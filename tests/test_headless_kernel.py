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

from mindsports import browser

ROOT = Path(__file__).resolve().parents[1]
BUNDLED = browser.bundled_browser_path(ROOT)


def wait_until(predicate, timeout: float = 15.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition not met before timeout")


@unittest.skipUnless(BUNDLED is not None, "bundled headless Chromium not installed")
class BundledHeadlessKernelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime = Path(self.tmp.name)
        self.env = os.environ.copy()
        self.env.pop("MINDSPORTS_CHROMIUM", None)
        self.env.update(
            {
                "MINDSPORTS_RUNTIME_DIR": str(self.runtime),
                "MINDSPORTS_STATE_DIR": str(self.runtime / "bin"),
                "MINDSPORTS_TMP_DIR": str(self.runtime / "tmp"),
                "MINDSPORTS_NO_POPUP": "1",
                "MINDSPORTS_DATA_DIR": str(self.runtime / "data"),
                "MINDSPORTS_NO_FRONTEND_WINDOW": "1",
            }
        )
        self.daemon: subprocess.Popen[bytes] | None = None

    def tearDown(self) -> None:
        if self.daemon is not None and self.daemon.poll() is None:
            self.daemon.send_signal(signal.SIGTERM)
            try:
                self.daemon.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.daemon.kill()
                self.daemon.wait(timeout=5)
        self.tmp.cleanup()

    def runtime_json(self, name: str):
        path = self.runtime / name
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return None

    def test_default_startup_uses_bundled_headless_shell_and_serves_app(self) -> None:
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
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        boot = wait_until(lambda: self.runtime_json("boot.json"))
        chromium = wait_until(lambda: self.runtime_json("chromium.json"))
        self.assertTrue(chromium["headless"])
        self.assertTrue(chromium["app_url"].startswith("http://127.0.0.1:"))
        self.assertIn("chromium_pid", boot)

        # The real headless Chromium kernel loaded the renderer page over HTTP.
        def loaded_page():
            targets = browser.cdp_targets(chromium["cdp_url"])
            for target in targets:
                if target.get("url", "").rstrip("/") == chromium["app_url"].rstrip("/"):
                    if "MindSportsStudio" in str(target.get("title", "")):
                        return target
            return None

        target = wait_until(loaded_page, timeout=10.0)
        self.assertEqual(target["type"], "page")

        with urllib.request.urlopen(chromium["app_url"] + "api/health", timeout=2) as response:
            health = json.loads(response.read().decode("utf-8"))
        self.assertEqual(health["status"], "ok")

        self.daemon.send_signal(signal.SIGTERM)
        self.assertEqual(self.daemon.wait(timeout=10), 0)


if __name__ == "__main__":
    unittest.main()
