"""Error dialog used by the daemon when a child process fails unexpectedly."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys

from .proc import silent_subprocess_kwargs


def _write_stderr(message: str) -> None:
    if sys.stderr is not None:
        sys.stderr.write(message)


def _has_display() -> bool:
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


def _windows_message_box(title: str, message: str, flags: int) -> int | None:
    if sys.platform != "win32":
        return None
    try:
        return int(ctypes.windll.user32.MessageBoxW(None, message, title, flags))
    except Exception:  # noqa: BLE001
        return None


def show_error(title: str, message: str) -> None:
    """Best-effort native error popup; never blocks or raises."""
    if os.environ.get("MINDSPORTS_NO_POPUP"):
        _write_stderr(f"[popup] {title}: {message}\n")
        return
    if not _has_display():
        _write_stderr(f"[popup] {title}: {message}\n")
        return
    if sys.platform == "win32":
        if _windows_message_box(title, message, 0x10) is not None:
            return
    try:
        if shutil.which("zenity"):
            subprocess.run(
                ["zenity", "--error", "--title", title, "--text", message, "--no-wrap"],
                check=False,
                timeout=30,
                **silent_subprocess_kwargs(),
            )
            return
        if shutil.which("kdialog"):
            subprocess.run(
                ["kdialog", "--title", title, "--error", message],
                check=False,
                timeout=30,
                **silent_subprocess_kwargs(),
            )
            return
        if shutil.which("notify-send"):
            subprocess.run(
                ["notify-send", "--urgency", "critical", title, message],
                check=False,
                timeout=10,
                **silent_subprocess_kwargs(),
            )
            return
    except (OSError, subprocess.SubprocessError):
        pass
    _write_stderr(f"[popup] {title}: {message}\n")


def ask_yes_no(title: str, message: str, *, default: bool = True) -> bool:
    """Best-effort native yes/no dialog used for partition/repair decisions."""
    if os.environ.get("MINDSPORTS_NO_POPUP"):
        _write_stderr(f"[popup yes/no default={default}] {title}: {message}\n")
        return default
    if not _has_display():
        _write_stderr(f"[popup yes/no default={default}] {title}: {message}\n")
        return default
    if sys.platform == "win32":
        answer = _windows_message_box(
            title,
            message,
            0x24 if default else 0x24 | 0x100,  # MB_YESNO | MB_ICONQUESTION
        )
        if answer is not None:
            return answer == 6  # IDYES
    try:
        if shutil.which("zenity"):
            result = subprocess.run(
                [
                    "zenity",
                    "--question",
                    "--title",
                    title,
                    "--text",
                    message,
                    "--no-wrap",
                ],
                check=False,
                timeout=60,
                **silent_subprocess_kwargs(),
            )
            return result.returncode == 0
        if shutil.which("kdialog"):
            result = subprocess.run(
                ["kdialog", "--title", title, "--yesno", message],
                check=False,
                timeout=60,
                **silent_subprocess_kwargs(),
            )
            return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        pass
    return default
