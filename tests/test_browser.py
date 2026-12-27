from __future__ import annotations

import os as _os
import sys as _sys
from pathlib import Path as _Path

_ROOT = _Path(__file__).resolve().parents[1]
_PROGRAM = _ROOT / "program"
for _path in (_ROOT, _PROGRAM):
    if str(_path) not in _sys.path:
        _sys.path.insert(0, str(_path))
_pythonpath = _os.environ.get("PYTHONPATH", "")
if str(_PROGRAM) not in _pythonpath.split(_os.pathsep):
    _os.environ["PYTHONPATH"] = str(_PROGRAM) + (
        _os.pathsep + _pythonpath if _pythonpath else ""
    )

import unittest
from pathlib import Path

from mindsports import browser
from scripts.install_browser import download_url, platform_info


class BrowserArgsTests(unittest.TestCase):
    def test_headless_args_use_positional_url(self) -> None:
        args = browser.build_chromium_args(
            "http://127.0.0.1:1234/", 9222, Path("/tmp/profile"), headless=True
        )
        self.assertEqual(args[0], "http://127.0.0.1:1234/")
        self.assertIn("--remote-debugging-port=9222", args)
        self.assertFalse(any(arg.startswith("--app=") for arg in args))

    def test_full_browser_args_use_app_flag(self) -> None:
        args = browser.build_chromium_args(
            "http://127.0.0.1:1234/", 9222, Path("/tmp/profile"), headless=False
        )
        self.assertEqual(args[0], "--app=http://127.0.0.1:1234/")
        self.assertIn("--remote-debugging-port=9222", args)

    def test_headless_shell_detection(self) -> None:
        self.assertTrue(browser.is_headless_shell("/opt/chrome-headless-shell"))
        self.assertTrue(browser.is_headless_shell(r"C:\x\chrome-headless-shell.exe"))
        self.assertFalse(browser.is_headless_shell("/usr/bin/chromium"))

    def test_download_url_matches_platform(self) -> None:
        info = platform_info()
        if info is None:
            self.skipTest("unsupported platform")
        key, folder = info
        self.assertTrue(folder.startswith("chrome-headless-shell-"))
        url = download_url(browser.CHROME_HEADLESS_SHELL_VERSION, key)
        self.assertIn(f"/{browser.CHROME_HEADLESS_SHELL_VERSION}/{key}/", url)
        self.assertTrue(url.endswith(f"chrome-headless-shell-{key}.zip"))


if __name__ == "__main__":
    unittest.main()
