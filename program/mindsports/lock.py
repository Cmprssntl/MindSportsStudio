"""Cross-platform singleton lock held by the daemon."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

if os.name == "nt":  # pragma: no cover - exercised on Windows only
    import msvcrt
else:
    import fcntl


class AlreadyRunning(RuntimeError):
    def __init__(self, info: dict[str, Any] | None) -> None:
        self.info = info or {}
        pid = self.info.get("pid")
        super().__init__(f"another instance is already running (pid={pid})")


class SingletonLock:
    """Advisory file lock plus PID metadata.

    The OS releases the advisory lock automatically if the daemon crashes, so a
    stale file left behind never blocks the next launch.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle = None

    def _read_info(self) -> dict[str, Any]:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def _try_lock(self, handle: Any) -> bool:
        try:
            if os.name == "nt":  # pragma: no cover
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+", encoding="utf-8")
        if not self._try_lock(handle):
            info = self._read_info()
            handle.close()
            raise AlreadyRunning(info)
        self._handle = handle
        self.write({"pid": os.getpid(), "state": "running", "started_at": time.time()})

    def write(self, info: dict[str, Any]) -> None:
        if self._handle is None:
            return
        self._handle.seek(0)
        self._handle.truncate()
        self._handle.write(json.dumps(info, ensure_ascii=False))
        self._handle.flush()
        try:
            os.fsync(self._handle.fileno())
        except OSError:
            pass

    def update(self, **fields: Any) -> None:
        info = self._read_info()
        info.update(fields)
        self.write(info)

    def release(self, final_state: str = "stopped") -> None:
        if self._handle is None:
            return
        try:
            info = self._read_info()
            info.update({"state": final_state, "exited_at": time.time()})
            self.write(info)
        finally:
            try:
                if os.name == "nt":  # pragma: no cover
                    self._handle.seek(0)
                    msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            self._handle.close()
            self._handle = None
