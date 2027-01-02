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
import re
import tempfile
import unittest
from pathlib import Path

from mindsports import i18n

ROOT = Path(__file__).resolve().parents[1]
LANG_DIR = ROOT / "data" / "lang"
EXPECTED_LOCALES = {
    "zh-Hans",
    "zh-Hant",
    "en",
    "ja",
    "ko",
    "fr",
    "de",
    "es",
    "pt",
    "ru",
    "it",
    "ar",
    "hi",
    "th",
    "vi",
    "id",
    "tr",
}
PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def flatten(tree: dict, prefix: str = "") -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in tree.items():
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            result.update(flatten(value, full))
        elif isinstance(value, str):
            result[full] = value
    return result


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

    def test_backend_translation_follows_ui_language_setting(self) -> None:
        previous = os.environ.get("MINDSPORTS_DATA_DIR")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["MINDSPORTS_DATA_DIR"] = tmp
            try:
                (Path(tmp) / "settings.json").write_text(
                    json.dumps({"ui_language": "en"}), encoding="utf-8"
                )
                self.assertEqual(i18n.tr("puzzleComplete"), "Puzzle completed!")
            finally:
                if previous is None:
                    os.environ.pop("MINDSPORTS_DATA_DIR", None)
                else:
                    os.environ["MINDSPORTS_DATA_DIR"] = previous

    def test_catalogue_contains_core_sections(self) -> None:
        payload = json.loads(
            (LANG_DIR / "zh-Hans.json").read_text(encoding="utf-8")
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
        self.assertIn("language", payload["general"])
        self.assertEqual(payload["general"]["language"], "语言")
        self.assertIn("languageHint", payload["general"])

    def test_all_locale_catalogues_match_keys_placeholders_and_blanks(self) -> None:
        source = json.loads((LANG_DIR / "zh-Hans.json").read_text(encoding="utf-8"))
        source_flat = flatten(source)
        files = {path.stem for path in LANG_DIR.glob("*.json")}
        self.assertEqual(files, EXPECTED_LOCALES)
        for locale in sorted(EXPECTED_LOCALES):
            path = LANG_DIR / f"{locale}.json"
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload.get("locale"), locale, locale)
            self.assertTrue(payload.get("name"), locale)
            target_flat = flatten(payload)
            self.assertEqual(set(target_flat), set(source_flat), locale)
            for key, source_value in source_flat.items():
                target_value = target_flat[key]
                self.assertEqual(
                    set(PLACEHOLDER_RE.findall(target_value)),
                    set(PLACEHOLDER_RE.findall(source_value)),
                    f"{locale}:{key}",
                )
                if source_value == "":
                    self.assertEqual(target_value, "", f"{locale}:{key} blank")
                else:
                    self.assertNotEqual(target_value, "", f"{locale}:{key} empty")
                self.assertEqual(
                    target_value.count("<b>"),
                    source_value.count("<b>"),
                    f"{locale}:{key} <b>",
                )
                self.assertEqual(
                    target_value.count("\n"),
                    source_value.count("\n"),
                    f"{locale}:{key} newline",
                )


if __name__ == "__main__":
    unittest.main()
