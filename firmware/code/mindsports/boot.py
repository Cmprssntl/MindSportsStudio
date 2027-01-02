"""Boot interpreter: spawn logic/render/user layers, report PIDs, then exit.

The daemon performs firmware validation and startup orchestration; this script
is launched from the active firmware slot's ``code/boot.py`` and hands the
three layer processes back to the daemon.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import browser
from .events import emit
from .net import allocate_port, backend_healthy
from .proc import silent_subprocess_kwargs
from .paths import (
    code_dir,
    ensure_runtime_dir,
    log_path,
    python_executable,
    renderer_dist_dir,
    runtime_environment,
)


def _terminate_children(children: dict[str, subprocess.Popen[Any]], timeout: float = 4.0) -> None:
    for proc in children.values():
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if all(proc.poll() is not None for proc in children.values()):
            return
        time.sleep(0.05)
    for proc in children.values():
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
    for proc in children.values():
        if proc.poll() is None:
            try:
                proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                pass


def _read_line_with_timeout(proc: subprocess.Popen[Any], timeout: float) -> str | None:
    result: list[str | None] = [None]
    done = threading.Event()

    def reader() -> None:
        try:
            line = proc.stdout.readline() if proc.stdout else ""
            result[0] = line if line else None
        except (OSError, ValueError):
            result[0] = None
        finally:
            done.set()

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    if not done.wait(timeout):
        return None
    return result[0]


def _layer_env() -> dict[str, str]:
    return runtime_environment()


def run_boot(args: argparse.Namespace) -> int:
    runtime_dir = ensure_runtime_dir(args.runtime_dir)
    for name in ("backend.json", "chromium.json", "boot.json", "exit.request"):
        try:
            (runtime_dir / name).unlink()
        except FileNotFoundError:
            pass

    children: dict[str, subprocess.Popen[Any]] = {}
    try:
        python = python_executable()
        layer_dir = code_dir()
        main_script = layer_dir / "main.py"
        tk_script = layer_dir / "tk.py"
        if not main_script.is_file() or not tk_script.is_file():
            raise RuntimeError(
                f"firmware code entry scripts missing in {layer_dir} "
                "(expected main.py and tk.py)"
            )

        # 1. Logic layer
        backend_log = open(log_path(runtime_dir, "backend"), "ab")
        backend_proc = subprocess.Popen(
            [
                python,
                str(main_script),
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--runtime-dir",
                str(runtime_dir),
                "--renderer-dir",
                str(args.renderer_dir or renderer_dist_dir()),
            ],
            stdin=subprocess.DEVNULL,
            stdout=backend_log,
            stderr=backend_log,
            env=_layer_env(),
            **silent_subprocess_kwargs(),
        )
        children["backend"] = backend_proc
        emit("component_started", component="backend", pid=backend_proc.pid)

        backend_info_path = runtime_dir / "backend.json"
        deadline = time.monotonic() + args.backend_timeout
        backend_info: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            if backend_proc.poll() is not None:
                raise RuntimeError(
                    f"backend exited early with code {backend_proc.returncode}"
                )
            if backend_info_path.is_file():
                try:
                    candidate = json.loads(backend_info_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    candidate = None
                if isinstance(candidate, dict) and candidate.get("url"):
                    if backend_healthy(str(candidate["url"])):
                        backend_info = candidate
                        break
            time.sleep(0.05)
        if backend_info is None:
            raise TimeoutError("backend did not become healthy in time")
        base_url = str(backend_info["url"]).rstrip("/") + "/"
        emit("component_ready", component="backend", url=base_url)

        # 2. Render layer (can be bypassed for headless framework tests)
        chromium_proc: subprocess.Popen[Any] | None = None
        cdp_url = ""
        headless = False
        if not args.no_chromium:
            chromium = browser.find_chromium()
            if not chromium:
                raise RuntimeError(
                    "Chromium not found; restore the bundled kernel under "
                    "lib/chrome-headless-shell, install Chromium/Chrome, or set "
                    "MINDSPORTS_CHROMIUM"
                )
            cdp_port = allocate_port()
            profile_dir = runtime_dir / "chromium-profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            headless = browser.is_headless_shell(chromium)
            chromium_args = browser.build_chromium_args(
                base_url, cdp_port, profile_dir, headless=headless
            )
            chromium_proc = browser.launch_chromium(
                chromium, chromium_args, log_path(runtime_dir, "chromium")
            )
            children["chromium"] = chromium_proc
            emit(
                "component_started",
                component="chromium",
                pid=chromium_proc.pid,
                cdp_port=cdp_port,
                headless=headless,
            )
            target = browser.wait_for_cdp(
                cdp_port,
                base_url,
                timeout=args.chromium_timeout,
                process=chromium_proc,
            )
            cdp_url = f"http://127.0.0.1:{cdp_port}"
            chromium_info_path = runtime_dir / "chromium.json"
            chromium_tmp = chromium_info_path.with_suffix(".json.tmp")
            chromium_tmp.write_text(
                json.dumps(
                    {
                        "pid": chromium_proc.pid,
                        "cdp_url": cdp_url,
                        "target": target,
                        "app_url": base_url,
                        "headless": headless,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            chromium_tmp.replace(chromium_info_path)
            emit(
                "component_ready",
                component="chromium",
                cdp_url=cdp_url,
                target=target,
                headless=headless,
            )

        # 3. User layer
        frontend_cmd = [
            python,
            str(tk_script),
            "--backend-url",
            base_url,
            "--runtime-dir",
            str(runtime_dir),
        ]
        if cdp_url:
            frontend_cmd.extend(["--cdp-url", cdp_url])
            if headless:
                frontend_cmd.append("--show-window")
        else:
            frontend_cmd.append("--no-cdp")
        frontend_log = open(log_path(runtime_dir, "frontend"), "ab")
        frontend_proc = subprocess.Popen(
            frontend_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=frontend_log,
            text=True,
            bufsize=1,
            env=_layer_env(),
            **silent_subprocess_kwargs(),
        )
        children["frontend"] = frontend_proc
        emit("component_started", component="frontend", pid=frontend_proc.pid)
        line = _read_line_with_timeout(frontend_proc, args.frontend_timeout)
        if line is None:
            if frontend_proc.poll() is not None:
                raise RuntimeError(
                    f"frontend exited early with code {frontend_proc.returncode}"
                )
            raise TimeoutError("frontend did not report ready in time")
        try:
            frontend_event = json.loads(line)
        except ValueError:
            frontend_event = {}
        if frontend_event.get("event") != "ready":
            raise RuntimeError(
                f"frontend did not become ready: {line.strip()[:200]}"
            )

        pids = {
            "backend": backend_proc.pid,
            "frontend": frontend_proc.pid,
            "chromium": chromium_proc.pid if chromium_proc else None,
        }
        emit(
            "ready",
            boot_pid=os.getpid(),
            backend_url=base_url,
            cdp_url=cdp_url,
            frontend_pid=frontend_proc.pid,
            chromium_pid=chromium_proc.pid if chromium_proc else None,
            backend_pid=backend_proc.pid,
            headless=headless,
            pids=pids,
        )
        # Hand the layer PIDs to the daemon; do not terminate children here.
        return 0
    except Exception as exc:  # noqa: BLE001 - report all startup failures to daemon
        emit("error", component="boot", message=str(exc))
        _terminate_children(children)
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MindSportsStudio boot interpreter")
    parser.add_argument("--runtime-dir", type=Path, default=None)
    parser.add_argument("--renderer-dir", type=Path, default=None)
    parser.add_argument("--no-chromium", action="store_true")
    parser.add_argument("--backend-timeout", type=float, default=10.0)
    parser.add_argument("--chromium-timeout", type=float, default=15.0)
    parser.add_argument("--frontend-timeout", type=float, default=10.0)
    args = parser.parse_args(argv)
    return run_boot(args)


if __name__ == "__main__":
    raise SystemExit(main())
