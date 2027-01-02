"""Supervising daemon: singleton lock, firmware validation, A/B OTA lifecycle."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import paths
from .control import DaemonControlServer
from .i18n import tr
from .lock import AlreadyRunning, SingletonLock
from .ota import package as ota_package
from .ota import service as ota_service
from .ota import state as ota_state
from .ota.package import OtaError, RestoreError
from .popup import ask_yes_no, show_error
from .proc import silent_subprocess_kwargs


def _log(runtime_dir: Path, message: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n"
    try:
        with open(paths.log_path(runtime_dir, "daemon"), "a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass
    if sys.stderr is not None:
        sys.stderr.write(line)
        sys.stderr.flush()


def _enable_subreaper() -> None:
    """Adopt orphaned layer processes on Linux so exit statuses can be reaped."""
    if not sys.platform.startswith("linux"):
        return
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(36, 1, 0, 0, 0)  # PR_SET_CHILD_SUBREAPER
    except Exception:  # noqa: BLE001
        pass


def _windows_process_status(pid: int) -> tuple[bool, int | None]:
    """Return ``(alive, exit_code)`` for a Windows PID without killing it."""
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x00100000 | 0x1000, False, int(pid))
        if not handle:
            return False, None
        try:
            code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False, None
            if code.value == 259:  # STILL_ACTIVE
                return True, None
            return False, int(code.value)
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return False, None


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":  # pragma: no cover - Windows path
        # os.kill(pid, 0) terminates the process on Windows; query the handle.
        alive, _ = _windows_process_status(pid)
        return alive
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill_pids(pids: list[int], sig: int) -> None:
    for pid in pids:
        if not pid or not _pid_alive(pid):
            continue
        try:
            if os.name == "nt":  # pragma: no cover - Windows path
                taskkill = shutil.which("taskkill")
                if taskkill:
                    subprocess.run(
                        [taskkill, "/T", "/F", "/PID", str(pid)],
                        check=False,
                        timeout=5,
                        **silent_subprocess_kwargs(),
                    )
                else:
                    kernel32 = ctypes.windll.kernel32
                    handle = kernel32.OpenProcess(0x0001, False, int(pid))
                    if handle:
                        try:
                            kernel32.TerminateProcess(handle, 1)
                        finally:
                            kernel32.CloseHandle(handle)
            else:
                os.kill(pid, sig)
        except (OSError, subprocess.SubprocessError):
            pass


def _kill_group(pgid: int | None, sig: int) -> None:
    if os.name == "nt" or not pgid:
        return
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        pass
    except OSError:
        pass


def _stop_layers(pgid: int | None, pids: dict[str, int | None], timeout: float = 4.0) -> None:
    active = [int(pid) for pid in pids.values() if isinstance(pid, int) and pid > 0]
    if os.name == "nt":  # pragma: no cover - Windows path
        _kill_pids(active, signal.SIGTERM)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and any(_pid_alive(pid) for pid in active):
            time.sleep(0.05)
        _kill_pids(active, signal.SIGKILL)
        return
    _kill_group(pgid, signal.SIGTERM)
    _kill_pids(active, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and any(_pid_alive(pid) for pid in active):
        time.sleep(0.05)
    _kill_group(pgid, signal.SIGKILL)
    _kill_pids(active, signal.SIGKILL)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and any(_pid_alive(pid) for pid in active):
        time.sleep(0.05)
    # Drain adopted statuses so no zombies linger.
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except (ChildProcessError, OSError):
            break
        if pid <= 0:
            break


@dataclass
class BootLaunch:
    boot_pid: int
    pgid: int | None
    pids: dict[str, int | None]
    ready: dict[str, Any] = field(default_factory=dict)


class BootFailure(RuntimeError):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _launch_boot(
    slot: str,
    args: argparse.Namespace,
    runtime_dir: Path,
) -> BootLaunch:
    slot_dir = ota_state.slot_dir(slot)
    boot_script = slot_dir / "code" / "boot.py"
    if not boot_script.is_file():
        raise BootFailure(f"boot.py not found in firmware slot {slot} ({boot_script})")
    env = paths.runtime_environment()
    code = slot_dir / "code"
    env["MINDSPORTS_ROOT"] = str(paths.app_root())
    env["MINDSPORTS_FIRMWARE_DIR"] = str(slot_dir)
    env["MINDSPORTS_LIB_DIR"] = str(paths.lib_dir())
    env["MINDSPORTS_TMP_DIR"] = str(paths.tmp_dir())
    env["MINDSPORTS_DATA_DIR"] = str(paths.data_dir())
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    parts = [str(code)]
    for part in env.get("PYTHONPATH", "").split(os.pathsep):
        if part and part not in parts:
            parts.append(part)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    boot_cmd = [
        paths.python_executable(),
        str(boot_script),
        "--runtime-dir",
        str(runtime_dir),
    ]
    if args.renderer_dir:
        boot_cmd.extend(["--renderer-dir", str(args.renderer_dir)])
    if args.no_chromium:
        boot_cmd.append("--no-chromium")
    log_handle = open(paths.log_path(runtime_dir, "boot_stderr"), "ab")
    try:
        proc = subprocess.Popen(
            boot_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=log_handle,
            text=True,
            bufsize=1,
            cwd=str(paths.app_root()),
            start_new_session=(os.name != "nt"),
            env=env,
            **silent_subprocess_kwargs(),
        )
    except OSError as exc:
        log_handle.close()
        raise BootFailure(f"failed to launch boot.py: {exc}") from exc
    pgid = proc.pid if os.name != "nt" else None

    events: queue.Queue[dict[str, Any]] = queue.Queue()

    def pump_stdout() -> None:
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except ValueError:
                    parsed = {"event": "log", "message": line}
                if isinstance(parsed, dict):
                    events.put(parsed)
        except (OSError, ValueError):
            pass

    reader = threading.Thread(target=pump_stdout, daemon=True)
    reader.start()

    pids: dict[str, int] = {}
    ready_event: dict[str, Any] | None = None
    error_message: str | None = None
    deadline = time.monotonic() + 45.0
    while time.monotonic() < deadline:
        while True:
            try:
                event = events.get_nowait()
            except queue.Empty:
                break
            name = event.get("event")
            if name == "component_started":
                component = str(event.get("component") or "")
                pid = event.get("pid")
                if component and isinstance(pid, int):
                    pids[component] = pid
                    _log(runtime_dir, f"layer {component} started pid={pid}")
            elif name == "error":
                component = event.get("component", "boot")
                message = event.get("message", "unknown error")
                error_message = f"{component}: {message}"
            elif name == "ready":
                ready_event = event
        if ready_event is not None:
            break
        if error_message is not None:
            break
        if proc.poll() is not None:
            # Drain any final queued events.
            time.sleep(0.05)
            while True:
                try:
                    event = events.get_nowait()
                except queue.Empty:
                    break
                if event.get("event") == "ready":
                    ready_event = event
                elif event.get("event") == "error":
                    error_message = f"{event.get('component', 'boot')}: {event.get('message')}"
                elif event.get("event") == "component_started":
                    component = str(event.get("component") or "")
                    pid = event.get("pid")
                    if component and isinstance(pid, int):
                        pids[component] = pid
            if ready_event is None and error_message is None:
                tail = ""
                try:
                    stderr_path = paths.log_path(runtime_dir, "boot_stderr")
                    if stderr_path.is_file():
                        tail = stderr_path.read_text(encoding="utf-8", errors="replace")[-400:]
                except OSError:
                    pass
                error_message = (
                    f"boot exited with code {proc.returncode}"
                    + (f": {tail.strip().splitlines()[-1]}" if tail.strip() else "")
                )
            break
        time.sleep(0.05)

    if ready_event is None:
        if error_message is None:
            error_message = "boot did not become ready in time"
        _kill_group(pgid, signal.SIGTERM)
        _kill_pids([int(pid) for pid in pids.values()], signal.SIGTERM)
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        raise BootFailure(error_message)

    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
    layer_pids: dict[str, int | None] = {
        "backend": pids.get("backend") or ready_event.get("backend_pid"),
        "frontend": pids.get("frontend") or ready_event.get("frontend_pid"),
        "chromium": pids.get("chromium") or ready_event.get("chromium_pid"),
    }
    # Prefer explicit pids dict from ready if present.
    ready_pids = ready_event.get("pids")
    if isinstance(ready_pids, dict):
        for key in ("backend", "frontend", "chromium"):
            value = ready_pids.get(key)
            if isinstance(value, int):
                layer_pids[key] = value
    log_handle.close()
    return BootLaunch(boot_pid=proc.pid, pgid=pgid, pids=layer_pids, ready=ready_event)


def _read_settings() -> dict[str, Any]:
    path = paths.data_dir() / "settings.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _maybe_auto_check_update(runtime_info: dict[str, Any], runtime_dir: Path) -> None:
    if not _read_settings().get("auto_check_update"):
        return

    def worker() -> None:
        try:
            result = ota_service.check_for_update(manual=False)
            if result.get("update_available"):
                runtime_info["update_available"] = result.get("latest_version")
        except Exception as exc:  # noqa: BLE001 - auto check must stay silent
            _log(runtime_dir, f"auto update check failed: {exc}")

    threading.Thread(target=worker, name="auto-update-check", daemon=True).start()


def _cleanup_runtime_files(runtime_dir: Path) -> None:
    for name in ("backend.json", "chromium.json", "boot.json", "exit.request"):
        try:
            (runtime_dir / name).unlink()
        except FileNotFoundError:
            pass


def _clear_data_freeze(runtime_dir: Path) -> None:
    try:
        (runtime_dir / "data.freeze").unlink()
    except FileNotFoundError:
        pass


def _write_boot_info(runtime_dir: Path, launch: BootLaunch, slot: str) -> None:
    backend_url = str(launch.ready.get("backend_url") or "")
    cdp_url = str(launch.ready.get("cdp_url") or "")
    payload = {
        "pid": launch.boot_pid,
        "slot": slot,
        "state": "running",
        "backend_url": backend_url,
        "cdp_url": cdp_url,
        "frontend_pid": launch.pids.get("frontend"),
        "chromium_pid": launch.pids.get("chromium"),
        "backend_pid": launch.pids.get("backend"),
    }
    ota_state.atomic_write_json(runtime_dir / "boot.json", payload)


def _partition_choice() -> str:
    override = os.environ.get("MINDSPORTS_PARTITION_CHOICE", "").strip().lower()
    if override in {"accept", "repair", "yes", "no"}:
        return "accept" if override in {"accept", "yes"} else "repair"
    trusted = ask_yes_no(
        tr("partitionWarningTitle"),
        tr("partitionWarningBody"),
        default=True,
    )
    return "accept" if trusted else "repair"


def _prompt_repair(reason: str) -> bool:
    override = os.environ.get("MINDSPORTS_PARTITION_CHOICE", "").strip().lower()
    if override in {"repair", "no"}:
        return True
    if override in {"accept", "yes"}:
        return False
    env_repair = os.environ.get("MINDSPORTS_REPAIR_PROMPT", "").strip().lower()
    if env_repair in {"1", "yes", "true", "repair"}:
        return True
    if env_repair in {"0", "no", "false"}:
        return False
    return ask_yes_no(
        tr("firmwareCorruptTitle"),
        tr("firmwareCorruptPrompt", reason=reason),
        default=False,
    )


def _monitor_layers(
    launch: BootLaunch,
    runtime_dir: Path,
    *,
    shutdown_state: dict[str, bool],
) -> tuple[bool, str | None]:
    """Poll the three layer PIDs and reap exit codes; returns (normal, error)."""
    pids = {
        name: pid
        for name, pid in launch.pids.items()
        if isinstance(pid, int) and pid > 0
    }
    exited: dict[int, int] = {}
    while True:
        # Reap orphaned layers (reparented to subreaper daemon on Linux).
        # Windows has no waitpid/WNOHANG; query process handles instead.
        if os.name == "nt":  # pragma: no cover - Windows path
            for name, pid in pids.items():
                if pid in exited:
                    continue
                alive, code = _windows_process_status(pid)
                if not alive:
                    exited[pid] = (
                        code
                        if code is not None
                        else (0 if name in {"frontend", "chromium"} else 1)
                    )
        elif hasattr(os, "waitpid") and hasattr(os, "WNOHANG"):
            while True:
                try:
                    pid, status = os.waitpid(-1, os.WNOHANG)
                except (ChildProcessError, OSError):
                    break
                if pid <= 0:
                    break
                if os.WIFEXITED(status):
                    code = os.WEXITSTATUS(status)
                elif os.WIFSIGNALED(status):
                    code = -os.WTERMSIG(status)
                else:
                    code = 1
                exited[pid] = code
        if shutdown_state.get("requested"):
            _stop_layers(launch.pgid, launch.pids)
            return True, None
        failure: str | None = None
        normal = False
        for name in ("backend", "chromium", "frontend"):
            pid = pids.get(name)
            if not pid:
                continue
            if pid in exited:
                code = exited[pid]
            elif not _pid_alive(pid):
                # Non-Linux fallback or status already reaped.
                code = 0 if name in {"frontend", "chromium"} else 1
            else:
                continue
            if name == "frontend" and code == 0:
                normal = True
                break
            if name == "chromium" and code == 0:
                normal = True
                break
            if name == "backend":
                failure = f"backend exited unexpectedly with code {code}"
                break
            failure = f"{name} exited unexpectedly with code {code}"
            break
        if normal:
            _stop_layers(launch.pgid, launch.pids)
            return True, None
        if failure:
            _stop_layers(launch.pgid, launch.pids)
            return False, failure
        time.sleep(0.05)


def _run_installer_mode(txn_dir: Path) -> int:
    return ota_service.installer_main(txn_dir)


def run_daemon(args: argparse.Namespace) -> int:
    runtime_dir = paths.ensure_runtime_dir(args.runtime_dir)
    paths.ensure_tmp_dir()
    try:
        ota_state.ensure_initialized()
    except Exception as exc:  # noqa: BLE001
        _log(runtime_dir, f"state initialization failed: {exc}")
        show_error(tr("launchFailedTitle"), str(exc))
        return 1
    if not ota_state.read_pending():
        _clear_data_freeze(runtime_dir)
    lock = SingletonLock(ota_state.daemon_lock_path())
    try:
        lock.acquire()
    except AlreadyRunning as exc:
        _log(runtime_dir, f"already running: {exc}")
        return 0

    _enable_subreaper()
    exit_code = 0
    failure_message: str | None = None
    shutdown_state = {"requested": False}
    runtime_info: dict[str, Any] = {
        "state": "starting",
        "pid": os.getpid(),
        "pids": {},
        "slot": None,
    }

    def handle_signal(signum: int, _frame: Any) -> None:
        shutdown_state["requested"] = True

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    def status_provider() -> dict[str, Any]:
        info = ota_state.read_version_info()
        return {
            "state": runtime_info.get("state"),
            "pid": os.getpid(),
            "version": info.get("current_version"),
            "active_slot": ota_state.active_slot(),
            "modified": ota_state.read_modified(),
            "pending": bool(ota_state.read_pending()),
            "slot": runtime_info.get("slot"),
            "pids": runtime_info.get("pids", {}),
            "backend_url": runtime_info.get("backend_url"),
            "cdp_url": runtime_info.get("cdp_url"),
            "update_available": runtime_info.get("update_available"),
            "update_status": ota_service.read_update_status(),
        }

    control = DaemonControlServer(runtime_dir, status_provider)
    try:
        control.start()
    except Exception as exc:  # noqa: BLE001
        _log(runtime_dir, f"failed to start control server: {exc}")

    try:
        while True:
            pending = ota_state.read_pending()
            if pending is not None:
                target_slot = str(pending.get("target_slot") or "B")
                target_dir = ota_state.slot_dir(target_slot)
                try:
                    actual_hash = ota_state.compute_tree_hash(target_dir)
                    if actual_hash != pending.get("target_hash"):
                        raise OtaError(
                            "target firmware hash mismatch before activation"
                        )
                    ota_package.run_tests(pending)
                except Exception as exc:  # noqa: BLE001
                    _log(runtime_dir, f"pending validation failed: {exc}")
                    try:
                        ota_package.rollback_pending(pending, "test")
                    except RestoreError as restore_exc:
                        failure_message = tr("restoreFailed", error=restore_exc)
                        _log(runtime_dir, failure_message)
                        show_error(tr("updateFailedTitle"), failure_message)
                        exit_code = 1
                        break
                    show_error(
                        tr("updateFailedTitle"),
                        tr("pendingRollback", error=exc),
                    )
                    continue
                ota_package.apply_pending(pending)
                runtime_info["state"] = "starting"
                try:
                    launch = _launch_boot(target_slot, args, runtime_dir)
                except BootFailure as exc:
                    _log(runtime_dir, f"new firmware boot failed: {exc}")
                    try:
                        ota_package.rollback_pending(pending, "boot")
                    except RestoreError as restore_exc:
                        failure_message = tr("restoreFailed", error=restore_exc)
                        _log(runtime_dir, failure_message)
                        show_error(tr("updateFailedTitle"), failure_message)
                        exit_code = 1
                        break
                    show_error(
                        tr("updateFailedTitle"),
                        tr("bootRollback", error=exc),
                    )
                    continue
                ota_package.finalize_pending(pending)
                _write_boot_info(runtime_dir, launch, target_slot)
                runtime_info.update(
                    {
                        "state": "running",
                        "slot": target_slot,
                        "pids": dict(launch.pids),
                        "backend_url": launch.ready.get("backend_url"),
                        "cdp_url": launch.ready.get("cdp_url"),
                    }
                )
                lock.update(state="running", slot=target_slot)
                _clear_data_freeze(runtime_dir)
                _log(runtime_dir, f"ready slot={target_slot} version={ota_state.current_version()}")
                _maybe_auto_check_update(runtime_info, runtime_dir)
                normal, error = _monitor_layers(
                    launch, runtime_dir, shutdown_state=shutdown_state
                )
                if error:
                    failure_message = error
                exit_code = 0 if normal and not failure_message else 1
                break

            # No pending update: validate the active slot.
            active = ota_state.active_slot()
            active_dir = ota_state.slot_dir(active)
            boot_script = active_dir / "code" / "boot.py"
            if not boot_script.is_file():
                reason = tr("bootMissing", slot=active)
                if _prompt_repair(reason):
                    result = ota_service.emergency_repair()
                    if result.get("ok"):
                        _log(runtime_dir, "emergency repair installed; retrying startup")
                        continue
                    failure_message = tr("emergencyRepairFailed", error=result.get("error"))
                    show_error(tr("repairFailedTitle"), failure_message)
                    exit_code = 1
                    break
                failure_message = reason
                show_error(tr("launchFailedTitle"), failure_message)
                exit_code = 1
                break

            try:
                actual_hash = ota_state.compute_tree_hash(active_dir)
            except OSError as exc:
                failure_message = tr("verifyFailed", error=exc)
                show_error(tr("launchFailedTitle"), failure_message)
                exit_code = 1
                break
            recorded = ota_state.read_firmware_hash()
            if recorded != actual_hash:
                _log(
                    runtime_dir,
                    f"partition hash mismatch slot={active} recorded={recorded} actual={actual_hash}",
                )
                if _partition_choice() == "accept":
                    ota_state.write_firmware_hash(actual_hash)
                    ota_state.write_modified(True)
                else:
                    result = ota_service.emergency_repair()
                    if result.get("ok"):
                        _log(runtime_dir, "repair installed for modified partition; retrying")
                        continue
                    failure_message = tr("repairFailed", error=result.get("error"))
                    show_error(tr("repairFailedTitle"), failure_message)
                    exit_code = 1
                    break
            try:
                launch = _launch_boot(active, args, runtime_dir)
            except BootFailure as exc:
                _log(runtime_dir, f"boot failed in slot {active}: {exc}")
                if _prompt_repair(tr("firmwareBootFailed", error=exc)):
                    result = ota_service.emergency_repair()
                    if result.get("ok"):
                        _log(runtime_dir, "emergency repair installed; retrying startup")
                        continue
                    failure_message = tr("emergencyRepairFailed", error=result.get("error"))
                    show_error(tr("repairFailedTitle"), failure_message)
                    exit_code = 1
                    break
                failure_message = exc.message
                show_error(tr("launchFailedTitle"), failure_message)
                exit_code = 1
                break
            _write_boot_info(runtime_dir, launch, active)
            runtime_info.update(
                {
                    "state": "running",
                    "slot": active,
                    "pids": dict(launch.pids),
                    "backend_url": launch.ready.get("backend_url"),
                    "cdp_url": launch.ready.get("cdp_url"),
                }
            )
            lock.update(state="running", slot=active)
            _clear_data_freeze(runtime_dir)
            _log(
                runtime_dir,
                f"ready slot={active} version={ota_state.current_version()}",
            )
            _maybe_auto_check_update(runtime_info, runtime_dir)
            normal, error = _monitor_layers(
                launch, runtime_dir, shutdown_state=shutdown_state
            )
            if error:
                failure_message = error
            exit_code = 0 if normal and not failure_message else 1
            break

        if failure_message:
            _log(runtime_dir, f"failure: {failure_message}")
            show_error(tr("runtimeFailedTitle"), failure_message)
            exit_code = 1
    finally:
        try:
            control.stop()
        except Exception:  # noqa: BLE001
            pass
        _cleanup_runtime_files(runtime_dir)
        lock.release("error" if failure_message else "stopped")
        _log(runtime_dir, f"exiting code={exit_code}")
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MindSportsStudio daemon")
    parser.add_argument("--runtime-dir", type=Path, default=None)
    parser.add_argument("--renderer-dir", type=Path, default=None)
    parser.add_argument("--no-chromium", action="store_true")
    parser.add_argument("--install-ota", type=Path, default=None, metavar="TXN_DIR")
    args = parser.parse_args(argv)
    if args.install_ota is not None:
        return _run_installer_mode(args.install_ota)
    return run_daemon(args)


if __name__ == "__main__":
    raise SystemExit(main())
