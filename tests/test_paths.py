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

import os
import tempfile
import unittest
from pathlib import Path

from mindsports import paths

ROOT = Path(__file__).resolve().parents[1]


class PathLayoutTests(unittest.TestCase):
    def test_distribution_directories(self) -> None:
        self.assertEqual(paths.app_root(), ROOT)
        self.assertEqual(paths.program_dir(), ROOT / "program")
        self.assertEqual(paths.resources_dir(), ROOT / "resources")
        self.assertEqual(paths.renderer_dist_dir(), ROOT / "resources" / "renderer")
        self.assertEqual(paths.lang_dir(), ROOT / "lang")
        self.assertEqual(paths.vendor_dir(), ROOT / "resources" / "vendor")
        self.assertEqual(
            paths.bundled_browser_root(),
            ROOT / "resources" / "vendor" / "chrome-headless-shell",
        )
        self.assertEqual(
            paths.bundled_stockfish_dir(),
            ROOT / "resources" / "vendor" / "stockfish",
        )
        self.assertTrue((ROOT / "lang" / "zh-Hans.json").is_file())

    def test_portable_data_and_runtime_defaults(self) -> None:
        old_data = os.environ.pop("MINDSPORTS_DATA_DIR", None)
        old_runtime = os.environ.pop("MINDSPORTS_RUNTIME_DIR", None)
        try:
            self.assertEqual(paths.default_data_dir(), ROOT / "data")
            self.assertEqual(paths.default_runtime_dir(), ROOT / "data" / "runtime")
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["MINDSPORTS_DATA_DIR"] = tmp
                self.assertEqual(paths.default_data_dir(), Path(tmp))
                self.assertEqual(paths.default_runtime_dir(), Path(tmp) / "runtime")
                self.assertEqual(paths.engines_dir(), Path(tmp) / "engines")
        finally:
            if old_data is not None:
                os.environ["MINDSPORTS_DATA_DIR"] = old_data
            if old_runtime is not None:
                os.environ["MINDSPORTS_RUNTIME_DIR"] = old_runtime

    def test_runtime_environment_exports_root_and_program(self) -> None:
        env = paths.runtime_environment({"PYTHONPATH": ""})
        self.assertEqual(env["MINDSPORTS_ROOT"], str(ROOT))
        self.assertIn(str(ROOT / "program"), env["PYTHONPATH"].split(os.pathsep))


if __name__ == "__main__":
    unittest.main()
