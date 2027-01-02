"""Cross-platform helpers for spawning child processes quietly."""

from __future__ import annotations

import subprocess
import sys
from typing import Any


def silent_subprocess_kwargs() -> dict[str, Any]:
    """Extra Popen/run kwargs preventing console windows on Windows.

    GUI applications on Windows otherwise flash a black console window for
    every engine, audio player or helper process they launch.  On other
    platforms this returns an empty mapping so callers stay unchanged.
    """
    if sys.platform != "win32":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    kwargs: dict[str, Any] = {"startupinfo": startupinfo}
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if creationflags:
        kwargs["creationflags"] = creationflags
    return kwargs
