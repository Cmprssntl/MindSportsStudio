"""Lichess Board API external chess session.

This session attaches to a real Lichess game (an ongoing game or a fresh
challenge against the Lichess computer) and exposes the same
``snapshot()`` / ``apply()`` protocol as the local :class:`ChessSession`, so
the renderer's regular board view can play it.  Moves are submitted through
the Board API and the game stream updates the board when the opponent moves.
"""

from __future__ import annotations

import threading
import time
import uuid
from types import SimpleNamespace
from typing import Any

from . import (
    board_to_snapshot,
    kings,
    legal_move_list,
    require_chess,
    square_name,
)
from . import lichess
from ..settings import load_settings

START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

_STATUS_REASONS = {
    "mate": "checkmate",
    "resign": "resignation",
    "stalemate": "stalemate",
    "timeout": "time forfeit",
    "outoftime": "time forfeit",
    "draw": "agreement",
    "aborted": "aborted",
    "noStart": "no start",
    "cheat": "cheat",
    "unknownFinish": "unknown",
    "variantEnd": "variant end",
}
_DRAW_STATUSES = {
    "stalemate",
    "draw",
    "aborted",
    "noStart",
    "unknownFinish",
}
_ACTIVE_STATUSES = {"started", "created"}


def _uci_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item]
    if isinstance(value, str):
        return [item for item in value.split() if item]
    return []


class LichessBoardSession:
    """Live Lichess game driven through the official Board API."""

    external = True

    def __init__(self, store: Any, config: Any, *, on_event: Any = None) -> None:
        chess = require_chess()
        self._store = store
        self._on_event = on_event
        self._lock = threading.RLock()
        self._closed = False
        self._closed_event = threading.Event()
        self._error = ""
        self._pending_move: dict[str, Any] | None = None
        self._pgn = ""
        self.mode = str(getattr(config, "mode", "sandbox") or "sandbox")
        if self.mode not in {"sandbox", "career"}:
            self.mode = "sandbox"
        self.career_mode = str(getattr(config, "career_mode", "ranked") or "ranked")
        if self.career_mode not in {"ranked", "casual"}:
            self.career_mode = "ranked"
        self.created_at = int(time.time() * 1000)
        self.session_id = uuid.uuid4().hex
        self._config = config

        token = str(load_settings().get("lichess_api_token") or "").strip()
        if not token:
            raise ValueError("请先在设置中配置并验证 Lichess API Token")
        self._client = lichess.LichessClient(token)
        try:
            self._account = self._client.account()
        except lichess.LichessError as exc:
            raise ValueError(str(exc)) from exc
        self._account_id = str(self._account.get("id") or "")
        self._account_name = str(self._account.get("username") or "")

        self._player_name = str(getattr(config, "player_name", "") or "human")
        game_id = str(getattr(config, "lichess_game_id", "") or "").strip()
        color_hint = str(getattr(config, "lichess_color", "") or "").strip().lower()
        challenge = getattr(config, "lichess_challenge", None)
        self._challenge_level: int | None = None
        self._opponent_rating_override: int | None = None
        ranked_auto = self.mode == "career" and self.career_mode == "ranked"
        if ranked_auto:
            if game_id or not isinstance(challenge, dict):
                raise ValueError(
                    "生涯排位赛的 Lichess 对局仅支持与 Lichess 电脑对战"
                    "（系统会按当前等级分自动选择 AI 等级）"
                )
            level = lichess.ai_level_for_rating(self._store.career.rating)
            self._challenge_level = level
            self._opponent_rating_override = lichess.LICHESS_AI_LEVEL_ESTIMATES[level]
            challenge = {**challenge, "level": level}
        elif self.mode == "sandbox":
            if isinstance(challenge, dict):
                raise ValueError(
                    "沙盒模式下使用 Lichess 对局时，另一方只能是人类玩家，"
                    "不能与 Lichess 电脑对战"
                )
        elif isinstance(challenge, dict):
            # Career casual may pick any Lichess AI level (1-8).
            level = max(1, min(8, int(challenge.get("level") or 2)))
            self._challenge_level = level
            self._opponent_rating_override = lichess.LICHESS_AI_LEVEL_ESTIMATES[level]
            challenge = {**challenge, "level": level}
        if not game_id and isinstance(challenge, dict):
            minutes_raw = challenge.get("minutes")
            minutes: float | None = None
            if minutes_raw is not None:
                try:
                    parsed_minutes = float(minutes_raw)
                except (TypeError, ValueError):
                    parsed_minutes = 0.0
                if parsed_minutes > 0:
                    minutes = parsed_minutes
            increment_raw = challenge.get("increment") or 0
            try:
                increment = max(0.0, float(increment_raw))
            except (TypeError, ValueError):
                increment = 0.0
            days_raw = challenge.get("days")
            days: int | None = None
            if days_raw is not None:
                try:
                    parsed_days = int(days_raw)
                except (TypeError, ValueError):
                    parsed_days = 0
                if parsed_days in {1, 2, 3, 5, 7, 10, 14}:
                    days = parsed_days
            if days is not None:
                minutes = None
            try:
                response = self._client.challenge_ai(
                    level=int(challenge.get("level") or 2),
                    minutes=minutes,
                    increment=increment,
                    days=days,
                    color=str(challenge.get("color") or "random"),
                )
            except lichess.LichessError as exc:
                raise ValueError(str(exc)) from exc
            game_id = str(response.get("id") or "").strip()
            if not color_hint and response.get("color") in {"white", "black"}:
                color_hint = str(response["color"])
            if not game_id:
                raise ValueError("Lichess 未返回新对局 ID")
        if not game_id:
            raise ValueError("缺少 Lichess 对局 ID")
        self.game_id = game_id
        self.url = f"https://lichess.org/{game_id}"

        self.player_color = color_hint if color_hint in {"white", "black"} else "white"
        self.engine_color = "black" if self.player_color == "white" else "white"
        self._flipped = self.player_color == "black"
        self._color_resolved = bool(color_hint in {"white", "black"})

        self.start_fen = START_FEN
        self.board = chess.Board()
        self.moves_uci: list[str] = []
        self.history: list[dict[str, Any]] = []
        self._last_move: dict[str, Any] | None = None
        self.players: dict[str, dict[str, Any]] = {
            "white": {"id": "white", "name": "White", "kind": "human", "rating": 0},
            "black": {"id": "black", "name": "Black", "kind": "human", "rating": 0},
        }
        self._status = "started"
        self._winner: str | None = None
        self._game_over = False
        self._outcome: dict[str, Any] | None = None
        self._result_text = ""
        self._speed: str | None = None
        self._rated = False
        self._variant: str | None = None
        self._winc = 0
        self._binc = 0
        self._clock_enabled = False
        self._clock_initial_minutes = 0.0
        self._clock_initial_increment = 0.0
        self._clock_base: tuple[int, int, bool, float] = (0, 0, True, time.monotonic())
        self._move_started = time.monotonic()
        self._started_mono = time.monotonic()
        self._undos = 0
        self._career_applied = False
        self._last_result: dict[str, Any] | None = None
        self._history_entry: dict[str, Any] | None = None

        try:
            response, events = self._open_stream(self._client, game_id)
            first = next(events, None)
        except lichess.LichessError as exc:
            raise ValueError(str(exc)) from exc
        if not isinstance(first, dict):
            raise ValueError("Lichess 对局流没有返回初始状态")
        self._stream_response = response
        self._apply_event(first)
        self._stream_thread = threading.Thread(
            target=self._stream_loop,
            args=(events,),
            name=f"lichess-stream-{game_id[:8]}",
            daemon=True,
        )
        self._stream_thread.start()

    # ------------------------------------------------------------------ setup
    def _open_stream(self, client: lichess.LichessClient, game_id: str):
        last_error: lichess.LichessError | None = None
        for attempt in range(6):
            try:
                response = client.open_game_stream(game_id, timeout=60.0)
                events = client.iter_game_events(response)
                first = next(events, None)
                if not isinstance(first, dict):
                    raise lichess.LichessError("Lichess 对局流没有返回初始状态")
                # Push the first event back by wrapping the remaining iterator.
                def chained(first_event=first, rest=events):
                    yield first_event
                    yield from rest

                return response, chained()
            except lichess.LichessError as exc:
                last_error = exc
                if exc.status in {401, 403}:
                    raise
                time.sleep(0.25 * (attempt + 1))
        raise last_error or lichess.LichessError("无法连接 Lichess 对局流")

    def _stream_loop(self, events: Any) -> None:
        while not self._closed_event.is_set() and not self._game_over:
            try:
                event = next(events)
            except StopIteration:
                if self._closed_event.wait(1.5):
                    break
                try:
                    response, events = self._open_stream(self._client, self.game_id)
                    self._stream_response = response
                    event = next(events, None)
                    if event is None:
                        continue
                except lichess.LichessError as exc:
                    with self._lock:
                        self._error = str(exc)
                    if self._closed_event.wait(1.5):
                        break
                    continue
            except (OSError, ValueError) as exc:
                if self._closed_event.is_set():
                    break
                with self._lock:
                    self._error = f"Lichess 对局流连接中断：{exc}"
                if self._closed_event.wait(1.5):
                    break
                try:
                    response, events = self._open_stream(self._client, self.game_id)
                    self._stream_response = response
                except lichess.LichessError:
                    continue
                continue
            if not isinstance(event, dict):
                continue
            with self._lock:
                if self._closed:
                    break
                self._apply_event(event)
                snapshot = self.snapshot()
            self._emit("session_updated", snapshot)
            if self._game_over:
                break

    # --------------------------------------------------------------- events
    def _apply_event(self, event: dict[str, Any]) -> None:
        chess = require_chess()
        kind = str(event.get("type") or "")
        now = time.monotonic()
        if kind == "gameFull":
            state = event.get("state") if isinstance(event.get("state"), dict) else {}
            initial = str(event.get("initialFen") or "startpos")
            if initial in {"startpos", ""}:
                initial = chess.STARTING_FEN
            try:
                chess.Board(initial)
            except ValueError:
                initial = chess.STARTING_FEN
            self.start_fen = initial
            white = event.get("white") if isinstance(event.get("white"), dict) else {}
            black = event.get("black") if isinstance(event.get("black"), dict) else {}
            self.players = {
                "white": self._player_info("white", white),
                "black": self._player_info("black", black),
            }
            self._resolve_color()
            self._apply_opponent_rating()
            self._speed = event.get("speed")
            self._rated = bool(event.get("rated"))
            variant = event.get("variant")
            if isinstance(variant, dict):
                variant = variant.get("key")
            self._variant = str(variant) if variant else None
            clock = event.get("clock") if isinstance(event.get("clock"), dict) else {}
            if clock:
                self._clock_enabled = True
                self._clock_initial_minutes = float(clock.get("initial") or 0) / 60.0
                self._clock_initial_increment = float(clock.get("increment") or 0)
                initial_ms = int(float(clock.get("initial") or 0) * 1000)
                self._winc = int(float(clock.get("increment") or 0) * 1000)
                self._binc = self._winc
                if state.get("wtime") is None and state.get("btime") is None and initial_ms > 0:
                    state = {
                        **state,
                        "wtime": initial_ms,
                        "btime": initial_ms,
                    }
            self._apply_state(state, now)
            return
        if kind == "gameState":
            self._apply_state(event, now)
            return
        if kind == "gameEnd":
            self._status = str(event.get("status") or "finished")
            winner = event.get("winner")
            self._winner = str(winner) if winner in {"white", "black"} else None
            self._finish_from_status()
            return
        if kind == "opponentGone":
            return

    def _player_info(self, color: str, raw: dict[str, Any]) -> dict[str, Any]:
        ident = str(raw.get("id") or color)
        name = str(raw.get("name") or raw.get("id") or color.capitalize())
        rating = raw.get("rating")
        try:
            rating = int(rating) if rating is not None else 0
        except (TypeError, ValueError):
            rating = 0
        kind = "human"
        lowered = f"{ident} {name}".lower()
        if raw.get("ai") or "stockfish" in lowered or lowered.startswith("bot "):
            kind = "engine"
        return {
            "id": ident,
            "name": name,
            "kind": kind,
            "rating": rating,
        }

    def _resolve_color(self) -> None:
        account_id = self._account_id.lower()
        account_name = self._account_name.lower()
        for color in ("white", "black"):
            info = self.players.get(color, {})
            ident = str(info.get("id") or "").lower()
            name = str(info.get("name") or "").lower()
            if (account_id and ident == account_id) or (
                account_name and (name == account_name or ident == account_name)
            ):
                self.player_color = color
                self.engine_color = "black" if color == "white" else "white"
                self._flipped = color == "black"
                self._color_resolved = True
                return

    def _apply_opponent_rating(self) -> None:
        if self._opponent_rating_override is None:
            return
        info = self.players.get(self.engine_color)
        if info is None:
            return
        info["rating"] = int(self._opponent_rating_override)
        if self._challenge_level is not None:
            info["kind"] = "engine"

    def _apply_state(self, state: dict[str, Any], now: float) -> None:
        moves = _uci_list(state.get("moves"))
        # Never roll the board back if a stale stream event arrives while an
        # optimistic local move is awaiting acknowledgement.
        stale_prefix = (
            len(moves) < len(self.moves_uci)
            and self.moves_uci[: len(moves)] == moves
        )
        if moves != self.moves_uci and not stale_prefix:
            self._rebuild_moves(moves)
        status = state.get("status")
        if status:
            self._status = str(status)
        winner = state.get("winner")
        if winner in {"white", "black"}:
            self._winner = str(winner)
        wtime = state.get("wtime")
        btime = state.get("btime")
        if state.get("winc") is not None:
            try:
                self._winc = max(0, int(state.get("winc") or 0))
            except (TypeError, ValueError):
                pass
        if state.get("binc") is not None:
            try:
                self._binc = max(0, int(state.get("binc") or 0))
            except (TypeError, ValueError):
                pass
        if wtime is not None or btime is not None:
            self._clock_enabled = True
            w_ms = max(0, int(wtime or 0))
            b_ms = max(0, int(btime or 0))
            self._clock_base = (
                w_ms,
                b_ms,
                bool(self.board.turn),
                now,
            )
        if self._status not in _ACTIVE_STATUSES:
            self._finish_from_status()

    def _finish_from_status(self) -> None:
        if self._status in _ACTIVE_STATUSES:
            return
        self._game_over = True
        self._pending_move = None
        winner = self._winner
        if self._status == "resign":
            # The API result event normally supplies the winner; only infer
            # the opponent when it is absent (e.g. a local resign action).
            if self._winner is None:
                winner = "black" if self.player_color == "white" else "white"
        elif self._status in _DRAW_STATUSES:
            winner = None
        if winner not in {"white", "black"}:
            winner = None
        reason = _STATUS_REASONS.get(self._status, self._status or "finished")
        self._outcome = {
            "winner": winner,
            "draw": winner is None,
            "reason": reason,
            "fen": self.board.fen(),
        }
        if winner is None:
            self._result_text = f"Draw · {reason}"
        else:
            name = self.players.get(winner, {}).get("name", winner)
            self._result_text = f"{name} wins · {reason}"
        self._finalize_result(winner, reason)

    def _compute_game_stats(self, result: str, reason: str) -> dict[str, Any]:
        from .session import empty_career_stats

        player = self.player_color
        stats = empty_career_stats()
        stats["wins_white"] = 0
        stats["wins_black"] = 0
        stats["wins_by_reason"] = {}
        stats["losses_by_reason"] = {}
        stats["draws_by_reason"] = {}
        opponent_moves = 0
        for item in self.history:
            color = str(item.get("color") or "white")
            if color == player:
                stats["moves"] += 1
                piece = str(item.get("piece") or "P").upper()
                by_piece = stats["moves_by_piece"]
                if piece not in by_piece:
                    piece = "P"
                by_piece[piece] += 1
                if item.get("capture"):
                    cap = str(item["capture"]).upper()
                    if cap not in stats["captures_by_piece"]:
                        cap = "P"
                    stats["captures"] += 1
                    stats["captures_by_piece"][cap] += 1
                if item.get("en_passant"):
                    stats["en_passant"] += 1
                castle = item.get("castle")
                if castle == "kingside":
                    stats["castle_kingside"] += 1
                elif castle == "queenside":
                    stats["castle_queenside"] += 1
                if item.get("promotion"):
                    promo = str(item["promotion"]).upper()
                    if promo not in stats["promotions_by_piece"]:
                        promo = "Q"
                    stats["promotions"] += 1
                    stats["promotions_by_piece"][promo] += 1
                if item.get("check"):
                    stats["checks_given"] += 1
            else:
                opponent_moves += 1
                if item.get("capture"):
                    cap = str(item["capture"]).upper()
                    if cap not in stats["lost_by_piece"]:
                        cap = "P"
                    stats["lost_pieces"] += 1
                    stats["lost_by_piece"][cap] += 1
                if item.get("check"):
                    stats["times_checked"] += 1
        stats["undos"] = int(self._undos)
        stats["opponent_moves"] = opponent_moves
        stats["game_duration_ms"] = max(
            0, int((time.monotonic() - self._started_mono) * 1000)
        )
        stats["longest_move_ms"] = 0
        stats["shortest_move_ms"] = None
        stats["longest_move"] = None
        stats["shortest_move"] = None
        if result == "win" and player == "white":
            stats["wins_white"] = 1
        elif result == "win" and player == "black":
            stats["wins_black"] = 1
        if result == "win":
            stats["wins_by_reason"][reason] = 1
        elif result == "loss":
            stats["losses_by_reason"][reason] = 1
        else:
            stats["draws_by_reason"][reason] = 1
        return stats

    def _finalize_result(self, winner: str | None, reason: str) -> None:
        if self._career_applied:
            return
        self._career_applied = True
        result = (
            "draw"
            if winner is None
            else ("win" if winner == self.player_color else "loss")
        )
        game_stats = self._compute_game_stats(result, reason)
        if self.mode != "career":
            self._last_result = {
                "mode": self.mode,
                "result": result,
                "rating_delta": 0,
                "rating_before": None,
                "rating_after": None,
                "reason": reason,
                "stats": game_stats,
            }
            return
        opponent_color = self.engine_color
        opponent_info = self.players.get(opponent_color, {})
        if self._opponent_rating_override is not None:
            opponent_rating = int(self._opponent_rating_override)
        else:
            try:
                opponent_rating = int(opponent_info.get("rating") or 0) or 1500
            except (TypeError, ValueError):
                opponent_rating = 1500
        opponent_id = str(opponent_info.get("id") or f"lichess:{opponent_color}")
        opponent_name = str(opponent_info.get("name") or "Lichess 对手")
        if self._challenge_level is not None and "lichess" not in opponent_id:
            opponent_id = f"lichess:ai:{self._challenge_level}"
        opponent = SimpleNamespace(id=opponent_id, name=opponent_name)
        entry = self._store.apply_career_result(
            result=result,
            opponent_rating=opponent_rating,
            opponent=opponent,
            player_color=self.player_color,
            moves=list(self.moves_uci),
            reason=reason,
            starting_fen=self.start_fen,
            time_mode="realtime" if self._clock_enabled else "correspondence",
            clock_minutes=(
                self._clock_initial_minutes
                if self._clock_enabled
                else 0.0
            ),
            clock_increment=(
                self._clock_initial_increment
                if self._clock_enabled
                else 0.0
            ),
            mode=self.career_mode,
            player_name=self._player_name,
            stats=game_stats,
        )
        self._history_entry = entry.public()
        self._last_result = {
            "mode": self.career_mode,
            "result": result,
            "rating_delta": entry.delta,
            "rating_before": entry.rating_before,
            "rating_after": entry.rating_after,
            "reason": reason,
            "stats": game_stats,
        }

    def _rebuild_moves(self, moves_uci: list[str]) -> None:
        chess = require_chess()
        board = chess.Board(self.start_fen)
        history: list[dict[str, Any]] = []
        applied: list[str] = []
        for uci in moves_uci:
            try:
                move = chess.Move.from_uci(str(uci))
            except ValueError:
                break
            if move not in board.legal_moves:
                break
            mover_color = "white" if board.turn else "black"
            san = board.san(move)
            piece = board.piece_at(move.from_square)
            is_en_passant = board.is_en_passant(move)
            castle = None
            if (
                piece is not None
                and piece.piece_type == chess.KING
                and move.from_square % 8 != move.to_square % 8
            ):
                delta = (move.to_square % 8) - (move.from_square % 8)
                if delta == 2:
                    castle = "kingside"
                elif delta == -2:
                    castle = "queenside"
            captured = None
            capture_square = None
            if board.is_capture(move):
                target = move.to_square
                captured_square = target
                if is_en_passant:
                    captured_square = target + (-8 if mover_color == "white" else 8)
                captured_piece = board.piece_at(captured_square)
                if captured_piece is not None:
                    captured = captured_piece.symbol()
                    capture_square = square_name(captured_square)
            board.push(move)
            applied.append(move.uci())
            history.append(
                {
                    "uci": move.uci(),
                    "san": san,
                    "from": square_name(move.from_square),
                    "to": square_name(move.to_square),
                    "promotion": (
                        chr(move.promotion + ord("a") - 1).lower()
                        if move.promotion
                        else None
                    ),
                    "color": mover_color,
                    "piece": piece.symbol().upper() if piece is not None else "P",
                    "capture": captured,
                    "capture_square": capture_square,
                    "en_passant": is_en_passant,
                    "castle": castle,
                    "elapsed_ms": 0,
                    "fen": board.fen(),
                    "before_fen": None,
                    "check": board.is_check(),
                    "annotation": None,
                    "interactive": True,
                }
            )
        self.board = board
        self.moves_uci = applied
        self.history = history
        self._last_move = history[-1] if history else None
        self._move_started = time.monotonic()

    # --------------------------------------------------------------- actions
    def _stage_move(self, move: Any) -> dict[str, Any]:
        preview = self.board.copy()
        mover_color = "white" if self.board.turn else "black"
        san = preview.san(move)
        piece = preview.piece_at(move.from_square)
        captured = None
        capture_square = None
        if preview.is_capture(move):
            target = move.to_square
            captured_square = target
            if preview.is_en_passant(move):
                captured_square = target + (-8 if preview.turn else 8)
            captured_piece = preview.piece_at(captured_square)
            if captured_piece is not None:
                captured = captured_piece.symbol()
                capture_square = square_name(captured_square)
        preview.push(move)
        self._pending_move = {
            "uci": move.uci(),
            "san": san,
            "from": square_name(move.from_square),
            "to": square_name(move.to_square),
            "promotion": (
                chr(move.promotion + ord("a") - 1).lower() if move.promotion else None
            ),
            "color": mover_color,
            "piece": piece.symbol().upper() if piece is not None else "P",
            "capture": captured,
            "capture_square": capture_square,
            "check": preview.is_check(),
            "move": move,
        }
        self._error = ""
        return self.snapshot()

    def _legal_move(self, action: dict[str, Any]) -> Any:
        chess = require_chess()
        raw = action.get("move") or action.get("uci") or action.get("san")
        if raw is None and action.get("from") and action.get("to"):
            raw = f"{action['from']}{action['to']}{action.get('promotion') or ''}"
        if not isinstance(raw, str):
            raise ValueError("missing move")
        try:
            move = chess.Move.from_uci(raw)
        except ValueError:
            move = None
        if move is not None and move not in self.board.legal_moves:
            move = None
        if move is None:
            raise ValueError(f"illegal move: {raw}")
        return move

    def _submit_move(self, move: Any) -> None:
        uci = move.uci()
        try:
            self._client.make_move(self.game_id, uci)
        except lichess.LichessError as exc:
            raise ValueError(str(exc)) from exc
        self._pending_move = None
        self._error = ""
        # Update the local board optimistically; the stream reconciles soon.
        self._rebuild_moves([*self.moves_uci, uci])
        # Approximate the clock switch until the server sends the next state.
        if self._clock_enabled:
            w_ms, b_ms, turn_white, base = self._clock_base
            elapsed = max(0, int((time.monotonic() - base) * 1000))
            if turn_white:
                w_ms = max(0, w_ms - elapsed) + self._winc
            else:
                b_ms = max(0, b_ms - elapsed) + self._binc
            self._clock_base = (w_ms, b_ms, not turn_white, time.monotonic())
        outcome = self.board.outcome()
        if outcome is not None:
            winner = None
            if outcome.winner is True:
                winner = "white"
            elif outcome.winner is False:
                winner = "black"
            termination = str(getattr(outcome, "termination", "") or "")
            if "checkmate" in termination.lower():
                self._status = "mate"
            elif "stalemate" in termination.lower():
                self._status = "stalemate"
            else:
                self._status = "draw"
            self._winner = winner
            self._finish_from_status()

    def apply(self, action: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(action, dict):
            raise ValueError("action must be an object")
        with self._lock:
            return self._apply_dispatch(action)

    def _apply_dispatch(self, action: dict[str, Any]) -> dict[str, Any]:
        kind = action.get("type")
        if kind in {"move", "play"}:
            if self._game_over:
                raise ValueError("game is over")
            if self._pending_move is not None:
                raise ValueError("a staged move is awaiting confirmation")
            turn = "white" if self.board.turn else "black"
            if turn != self.player_color:
                raise ValueError("it is not your turn on Lichess")
            move = self._legal_move(action)
            if action.get("defer") or action.get("stage") or action.get("pending"):
                return self._stage_move(move)
            self._submit_move(move)
            return self.snapshot()
        if kind in {"confirm_move", "confirm"}:
            if self._pending_move is None:
                return self.snapshot()
            if self._game_over:
                raise ValueError("game is over")
            move = self._pending_move.get("move")
            if move is None or move not in self.board.legal_moves:
                self._pending_move = None
                raise ValueError("staged move is no longer legal")
            self._submit_move(move)
            return self.snapshot()
        if kind in {"cancel_move", "cancel_move_confirm", "cancel"}:
            self._pending_move = None
            self._error = ""
            return self.snapshot()
        if kind in {"resign", "resignation"}:
            if self._game_over:
                return self.snapshot()
            try:
                self._client.resign(self.game_id)
            except lichess.LichessError as exc:
                raise ValueError(str(exc)) from exc
            self._status = "resign"
            self._winner = "black" if self.player_color == "white" else "white"
            self._finish_from_status()
            return self.snapshot()
        if kind in {"offer_draw", "draw_offer", "draw"}:
            if self._game_over:
                return self.snapshot()
            try:
                self._client.draw(self.game_id, accept=True)
            except lichess.LichessError as exc:
                raise ValueError(str(exc)) from exc
            return self.snapshot()
        if kind == "flip":
            self._flipped = not self._flipped
            return self.snapshot()
        if kind == "pgn":
            self._pgn = self._build_pgn()
            return self.snapshot()
        if kind == "clock_tick":
            return self.snapshot()
        if kind == "refresh":
            try:
                event = self._client.first_game_event(self.game_id)
            except lichess.LichessError as exc:
                raise ValueError(str(exc)) from exc
            self._apply_event(event)
            return self.snapshot()
        if kind in {
            "undo",
            "hint",
            "pause",
            "stop",
            "resume",
            "analyse",
            "set_strength",
            "set_clock",
            "set_player",
            "rematch",
        }:
            return self.snapshot()
        raise ValueError(f"unknown action type: {kind!r}")

    def _build_pgn(self) -> str:
        chess = require_chess()
        try:
            import chess.pgn  # type: ignore

            game = chess.pgn.Game()
            board = chess.Board(self.start_fen)
            if self.start_fen != chess.STARTING_FEN:
                game.setup(board)
            node = game
            for uci in self.moves_uci:
                move = chess.Move.from_uci(uci)
                if move not in board.legal_moves:
                    break
                board.push(move)
                node = node.add_variation(move)
            return str(game)
        except Exception:  # noqa: BLE001
            return " ".join(self.moves_uci)

    # --------------------------------------------------------------- queries
    def _pending_snapshot(self) -> dict[str, Any] | None:
        pending = self._pending_move
        if pending is None:
            return None
        return {
            "uci": pending["uci"],
            "san": pending["san"],
            "from": pending["from"],
            "to": pending["to"],
            "promotion": pending.get("promotion"),
            "color": pending["color"],
            "piece": pending.get("piece"),
            "capture": pending.get("capture"),
            "capture_square": pending.get("capture_square"),
            "check": bool(pending.get("check", False)),
        }

    def _preview_board(self) -> Any:
        if self._pending_move is None:
            return self.board
        move = self._pending_move.get("move")
        if move is None or move not in self.board.legal_moves:
            return self.board
        preview = self.board.copy()
        preview.push(move)
        return preview

    def _clock_snapshot(self) -> dict[str, Any]:
        w_ms, b_ms, turn_white, base = self._clock_base
        if self._clock_enabled and not self._game_over:
            elapsed = max(0, int((time.monotonic() - base) * 1000))
            if turn_white:
                w_ms = max(0, w_ms - elapsed)
            else:
                b_ms = max(0, b_ms - elapsed)
        return {
            "enabled": self._clock_enabled,
            "minutes": round(max(w_ms, b_ms) / 60000.0, 2) if self._clock_enabled else 0.0,
            "increment": round(self._winc / 1000.0, 2),
            "white_ms": max(0, int(w_ms)),
            "black_ms": max(0, int(b_ms)),
            "turn": "white" if self.board.turn else "black",
            "running": self._clock_enabled and not self._game_over,
        }

    def _captured(self, board: Any) -> dict[str, list[str]]:
        chess = require_chess()
        starting = chess.Board(self.start_fen)
        missing_white: list[str] = []
        missing_black: list[str] = []
        for piece_type, letter in (
            (chess.PAWN, "P"),
            (chess.KNIGHT, "N"),
            (chess.BISHOP, "B"),
            (chess.ROOK, "R"),
            (chess.QUEEN, "Q"),
        ):
            start_white = len(starting.pieces(piece_type, chess.WHITE))
            start_black = len(starting.pieces(piece_type, chess.BLACK))
            now_white = len(board.pieces(piece_type, chess.WHITE))
            now_black = len(board.pieces(piece_type, chess.BLACK))
            missing_white.extend([letter.lower()] * max(0, start_white - now_white))
            missing_black.extend([letter.upper()] * max(0, start_black - now_black))
        return {"white": missing_white, "black": missing_black}

    def _status_label(self) -> str:
        if self._game_over and self._result_text:
            return self._result_text
        if self._pending_move is not None:
            return "Move staged, confirm to submit to Lichess"
        turn = "white" if self.board.turn else "black"
        if turn == self.player_color:
            label = f"{turn.capitalize()} to move · Lichess"
            if self.board.is_check():
                label += " · check!"
            return label
        return f"{turn.capitalize()} to move · waiting for opponent on Lichess"

    def snapshot(self) -> dict[str, Any]:
        require_chess()
        preview = self._preview_board()
        pending = self._pending_move is not None
        in_check = preview.is_check()
        turn = "white" if self.board.turn else "black"
        legal = (
            legal_move_list(self.board)
            if (
                not self._game_over
                and not pending
                and turn == self.player_color
            )
            else []
        )
        clock = self._clock_snapshot()
        can_move = (
            not self._game_over
            and not pending
            and turn == self.player_color
        )
        return {
            "session_id": self.session_id,
            "fen": preview.fen(),
            "start_fen": self.start_fen,
            "turn": turn,
            "check": in_check,
            "pieces": board_to_snapshot(preview),
            "legal": legal,
            "pending_move": self._pending_snapshot(),
            "status": self._status_label(),
            "in_check": in_check,
            "moves": [
                {
                    "uci": item["uci"],
                    "san": item["san"],
                    "from": item["from"],
                    "to": item["to"],
                    "promotion": item.get("promotion"),
                    "capture": item.get("capture"),
                    "capture_square": item.get("capture_square"),
                    "color": item["color"],
                    "piece": item.get("piece"),
                    "fen": item["fen"],
                    "check": bool(item.get("check", False)),
                    "en_passant": bool(item.get("en_passant", False)),
                    "castle": item.get("castle"),
                    "annotation": item.get("annotation"),
                }
                for item in self.history
            ],
            "annotations": [item.get("annotation") for item in self.history],
            "last_move": self._last_move,
            "hint": None,
            "analysis": None,
            "flipped": self._flipped,
            "captured": self._captured(preview),
            "kings": kings(preview),
            "mode": self.mode,
            "career_mode": self.career_mode if self.mode == "career" else None,
            "players": self.players,
            "player_color": self.player_color,
            "engine_color": self.engine_color if self.mode == "career" else None,
            "engine_thinking": False,
            "paused": False,
            "game_over": self._game_over,
            "outcome": self._outcome,
            "result_text": self._result_text,
            "last_result": self._last_result,
            "history_entry": self._history_entry,
            "rating": self._store.career.rating if self.mode == "career" else None,
            "career": self._store.career_view(),
            "analysis_allowed": False,
            "hint_allowed": False,
            "opponent_rating": (
                int(
                    self._opponent_rating_override
                    if self._opponent_rating_override is not None
                    else (
                        self.players.get(self.engine_color, {}).get("rating")
                        or 1500
                    )
                )
                if self.mode == "career"
                else None
            ),
            "recommended_rating": None,
            "engine_strength": None,
            "clock": clock,
            "time_mode": "realtime" if clock["enabled"] else "correspondence",
            "move_reminder": 0.0,
            "reminder_at": 0,
            "pgn": self._pgn,
            "error": self._error,
            "external": True,
            "external_platform": "lichess",
            "external_game_id": self.game_id,
            "external_url": self.url,
            "_meta": {
                "mode": self.mode,
                "career_mode": self.career_mode if self.mode == "career" else None,
                "player_color": self.player_color,
                "engine_color": self.engine_color if self.mode == "career" else None,
                "can_move": can_move,
                "engine_turn": False,
                "legal_squares": [item["uci"] for item in legal],
                "outcome": self._outcome,
                "result_text": self._result_text,
                "clock": clock,
                "pgn": self._pgn,
            },
        }

    def _emit(self, event: str, payload: Any) -> None:
        if self._on_event is not None:
            self._on_event(event, payload)

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._closed_event.set()
        response = getattr(self, "_stream_response", None)
        if response is not None:
            try:
                response.close()
            except OSError:
                pass
