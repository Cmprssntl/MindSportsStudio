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
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mindsports.backend.settings import load_settings, save_settings

PUZZLE_PGN = "1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6 4. Qxf7# 1-0"


class FakeLichessHandler(BaseHTTPRequestHandler):
    requests: list[dict] = []
    valid_token = "good-token"
    account_username = "tester"
    stream_events: dict[str, list[dict]] = {}

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass

    def _send(self, status: int, payload: object) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        return self.headers.get("Authorization") == f"Bearer {self.valid_token}"

    def _record(self, body: str = "") -> None:
        self.__class__.requests.append(
            {
                "method": self.command,
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "body": body,
            }
        )

    def do_GET(self) -> None:  # noqa: N802
        self._record()
        if not self._authorized():
            self._send(401, {"error": "No such token"})
            return
        if self.path == "/api/account":
            self._send(
                200,
                {
                    "id": "testerid",
                    "username": self.__class__.account_username,
                    "title": "LM",
                    "perfs": {
                        "blitz": {"rating": 2100},
                        "rapid": {"rating": 2050},
                        "puzzle": {"rating": 1700},
                    },
                },
            )
            return
        if self.path == "/api/account/playing":
            self._send(
                200,
                {
                    "nowInSeconds": 1000,
                    "games": [
                        {
                            "gameId": "abc123",
                            "color": "white",
                            "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
                            "isMyTurn": True,
                            "lastMove": "e2e4",
                            "opponent": {"id": "bot", "name": "Stockfish", "rating": 1800},
                            "speed": "blitz",
                            "rated": False,
                            "variant": {"key": "standard"},
                        }
                    ],
                },
            )
            return
        if self.path == "/api/puzzle/daily":
            self._send(
                200,
                {
                    "game": {"id": "puzzlegame", "pgn": PUZZLE_PGN},
                    "puzzle": {
                        "id": "puzzle1",
                        "rating": 1234,
                        "plays": 42,
                        "initialPly": 6,
                        "fen": "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4",
                        "lastMove": "g8f6",
                        "themes": ["mateIn1", "backRankMate"],
                        "solution": ["h5f7"],
                    },
                },
            )
            return
        if self.path.startswith("/api/puzzle/next"):
            self._send(
                200,
                {
                    "game": {"id": "puzzlegame2", "pgn": PUZZLE_PGN},
                    "puzzle": {
                        "id": "puzzle2",
                        "rating": 1500,
                        "plays": 7,
                        "initialPly": 6,
                        "themes": ["mateIn1"],
                        "solution": ["h5f7"],
                    },
                },
            )
            return
        if self.path == "/api/puzzle/batch/solve":
            self._send(200, {"puzzles": [], "rounds": []})
            return
        if self.path.startswith("/api/board/game/") and self.path.endswith("/stream"):
            gid = self.path[len("/api/board/game/") : -len("/stream")].strip("/")
            events = self.__class__.stream_events.get(gid)
            if events is None:
                self._send(404, {"error": "not found"})
                return
            body = ("\n".join(json.dumps(item) for item in events) + "\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or "0")
        body = self.rfile.read(length).decode("utf-8") if length else ""
        self._record(body)
        if not self._authorized():
            self._send(401, {"error": "No such token"})
            return
        if self.path == "/api/challenge/ai":
            self._send(
                200,
                {
                    "id": "newgame1",
                    "url": "https://lichess.org/newgame1",
                    "status": "created",
                    "color": "white",
                },
            )
            return
        if self.path == "/api/puzzle/batch/solve":
            self._send(200, {"puzzles": [], "rounds": []})
            return
        if self.path.startswith("/api/board/game/") and "/move/" in self.path:
            self._send(200, {"ok": True})
            return
        if self.path.startswith("/api/board/game/") and self.path.endswith("/resign"):
            self._send(200, {"ok": True})
            return
        self._send(404, {"error": "not found"})


class LichessTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from mindsports.backend.chess.session import ChessGame, ProfileStore
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"chess backend unavailable: {exc}")
        self._old_analysis = os.environ.get("MINDSPORTS_DISABLE_ANALYSIS")
        os.environ["MINDSPORTS_DISABLE_ANALYSIS"] = "1"
        self.addCleanup(self._restore_env, "MINDSPORTS_DISABLE_ANALYSIS", self._old_analysis)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("MINDSPORTS_DATA_DIR")
        os.environ["MINDSPORTS_DATA_DIR"] = str(self.data_dir)
        self.addCleanup(self._restore_env, "MINDSPORTS_DATA_DIR", self._old_data)
        self._old_token = os.environ.pop("MINDSPORTS_LICHESS_TOKEN", None)
        self.addCleanup(self._restore_env, "MINDSPORTS_LICHESS_TOKEN", self._old_token)
        FakeLichessHandler.requests = []
        FakeLichessHandler.stream_events = {
            "stream1": [
                {
                    "type": "gameFull",
                    "id": "stream1",
                    "rated": False,
                    "speed": "blitz",
                    "variant": {"key": "standard"},
                    "clock": {"initial": 300, "increment": 0},
                    "white": {"id": "testerid", "name": "tester", "rating": 2100},
                    "black": {
                        "id": "stockfish",
                        "name": "Stockfish level 2",
                        "rating": 1800,
                        "ai": 2,
                    },
                    "state": {
                        "type": "gameState",
                        "moves": "",
                        "status": "started",
                        "wtime": 300000,
                        "btime": 300000,
                    },
                }
            ],
            "newgame1": [
                {
                    "type": "gameFull",
                    "id": "newgame1",
                    "rated": False,
                    "speed": "blitz",
                    "variant": {"key": "standard"},
                    "clock": {"initial": 300, "increment": 2},
                    "white": {"id": "testerid", "name": "tester", "rating": 2100},
                    "black": {
                        "id": "stockfish",
                        "name": "Stockfish level 3",
                        "rating": 1900,
                        "ai": 3,
                    },
                    "state": {
                        "type": "gameState",
                        "moves": "",
                        "status": "started",
                        "wtime": 300000,
                        "btime": 300000,
                    },
                }
            ],
        }
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeLichessHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self._old_api = os.environ.get("MINDSPORTS_LICHESS_API_URL")
        os.environ["MINDSPORTS_LICHESS_API_URL"] = (
            f"http://127.0.0.1:{self.server.server_address[1]}"
        )
        self.addCleanup(self._restore_env, "MINDSPORTS_LICHESS_API_URL", self._old_api)
        self.store = ProfileStore(Path(self.tmp.name) / "chess_profiles.json")
        self.game = ChessGame(self.store)
        self.addCleanup(self.game.close_all)

    def _restore_env(self, key: str, value: str | None) -> None:
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

    def test_status_requires_valid_token_and_saves_only_valid(self) -> None:
        status = self.game.handle({"op": "lichess_status"})
        self.assertFalse(status["valid"])
        self.assertFalse(status["token_configured"])
        with self.assertRaises(ValueError):
            self.game.handle({"op": "lichess_games"})

        invalid = self.game.handle(
            {"op": "lichess_status", "token": "bad-token"}
        )
        self.assertFalse(invalid["valid"])
        self.assertFalse(invalid["ok"])
        self.assertTrue(invalid["error"])
        self.assertEqual(load_settings().get("lichess_api_token", ""), "")
        with self.assertRaises(Exception):
            self.game.handle({"op": "lichess_games"})

        valid = self.game.handle(
            {"op": "lichess_status", "token": "good-token"}
        )
        self.assertTrue(valid["ok"])
        self.assertTrue(valid["valid"])
        self.assertEqual(valid["account"]["username"], "tester")
        self.assertEqual(valid["account"]["ratings"]["blitz"], 2100)
        self.assertEqual(valid["account"]["ratings"]["puzzle"], 1700)
        self.assertEqual(load_settings()["lichess_api_token"], "good-token")

        # Re-reading without a provided token uses the saved token.
        again = self.game.handle({"op": "lichess_status"})
        self.assertTrue(again["valid"])
        self.assertEqual(again["account"]["username"], "tester")

        cleared = self.game.handle({"op": "lichess_status", "token": ""})
        self.assertTrue(cleared["ok"])
        self.assertFalse(cleared["valid"])
        self.assertEqual(load_settings().get("lichess_api_token", ""), "")

    def test_games_challenge_move_resign(self) -> None:
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        listed = self.game.handle({"op": "lichess_games"})
        self.assertTrue(listed["ok"])
        self.assertEqual(listed["account"]["username"], "tester")
        self.assertEqual(len(listed["games"]), 1)
        game = listed["games"][0]
        self.assertEqual(game["id"], "abc123")
        self.assertEqual(game["color"], "white")
        self.assertEqual(game["opponent"]["name"], "Stockfish")
        self.assertEqual(game["last_move"], {"from": "e2", "to": "e4"})
        self.assertTrue(game["is_my_turn"])
        self.assertTrue(any(move["uci"] == "e2e4" for move in game["legal"]))
        self.assertEqual(len(game["pieces"]), 32)

        challenged = self.game.handle(
            {
                "op": "lichess_challenge_ai",
                "level": 3,
                "minutes": 5,
                "increment": 2,
                "color": "black",
            }
        )
        self.assertTrue(challenged["ok"])
        self.assertEqual(challenged["challenge"]["id"], "newgame1")
        challenge_request = next(
            item for item in FakeLichessHandler.requests if item["path"] == "/api/challenge/ai"
        )
        form = urllib.parse.parse_qs(challenge_request["body"])
        self.assertEqual(form["level"], ["3"])
        self.assertEqual(form["clock.limit"], ["300"])
        self.assertEqual(form["clock.increment"], ["2"])
        self.assertEqual(form["color"], ["black"])

        moved = self.game.handle(
            {"op": "lichess_move", "game_id": "abc123", "move": "e2e4"}
        )
        self.assertTrue(moved["ok"])
        self.assertTrue(
            any(
                item["path"] == "/api/board/game/abc123/move/e2e4"
                for item in FakeLichessHandler.requests
            )
        )
        resigned = self.game.handle({"op": "lichess_resign", "game_id": "abc123"})
        self.assertTrue(resigned["ok"])
        self.assertTrue(
            any(
                item["path"] == "/api/board/game/abc123/resign"
                for item in FakeLichessHandler.requests
            )
        )

    def test_external_session_attach_move_sync_and_resign(self) -> None:
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        session = self.game.create_session(
            {
                "mode": "sandbox",
                "external": "lichess",
                "lichess_game_id": "stream1",
            }
        )
        self.addCleanup(session.close)
        view = session.snapshot()
        self.assertTrue(view["external"])
        self.assertEqual(view["external_platform"], "lichess")
        self.assertEqual(view["external_game_id"], "stream1")
        self.assertEqual(view["player_color"], "white")
        self.assertEqual(view["players"]["white"]["name"], "tester")
        self.assertEqual(view["players"]["black"]["kind"], "engine")
        self.assertTrue(view["clock"]["enabled"])
        self.assertTrue(any(move["uci"] == "e2e4" for move in view["legal"]))
        # External sandbox games are not persisted local career saves.
        self.assertIsNone(self.game.active_career_view())

        staged = session.apply(
            {"type": "move", "from": "e2", "to": "e4", "defer": True}
        )
        self.assertEqual(staged["pending_move"]["uci"], "e2e4")
        self.assertEqual(staged["moves"], [])
        self.assertFalse(
            any(
                item["path"] == "/api/board/game/stream1/move/e2e4"
                for item in FakeLichessHandler.requests
            )
        )

        confirmed = session.apply({"type": "confirm_move"})
        self.assertIsNone(confirmed["pending_move"])
        self.assertEqual([move["uci"] for move in confirmed["moves"]], ["e2e4"])
        self.assertTrue(
            any(
                item["path"] == "/api/board/game/stream1/move/e2e4"
                for item in FakeLichessHandler.requests
            )
        )

        # The opponent replies on Lichess; refreshing applies the new state.
        FakeLichessHandler.stream_events["stream1"] = [
            {
                "type": "gameState",
                "moves": "e2e4 e7e5",
                "status": "started",
                "wtime": 294000,
                "btime": 296000,
            }
        ]
        synced = session.apply({"type": "refresh"})
        self.assertEqual(
            [move["uci"] for move in synced["moves"]], ["e2e4", "e7e5"]
        )
        self.assertEqual(synced["turn"], "white")
        self.assertEqual(synced["last_move"]["from"], "e7")
        self.assertTrue(synced["legal"])

        resigned = session.apply({"type": "resign"})
        self.assertTrue(resigned["game_over"])
        self.assertEqual(resigned["outcome"]["winner"], "black")
        self.assertEqual(resigned["outcome"]["reason"], "resignation")
        self.assertTrue(
            any(
                item["path"] == "/api/board/game/stream1/resign"
                for item in FakeLichessHandler.requests
            )
        )

    def test_lichess_ai_level_estimate_and_options(self) -> None:
        from mindsports.backend.chess import lichess

        self.assertEqual(lichess.ai_level_for_rating(500), 1)
        self.assertEqual(lichess.ai_level_for_rating(960), 1)
        self.assertEqual(lichess.ai_level_for_rating(1140), 2)
        self.assertEqual(lichess.ai_level_for_rating(1500), 4)
        self.assertEqual(lichess.ai_level_for_rating(1800), 5)
        self.assertEqual(lichess.ai_level_for_rating(2000), 6)
        self.assertEqual(lichess.ai_level_for_rating(2300), 7)
        self.assertEqual(lichess.ai_level_for_rating(3200), 8)
        options = self.game.options()
        self.assertEqual(options["lichess"]["ranked_ai_level"], 4)
        self.assertEqual(options["lichess"]["ai_level_estimates"]["8"], 2780)

    def test_ranked_external_uses_rating_level_and_records_career(self) -> None:
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        self.store.career.rating = 1500
        self.store.career.peak_rating = 1500
        session = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "ranked",
                "external": "lichess",
                "lichess_challenge": {
                    "level": 1,
                    "minutes": 5,
                    "increment": 2,
                    "color": "white",
                },
            }
        )
        self.addCleanup(session.close)
        # Ranked overrides any supplied level with the rating-derived level.
        request = next(
            item
            for item in FakeLichessHandler.requests
            if item["path"] == "/api/challenge/ai"
        )
        form = urllib.parse.parse_qs(request["body"])
        self.assertEqual(form["level"], ["4"])
        view = session.snapshot()
        self.assertEqual(view["opponent_rating"], 1590)
        self.assertEqual(view["players"]["black"]["rating"], 1590)
        self.assertEqual(view["players"]["black"]["kind"], "engine")
        self.assertEqual(view["rating"], 1500)

        staged = session.apply(
            {"type": "move", "from": "e2", "to": "e4", "defer": True}
        )
        self.assertEqual(staged["pending_move"]["uci"], "e2e4")
        session.apply({"type": "confirm_move"})
        resigned = session.apply({"type": "resign"})
        self.assertTrue(resigned["game_over"])
        self.assertEqual(resigned["outcome"]["winner"], "black")
        self.assertEqual(resigned["outcome"]["reason"], "resignation")
        self.assertEqual(self.store.career.games, 1)
        self.assertEqual(self.store.career.losses, 1)
        self.assertLess(self.store.career.rating, 1500)
        self.assertEqual(resigned["rating"], self.store.career.rating)
        self.assertEqual(resigned["last_result"]["mode"], "ranked")
        self.assertEqual(resigned["last_result"]["result"], "loss")
        self.assertLess(resigned["last_result"]["rating_delta"], 0)
        self.assertEqual(resigned["last_result"]["stats"]["moves"], 1)
        self.assertEqual(resigned["history_entry"]["opponent_rating"], 1590)
        self.assertIsNone(self.game.active_career_view())
        history = self.game.options()["history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["mode"], "ranked")
        self.assertEqual(history[0]["opponent_name"], "Stockfish level 3")

        # A duplicated stream gameEnd must not apply the career result twice.
        FakeLichessHandler.stream_events["newgame1"] = [
            {"type": "gameEnd", "status": "resign", "winner": "black"}
        ]
        session.apply({"type": "refresh"})
        self.assertEqual(self.store.career.games, 1)
        self.assertEqual(len(self.store.history), 1)

    def test_casual_external_records_history_without_rating_change(self) -> None:
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        self.store.career.rating = 1500
        session = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "casual",
                "external": "lichess",
                "lichess_challenge": {
                    "level": 2,
                    "minutes": 5,
                    "increment": 0,
                    "color": "black",
                },
            }
        )
        self.addCleanup(session.close)
        request = next(
            item
            for item in FakeLichessHandler.requests
            if item["path"] == "/api/challenge/ai"
        )
        form = urllib.parse.parse_qs(request["body"])
        self.assertEqual(form["level"], ["2"])
        resigned = session.apply({"type": "resign"})
        self.assertTrue(resigned["game_over"])
        self.assertEqual(self.store.career.rating, 1500)
        self.assertEqual(self.store.career.games, 0)
        self.assertEqual(len(self.store.history), 1)
        entry = self.store.history[0]
        self.assertEqual(entry.mode, "casual")
        self.assertEqual(entry.delta, 0)
        self.assertEqual(resigned["last_result"]["mode"], "casual")
        self.assertEqual(resigned["last_result"]["rating_delta"], 0)
        self.assertTrue(entry.stats)

    def test_ranked_external_rejects_ongoing_human_game(self) -> None:
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        with self.assertRaises(ValueError):
            self.game.create_session(
                {
                    "mode": "career",
                    "career_mode": "ranked",
                    "external": "lichess",
                    "lichess_game_id": "stream1",
                }
            )

    def test_sandbox_external_rejects_lichess_ai_challenge(self) -> None:
        # Sandbox + Lichess: the opponent must be human, machines cannot play
        # against Lichess AI.
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        with self.assertRaises(ValueError):
            self.game.create_session(
                {
                    "mode": "sandbox",
                    "external": "lichess",
                    "lichess_challenge": {
                        "level": 3,
                        "minutes": 5,
                        "increment": 2,
                        "color": "black",
                    },
                }
            )

    def test_challenge_ai_unlimited_omits_clock_fields(self) -> None:
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        FakeLichessHandler.requests = []
        result = self.game.handle(
            {
                "op": "lichess_challenge_ai",
                "level": 3,
                "color": "black",
            }
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["challenge"]["id"], "newgame1")
        request = next(
            item
            for item in FakeLichessHandler.requests
            if item["path"] == "/api/challenge/ai"
        )
        form = urllib.parse.parse_qs(request["body"])
        # Omitting clock.limit/clock.increment/days creates an unlimited game.
        self.assertNotIn("clock.limit", form)
        self.assertNotIn("clock.increment", form)
        self.assertNotIn("days", form)
        self.assertEqual(form["level"], ["3"])
        self.assertEqual(form["color"], ["black"])
        self.assertEqual(form["variant"], ["standard"])

    def test_casual_external_unlimited_challenge(self) -> None:
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        FakeLichessHandler.requests = []
        FakeLichessHandler.stream_events["newgame1"] = [
            {
                "type": "gameFull",
                "id": "newgame1",
                "rated": False,
                "speed": "correspondence",
                "variant": {"key": "standard"},
                "white": {"id": "testerid", "name": "tester", "rating": 1500},
                "black": {
                    "id": "stockfish",
                    "name": "Stockfish level 2",
                    "rating": 1500,
                    "ai": 2,
                },
                "state": {
                    "type": "gameState",
                    "moves": "",
                    "status": "started",
                },
            }
        ]
        session = self.game.create_session(
            {
                "mode": "career",
                "career_mode": "casual",
                "external": "lichess",
                "lichess_challenge": {
                    "level": 2,
                    "color": "white",
                },
            }
        )
        self.addCleanup(session.close)
        request = next(
            item
            for item in FakeLichessHandler.requests
            if item["path"] == "/api/challenge/ai"
        )
        form = urllib.parse.parse_qs(request["body"])
        self.assertEqual(form["level"], ["2"])
        self.assertNotIn("clock.limit", form)
        self.assertNotIn("clock.increment", form)
        self.assertNotIn("days", form)
        view = session.snapshot()
        self.assertEqual(view["time_mode"], "correspondence")

    def test_external_session_requires_token(self) -> None:
        with self.assertRaises(ValueError):
            self.game.create_session(
                {
                    "mode": "sandbox",
                    "external": "lichess",
                    "lichess_game_id": "stream1",
                }
            )

    def test_puzzle_daily_move_wrong_then_solved_and_next(self) -> None:
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        started = self.game.handle({"op": "lichess_puzzle", "mode": "daily"})
        puzzle = started["puzzle"]
        self.assertEqual(puzzle["id"], "puzzle1")
        self.assertEqual(puzzle["rating"], 1234)
        self.assertEqual(puzzle["themes"], ["mateIn1", "backRankMate"])
        self.assertEqual(puzzle["solution_length"], 1)
        self.assertFalse(puzzle["solved"])
        self.assertIn("white", puzzle["turn"])
        self.assertEqual(puzzle["last_move"], {"from": "g8", "to": "f6"})
        self.assertTrue(
            puzzle["fen"].startswith(
                "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w"
            )
        )
        self.assertTrue(any(move["uci"] == "h5f7" for move in puzzle["legal"]))
        # The solution must not be exposed in the response.
        self.assertNotIn("solution", puzzle)

        piece_hint = self.game.handle({"op": "lichess_puzzle_hint"})["hint"]
        self.assertEqual(piece_hint["stage"], "piece")
        self.assertEqual(piece_hint["from"], "h5")
        self.assertEqual(piece_hint["piece"], "q")
        self.assertEqual(piece_hint["color"], "white")
        self.assertNotIn("san", piece_hint)
        self.assertNotIn("line", piece_hint)

        solution_hint = self.game.handle(
            {"op": "lichess_puzzle_hint", "stage": "solution"}
        )["hint"]
        self.assertEqual(solution_hint["stage"], "solution")
        self.assertEqual(solution_hint["from"], "h5")
        self.assertEqual(solution_hint["to"], "f7")
        self.assertTrue(solution_hint["san"].startswith("Qxf7"))
        self.assertEqual(solution_hint["line"], [solution_hint["san"]])

        wrong = self.game.handle(
            {"op": "lichess_puzzle_move", "move": "d2d4"}
        )["puzzle"]
        self.assertTrue(wrong["wrong"])
        self.assertFalse(wrong["solved"])
        self.assertEqual(wrong["index"], 0)

        solved = self.game.handle(
            {"op": "lichess_puzzle_move", "move": "h5f7"}
        )["puzzle"]
        self.assertTrue(solved["solved"])
        self.assertFalse(solved["wrong"])
        self.assertEqual(solved["index"], 1)
        self.assertEqual(solved["legal"], [])

        next_puzzle = self.game.handle({"op": "lichess_puzzle", "mode": "next"})[
            "puzzle"
        ]
        self.assertEqual(next_puzzle["id"], "puzzle2")

    def test_parse_puzzle_prefers_explicit_fen_over_pgn(self) -> None:
        from mindsports.backend.chess import lichess

        fen = "8/p2Q1pp1/1p2p2p/4q3/2k5/P6P/KPP5/8 w - - 1 1"
        parsed = lichess.parse_puzzle(
            {
                "game": {"id": "g1", "pgn": "1. a3 a6 2. b3 b6"},
                "puzzle": {
                    "id": "p1",
                    "fen": fen,
                    "lastMove": "c4b4",
                    "initialPly": 4,
                    "solution": ["b2b3", "c4c5", "b3b4", "c5c4", "d7d3"],
                    "themes": ["endgame"],
                },
            }
        )
        self.assertEqual(parsed["board"].fen(), fen)
        self.assertEqual(parsed["last_move"], {"from": "c4", "to": "b4"})
        self.assertTrue(parsed["solution"][0] == "b2b3")
        first = lichess.require_chess().Move.from_uci(parsed["solution"][0])
        self.assertIn(first, parsed["board"].legal_moves)

    def test_parse_puzzle_falls_back_to_pgn_and_rejects_unsolvable(self) -> None:
        from mindsports.backend.chess import lichess

        parsed = lichess.parse_puzzle(
            {
                "game": {"id": "g2", "pgn": PUZZLE_PGN},
                "puzzle": {
                    "id": "p2",
                    "initialPly": 6,
                    "solution": ["h5f7"],
                    "themes": ["mateIn1"],
                },
            }
        )
        chess = lichess.require_chess()
        self.assertEqual(parsed["board"].fen().split()[0], "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR")
        self.assertIn(chess.Move.from_uci("h5f7"), parsed["board"].legal_moves)
        with self.assertRaises(lichess.LichessError):
            lichess.parse_puzzle(
                {
                    "game": {"id": "g3", "pgn": "1. a3 a6"},
                    "puzzle": {
                        "id": "p3",
                        "initialPly": 2,
                        "solution": ["h5f7"],
                    },
                }
            )

    def test_puzzle_next_supports_difficulty(self) -> None:
        from mindsports.backend.chess import lichess

        self.game.handle({"op": "lichess_status", "token": "good-token"})
        loaded = self.game.handle(
            {"op": "lichess_puzzle", "mode": "next", "difficulty": "harder"}
        )
        self.assertEqual(loaded["puzzle"]["id"], "puzzle2")
        request = next(
            item
            for item in FakeLichessHandler.requests
            if item["path"].startswith("/api/puzzle/next")
        )
        self.assertIn("difficulty=harder", request["path"])
        # Invalid difficulty values are ignored rather than forwarded.
        self.game.handle(
            {"op": "lichess_puzzle", "mode": "next", "difficulty": "bogus"}
        )
        request = [
            item
            for item in FakeLichessHandler.requests
            if item["path"].startswith("/api/puzzle/next")
        ][-1]
        self.assertNotIn("difficulty=", request["path"])

        # Account-recommended omits the difficulty parameter entirely.
        self.game.handle(
            {"op": "lichess_puzzle", "mode": "next", "difficulty": "recommended"}
        )
        request = [
            item
            for item in FakeLichessHandler.requests
            if item["path"].startswith("/api/puzzle/next")
        ][-1]
        self.assertNotIn("difficulty=", request["path"])

        # Custom target rating maps to the nearest preset relative to the
        # account's Lichess puzzle rating (1700 in the fake account).
        loaded = self.game.handle(
            {
                "op": "lichess_puzzle",
                "mode": "next",
                "difficulty": "custom",
                "custom_rating": 1400,
            }
        )
        self.assertEqual(loaded["difficulty"]["resolved"], "easier")
        self.assertEqual(loaded["difficulty"]["custom_rating"], 1400)
        self.assertEqual(loaded["difficulty"]["account_puzzle_rating"], 1700)
        request = [
            item
            for item in FakeLichessHandler.requests
            if item["path"].startswith("/api/puzzle/next")
        ][-1]
        self.assertIn("difficulty=easier", request["path"])

        loaded = self.game.handle(
            {
                "op": "lichess_puzzle",
                "mode": "next",
                "difficulty": "custom",
                "custom_rating": 2150,
            }
        )
        self.assertEqual(loaded["difficulty"]["resolved"], "harder")
        self.assertEqual(
            lichess.difficulty_for_puzzle_rating(1000, 1700), "easiest"
        )
        self.assertEqual(
            lichess.difficulty_for_puzzle_rating(2500, 1700), "hardest"
        )

    def test_puzzle_stats_lifecycle_and_persistence(self) -> None:
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        stats = self.game.handle({"op": "lichess_puzzle_stats"})["stats"]
        self.assertEqual(stats["successful_moves"], 0)
        self.assertEqual(stats["completed_count"], 0)

        # Clean solve of puzzle2 (rating 1500): perfect.
        self.game.handle({"op": "lichess_puzzle", "mode": "next"})
        solved = self.game.handle({"op": "lichess_puzzle_move", "move": "h5f7"})
        stats = solved["stats"]
        self.assertEqual(stats["successful_moves"], 1)
        self.assertEqual(stats["failed_moves"], 0)
        self.assertEqual(stats["completed_count"], 1)
        self.assertEqual(stats["completed_avg_rating"], 1500)
        self.assertEqual(stats["solved_without_answer_count"], 1)
        self.assertEqual(stats["no_hint_count"], 1)
        self.assertEqual(stats["no_wrong_count"], 1)
        self.assertEqual(stats["perfect_count"], 1)
        self.assertEqual(stats["perfect_avg_rating"], 1500)
        self.assertEqual(stats["hints_used"], 0)
        self.assertEqual(stats["answers_viewed"], 0)
        self.assertEqual(stats["skipped_count"], 0)
        self.assertEqual(solved["puzzle"]["last_piece"], "q")
        self.assertEqual(solved["puzzle"]["last_color"], "white")
        self.assertTrue(solved["puzzle"]["last_check"])

        # Next after a completed puzzle is not a skip.
        self.game.handle({"op": "lichess_puzzle", "mode": "next"})
        self.assertEqual(
            self.game.handle({"op": "lichess_puzzle_stats"})["stats"]["skipped_count"],
            0,
        )

        # Hint + wrong move + reveal answer: counts tracked, not clean/perfect.
        hinted = self.game.handle({"op": "lichess_puzzle_hint", "stage": "piece"})
        self.assertEqual(hinted["stats"]["hints_used"], 1)
        wrong = self.game.handle({"op": "lichess_puzzle_move", "move": "d2d4"})
        self.assertEqual(wrong["stats"]["failed_moves"], 1)
        reveal = self.game.handle(
            {"op": "lichess_puzzle_hint", "stage": "solution"}
        )
        self.assertEqual(reveal["stats"]["answers_viewed"], 1)
        finished = self.game.handle({"op": "lichess_puzzle_move", "move": "h5f7"})
        stats = finished["stats"]
        self.assertEqual(stats["successful_moves"], 2)
        self.assertEqual(stats["failed_moves"], 1)
        self.assertEqual(stats["completed_count"], 2)
        self.assertEqual(stats["completed_avg_rating"], 1500)
        self.assertEqual(stats["solved_without_answer_count"], 1)
        self.assertEqual(stats["no_hint_count"], 1)
        self.assertEqual(stats["no_wrong_count"], 1)
        self.assertEqual(stats["perfect_count"], 1)

        # Loading a new puzzle while the current one is unsolved counts a skip.
        self.game.handle({"op": "lichess_puzzle", "mode": "next"})
        skipped = self.game.handle({"op": "lichess_puzzle", "mode": "next"})
        self.assertEqual(skipped["stats"]["skipped_count"], 1)

        # Persisted in chess_profiles.json and reloaded by a fresh store.
        from mindsports.backend.chess.session import ChessGame, ProfileStore

        reloaded = ChessGame(ProfileStore(self.store.path))
        persisted = reloaded.handle({"op": "lichess_puzzle_stats"})["stats"]
        self.assertEqual(persisted, skipped["stats"])

        # Resetting clears every counter and persists the empty state.
        cleared = self.game.handle({"op": "reset_puzzle_stats"})["stats"]
        self.assertEqual(cleared["successful_moves"], 0)
        self.assertEqual(cleared["completed_count"], 0)
        self.assertEqual(
            ChessGame(ProfileStore(self.store.path)).handle({"op": "lichess_puzzle_stats"})[
                "stats"
            ],
            cleared,
        )

    def test_puzzle_next_excludes_previously_served_puzzles(self) -> None:
        from mindsports.backend.chess.session import PUZZLE_RECALL_LIMIT

        self.game.handle({"op": "lichess_status", "token": "good-token"})
        # puzzle1 (daily) -> puzzle2 (next): puzzle1 must be excluded on "next".
        self.game.handle({"op": "lichess_puzzle", "mode": "daily"})
        self.game.handle({"op": "lichess_puzzle", "mode": "next"})
        solve_bodies = [
            item["body"]
            for item in FakeLichessHandler.requests
            if item["path"] == "/api/puzzle/batch/solve"
        ]
        self.assertTrue(solve_bodies)
        self.assertIn("puzzle1", solve_bodies[-1])
        self.assertIn('"win":true', solve_bodies[-1].replace(" ", "").lower())

        # One more fetch keeps the recall list bounded and deduplicated.
        self.game.handle({"op": "lichess_puzzle", "mode": "next"})
        solve_bodies = [
            item["body"]
            for item in FakeLichessHandler.requests
            if item["path"] == "/api/puzzle/batch/solve"
        ]
        # The second fetch replays the whole recall list (both served puzzles).
        self.assertIn("puzzle2", solve_bodies[-1])
        self.assertIn("puzzle1", solve_bodies[-1])
        self.assertLessEqual(
            len(json.loads(solve_bodies[-1])["solutions"]), PUZZLE_RECALL_LIMIT
        )
        # The recall list itself still remembers both served puzzles.
        self.assertIn("puzzle1", self.game._lichess_puzzle_solved_ids)
        self.assertIn("puzzle2", self.game._lichess_puzzle_solved_ids)

    def test_puzzle_orientation_uses_solver_color(self) -> None:
        # Regression: board orientation must stay fixed to the solver's first
        # colour; after the final move the turn flips and the whole board used
        # to rotate 180° ("棋盘突然变成其他形式").
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        started = self.game.handle({"op": "lichess_puzzle", "mode": "next"})["puzzle"]
        self.assertEqual(started["solver_color"], "white")
        self.assertEqual(started["turn"], "white")
        solved = self.game.handle({"op": "lichess_puzzle_move", "move": "h5f7"})["puzzle"]
        self.assertTrue(solved["solved"])
        self.assertEqual(solved["solver_color"], "white")
        # Turn flips to black after the mating move, but the view must not flip.
        self.assertEqual(solved["turn"], "black")

        # A black-to-move puzzle keeps the solver colour black through completion.
        state = self.game._lichess_puzzle_state
        state["solver_color"] = "black"
        self.assertEqual(self.game._lichess_puzzle_snapshot()["solver_color"], "black")

    def test_solved_puzzle_stays_locked_until_next(self) -> None:
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        self.game.handle({"op": "lichess_puzzle", "mode": "next"})
        solved = self.game.handle({"op": "lichess_puzzle_move", "move": "h5f7"})
        self.assertTrue(solved["puzzle"]["solved"])
        # A move after completion must not mutate the puzzle or its counters.
        again = self.game.handle({"op": "lichess_puzzle_move", "move": "d2d4"})
        self.assertTrue(again["puzzle"]["solved"])
        self.assertEqual(again["puzzle"]["legal"], [])
        self.assertEqual(again["stats"], solved["stats"])
        self.assertIn("下一题", again["puzzle"]["message"])

    def test_reloading_in_progress_same_puzzle_keeps_progress(self) -> None:
        # The selector occasionally hands back the puzzle currently being
        # solved; loading it again must not roll the board back to move 0.
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        self.game.handle({"op": "lichess_puzzle", "mode": "next"})
        state = self.game._lichess_puzzle_state
        self.assertIsNotNone(state)
        # Simulate an in-progress multi-step puzzle (1 of 2 moves done).
        state["solution"] = ["h5f7", "a7a6"]
        state["index"] = 1
        before = self.game._lichess_puzzle_snapshot()["fen"]
        again = self.game.handle({"op": "lichess_puzzle", "mode": "next"})["puzzle"]
        self.assertEqual(again["index"], 1)
        self.assertEqual(again["fen"], before)
        self.assertFalse(again["solved"])

    def test_reset_to_start_is_playable_even_if_marked_solved(self) -> None:
        # Regression for the reported "auto jump then cannot move" state: a
        # solved puzzle whose board was rolled back to its start position must
        # not lock the player out.
        self.game.handle({"op": "lichess_status", "token": "good-token"})
        self.game.handle({"op": "lichess_puzzle", "mode": "next"})
        solved = self.game.handle({"op": "lichess_puzzle_move", "move": "h5f7"})
        self.assertTrue(solved["puzzle"]["solved"])
        state = self.game._lichess_puzzle_state
        state["index"] = len(state["solution"])  # still "solved"
        # Roll the board back to the start while leaving index=solved.
        import chess as pychess

        state["board"] = pychess.Board(state["initial_fen"])
        snap = self.game._lichess_puzzle_snapshot()
        # Snapshot must agree with the board: not solved, legal moves offered.
        self.assertFalse(snap["solved"])
        self.assertTrue(snap["legal"])
        resumed = self.game.handle({"op": "lichess_puzzle_move", "move": "h5f7"})
        self.assertTrue(resumed["puzzle"]["solved"])


if __name__ == "__main__":
    unittest.main()
