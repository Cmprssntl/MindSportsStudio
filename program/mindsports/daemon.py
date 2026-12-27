"""Supervising daemon: singleton lock, boot lifecycle, crash handling."""

from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .lock import AlreadyRunning, SingletonLock
from .paths import ensure_runtime_dir, log_path, python_executable, runtime_environment
from .popup import show_error


def _log(runtime_dir: Path, message: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n"
    try:
        with open(log_path(runtime_dir, "daemon"), "a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass
    sys.stderr.write(line)
    sys.stderr.flush()


def _kill_process_group(pid: int, sig: int) -> None:
    if os.name == "nt":  # pragma: no cover - Windows path
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], check=False, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        pass
    except OSError:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def _stop_boot(proc: subprocess.Popen[Any], timeout: float = 5.0) -> None:
    if proc.poll() is not None:
        return
    _kill_process_group(proc.pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.05)
    _kill_process_group(proc.pid, signal.SIGKILL)
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass


def run_daemon(args: argparse.Namespace) -> int:
    runtime_dir = ensure_runtime_dir(args.runtime_dir)
    lock = SingletonLock(runtime_dir / "daemon.lock")
    try:
        lock.acquire()
    except AlreadyRunning as exc:
        _log(runtime_dir, f"already running: {exc}")
        return 0

    exit_code = 0
    failure_message: str | None = None
    boot_proc: subprocess.Popen[Any] | None = None
    shutdown_requested = False
    events: queue.Queue[dict[str, Any]] = queue.Queue()

    def handle_signal(signum: int, _frame: Any) -> None:
        nonlocal shutdown_requested
        shutdown_requested = True

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    try:
        boot_cmd = [
            python_executable(),
            "-m",
            "mindsports.boot",
            "--runtime-dir",
            str(runtime_dir),
        ]
        if args.renderer_dir:
            boot_cmd.extend(["--renderer-dir", str(args.renderer_dir)])
        if args.no_chromium:
            boot_cmd.append("--no-chromium")
        log_handle = open(log_path(runtime_dir, "boot_stderr"), "ab")
        boot_proc = subprocess.Popen(
            boot_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=log_handle,
            text=True,
            bufsize=1,
            start_new_session=(os.name != "nt"),
            env=runtime_environment(),
        )
        lock.update(boot_pid=boot_proc.pid)
        _log(runtime_dir, f"started boot pid={boot_proc.pid}")

        def pump_stdout() -> None:
            assert boot_proc is not None and boot_proc.stdout is not None
            for raw in boot_proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except ValueError:
                    parsed = {"event": "log", "message": line}
                if isinstance(parsed, dict):
                    events.put(parsed)

        reader = threading.Thread(target=pump_stdout, daemon=True)
        reader.start()

        while True:
            while True:
                try:
                    event = events.get_nowait()
                except queue.Empty:
                    break
                name = event.get("event")
                if name == "ready":
                    _log(runtime_dir, f"ready backend={event.get('backend_url')}")
                    lock.update(state="running")
                elif name == "error":
                    component = event.get("component", "unknown")
                    message = event.get("message", "unknown error")
                    failure_message = f"{component}: {message}"
                    _log(runtime_dir, f"child failure: {failure_message}")
                else:
                    _log(runtime_dir, f"event {name}: {event}")

            if failure_message and not shutdown_requested:
                exit_code = 1
                shutdown_requested = True
                _stop_boot(boot_proc)
                break

            if boot_proc.poll() is not None:
                # Drain remaining queued events.
                while True:
                    try:
                        event = events.get_nowait()
                    except queue.Empty:
                        break
                    if event.get("event") == "error":
                        component = event.get("component", "unknown")
                        message = event.get("message", "unknown error")
                        failure_message = f"{component}: {message}"
                if failure_message:
                    exit_code = 1
                elif shutdown_requested:
                    exit_code = 0
                elif boot_proc.returncode == 0:
                    exit_code = 0
                else:
                    failure_message = f"boot exited unexpectedly with code {boot_proc.returncode}"
                    exit_code = 1
                break

            if shutdown_requested:
                _stop_boot(boot_proc)
                break

            time.sleep(0.05)

        if shutdown_requested and boot_proc.poll() is None:
            _stop_boot(boot_proc)

        if failure_message:
            show_error("MindSportsStudio 启动失败", failure_message)
    finally:
        if boot_proc is not None and boot_proc.poll() is None:
            _stop_boot(boot_proc)
        for name in ("backend.json", "chromium.json", "boot.json", "exit.request"):
            try:
                (runtime_dir / name).unlink()
            except FileNotFoundError:
                pass
        lock.release("error" if failure_message else "stopped")
        _log(runtime_dir, f"exiting code={exit_code}")
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MindSportsStudio daemon")
    parser.add_argument("--runtime-dir", type=Path, default=None)
    parser.add_argument("--renderer-dir", type=Path, default=None)
    parser.add_argument("--no-chromium", action="store_true")
    args = parser.parse_args(argv)
    return run_daemon(args)


if __name__ == "__main__":
    raise SystemExit(main())
