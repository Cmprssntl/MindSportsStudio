from __future__ import annotations

import os as _os
import sys as _sys
from pathlib import Path as _Path

_ROOT = _Path(__file__).resolve().parents[1]
_PROGRAM = _ROOT / "firmware" / "code"
for _path in (_ROOT, _PROGRAM):
    if str(_path) not in _sys.path:
        _sys.path.insert(0, str(_path))
_pythonpath = _os.environ.get("PYTHONPATH", "")
if str(_PROGRAM) not in _pythonpath.split(_os.pathsep):
    _os.environ["PYTHONPATH"] = str(_PROGRAM) + (
        _os.pathsep + _pythonpath if _pythonpath else ""
    )

import tempfile
import unittest
from pathlib import Path

from mindsports.lock import AlreadyRunning, SingletonLock


class SingletonLockTests(unittest.TestCase):
    def test_second_acquire_fails_until_released(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "daemon.lock"
            first = SingletonLock(path)
            second = SingletonLock(path)
            first.acquire()
            try:
                with self.assertRaises(AlreadyRunning):
                    second.acquire()
            finally:
                first.release("stopped")

            second.acquire()
            second.release("stopped")
            self.assertIn("stopped", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
