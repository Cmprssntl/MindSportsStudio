"""Error dialog used by the daemon when a child process fails unexpectedly."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from .proc import silent_subprocess_kwargs


def _has_display() -> bool:
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


def show_error(title: str, message: str) -> None:
    """Best-effort native error popup; never blocks or raises."""
    if os.environ.get("MINDSPORTS_NO_POPUP"):
        sys.stderr.write(f"[popup] {title}: {message}\n")
        return
    if not _has_display():
        sys.stderr.write(f"[popup] {title}: {message}\n")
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
    sys.stderr.write(f"[popup] {title}: {message}\n")


def ask_yes_no(title: str, message: str, *, default: bool = True) -> bool:
    """Best-effort native yes/no dialog used for partition/repair decisions."""
    if os.environ.get("MINDSPORTS_NO_POPUP"):
        sys.stderr.write(f"[popup yes/no default={default}] {title}: {message}\n")
        return default
    if not _has_display():
        sys.stderr.write(f"[popup yes/no default={default}] {title}: {message}\n")
        return default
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
