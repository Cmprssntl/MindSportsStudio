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
import tempfile
import unittest
from pathlib import Path

from mindsports import paths

ROOT = Path(__file__).resolve().parents[1]


class PathLayoutTests(unittest.TestCase):
    def test_distribution_directories(self) -> None:
        self.assertEqual(paths.app_root(), ROOT)
        self.assertEqual(paths.payload_code_dir(), ROOT / "firmware" / "code")
        self.assertEqual(paths.payload_resources_dir(), ROOT / "firmware" / "resources")
        self.assertEqual(paths.resources_dir(), ROOT / "firmware" / "resources")
        self.assertEqual(
            paths.renderer_dist_dir(), ROOT / "firmware" / "resources" / "renderer"
        )
        self.assertEqual(paths.lang_dir(), ROOT / "data" / "lang")
        self.assertEqual(paths.vendor_dir(), ROOT / "lib")
        self.assertEqual(
            paths.bundled_browser_root(),
            ROOT / "lib" / "chrome-headless-shell",
        )
        self.assertEqual(
            paths.bundled_stockfish_dir(),
            ROOT / "lib" / "stockfish",
        )
        self.assertEqual(paths.bin_dir(), ROOT / "bin")
        self.assertEqual(paths.tmp_dir(), ROOT / "tmp")
        self.assertEqual(paths.ota_dir(), ROOT / "tmp" / "ota")
        self.assertTrue((ROOT / "data" / "lang" / "zh-Hans.json").is_file())

    def test_portable_data_and_runtime_defaults(self) -> None:
        old_data = os.environ.pop("MINDSPORTS_DATA_DIR", None)
        old_runtime = os.environ.pop("MINDSPORTS_RUNTIME_DIR", None)
        old_tmp = os.environ.pop("MINDSPORTS_TMP_DIR", None)
        try:
            self.assertEqual(paths.default_data_dir(), ROOT / "data")
            self.assertEqual(paths.default_runtime_dir(), ROOT / "tmp" / "runtime")
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["MINDSPORTS_DATA_DIR"] = tmp
                os.environ["MINDSPORTS_TMP_DIR"] = str(Path(tmp) / "tmp")
                self.assertEqual(paths.default_data_dir(), Path(tmp))
                self.assertEqual(
                    paths.default_runtime_dir(), Path(tmp) / "tmp" / "runtime"
                )
                self.assertEqual(paths.engines_dir(), Path(tmp) / "engines")
        finally:
            for key, value in (
                ("MINDSPORTS_DATA_DIR", old_data),
                ("MINDSPORTS_RUNTIME_DIR", old_runtime),
                ("MINDSPORTS_TMP_DIR", old_tmp),
            ):
                if value is not None:
                    os.environ[key] = value
                else:
                    os.environ.pop(key, None)

    def test_runtime_environment_exports_root_and_code(self) -> None:
        env = paths.runtime_environment({"PYTHONPATH": ""})
        self.assertEqual(env["MINDSPORTS_ROOT"], str(ROOT))
        self.assertIn(
            str(ROOT / "firmware" / "code"), env["PYTHONPATH"].split(os.pathsep)
        )
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(env["MINDSPORTS_LIB_DIR"], str(ROOT / "lib"))
        self.assertEqual(env["MINDSPORTS_TMP_DIR"], str(ROOT / "tmp"))


if __name__ == "__main__":
    unittest.main()
