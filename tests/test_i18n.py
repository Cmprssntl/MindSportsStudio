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
import unittest
from pathlib import Path

from mindsports import i18n

ROOT = Path(__file__).resolve().parents[1]


class I18nTests(unittest.TestCase):
    def test_backend_translation_lookup_and_interpolation(self) -> None:
        self.assertEqual(
            i18n.tr("puzzleCompleteNext"),
            "谜题已完成！点击“下一题”继续",
        )
        self.assertEqual(
            i18n.tr("engineStartFailed", error="boom"),
            "候选引擎无法启动：boom",
        )
        self.assertEqual(i18n.tr("doesNotExist"), "doesNotExist")

    def test_catalogue_contains_core_sections(self) -> None:
        payload = json.loads(
            (ROOT / "data" / "lang" / "zh-Hans.json").read_text(encoding="utf-8")
        )
        for section in (
            "app",
            "catalog",
            "common",
            "title",
            "select",
            "setup",
            "general",
            "settings",
            "puzzles",
            "game",
            "format",
            "update",
            "dialogs",
            "toast",
            "audio",
            "backend",
        ):
            self.assertIsInstance(payload.get(section), dict, section)
        self.assertIn("themes", payload["general"])
        self.assertEqual(payload["general"]["themes"]["system"], "跟随系统")


if __name__ == "__main__":
    unittest.main()
