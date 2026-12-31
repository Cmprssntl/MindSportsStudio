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

import unittest

from mindsports.backend.chess.annotate import (
    classify_move,
    white_cp,
)


class AnnotationTests(unittest.TestCase):
    def test_white_cp_converts_mate(self) -> None:
        self.assertGreater(white_cp({"mate": 3}), 9000)
        self.assertLess(white_cp({"mate": -2}), -9000)
        self.assertEqual(white_cp({"cp": 42}), 42)
        self.assertIsNone(white_cp(None))

    def test_best_move_is_good_or_brilliant(self) -> None:
        before = {"cp": 20, "bestmove": "e2e4"}
        after = {"cp": 25}
        self.assertEqual(
            classify_move(before, after, "white", "e2e4", "e2e4").category,
            "good",
        )
        self.assertEqual(
            classify_move(before, after, "white", "d2d4", "e2e4").category,
            "normal",
        )

    def test_white_and_black_perspectives(self) -> None:
        # White throws away 350 cp.
        self.assertEqual(
            classify_move({"cp": 100}, {"cp": -250}, "white", "a2a3", "e2e4").category,
            "blunder",
        )
        # Black throws away 350 cp from White's point of view (cp goes up).
        self.assertEqual(
            classify_move({"cp": -100}, {"cp": 250}, "black", "a7a6", "e7e5").category,
            "blunder",
        )
        # Small loss is an inaccuracy, medium loss is a mistake.
        self.assertEqual(
            classify_move({"cp": 0}, {"cp": -60}, "white", "a2a3", "e2e4").symbol,
            "?!",
        )
        self.assertEqual(
            classify_move({"cp": 0}, {"cp": -150}, "white", "a2a3", "e2e4").symbol,
            "?",
        )
        self.assertEqual(
            classify_move({"cp": 0}, {"cp": -300}, "white", "a2a3", "e2e4").symbol,
            "??",
        )

    def test_mate_delivery_is_brilliant(self) -> None:
        annotation = classify_move(
            {"cp": 300, "bestmove": "d1h5"},
            {"mate": 1},
            "white",
            "d1h5",
            "d1h5",
        )
        self.assertEqual(annotation.symbol, "!!")
        self.assertEqual(annotation.category, "brilliant")

    def test_missing_evaluation_returns_none(self) -> None:
        self.assertIsNone(classify_move(None, {"cp": 0}, "white"))


if __name__ == "__main__":
    unittest.main()
