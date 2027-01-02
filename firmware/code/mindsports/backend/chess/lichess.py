"""Optional Lichess API client (stdlib HTTP) and data normalisers.

The token is provided by the user through the settings file and is only used
for the official Lichess REST API:
    https://lichess.org/api

This module has no UI/transport code; ``ChessGame.handle`` exposes the
operations through the existing profile endpoint.
"""

from __future__ import annotations

import io
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from . import board_to_snapshot, legal_move_list, require_chess

DEFAULT_API_BASE = "https://lichess.org"
USER_AGENT = "MindSportsStudio-Lichess/1.0"

# Estimated playing strength of the Lichess Stockfish levels (averaged from
# several public reference tables, rounded to the nearest 10 Elo). Used to
# choose an automatic level for career ranked games and as the opponent
# rating when a Lichess game is recorded in career statistics.
LICHESS_AI_LEVEL_ESTIMATES: dict[int, int] = {
    1: 960,
    2: 1140,
    3: 1360,
    4: 1590,
    5: 1800,
    6: 2040,
    7: 2360,
    8: 2780,
}

PUZZLE_DIFFICULTIES = ("easiest", "easier", "normal", "harder", "hardest")
PUZZLE_DIFFICULTY_DELTAS: dict[str, int] = {
    "easiest": -600,
    "easier": -300,
    "normal": 0,
    "harder": 300,
    "hardest": 600,
}
DEFAULT_PUZZLE_RATING = 1500


def normalize_puzzle_difficulty(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in PUZZLE_DIFFICULTIES else ""


def difficulty_for_puzzle_rating(target_rating: Any, base_rating: Any = None) -> str:
    """Map a desired puzzle rating to the nearest Lichess difficulty preset.

    The official ``/api/puzzle/next`` endpoint only accepts the five preset
    difficulties, which Lichess applies as rating deltas relative to the
    player's puzzle rating. We pick the closest delta for custom targets.
    """
    try:
        target = float(target_rating)
    except (TypeError, ValueError):
        target = float(DEFAULT_PUZZLE_RATING)
    try:
        base = float(base_rating)
    except (TypeError, ValueError):
        base = float(DEFAULT_PUZZLE_RATING)
    target = max(400.0, min(3500.0, target))
    base = max(400.0, min(3500.0, base))
    delta = target - base
    return min(
        PUZZLE_DIFFICULTIES,
        key=lambda key: (abs(delta - PUZZLE_DIFFICULTY_DELTAS[key]), abs(PUZZLE_DIFFICULTY_DELTAS[key])),
    )


def ai_level_for_rating(rating: float) -> int:
    """Pick the Lichess Stockfish level closest to the player's rating."""
    try:
        value = float(rating)
    except (TypeError, ValueError):
        value = 1500.0
    value = max(400.0, min(3500.0, value))
    best_level = 1
    best_gap = float("inf")
    for level in sorted(LICHESS_AI_LEVEL_ESTIMATES):
        gap = abs(LICHESS_AI_LEVEL_ESTIMATES[level] - value)
        if gap < best_gap:
            best_gap = gap
            best_level = level
    return best_level


class LichessError(RuntimeError):
    """A Lichess API / token / payload error."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def api_base() -> str:
    override = os.environ.get("MINDSPORTS_LICHESS_API_URL", "").strip()
    return (override or DEFAULT_API_BASE).rstrip("/")


class LichessClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.token = str(token or "").strip()
        self.base_url = (base_url or api_base()).rstrip("/")
        self.timeout = float(timeout)

    def _request(
        self,
        method: str,
        path: str,
        *,
        form: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        data: bytes | None = None
        if form is not None:
            data = urllib.parse.urlencode(
                {str(key): str(value) for key, value in form.items()}
            ).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raw = ""
            try:
                raw = exc.read().decode("utf-8", errors="replace")
            except OSError:
                pass
            message = ""
            try:
                payload = json.loads(raw) if raw else None
                if isinstance(payload, dict):
                    message = str(payload.get("error") or payload.get("message") or "")
            except ValueError:
                message = raw.strip()
            if exc.code in {401, 403}:
                raise LichessError(
                    "Lichess API Token 无效、已过期或权限不足", status=exc.code
                ) from exc
            raise LichessError(
                message or f"Lichess API 请求失败（HTTP {exc.code}）",
                status=exc.code,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LichessError(f"无法连接 Lichess API：{exc}") from exc
        if not raw.strip():
            return {}
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise LichessError("Lichess API 返回了无效的 JSON") from exc

    def account(self) -> dict[str, Any]:
        payload = self._request("GET", "/api/account")
        if not isinstance(payload, dict) or not payload.get("id"):
            raise LichessError("Lichess API Token 无效：无法读取账号信息")
        return payload

    def playing(self) -> dict[str, Any]:
        payload = self._request("GET", "/api/account/playing")
        return payload if isinstance(payload, dict) else {}

    def challenge_ai(
        self,
        *,
        level: int = 2,
        minutes: float = 5.0,
        increment: float = 0.0,
        color: str = "random",
    ) -> dict[str, Any]:
        form = {
            "level": max(1, min(8, int(level))),
            "clock.limit": max(1, int(round(float(minutes) * 60))),
            "clock.increment": max(0, int(round(float(increment)))),
            "color": color if color in {"white", "black", "random"} else "random",
            "variant": "standard",
        }
        payload = self._request("POST", "/api/challenge/ai", form=form)
        if isinstance(payload, dict) and payload.get("error"):
            raise LichessError(str(payload["error"]))
        return payload if isinstance(payload, dict) else {}

    def challenge_user(
        self,
        username: str,
        *,
        minutes: float | None = None,
        increment: float = 0.0,
        days: int | None = None,
        color: str = "random",
        rated: bool = False,
    ) -> dict[str, Any]:
        """Challenge a human Lichess user.

        Omitting ``clock.limit``/``clock.increment`` and ``days`` creates an
        unlimited (no clock) game; passing ``days`` creates a correspondence
        game and passing ``minutes`` a realtime game.
        """
        name = urllib.parse.quote(str(username or "").strip(), safe="")
        if not name:
            raise LichessError("缺少 Lichess 用户名")
        form: dict[str, Any] = {
            "rated": "true" if rated else "false",
            "color": color if color in {"white", "black", "random"} else "random",
            "variant": "standard",
        }
        if days is not None:
            form["days"] = int(days)
        elif minutes is not None and float(minutes) > 0:
            form["clock.limit"] = max(1, int(round(float(minutes) * 60)))
            form["clock.increment"] = max(0, int(round(float(increment or 0))))
        payload = self._request("POST", f"/api/challenge/{name}", form=form)
        if isinstance(payload, dict) and payload.get("error"):
            raise LichessError(str(payload["error"]))
        return payload if isinstance(payload, dict) else {}

    def make_move(self, game_id: str, move: str) -> dict[str, Any]:
        gid = urllib.parse.quote(str(game_id), safe="")
        uci = urllib.parse.quote(str(move), safe="")
        payload = self._request("POST", f"/api/board/game/{gid}/move/{uci}")
        if isinstance(payload, dict) and payload.get("error"):
            raise LichessError(str(payload["error"]))
        return payload if isinstance(payload, dict) else {"ok": True}

    def resign(self, game_id: str) -> dict[str, Any]:
        gid = urllib.parse.quote(str(game_id), safe="")
        payload = self._request("POST", f"/api/board/game/{gid}/resign")
        if isinstance(payload, dict) and payload.get("error"):
            raise LichessError(str(payload["error"]))
        return payload if isinstance(payload, dict) else {"ok": True}

    def draw(self, game_id: str, *, accept: bool = True) -> dict[str, Any]:
        gid = urllib.parse.quote(str(game_id), safe="")
        answer = "yes" if accept else "no"
        payload = self._request("POST", f"/api/board/game/{gid}/draw/{answer}")
        if isinstance(payload, dict) and payload.get("error"):
            raise LichessError(str(payload["error"]))
        return payload if isinstance(payload, dict) else {"ok": True}

    def open_game_stream(self, game_id: str, *, timeout: float = 60.0):
        """Open the Board API NDJSON stream for one game."""
        gid = urllib.parse.quote(str(game_id), safe="")
        return self._stream_request(f"/api/board/game/{gid}/stream", timeout=timeout)

    def iter_game_events(self, response):
        """Yield parsed JSON events from a Board API stream response."""
        try:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except ValueError:
                    continue
                if isinstance(payload, dict):
                    yield payload
        finally:
            try:
                response.close()
            except OSError:
                pass

    def _stream_request(self, path: str, timeout: float = 30.0):
        url = f"{self.base_url}{path}"
        request = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/x-ndjson",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            raw = ""
            try:
                raw = exc.read().decode("utf-8", errors="replace")
            except OSError:
                pass
            message = ""
            try:
                payload = json.loads(raw) if raw else None
                if isinstance(payload, dict):
                    message = str(payload.get("error") or payload.get("message") or "")
            except ValueError:
                message = raw.strip()
            if exc.code in {401, 403}:
                raise LichessError(
                    "Lichess API Token 无效、已过期或权限不足", status=exc.code
                ) from exc
            raise LichessError(
                message or f"Lichess API 请求失败（HTTP {exc.code}）",
                status=exc.code,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LichessError(f"无法连接 Lichess API：{exc}") from exc

    def first_game_event(self, game_id: str) -> dict[str, Any]:
        """Open the Board API stream and read the initial gameFull/gameState event."""
        gid = urllib.parse.quote(str(game_id), safe="")
        response = self._stream_request(f"/api/board/game/{gid}/stream", timeout=15.0)
        try:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except ValueError:
                    continue
                if isinstance(payload, dict):
                    return payload
        finally:
            try:
                response.close()
            except OSError:
                pass
        raise LichessError("Lichess 对局流没有返回初始状态")

    def stream_game(self, game_id: str):
        """Yield NDJSON events from the Lichess Board API game stream."""
        gid = urllib.parse.quote(str(game_id), safe="")
        response = self._stream_request(f"/api/board/game/{gid}/stream", timeout=30.0)
        try:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except ValueError:
                    continue
                if isinstance(payload, dict):
                    yield payload
        finally:
            try:
                response.close()
            except OSError:
                pass

    def daily_puzzle(self) -> dict[str, Any]:
        payload = self._request("GET", "/api/puzzle/daily")
        return payload if isinstance(payload, dict) else {}

    def next_puzzle(
        self,
        *,
        difficulty: str = "",
        solved_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Fetch the next puzzle, avoiding recently played ones.

        ``/api/puzzle/next`` has no "exclude" parameter, and the anonymous
        endpoint can repeat a puzzle. The official batch/solve endpoint accepts
        ``solutions: [{"id": ..., "win": true/false}]`` and answers with an
        empty payload (``{"puzzles": [], "rounds": []}``) when the listed
        puzzles are excluded from future selections, so we replay the solved
        ids through it before requesting the next puzzle.
        """
        normalized = normalize_puzzle_difficulty(difficulty)
        path = "/api/puzzle/next"
        if normalized:
            path += "?" + urllib.parse.urlencode({"difficulty": normalized})
        if solved_ids:
            try:
                self._request(
                    "POST",
                    "/api/puzzle/batch/solve",
                    body={
                        "solutions": [
                            {"id": puzzle_id, "win": True} for puzzle_id in solved_ids
                        ]
                    },
                )
            except LichessError:
                # Excluding is best-effort; still return the next puzzle.
                pass
        payload = self._request("GET", path)
        return payload if isinstance(payload, dict) else {}


def normalize_account(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    ratings: dict[str, int] = {}
    perfs = raw.get("perfs")
    if isinstance(perfs, dict):
        for key in (
            "bullet",
            "blitz",
            "rapid",
            "classical",
            "correspondence",
            "puzzle",
        ):
            item = perfs.get(key)
            if isinstance(item, dict) and item.get("rating") is not None:
                try:
                    ratings[key] = int(item["rating"])
                except (TypeError, ValueError):
                    pass
    return {
        "id": raw.get("id"),
        "username": raw.get("username") or raw.get("id") or "Lichess",
        "title": raw.get("title"),
        "online": raw.get("online"),
        "ratings": ratings,
    }


def _last_move(raw: Any) -> dict[str, str] | None:
    if isinstance(raw, str) and len(raw) >= 4:
        return {"from": raw[:2], "to": raw[2:4]}
    if isinstance(raw, dict) and raw.get("from") and raw.get("to"):
        return {"from": str(raw["from"]), "to": str(raw["to"])}
    return None


def normalize_game(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalise one Lichess ongoing game and compute legal moves if needed."""
    chess = require_chess()
    game_id = str(raw.get("gameId") or raw.get("id") or "")
    color = str(raw.get("color") or "white").lower()
    if color not in {"white", "black"}:
        color = "white"
    fen = str(raw.get("fen") or chess.STARTING_FEN)
    board = None
    try:
        board = chess.Board(fen)
    except ValueError:
        board = chess.Board()
        fen = board.fen()
    is_my_turn = bool(raw.get("isMyTurn"))
    opponent_raw = raw.get("opponent") if isinstance(raw.get("opponent"), dict) else {}
    opponent = {
        "id": opponent_raw.get("id"),
        "name": opponent_raw.get("name") or opponent_raw.get("id") or "对手",
        "rating": opponent_raw.get("rating"),
        "title": opponent_raw.get("title"),
    }
    perf = raw.get("perf")
    if isinstance(perf, dict):
        perf = perf.get("key") or perf.get("name")
    return {
        "id": game_id,
        "color": color,
        "fen": board.fen(),
        "turn": "white" if board.turn else "black",
        "is_my_turn": is_my_turn,
        "last_move": _last_move(raw.get("lastMove") or raw.get("last_move")),
        "opponent": opponent,
        "speed": raw.get("speed") or perf,
        "perf": perf,
        "rated": bool(raw.get("rated")),
        "variant": raw.get("variant") if isinstance(raw.get("variant"), str) else (
            raw.get("variant", {}).get("key")
            if isinstance(raw.get("variant"), dict)
            else "standard"
        ),
        "seconds_left": raw.get("secondsLeft"),
        "has_moved": bool(raw.get("hasMoved")),
        "pieces": board_to_snapshot(board),
        "legal": legal_move_list(board) if is_my_turn else [],
        "status": raw.get("status"),
    }


def _puzzle_board_from_pgn(game_data: dict[str, Any], initial_ply: int):
    chess = require_chess()
    board = chess.Board()
    pgn = str(game_data.get("pgn") or "").strip()
    if pgn:
        import chess.pgn  # type: ignore

        parsed_game = chess.pgn.read_game(io.StringIO(pgn))
        if parsed_game is not None:
            for index, move in enumerate(parsed_game.mainline_moves()):
                if index >= initial_ply:
                    break
                board.push(move)
    return board


def _puzzle_solution_starts_legal(board, solution: list[str]) -> bool:
    if not solution:
        return False
    chess = require_chess()
    try:
        first = chess.Move.from_uci(solution[0])
    except ValueError:
        return False
    return first in board.legal_moves


def parse_puzzle(raw: Any) -> dict[str, Any]:
    """Extract a solvable chess.Board + solution list from Lichess puzzle JSON.

    Modern Lichess puzzle payloads include ``puzzle.fen`` (the exact position
    to solve) and ``puzzle.lastMove``. Older/compatible payloads only carry the
    game PGN plus ``initialPly``. We prefer the explicit FEN, falling back to
    the PGN replay only when the FEN is missing/invalid, and reject payloads
    whose first solution move is not legal in the resulting position.
    """
    chess = require_chess()
    if not isinstance(raw, dict):
        raise LichessError("Lichess 谜题数据无效")
    puzzle = raw.get("puzzle") if isinstance(raw.get("puzzle"), dict) else {}
    game_data = raw.get("game") if isinstance(raw.get("game"), dict) else {}
    puzzle_id = str(puzzle.get("id") or raw.get("id") or "").strip()
    solution = [str(item).strip().lower() for item in (puzzle.get("solution") or []) if item]
    if not puzzle_id or not solution:
        raise LichessError("Lichess 谜题数据缺少 id 或解法")
    initial_ply = int(puzzle.get("initialPly") or 0)

    board = None
    fen = str(puzzle.get("fen") or "").strip()
    if fen:
        try:
            candidate = chess.Board(fen)
        except ValueError:
            candidate = None
        if candidate is not None and _puzzle_solution_starts_legal(candidate, solution):
            board = candidate
    if board is None:
        board = _puzzle_board_from_pgn(game_data, initial_ply)
        if not _puzzle_solution_starts_legal(board, solution):
            raise LichessError("Lichess 谜题数据无效：解法与初始局面不一致")
    return {
        "id": puzzle_id,
        "board": board,
        "solution": solution,
        "rating": puzzle.get("rating"),
        "plays": puzzle.get("plays"),
        "themes": list(puzzle.get("themes") or []),
        "game_id": game_data.get("id") or puzzle.get("gameId"),
        "last_move": _last_move(puzzle.get("lastMove") or raw.get("lastMove")),
    }


def parse_board_event(event: Any, *, fallback_fen: str | None = None) -> dict[str, Any] | None:
    """Normalise a Board API stream event (gameFull/gameState/gameEnd)."""
    chess = require_chess()
    if not isinstance(event, dict):
        return None
    kind = str(event.get("type") or "")
    if kind == "gameFull":
        state = event.get("state") if isinstance(event.get("state"), dict) else {}
        initial = str(event.get("initialFen") or "startpos")
        if initial in {"startpos", ""}:
            initial = chess.STARTING_FEN
        else:
            try:
                chess.Board(initial)
            except ValueError:
                initial = chess.STARTING_FEN
        players: dict[str, Any] = {}
        for color in ("white", "black"):
            raw = event.get(color)
            if isinstance(raw, dict):
                players[color] = {
                    "id": raw.get("id"),
                    "name": raw.get("name") or raw.get("id") or color.capitalize(),
                    "title": raw.get("title"),
                    "rating": raw.get("rating"),
                    "ai": raw.get("ai"),
                }
        return {
            "type": "gameFull",
            "game_id": str(event.get("id") or ""),
            "initial_fen": initial,
            "moves": str(state.get("moves") or "").split(),
            "status": str(state.get("status") or "started"),
            "winner": state.get("winner"),
            "wtime": state.get("wtime"),
            "btime": state.get("btime"),
            "winc": state.get("winc"),
            "binc": state.get("binc"),
            "players": players,
            "speed": event.get("speed"),
            "rated": bool(event.get("rated")),
            "variant": event.get("variant"),
            "clock": event.get("clock"),
        }
    if kind == "gameState":
        return {
            "type": "gameState",
            "initial_fen": fallback_fen,
            "moves": str(event.get("moves") or "").split(),
            "status": str(event.get("status") or "started"),
            "winner": event.get("winner"),
            "wtime": event.get("wtime"),
            "btime": event.get("btime"),
            "winc": event.get("winc"),
            "binc": event.get("binc"),
        }
    if kind == "gameEnd":
        return {
            "type": "gameEnd",
            "initial_fen": fallback_fen,
            "moves": None,
            "status": str(event.get("status") or "finished"),
            "winner": event.get("winner"),
        }
    if kind == "opponentGone":
        return {"type": "opponentGone", "gone": bool(event.get("gone")), "claimWinInSeconds": event.get("claimWinInSeconds")}
    return None
