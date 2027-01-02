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

import os
import sys
import tempfile
import unittest
from pathlib import Path

from mindsports import browser
from scripts.verify_browser import check as verify_browser_check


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
        self.assertTrue(browser.is_headless_shell("/opt/chromium-headless-shell"))
        self.assertTrue(browser.is_headless_shell(r"C:\x\chrome-headless-shell.exe"))
        self.assertFalse(browser.is_headless_shell("/usr/bin/chromium"))

    def test_bundled_browser_uses_distro_build_and_licenses(self) -> None:
        if browser.bundled_platform_key() is None:
            self.skipTest("no bundled Chromium build for this platform")
        binary = browser.bundled_browser_path(_ROOT)
        if binary is None:
            self.skipTest("bundled Chromium runtime not provisioned")
        self.assertEqual(binary.name, "chromium-headless-shell")
        bundle = _ROOT / "lib" / "chrome-headless-shell"
        self.assertTrue((bundle / "VERSION").is_file())
        self.assertIn(
            browser.CHROME_HEADLESS_SHELL_VERSION,
            (bundle / "VERSION").read_text(encoding="utf-8"),
        )
        self.assertTrue((bundle / "README.md").is_file())
        self.assertTrue(
            (bundle / "licenses" / "chromium-headless-shell.copyright").is_file()
        )
        self.assertTrue((bundle / "licenses" / "chromium-common.copyright").is_file())

    def test_chromium_environment_prepends_bundled_library_dir(self) -> None:
        if sys.platform == "win32":
            self.skipTest("LD_LIBRARY_PATH is Unix-only")
        binary = Path("/opt/mss/lib/chrome-headless-shell/linux64/chromium-headless-shell")
        env = browser.chromium_environment(
            binary, {"LD_LIBRARY_PATH": "/custom/libs", "PATH": "/usr/bin"}
        )
        parts = env["LD_LIBRARY_PATH"].split(os.pathsep)
        self.assertEqual(parts[0], str(binary.parent))
        self.assertIn("/custom/libs", parts)
        self.assertEqual(env["MINDSPORTS_CHROMIUM_ACTIVE"], "1")
        self.assertEqual(env["PATH"], "/usr/bin")

    def test_verify_browser_reports_bundled_kernel(self) -> None:
        if browser.bundled_platform_key() is None:
            self.skipTest("no bundled Chromium build for this platform")
        if browser.bundled_browser_path(_ROOT) is None:
            self.skipTest("bundled Chromium runtime not provisioned")
        self.assertEqual(verify_browser_check(_ROOT), 0)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(verify_browser_check(Path(tmp)), 1)


if __name__ == "__main__":
    unittest.main()
