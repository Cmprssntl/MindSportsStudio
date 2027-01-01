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
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_chess_plugin():
    from mindsports.backend.chess.session import ChessGame, ProfileStore

    return ChessGame, ProfileStore


class ChessPluginTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            ChessGame, ProfileStore = _load_chess_plugin()
        except Exception as exc:  # pragma: no cover - optional dependency
            self.skipTest(f"chess backend unavailable: {exc}")
        self._old_analysis = os.environ.get("MINDSPORTS_DISABLE_ANALYSIS")
        os.environ["MINDSPORTS_DISABLE_ANALYSIS"] = "1"
        self.addCleanup(self._restore_analysis_env)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ProfileStore(Path(self.tmp.name) / "chess_profiles.json")
        self.game = ChessGame(self.store)

    def tearDown(self) -> None:
        self.game.close_all()

    def _restore_analysis_env(self) -> None:
        if self._old_analysis is None:
            os.environ.pop("MINDSPORTS_DISABLE_ANALYSIS", None)
        else:
            os.environ["MINDSPORTS_DISABLE_ANALYSIS"] = self._old_analysis

    def test_engine_profiles_and_defaults(self) -> None:
        options = self.game.options()
        ids = [item["id"] for item in options["engines"]]
        self.assertEqual(
            ids[:4],
            ["stockfish19", "builtin:random", "builtin:greedy", "builtin:minimax"],
        )
        self.assertEqual(options["career"]["rating"], 1500)
        self.assertEqual(options["defaults"]["recommended_elo"], 1500)
        self.assertEqual(options["stockfish"]["version"], "19")

        added = self.game.handle(
            {
                "op": "add_engine",
                "name": "Custom",
                "path": sys.executable,
                "rating": 1800,
            }
        )["engine"]
        self.assertTrue(added["id"].startswith("uci:"))
        self.assertEqual(added["rating"], 1800)
        updated = self.game.handle(
            {"op": "update_engine", "id": added["id"], "rating": 2100}
        )["engine"]
        self.assertEqual(updated["rating"], 2100)
        measured = self.game.handle(
            {"op": "measure_engine", "id": "builtin:random"}
        )["measurement"]
        self.assertEqual(measured["rating"], 400)
        removed = self.game.handle(
            {"op": "remove_engine", "id": added["id"]}
        )
        self.assertTrue(removed["removed"])
        with self.assertRaises(ValueError):
            self.store.add_engine(name="Bad", path="/no/such/engine", rating=1500)

    def test_match_based_calibration_estimation_and_store(self) -> None:
        from unittest.mock import patch

        from mindsports.backend.chess import engines as engine_mod

        # An even score against an anchor keeps the estimate at the anchor.
        self.assertEqual(
            engine_mod._fit_rating([(2000, 0.5), (2000, 0.5)], fallback=1500),
            2000,
        )
        mixed = engine_mod._fit_rating([(1500, 1.0), (2200, 0.0)], fallback=1500)
        self.assertGreaterEqual(mixed, 1750)
        self.assertLessEqual(mixed, 1950)
        # All wins/losses extrapolate by 400 points from the strongest/weakest
        # anchor while staying inside the calibration bounds.
        self.assertEqual(engine_mod._fit_rating([(1500, 1.0)], fallback=1500), 1900)
        self.assertEqual(engine_mod._fit_rating([(1320, 0.0)], fallback=1500), 920)
        # Anchor selection uses Stockfish in its UCI_Elo range and built-ins
        # for lower ratings.
        self.assertEqual(engine_mod._calibration_anchor(2000), (2000, "stockfish"))
        self.assertEqual(engine_mod._calibration_anchor(900), (800, "greedy"))
        self.assertEqual(engine_mod._calibration_anchor(300), (400, "random"))

        added = self.game.handle(
            {
                "op": "add_engine",
                "name": "Calibrated",
                "path": sys.executable,
                "rating": 1500,
            }
        )["engine"]
        fake_result = {
            "rating": 1960,
            "method": "match_vs_anchor",
            "games": 8,
            "wins": 4,
            "draws": 2,
            "losses": 2,
            "score": 5.0,
            "anchors": [
                {
                    "rating": 1900,
                    "engine": "Stockfish",
                    "games": 8,
                    "wins": 4,
                    "draws": 2,
                    "losses": 2,
                }
            ],
        }
        with patch(
            "mindsports.backend.chess.session.find_engine_binary",
            side_effect=lambda path=None: Path(sys.executable),
        ), patch(
            "mindsports.backend.chess.session.calibrate_engine_rating",
            return_value=fake_result,
        ) as calibrator:
            response = self.game.handle(
                {"op": "measure_engine", "id": added["id"], "store": True}
            )
        self.assertTrue(calibrator.called)
        measurement = response["measurement"]
        self.assertEqual(measurement["rating"], 1960)
        self.assertEqual(measurement["method"], "match_vs_anchor")
        self.assertEqual(measurement["games"], 8)
        self.assertTrue(measurement["stored"])
        self.assertEqual(self.store.get_engine(added["id"]).rating, 1960)
        calibrated = next(
            item for item in response["engines"] if item["id"] == added["id"]
        )
        self.assertEqual(calibrated["rating"], 1960)

    def test_ranked_career_changes_rating(self) -> None:
        session = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "ranked",
                "opponent_id": "builtin:random",
                "player_color": "white",
                "time_mode": "correspondence",
                "player_name": "Tester",
            }
        )
        snap = session.snapshot()
        self.assertEqual(snap["mode"], "career")
        self.assertEqual(snap["career_mode"], "ranked")
        self.assertEqual(snap["opponent_rating"], 1500)
        self.assertEqual(snap["recommended_rating"], 1500)
        session.apply({"type": "resign"})
        snap = session.snapshot()
        self.assertTrue(snap["game_over"])
        self.assertEqual(snap["last_result"]["result"], "loss")
        self.assertEqual(snap["last_result"]["mode"], "ranked")
        self.assertLess(snap["career"]["rating"], 1500)
        self.assertEqual(snap["career"]["losses"], 1)
        self.assertEqual(snap["career"]["games"], 1)
        history = self.store.history_view()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["mode"], "ranked")
        self.assertEqual(history[0]["opponent_id"], "builtin:random")
        self.assertEqual(history[0]["rating_before"], 1500)
        self.assertEqual(history[0]["rating_after"], snap["career"]["rating"])

    def test_casual_career_keeps_rating_and_uses_chosen_strength(self) -> None:
        session = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "casual",
                "opponent_id": "builtin:random",
                "player_color": "black",
                "casual_rating": 2200,
                "time_mode": "correspondence",
            }
        )
        snap = session.snapshot()
        self.assertEqual(snap["opponent_rating"], 2200)
        self.assertEqual(snap["recommended_rating"], 1500)
        self.assertEqual(snap["player_color"], "black")
        session.apply({"type": "set_strength", "strength": {"rating": 1900}})
        self.assertEqual(session.snapshot()["opponent_rating"], 1900)
        session.apply({"type": "resign"})
        snap = session.snapshot()
        self.assertEqual(snap["career"]["rating"], 1500)
        self.assertEqual(snap["career"]["games"], 0)
        self.assertEqual(snap["last_result"]["mode"], "casual")
        self.assertEqual(snap["last_result"]["rating_delta"], 0)
        self.assertEqual(self.store.history_view()[0]["mode"], "casual")

    def test_ranked_strength_follows_player_rating(self) -> None:
        session = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "ranked",
                "opponent_id": "builtin:minimax",
                "player_color": "white",
                "player_rating": 2000,
                "time_mode": "correspondence",
            }
        )
        snap = session.snapshot()
        self.assertEqual(snap["opponent_rating"], 2000)
        self.assertEqual(snap["recommended_rating"], 2000)
        self.assertEqual(snap["players"]["white"]["rating"], 2000)
        self.assertEqual(snap["players"]["black"]["rating"], 2000)
        with self.assertRaises(ValueError):
            session.apply({"type": "set_strength", "strength": {"rating": 1200}})

    def test_sandbox_free_play_undo_flip_pgn(self) -> None:
        session = self.game.create_session(
            {
                "mode": "sandbox",
                "sandbox": {
                    "white": {"id": "human", "name": "White Human"},
                    "black": {"id": "human", "name": "Black Human"},
                },
                "time_mode": "correspondence",
            }
        )
        snap = session.snapshot()
        self.assertEqual(snap["mode"], "sandbox")
        self.assertTrue(any(m["uci"] == "e2e4" for m in snap["legal"]))
        moved = session.apply({"type": "move", "move": "e2e4"})
        self.assertEqual(moved["moves"][0]["san"], "e4")
        self.assertEqual(moved["turn"], "black")
        self.assertIn("e7e5", [m["uci"] for m in moved["legal"]])
        with self.assertRaises(ValueError):
            session.apply({"type": "move", "move": "e2e5"})
        undone = session.apply({"type": "undo"})
        self.assertEqual(undone["moves"], [])
        self.assertEqual(undone["turn"], "white")
        flipped = session.apply({"type": "flip"})
        self.assertTrue(flipped["flipped"])
        session.apply({"type": "move", "move": "d2d4"})
        pgn = session.apply({"type": "pgn"})["pgn"]
        self.assertIn("1. d4", pgn)

    def test_move_metadata_en_passant_check_and_mate(self) -> None:
        session = self.game.create_session(
            {
                "mode": "sandbox",
                "start_fen": "rnbqkbnr/ppp1p1pp/8/3pPp2/8/8/PPPP1PPP/RNBQKBNR w KQkq f6 0 3",
                "sandbox": {
                    "white": {"id": "human"},
                    "black": {"id": "human"},
                },
                "time_mode": "correspondence",
            }
        )
        moved = session.apply({"type": "move", "move": "e5f6"})
        record = moved["last_move"]
        self.assertEqual(record["capture"], "p")
        self.assertEqual(record["capture_square"], "f5")
        self.assertFalse(record["check"])

        mate_session = self.game.create_session(
            {
                "mode": "sandbox",
                "sandbox": {
                    "white": {"id": "human"},
                    "black": {"id": "human"},
                },
                "time_mode": "correspondence",
            }
        )
        for uci in ("f2f3", "e7e5", "g2g4", "d8h4"):
            mate = mate_session.apply({"type": "move", "move": uci})
        self.assertTrue(mate["game_over"])
        self.assertEqual(mate["outcome"]["reason"], "checkmate")
        self.assertTrue(mate["last_move"]["check"])
        self.assertTrue(mate["moves"][-1]["check"])
        self.assertEqual(mate["outcome"]["winner"], "black")

    def test_average_centipawn_loss_after_move_vs_optimal_solution(self) -> None:
        from mindsports.backend.chess.annotate import classify_move

        annotation = classify_move(
            {"cp": 0, "bestmove": "d2d4"},
            {"cp": -20},
            "white",
            "e2e4",
            "d2d4",
        )
        self.assertIsNotNone(annotation)
        assert annotation is not None
        self.assertEqual(annotation.category, "normal")
        self.assertEqual(annotation.delta_cp, -20)
        self.assertEqual(annotation.loss_cp, 20)

        session = self.game.create_session(
            {
                "mode": "sandbox",
                "sandbox": {
                    "white": {"id": "human"},
                    "black": {"id": "human"},
                },
                "time_mode": "correspondence",
            }
        )
        session.apply({"type": "move", "move": "e2e4"})
        session.apply({"type": "move", "move": "e7e5"})
        session.apply({"type": "move", "move": "g1f3"})
        start = session.start_fen
        f0 = session.history[0]["fen"]
        f1 = session.history[1]["fen"]
        f2 = session.history[2]["fen"]
        # White e2e4: optimal value +20, actual after move -80 => loss 100.
        # White g1f3: optimal value -30, actual after move -90 => loss 60.
        session._on_analysis_result(
            start, {"fen": start, "cp": 20, "bestmove": "d2d4", "pv": ["d2d4"], "depth": 10}
        )
        session._on_analysis_result(
            f0, {"fen": f0, "cp": -80, "bestmove": "e7e5", "pv": ["e7e5"], "depth": 10}
        )
        session._on_analysis_result(
            f1, {"fen": f1, "cp": -30, "bestmove": "f1c4", "pv": ["f1c4"], "depth": 10}
        )
        session._on_analysis_result(
            f2, {"fen": f2, "cp": -90, "bestmove": "b8c6", "pv": ["b8c6"], "depth": 10}
        )
        session.apply({"type": "resign", "color": "white"})
        stats = session.snapshot()["last_result"]["stats"]
        self.assertEqual(stats["cp_loss_samples"], 2)
        self.assertEqual(stats["cp_loss_total"], 160)
        self.assertEqual(stats["avg_cp_loss"], 80.0)
        self.assertEqual(stats["max_move_loss_cp"], 100)

        # Sandbox games also recompute ACPL when post-game analysis arrives.
        sandbox = self.game.create_session(
            {
                "mode": "sandbox",
                "sandbox": {"white": {"id": "human"}, "black": {"id": "human"}},
                "time_mode": "correspondence",
            }
        )
        sandbox.apply({"type": "move", "move": "e2e4"})
        sandbox.apply({"type": "resign", "color": "white"})
        self.assertIsNone(
            sandbox.snapshot()["last_result"]["stats"]["avg_cp_loss"]
        )
        sandbox._on_analysis_result(
            sandbox.start_fen,
            {
                "fen": sandbox.start_fen,
                "cp": 10,
                "bestmove": "d2d4",
                "pv": ["d2d4"],
                "depth": 10,
            },
        )
        sandbox._on_analysis_result(
            sandbox.history[0]["fen"],
            {
                "fen": sandbox.history[0]["fen"],
                "cp": -110,
                "bestmove": "e7e5",
                "pv": ["e7e5"],
                "depth": 10,
            },
        )
        self.assertEqual(
            sandbox.snapshot()["last_result"]["stats"]["avg_cp_loss"], 120.0
        )

    def test_annotation_pipeline_updates_snapshot_and_pgn(self) -> None:
        session = self.game.create_session(
            {
                "mode": "sandbox",
                "sandbox": {
                    "white": {"id": "human"},
                    "black": {"id": "human"},
                },
                "time_mode": "correspondence",
            }
        )
        session.apply({"type": "move", "move": "e2e4"})
        record = session.history[0]
        before = record["before_fen"]
        after = record["fen"]
        session._on_analysis_result(
            before,
            {
                "fen": before,
                "cp": 20,
                "bestmove": "e2e4",
                "pv": ["e2e4"],
                "pv_san": ["e4"],
                "depth": 10,
            },
        )
        session._on_analysis_result(
            after,
            {
                "fen": after,
                "cp": 25,
                "bestmove": "e7e5",
                "pv": ["e7e5"],
                "pv_san": ["e5"],
                "depth": 10,
            },
        )
        snap = session.snapshot()
        self.assertEqual(snap["moves"][0]["annotation"]["category"], "good")
        self.assertEqual(snap["annotations"][0]["symbol"], "!")
        self.assertIn("e4!", session.apply({"type": "pgn"})["pgn"])

    def test_sandbox_engine_vs_engine_and_pause(self) -> None:
        session = self.game.create_session(
            {
                "mode": "sandbox",
                "sandbox": {
                    "white": {"id": "builtin:random"},
                    "black": {"id": "builtin:greedy"},
                },
                "time_mode": "correspondence",
            }
        )
        deadline = time.monotonic() + 5.0
        while len(session.snapshot()["moves"]) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        snap = session.snapshot()
        self.assertGreaterEqual(len(snap["moves"]), 2)
        paused = session.apply({"type": "pause"})
        self.assertTrue(paused["paused"])
        resumed = session.apply({"type": "resume"})
        self.assertFalse(resumed["paused"])

    def test_career_restrictions_draw_offer_and_undo_stats(self) -> None:
        session = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "ranked",
                "opponent_id": "builtin:random",
                "player_color": "white",
                "time_mode": "correspondence",
            }
        )
        snap = session.snapshot()
        self.assertFalse(snap["analysis_allowed"])
        self.assertFalse(snap["hint_allowed"])
        with self.assertRaises(ValueError):
            session.apply({"type": "hint"})
        with self.assertRaises(ValueError):
            session.apply({"type": "analyse"})
        session.apply({"type": "move", "move": "e2e4"})
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            snap = session.snapshot()
            if len(snap["moves"]) >= 2 and not snap["engine_thinking"]:
                break
            time.sleep(0.03)
        undone = session.apply({"type": "undo"})
        self.assertEqual(undone["moves"], [])
        resumed = session.apply({"type": "move", "move": "d4"})
        self.assertIsNone(resumed["analysis"])
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            snap = session.snapshot()
            if not snap["engine_thinking"]:
                break
            time.sleep(0.03)
        drawn = session.apply({"type": "offer_draw"})
        self.assertTrue(drawn["game_over"])
        self.assertEqual(drawn["outcome"]["reason"], "agreement")
        self.assertEqual(drawn["last_result"]["result"], "draw")
        self.assertTrue(drawn["analysis_allowed"])
        stats = drawn["career"]["stats"]
        self.assertEqual(stats["draws_by_reason"].get("agreement"), 1)
        self.assertEqual(stats["undos"], 1)
        self.assertEqual(stats["moves_by_piece"]["P"], 1)
        # Rematch is allowed after a career game ends, and swaps colours.
        rematched = session.apply({"type": "rematch"})
        self.assertFalse(rematched["game_over"])
        self.assertEqual(rematched["player_color"], "black")
        with self.assertRaises(ValueError):
            session.apply({"type": "rematch"})

    def test_career_postgame_analysis_updates_annotations_and_stats(self) -> None:
        session = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "ranked",
                "opponent_id": "builtin:random",
                "player_color": "white",
                "time_mode": "correspondence",
            }
        )
        session.apply({"type": "move", "move": "e2e4"})
        before = session.history[0]["before_fen"]
        after = session.history[0]["fen"]
        session.apply({"type": "resign", "color": "white"})
        snap = session.snapshot()
        self.assertEqual(snap["last_result"]["result"], "loss")
        self.assertIsNone(snap["moves"][0]["annotation"])
        # Simulate the post-game analyzer returning evaluations.
        session._on_analysis_result(
            before,
            {"fen": before, "cp": 20, "bestmove": "e2e4", "pv": ["e2e4"], "depth": 10},
        )
        session._on_analysis_result(
            after,
            {"fen": after, "cp": 25, "bestmove": "e7e5", "pv": ["e7e5"], "depth": 10},
        )
        snap = session.snapshot()
        self.assertEqual(snap["moves"][0]["annotation"]["category"], "good")
        self.assertTrue(snap["analysis_allowed"])
        stats = snap["career"]["stats"]
        self.assertEqual(stats["annotations"]["good"], 1)
        self.assertEqual(stats["cp_loss_samples"], 1)
        self.assertEqual(stats["avg_cp_loss"], 0.0)
        self.assertGreaterEqual(stats["max_move_gain_cp"], 5)
        self.assertEqual(snap["last_result"]["stats"]["annotations"]["good"], 1)

    def test_detailed_sandbox_game_stats(self) -> None:
        session = self.game.create_session(
            {
                "mode": "sandbox",
                "sandbox": {
                    "white": {"id": "human"},
                    "black": {"id": "human"},
                },
                "time_mode": "correspondence",
            }
        )
        for uci in ("e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5", "e1g1"):
            session.apply({"type": "move", "move": uci})
        finished = session.apply({"type": "resign", "color": "white"})
        stats = finished["last_result"]["stats"]
        self.assertTrue(finished["game_over"])
        self.assertEqual(stats["moves"], 4)
        self.assertEqual(stats["moves_by_piece"]["P"], 1)
        self.assertEqual(stats["moves_by_piece"]["N"], 1)
        self.assertEqual(stats["moves_by_piece"]["B"], 1)
        self.assertEqual(stats["moves_by_piece"]["K"], 1)
        self.assertEqual(stats["castle_kingside"], 1)
        self.assertEqual(stats["opponent_moves"], 3)
        self.assertEqual(stats["losses_by_reason"].get("resignation"), 1)

    def test_active_career_persists_but_sandbox_does_not(self) -> None:
        ChessGame, ProfileStore = _load_chess_plugin()
        profile_path = Path(self.tmp.name) / "chess_profiles.json"
        sandbox = self.game.create_session(
            {
                "mode": "sandbox",
                "sandbox": {"white": {"id": "human"}, "black": {"id": "human"}},
                "time_mode": "correspondence",
            }
        )
        sandbox.apply({"type": "move", "move": "e2e4"})
        self.assertFalse(self.store.active_game_path.exists())
        self.game.close_all()
        restarted = ChessGame(ProfileStore(profile_path))
        try:
            self.assertEqual(restarted._sessions, {})
            self.assertIsNone(restarted.active_career_view())
        finally:
            restarted.close_all()

        self.game = ChessGame(ProfileStore(profile_path))
        career = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "ranked",
                "opponent_id": "builtin:random",
                "player_color": "white",
                "time_mode": "correspondence",
            }
        )
        career.apply({"type": "move", "move": "e2e4"})
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            snap = career.snapshot()
            if len(snap["moves"]) >= 2 and not snap["engine_thinking"]:
                break
            time.sleep(0.03)
        before = career.snapshot()
        self.assertGreaterEqual(len(before["moves"]), 2)
        self.assertTrue(self.store.active_game_path.is_file())
        self.assertIsNotNone(self.game.options()["active_career"])
        session_id = career.session_id
        self.game.close_all()

        restored_game = ChessGame(ProfileStore(profile_path))
        try:
            active = restored_game.active_career_view()
            self.assertIsNotNone(active)
            self.assertEqual(active["session_id"], session_id)
            self.assertEqual(active["moves"], len(before["moves"]))
            restored = restored_game.get_session(session_id)
            after = restored.snapshot()
            self.assertEqual(after["fen"], before["fen"])
            self.assertEqual(after["moves"], before["moves"])
            self.assertFalse(after["analysis_allowed"])
            self.assertFalse(after["hint_allowed"])
            restored.apply({"type": "move", "move": "d2d4"})
            self.assertGreaterEqual(
                len(restored.snapshot()["moves"]), len(before["moves"]) + 1
            )
        finally:
            restored_game.close_all()

    def test_staged_move_confirm_cancel_and_not_a_takeback(self) -> None:
        session = self.game.create_session(
            {
                "mode": "sandbox",
                "sandbox": {"white": {"id": "human"}, "black": {"id": "human"}},
                "time_mode": "correspondence",
            }
        )
        staged = session.apply({"type": "move", "move": "e2e4", "defer": True})
        self.assertIn("e2e4", staged["pending_move"]["uci"])
        self.assertEqual(staged["pending_move"]["san"], "e4")
        self.assertEqual(staged["pending_move"]["color"], "white")
        self.assertEqual(staged["turn"], "white")
        self.assertEqual(staged["moves"], [])
        self.assertEqual(staged["legal"], [])
        self.assertIn("4P3", staged["fen"])
        # A second move cannot be made while confirmation is pending.
        with self.assertRaises(ValueError):
            session.apply({"type": "move", "move": "d2d4", "defer": True})
        cancelled = session.apply({"type": "cancel_move"})
        self.assertIsNone(cancelled["pending_move"])
        self.assertEqual(cancelled["moves"], [])
        self.assertEqual(cancelled["turn"], "white")
        self.assertIn("PPPPPPPP", cancelled["fen"])
        self.assertEqual(cancelled["career"]["stats"]["undos"], 0)

        staged = session.apply({"type": "move", "move": "e2e4", "defer": True})
        self.assertIsNotNone(staged["pending_move"])
        # Legacy undo while pending also cancels without counting a takeback.
        undone = session.apply({"type": "undo"})
        self.assertIsNone(undone["pending_move"])
        self.assertEqual(undone["moves"], [])
        self.assertEqual(undone["career"]["stats"]["undos"], 0)

        session.apply({"type": "move", "move": "e2e4", "defer": True})
        confirmed = session.apply({"type": "confirm_move"})
        self.assertIsNone(confirmed["pending_move"])
        self.assertEqual(confirmed["moves"][0]["san"], "e4")
        self.assertEqual(confirmed["turn"], "black")
        self.assertIn("e7e5", [move["uci"] for move in confirmed["legal"]])

    def test_staged_move_keeps_clock_running_until_confirm(self) -> None:
        session = self.game.create_session(
            {
                "mode": "sandbox",
                "sandbox": {"white": {"id": "human"}, "black": {"id": "human"}},
                "time_mode": "realtime",
                "clock_minutes": 5,
                "clock_increment": 2,
            }
        )
        before = session.snapshot()["clock"]
        self.assertTrue(before["running"])
        self.assertEqual(before["turn"], "white")
        staged = session.apply({"type": "move", "move": "e2e4", "defer": True})
        self.assertIsNotNone(staged["pending_move"])
        # Clock still belongs to and runs for White until the move is confirmed.
        self.assertEqual(staged["clock"]["turn"], "white")
        self.assertTrue(staged["clock"]["running"])
        cancelled = session.apply({"type": "cancel_move"})
        self.assertEqual(cancelled["clock"]["turn"], "white")
        self.assertTrue(cancelled["clock"]["running"])
        session.apply({"type": "move", "move": "e2e4", "defer": True})
        confirmed = session.apply({"type": "confirm_move"})
        self.assertEqual(confirmed["clock"]["turn"], "black")
        self.assertTrue(confirmed["clock"]["running"])
        # White received the increment; Black's clock is now the running one.
        self.assertGreaterEqual(confirmed["clock"]["white_ms"], 5 * 60_000)
        self.assertEqual(confirmed["moves"][0]["san"], "e4")

    def test_confirm_required_in_correspondence_and_engine_reply_waits(self) -> None:
        session = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "ranked",
                "opponent_id": "builtin:random",
                "player_color": "white",
                "time_mode": "correspondence",
            }
        )
        staged = session.apply({"type": "move", "move": "e2e4", "defer": True})
        self.assertIsNotNone(staged["pending_move"])
        time.sleep(0.15)
        self.assertEqual(len(session.snapshot()["moves"]), 0)
        self.assertFalse(session.snapshot()["engine_thinking"])
        confirmed = session.apply({"type": "confirm_move"})
        self.assertEqual(confirmed["moves"][0]["san"], "e4")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            snap = session.snapshot()
            if len(snap["moves"]) >= 2 and not snap["engine_thinking"]:
                break
            time.sleep(0.03)
        self.assertGreaterEqual(len(session.snapshot()["moves"]), 2)

    def test_reset_career(self) -> None:
        session = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "ranked",
                "opponent_id": "builtin:random",
                "player_color": "white",
            }
        )
        session.apply({"type": "resign"})
        self.assertLess(self.store.career.rating, 1500)
        career = self.game.reset_career()
        self.assertEqual(career["rating"], 1500)
        self.assertEqual(career["games"], 0)
        self.assertEqual(self.store.history_view(), [])


if __name__ == "__main__":
    unittest.main()
