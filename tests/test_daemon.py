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

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAKE_CHROMIUM = ROOT / "tests" / "fakes" / "fake_chromium.py"


def wait_until(predicate, timeout: float = 10.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition not met before timeout")


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class DaemonIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime = Path(self.tmp.name)
        self.env = os.environ.copy()
        self.env.update(
            {
                "MINDSPORTS_RUNTIME_DIR": str(self.runtime),
                "MINDSPORTS_STATE_DIR": str(self.runtime / "bin"),
                "MINDSPORTS_TMP_DIR": str(self.runtime / "tmp"),
                "MINDSPORTS_CHROMIUM": str(FAKE_CHROMIUM),
                "MINDSPORTS_NO_POPUP": "1",
                "MINDSPORTS_DATA_DIR": str(self.runtime / "data"),
            }
        )
        self.daemon: subprocess.Popen[bytes] | None = None

    def tearDown(self) -> None:
        if self.daemon is not None and self.daemon.poll() is None:
            self.daemon.kill()
            self.daemon.wait(timeout=5)
        # Defensive cleanup in case a failed assertion left a process group.
        boot_file = self.runtime / "boot.json"
        if boot_file.is_file():
            try:
                data = json.loads(boot_file.read_text(encoding="utf-8"))
                for key in ("pid", "frontend_pid", "chromium_pid"):
                    pid = data.get(key)
                    if isinstance(pid, int) and pid_alive(pid):
                        os.kill(pid, signal.SIGKILL)
                backend_file = self.runtime / "backend.json"
                if backend_file.is_file():
                    backend = json.loads(backend_file.read_text(encoding="utf-8"))
                    pid = backend.get("pid")
                    if isinstance(pid, int) and pid_alive(pid):
                        os.kill(pid, signal.SIGKILL)
            except (OSError, ValueError):
                pass
        self.tmp.cleanup()

    def start_daemon(self, extra_env: dict[str, str] | None = None) -> subprocess.Popen[bytes]:
        env = self.env.copy()
        if extra_env:
            env.update(extra_env)
        self.daemon = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "mindsports",
                "--runtime-dir",
                str(self.runtime),
                "--renderer-dir",
                str(ROOT / "firmware" / "resources" / "renderer"),
            ],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return self.daemon

    def runtime_json(self, name: str):
        path = self.runtime / name
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return None

    def test_full_startup_duplicate_and_clean_shutdown(self) -> None:
        daemon = self.start_daemon()
        boot = wait_until(lambda: self.runtime_json("boot.json"))
        self.assertEqual(boot["state"], "running")
        self.assertTrue(boot["backend_url"].startswith("http://127.0.0.1:"))

        with urllib.request.urlopen(boot["backend_url"] + "/api/health", timeout=2) as response:
            health = json.loads(response.read().decode("utf-8"))
        self.assertEqual(health["status"], "ok")

        lock_info = json.loads((self.runtime / "bin" / "daemon.lock").read_text(encoding="utf-8"))
        self.assertEqual(lock_info["pid"], daemon.pid)
        self.assertEqual(lock_info["state"], "running")

        # Second daemon must exit quickly because the singleton lock is held.
        duplicate = subprocess.run(
            [sys.executable, "-m", "mindsports", "--runtime-dir", str(self.runtime)],
            cwd=ROOT,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(duplicate.returncode, 0)
        self.assertIn("already running", duplicate.stderr)

        children = [
            boot["pid"],
            boot["frontend_pid"],
            boot["chromium_pid"],
            health["pid"],
        ]
        self.assertTrue(all(isinstance(pid, int) for pid in children))

        daemon.send_signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(timeout=10), 0)
        wait_until(lambda: not any(pid_alive(pid) for pid in children if pid))
        self.assertFalse((self.runtime / "boot.json").exists())
        self.assertEqual(
            json.loads((self.runtime / "bin" / "daemon.lock").read_text(encoding="utf-8"))[
                "state"
            ],
            "stopped",
        )

    def test_child_crash_reports_error_and_cleans_up(self) -> None:
        daemon = self.start_daemon(
            {
                "FAKE_CHROMIUM_FAIL_AFTER": "0.4",
                "FAKE_CHROMIUM_FAIL_CODE": "7",
            }
        )
        wait_until(lambda: self.runtime_json("backend.json"))
        backend = self.runtime_json("backend.json")
        boot = wait_until(lambda: self.runtime_json("boot.json"))
        children = [
            boot["pid"],
            boot["frontend_pid"],
            boot["chromium_pid"],
            backend["pid"],
        ]

        self.assertEqual(daemon.wait(timeout=10), 1)
        wait_until(lambda: not any(pid_alive(pid) for pid in children if pid))
        self.assertEqual(
            json.loads((self.runtime / "bin" / "daemon.lock").read_text(encoding="utf-8"))[
                "state"
            ],
            "error",
        )
        self.assertFalse((self.runtime / "boot.json").exists())
        self.assertFalse((self.runtime / "backend.json").exists())

    def test_closing_chromium_window_is_clean_shutdown(self) -> None:
        daemon = self.start_daemon({"FAKE_CHROMIUM_EXIT_AFTER": "1.0"})
        wait_until(lambda: self.runtime_json("boot.json"))
        self.assertEqual(daemon.wait(timeout=10), 0)
        self.assertEqual(
            json.loads((self.runtime / "bin" / "daemon.lock").read_text(encoding="utf-8"))[
                "state"
            ],
            "stopped",
        )


if __name__ == "__main__":
    unittest.main()
