"""Career (ranked/casual) and sandbox chess plugin.

This module owns the pure game logic of MindSportsStudio's built-in chess
game.  It does not touch HTTP or the renderer; ``server.py`` exposes it as a
session-based game, and the TypeScript renderer draws snapshots returned by
``snapshot()``.

Two top-level modes share the same board/action protocol:

* ``sandbox``  — the original free configuration (both sides selectable).
* ``career``   — the user plays against an engine.  ``ranked`` changes the
  user's persisted Elo according to the result and chooses the engine strength
  from the user's rating; ``casual`` leaves the rating untouched and lets the
  user choose strength (defaulting to the rating-based recommendation).

The built-in Stockfish 19 binary is discovered automatically or supplied by the
user as a custom UCI executable.  A human-provided rating is stored per engine;
``measure_engine`` calibrates a UCI engine by playing short matches against
known-strength anchors (Stockfish at UCI_Elo levels and built-in engines) and
estimating its Elo from the score.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import (
    board_to_snapshot,
    kings,
    legal_move_list,
    parse_move,
    require_chess,
    resolve_winner,
    square_name,
)
from .analysis import PositionAnalyzer, analysis_available, analysis_binary
from .annotate import classify_move, white_cp
from .engines import (
    DEFAULT_PLAYER_RATING,
    STOCKFISH_ELO_MAX,
    STOCKFISH_ELO_MIN,
    Strength,
    UCIEngine,
    bundled_stockfish_path,
    calibrate_engine_rating,
    data_dir,
    download_stockfish,
    find_engine_binary,
    rating_to_elo,
)
from .players import BuiltinEngine, BuiltinSpec
from ..settings import load_settings, update_settings
from . import lichess

START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
TIME_MODES = ("realtime", "correspondence")
TIME_CONTROLS: tuple[tuple[float, float], ...] = (
    (1.0, 0.0),
    (2.0, 1.0),
    (3.0, 0.0),
    (3.0, 2.0),
    (5.0, 0.0),
    (5.0, 3.0),
    (10.0, 0.0),
    (10.0, 5.0),
    (15.0, 10.0),
    (30.0, 0.0),
    (30.0, 20.0),
)
DEFAULT_TIME_CONTROL: tuple[float, float] = (10.0, 0.0)
DEFAULT_REMINDERS = {"bullet": 5.0, "blitz": 10.0, "rapid": 30.0, "classical": 60.0}

ELO_K = 32.0
MIN_RATING = 400
MAX_RATING = 3600
MIN_ELO_FLOOR = 100

PIECE_ORDER = ("P", "N", "B", "R", "Q", "K")
CAPTURE_PIECE_ORDER = ("P", "N", "B", "R", "Q")
PROMOTION_ORDER = ("Q", "R", "B", "N")
ANNOTATION_ORDER = (
    "brilliant",
    "good",
    "normal",
    "inaccuracy",
    "mistake",
    "blunder",
)
PIECE_VALUE_CP = {"P": 100, "N": 320, "B": 330, "R": 500, "Q": 900, "K": 0}


def now_ms() -> int:
    return int(time.time() * 1000)


def empty_career_stats() -> dict[str, Any]:
    """Aggregated detailed career statistics (all values are lifetime totals)."""
    return {
        "moves": 0,
        "moves_by_piece": {piece: 0 for piece in PIECE_ORDER},
        "captures": 0,
        "captures_by_piece": {piece: 0 for piece in CAPTURE_PIECE_ORDER},
        "lost_pieces": 0,
        "lost_by_piece": {piece: 0 for piece in CAPTURE_PIECE_ORDER},
        "en_passant": 0,
        "castle_kingside": 0,
        "castle_queenside": 0,
        "promotions": 0,
        "promotions_by_piece": {piece: 0 for piece in PROMOTION_ORDER},
        "checks_given": 0,
        "times_checked": 0,
        "undos": 0,
        "wins_white": 0,
        "wins_black": 0,
        "wins_by_reason": {},
        "losses_by_reason": {},
        "draws_by_reason": {},
        "annotations": {key: 0 for key in ANNOTATION_ORDER},
        "cp_loss_total": 0,
        "cp_loss_samples": 0,
        "avg_cp_loss": None,
        "player_think_ms": 0,
        "opponent_think_ms": 0,
        "opponent_moves": 0,
        "game_duration_ms": 0,
        "avg_move_time_ms": None,
        "avg_game_duration_ms": None,
        "longest_move_ms": 0,
        "shortest_move_ms": None,
        "best_comeback_cp": 0,
        "worst_blown_lead_cp": 0,
        "max_move_gain_cp": 0,
        "max_move_loss_cp": 0,
    }


# Recently served puzzle ids replayed through /api/puzzle/batch/solve so the
# Lichess selector stops repeating them (see LichessClient.next_puzzle).
PUZZLE_RECALL_LIMIT = 30


def _puzzle_is_reset_to_start(state: dict[str, Any]) -> bool:
    """True when a solved puzzle's board was rolled back to its start position."""
    try:
        start_fen = str(state.get("initial_fen") or "")
        return bool(start_fen) and state["board"].fen() == start_fen
    except Exception:  # noqa: BLE001 - defensive: never fail the move handler
        return False


def empty_puzzle_stats() -> dict[str, int]:
    """Lifetime Lichess puzzle training counters (persisted in chess_profiles.json)."""
    return {
        "successful_moves": 0,
        "failed_moves": 0,
        "completed": 0,
        "completed_rating_sum": 0,
        "solved_without_answer": 0,
        "solved_without_answer_rating_sum": 0,
        "no_hint": 0,
        "no_hint_rating_sum": 0,
        "no_wrong": 0,
        "no_wrong_rating_sum": 0,
        "perfect": 0,
        "perfect_rating_sum": 0,
        "hints_used": 0,
        "answers_viewed": 0,
        "skipped": 0,
    }


def normalize_puzzle_stats(raw: Any) -> dict[str, int]:
    stats = empty_puzzle_stats()
    if isinstance(raw, dict):
        for key in stats:
            try:
                stats[key] = max(0, int(raw.get(key, 0) or 0))
            except (TypeError, ValueError):
                stats[key] = 0
    return stats


def normalize_career_stats(raw: Any) -> dict[str, Any]:
    stats = empty_career_stats()
    if not isinstance(raw, dict):
        return stats
    for key, default in list(stats.items()):
        value = raw.get(key, default)
        if isinstance(default, dict):
            if isinstance(value, dict):
                stats[key] = {str(k): int(v or 0) for k, v in value.items()}
        elif default is None:
            if value is not None:
                try:
                    stats[key] = float(value)
                except (TypeError, ValueError):
                    stats[key] = None
        else:
            try:
                stats[key] = int(value or 0)
            except (TypeError, ValueError):
                stats[key] = default
    return stats


def merge_career_stats(
    current: dict[str, Any] | None,
    game: dict[str, Any],
    *,
    result: str,
    reason: str,
    player_color: str,
    games: int,
) -> dict[str, Any]:
    """Merge one ranked game's detailed statistics into the career totals."""
    stats = normalize_career_stats(current)
    for key in (
        "moves",
        "captures",
        "lost_pieces",
        "en_passant",
        "castle_kingside",
        "castle_queenside",
        "promotions",
        "checks_given",
        "times_checked",
        "undos",
        "opponent_moves",
        "cp_loss_total",
        "cp_loss_samples",
        "player_think_ms",
        "opponent_think_ms",
        "game_duration_ms",
    ):
        stats[key] = int(stats.get(key) or 0) + int(game.get(key) or 0)
    for key in ("moves_by_piece", "captures_by_piece", "lost_by_piece", "promotions_by_piece", "annotations"):
        target = stats.setdefault(key, {})
        source = game.get(key) or {}
        if isinstance(source, dict):
            for name, count in source.items():
                target[name] = int(target.get(name) or 0) + int(count or 0)
    if result == "win":
        if player_color == "white":
            stats["wins_white"] = int(stats.get("wins_white") or 0) + 1
        else:
            stats["wins_black"] = int(stats.get("wins_black") or 0) + 1
        bucket = stats.setdefault("wins_by_reason", {})
        bucket[reason] = int(bucket.get(reason) or 0) + 1
    elif result == "loss":
        bucket = stats.setdefault("losses_by_reason", {})
        bucket[reason] = int(bucket.get(reason) or 0) + 1
    else:
        bucket = stats.setdefault("draws_by_reason", {})
        bucket[reason] = int(bucket.get(reason) or 0) + 1
    samples = int(stats.get("cp_loss_samples") or 0)
    total_loss = int(stats.get("cp_loss_total") or 0)
    stats["avg_cp_loss"] = round(total_loss / samples, 2) if samples > 0 else None
    moves = int(stats.get("moves") or 0)
    stats["avg_move_time_ms"] = (
        round(int(stats.get("player_think_ms") or 0) / moves, 1) if moves > 0 else None
    )
    stats["avg_game_duration_ms"] = (
        round(int(stats.get("game_duration_ms") or 0) / games, 1) if games > 0 else None
    )
    longest = int(stats.get("longest_move_ms") or 0)
    shortest_game = game.get("shortest_move_ms")
    shortest = stats.get("shortest_move_ms")
    if shortest_game is not None:
        candidate = int(shortest_game)
        shortest = candidate if shortest is None else min(int(shortest), candidate)
    stats["shortest_move_ms"] = shortest
    stats["longest_move_ms"] = max(longest, int(game.get("longest_move_ms") or 0))
    stats["best_comeback_cp"] = max(
        int(stats.get("best_comeback_cp") or 0), int(game.get("comeback_cp") or 0)
    )
    stats["worst_blown_lead_cp"] = max(
        int(stats.get("worst_blown_lead_cp") or 0), int(game.get("blown_lead_cp") or 0)
    )
    stats["max_move_gain_cp"] = max(
        int(stats.get("max_move_gain_cp") or 0), int(game.get("max_move_gain_cp") or 0)
    )
    stats["max_move_loss_cp"] = max(
        int(stats.get("max_move_loss_cp") or 0), int(game.get("max_move_loss_cp") or 0)
    )
    return stats


# --------------------------------------------------------------------------
# Persistence


@dataclass
class EngineRecord:
    id: str
    name: str
    kind: str = "uci"  # uci | builtin
    path: str = ""
    builtin: str = "minimax"  # random | greedy | minimax when kind == builtin
    rating: int = DEFAULT_PLAYER_RATING
    strength: dict[str, Any] = field(default_factory=lambda: Strength().to_dict())
    created_at: int = field(default_factory=now_ms)

    def strength_obj(self) -> Strength:
        raw = self.strength or {}
        return Strength(
            skill_level=max(0, min(20, int(raw.get("skill_level", 20)))),
            target_elo=(
                None
                if raw.get("target_elo") is None
                else max(STOCKFISH_ELO_MIN, min(4000, int(raw["target_elo"])))
            ),
            depth=max(0, min(60, int(raw.get("depth", 0)))),
            time_limit=max(0.01, float(raw.get("time_limit", 0.8))),
            threads=max(1, min(32, int(raw.get("threads", 1)))),
            hash_mb=max(16, min(8192, int(raw.get("hash_mb", 128)))),
            auto_resign_cp=max(0, min(5000, int(raw.get("auto_resign_cp", 1500)))),
        )

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "path": self.path,
            "builtin": self.builtin,
            "rating": self.rating,
            "strength": self.strength_obj().to_dict(),
            "available": self.is_available(),
            "builtin_default": self.id == "stockfish19",
        }

    def is_available(self) -> bool:
        if self.kind == "builtin":
            return True
        resolved = find_engine_binary(self.path or None)
        return resolved is not None


@dataclass
class CareerRecord:
    rating: int = DEFAULT_PLAYER_RATING
    peak_rating: int = DEFAULT_PLAYER_RATING
    wins: int = 0
    losses: int = 0
    draws: int = 0
    streak: int = 0
    best_streak: int = 0
    games: int = 0
    stats: dict[str, Any] = field(default_factory=empty_career_stats)

    def public(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["stats"] = normalize_career_stats(payload.get("stats"))
        return payload


@dataclass
class HistoryEntry:
    id: str
    played_at: int
    mode: str
    variant: str
    opponent_id: str
    opponent_name: str
    opponent_rating: int
    player_color: str
    result: str  # win | loss | draw
    reason: str
    rating_before: int
    rating_after: int
    delta: int
    moves: list[str]
    starting_fen: str
    time_mode: str
    clock_minutes: float
    clock_increment: float
    player: str = "human"
    stats: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return asdict(self)


class ProfileStore:
    """Thread-safe JSON store next to the MindSportsStudio runtime data."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_dir() / "chess_profiles.json")
        self.active_game_path = self.path.with_name("chess_active_game.json")
        self._lock = threading.RLock()
        self.engines: dict[str, EngineRecord] = {}
        self.career = CareerRecord()
        self.history: list[HistoryEntry] = []
        self.puzzle_stats = empty_puzzle_stats()
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        engines_raw = raw.get("engines")
        if isinstance(engines_raw, list):
            for item in engines_raw:
                if isinstance(item, dict) and item.get("id"):
                    record = EngineRecord(
                        id=str(item["id"]),
                        name=str(item.get("name") or item["id"]),
                        kind="builtin" if item.get("kind") == "builtin" else "uci",
                        path=str(item.get("path") or ""),
                        builtin=str(item.get("builtin") or "minimax"),
                        rating=max(MIN_ELO_FLOOR, int(item.get("rating") or DEFAULT_PLAYER_RATING)),
                        strength=dict(item.get("strength") or Strength().to_dict()),
                        created_at=int(item.get("created_at") or now_ms()),
                    )
                    self.engines[record.id] = record
        career_raw = raw.get("career")
        if isinstance(career_raw, dict):
            try:
                self.career = CareerRecord(
                    rating=max(MIN_ELO_FLOOR, int(career_raw.get("rating", DEFAULT_PLAYER_RATING))),
                    peak_rating=max(MIN_ELO_FLOOR, int(career_raw.get("peak_rating", DEFAULT_PLAYER_RATING))),
                    wins=max(0, int(career_raw.get("wins", 0))),
                    losses=max(0, int(career_raw.get("losses", 0))),
                    draws=max(0, int(career_raw.get("draws", 0))),
                    streak=int(career_raw.get("streak", 0)),
                    best_streak=max(0, int(career_raw.get("best_streak", 0))),
                    games=max(0, int(career_raw.get("games", 0))),
                    stats=normalize_career_stats(career_raw.get("stats")),
                )
            except (TypeError, ValueError):
                self.career = CareerRecord()
        history_raw = raw.get("history")
        if isinstance(history_raw, list):
            for item in history_raw:
                if isinstance(item, dict) and item.get("id"):
                    try:
                        self.history.append(HistoryEntry(**item))
                    except TypeError:
                        continue
        self.puzzle_stats = normalize_puzzle_stats(raw.get("puzzle_stats"))
        self.ensure_defaults()

    def ensure_defaults(self) -> None:
        if "stockfish19" not in self.engines:
            self.engines["stockfish19"] = EngineRecord(
                id="stockfish19",
                name="Stockfish 19",
                kind="uci",
                path="",
                rating=3190,
                strength=Strength(skill_level=20).to_dict(),
            )
        for builtin, name, rating in (
            ("random", "Random", 400),
            ("greedy", "Greedy", 800),
            ("minimax", "Minimax", 1200),
        ):
            engine_id = f"builtin:{builtin}"
            if engine_id not in self.engines:
                self.engines[engine_id] = EngineRecord(
                    id=engine_id,
                    name=name,
                    kind="builtin",
                    builtin=builtin,
                    rating=rating,
                )
        # Do not crash when data dir is read-only; persistence is best-effort.
        save = False
        if not self.path.exists():
            save = True
        if save:
            self._write()

    def _write(self) -> None:
        payload = {
            "version": 1,
            "engines": [asdict(engine) for engine in self.engines.values()],
            "career": asdict(self.career),
            "history": [asdict(item) for item in self.history[-200:]],
            "puzzle_stats": dict(self.puzzle_stats),
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    # ------------------------------------------------------------------ ops
    def save(self) -> None:
        with self._lock:
            self._write()

    def list_engines(self) -> list[dict[str, Any]]:
        with self._lock:
            ordered = sorted(
                self.engines.values(),
                key=lambda item: (item.id != "stockfish19", item.created_at),
            )
            return [item.public() for item in ordered]

    def get_engine(self, engine_id: str) -> EngineRecord | None:
        with self._lock:
            return self.engines.get(engine_id)

    def add_engine(self, *, name: str, path: str, rating: int) -> EngineRecord:
        if not str(path or "").strip():
            raise ValueError("engine path is required")
        expanded = Path(path).expanduser()
        if not expanded.is_file():
            raise ValueError(f"engine executable not found: {expanded}")
        engine_id = f"uci:{uuid.uuid4().hex[:8]}"
        record = EngineRecord(
            id=engine_id,
            name=(name or "Custom UCI").strip(),
            kind="uci",
            path=str(expanded),
            rating=max(MIN_ELO_FLOOR, int(rating)),
        )
        self.engines[engine_id] = record
        self._write()
        return record

    def update_engine(
        self,
        engine_id: str,
        *,
        name: str | None = None,
        path: str | None = None,
        rating: int | None = None,
        strength: dict[str, Any] | None = None,
    ) -> EngineRecord:
        record = self.engines.get(engine_id)
        if record is None:
            raise KeyError(engine_id)
        if name is not None:
            record.name = name.strip() or record.name
        if path is not None:
            record.path = str(Path(path).expanduser()) if path else ""
        if rating is not None:
            record.rating = max(MIN_ELO_FLOOR, int(rating))
        if strength is not None:
            obj = EngineRecord(
                id=record.id,
                name=record.name,
                kind=record.kind,
                path=record.path,
                builtin=record.builtin,
                rating=record.rating,
                strength=strength,
            ).strength_obj()
            record.strength = obj.to_dict()
        self._write()
        return record

    def remove_engine(self, engine_id: str) -> bool:
        if engine_id == "stockfish19":
            return False
        record = self.engines.get(engine_id)
        if record is None or record.kind == "builtin":
            return False
        del self.engines[engine_id]
        self._write()
        return True

    def remember_measured_rating(self, engine_id: str, measured: int) -> int:
        record = self.engines.get(engine_id)
        value = max(MIN_ELO_FLOOR, int(measured))
        if record is not None:
            record.rating = value
            self._write()
        return value

    def career_view(self) -> dict[str, Any]:
        return self.career.public()

    def history_view(self, limit: int = 50) -> list[dict[str, Any]]:
        return [item.public() for item in reversed(self.history[-limit:])]

    # ---------------------------------------------------------- puzzle stats
    @staticmethod
    def _puzzle_average(count: int, rating_sum: int) -> float | None:
        if count <= 0:
            return None
        return round(rating_sum / count, 1)

    def puzzle_stats_view(self) -> dict[str, Any]:
        with self._lock:
            raw = normalize_puzzle_stats(self.puzzle_stats)
            return {
                "successful_moves": raw["successful_moves"],
                "failed_moves": raw["failed_moves"],
                "completed_count": raw["completed"],
                "completed_avg_rating": self._puzzle_average(
                    raw["completed"], raw["completed_rating_sum"]
                ),
                "solved_without_answer_count": raw["solved_without_answer"],
                "solved_without_answer_avg_rating": self._puzzle_average(
                    raw["solved_without_answer"],
                    raw["solved_without_answer_rating_sum"],
                ),
                "no_hint_count": raw["no_hint"],
                "no_hint_avg_rating": self._puzzle_average(
                    raw["no_hint"], raw["no_hint_rating_sum"]
                ),
                "no_wrong_count": raw["no_wrong"],
                "no_wrong_avg_rating": self._puzzle_average(
                    raw["no_wrong"], raw["no_wrong_rating_sum"]
                ),
                "perfect_count": raw["perfect"],
                "perfect_avg_rating": self._puzzle_average(
                    raw["perfect"], raw["perfect_rating_sum"]
                ),
                "hints_used": raw["hints_used"],
                "answers_viewed": raw["answers_viewed"],
                "skipped_count": raw["skipped"],
            }

    def record_puzzle_success_move(self) -> None:
        with self._lock:
            self.puzzle_stats["successful_moves"] += 1
            self._write()

    def record_puzzle_failed_move(self) -> None:
        with self._lock:
            self.puzzle_stats["failed_moves"] += 1
            self._write()

    def record_puzzle_hint(self) -> None:
        with self._lock:
            self.puzzle_stats["hints_used"] += 1
            self._write()

    def record_puzzle_answer_viewed(self) -> None:
        with self._lock:
            self.puzzle_stats["answers_viewed"] += 1
            self._write()

    def record_puzzle_skip(self) -> None:
        with self._lock:
            self.puzzle_stats["skipped"] += 1
            self._write()

    def record_puzzle_completion(
        self,
        rating: Any,
        *,
        used_hint: bool,
        viewed_answer: bool,
        had_wrong_move: bool,
    ) -> None:
        try:
            value = max(0, int(rating or 0))
        except (TypeError, ValueError):
            value = 0
        with self._lock:
            stats = self.puzzle_stats
            stats["completed"] += 1
            stats["completed_rating_sum"] += value
            if not viewed_answer:
                stats["solved_without_answer"] += 1
                stats["solved_without_answer_rating_sum"] += value
                if not used_hint:
                    stats["no_hint"] += 1
                    stats["no_hint_rating_sum"] += value
                if not had_wrong_move:
                    stats["no_wrong"] += 1
                    stats["no_wrong_rating_sum"] += value
                if not used_hint and not had_wrong_move:
                    stats["perfect"] += 1
                    stats["perfect_rating_sum"] += value
            self._write()

    def apply_career_result(
        self,
        *,
        result: str,  # win | loss | draw
        opponent_rating: int,
        opponent: EngineRecord,
        player_color: str,
        moves: list[str],
        reason: str,
        starting_fen: str,
        time_mode: str,
        clock_minutes: float,
        clock_increment: float,
        mode: str = "ranked",
        player_name: str = "human",
        stats: dict[str, Any] | None = None,
    ) -> HistoryEntry:
        with self._lock:
            before = self.career.rating
            after = before
            delta = 0
            if mode == "ranked":
                expected = 1.0 / (1.0 + 10.0 ** ((opponent_rating - before) / 400.0))
                score = 1.0 if result == "win" else 0.5 if result == "draw" else 0.0
                delta = int(round(ELO_K * (score - expected)))
                after = max(MIN_ELO_FLOOR, before + delta)
                delta = after - before
                self.career.rating = after
                self.career.peak_rating = max(self.career.peak_rating, after)
                self.career.games += 1
                if result == "win":
                    self.career.wins += 1
                    self.career.streak = max(0, self.career.streak) + 1
                elif result == "loss":
                    self.career.losses += 1
                    self.career.streak = min(0, self.career.streak) - 1
                else:
                    self.career.draws += 1
                    self.career.streak = 0
                self.career.best_streak = max(self.career.best_streak, self.career.streak)
            entry = HistoryEntry(
                id=uuid.uuid4().hex,
                played_at=now_ms(),
                mode=mode,
                variant="standard",
                opponent_id=opponent.id,
                opponent_name=opponent.name,
                opponent_rating=opponent_rating,
                player_color=player_color,
                result=result,
                reason=reason,
                rating_before=before,
                rating_after=after,
                delta=delta,
                moves=list(moves),
                starting_fen=starting_fen,
                time_mode=time_mode,
                clock_minutes=clock_minutes,
                clock_increment=clock_increment,
                player=player_name,
                stats=dict(stats or {}),
            )
            self.history.append(entry)
            if len(self.history) > 300:
                self.history = self.history[-300:]
            if mode == "ranked":
                self._recompute_career_stats()
            self._write()
            return entry

    def _recompute_career_stats(self) -> None:
        aggregate = empty_career_stats()
        games = 0
        for item in self.history:
            if item.mode != "ranked":
                continue
            games += 1
            aggregate = merge_career_stats(
                aggregate,
                item.stats or {},
                result=item.result,
                reason=item.reason,
                player_color=item.player_color,
                games=games,
            )
        self.career.stats = aggregate

    def update_history_stats(self, entry_id: str, stats: dict[str, Any]) -> HistoryEntry | None:
        with self._lock:
            for item in self.history:
                if item.id == entry_id:
                    item.stats = dict(stats)
                    if item.mode == "ranked":
                        self._recompute_career_stats()
                    self._write()
                    return item
        return None


# --------------------------------------------------------------------------
# Clock


class ChessClock:
    def __init__(self) -> None:
        self.minutes = 0.0
        self.increment = 0.0
        self.white_ms = 0
        self.black_ms = 0
        self.turn = True
        self.running = False
        self._since: float | None = None

    @property
    def enabled(self) -> bool:
        return self.minutes > 0

    def reset(self, *, minutes: float = 0.0, increment: float = 0.0) -> None:
        self.minutes = max(0.0, float(minutes))
        self.increment = max(0.0, float(increment))
        base = int(round(self.minutes * 60_000))
        self.white_ms = base
        self.black_ms = base
        self.turn = True
        self.running = False
        self._since = None

    def start(self) -> None:
        if self.enabled and not self.running:
            self._since = time.monotonic()
            self.running = True

    def _commit(self) -> None:
        if self.running and self._since is not None:
            elapsed = int((time.monotonic() - self._since) * 1000)
            if self.turn:
                self.white_ms = max(0, self.white_ms - elapsed)
            else:
                self.black_ms = max(0, self.black_ms - elapsed)

    def stop(self) -> None:
        if not self.running:
            return
        self._commit()
        self.running = False
        self._since = None

    def press(self, mover: bool) -> None:
        if not self.enabled:
            return
        now = time.monotonic()
        if self.running:
            self._commit()
        else:
            self.running = True
        self._since = now
        inc = int(round(self.increment * 1000))
        if mover:
            self.white_ms += inc
        else:
            self.black_ms += inc
        self.turn = not mover

    def set_turn(self, turn: bool) -> None:
        self.turn = turn
        if self.running:
            self._since = time.monotonic()

    def remaining_ms(self, color: bool) -> int:
        base = self.white_ms if color else self.black_ms
        if self.running and color == self.turn and self._since is not None:
            elapsed = int((time.monotonic() - self._since) * 1000)
            return max(0, base - elapsed)
        return max(0, base)

    def flagged(self) -> str | None:
        if not self.enabled or not self.running:
            return None
        if self.remaining_ms(True) <= 0:
            return "white"
        if self.remaining_ms(False) <= 0:
            return "black"
        return None


def time_category(minutes: float, increment: float) -> str:
    if minutes <= 0:
        return "unlimited"
    estimate = float(minutes) + float(increment) * (2.0 / 3.0)
    if estimate < 3.0:
        return "bullet"
    if estimate < 8.0:
        return "blitz"
    if estimate < 25.0:
        return "rapid"
    return "classical"


def default_reminder(minutes: float, increment: float) -> float:
    return DEFAULT_REMINDERS.get(time_category(minutes, increment), 0.0)


def time_preset_key(minutes: float, increment: float) -> str:
    for preset_minutes, preset_increment in TIME_CONTROLS:
        if abs(float(minutes) - preset_minutes) < 1e-9 and abs(
            float(increment) - preset_increment
        ) < 1e-9:
            return f"{preset_minutes:g}+{preset_increment:g}"
    return "custom"


# --------------------------------------------------------------------------
# Player wrappers


class EnginePlayer:
    """Common facade over a UCI binary or a built-in player."""

    def __init__(self, record: EngineRecord, *, strength: Strength | None = None) -> None:
        self.record = record
        self.strength = strength or record.strength_obj()
        self._uci: UCIEngine | None = None
        self._builtin: BuiltinEngine | None = None
        if record.kind == "builtin":
            self._builtin = BuiltinEngine(
                BuiltinSpec(record.builtin, depth=max(1, self.strength.depth or 2))
            )
        else:
            binary = find_engine_binary(record.path or None)
            if binary is None:
                raise RuntimeError(
                    "No UCI engine available: install Stockfish or choose an executable in Career."
                )
            self._uci = UCIEngine(binary, name=record.name, strength=self.strength)

    @property
    def name(self) -> str:
        return self._uci.name if self._uci is not None else self.record.name

    def choose(self, board: Any, *, time_limit: float | None = None) -> Any:
        if self._builtin is not None:
            return self._builtin.choose_move(board, time_limit=time_limit)
        assert self._uci is not None
        return self._uci.choose_move(board, time_limit=time_limit)

    def ping(self) -> tuple[bool, str]:
        if self._builtin is not None:
            return self._builtin.ping()
        assert self._uci is not None
        return self._uci.ping()

    def set_strength(self, strength: Strength) -> None:
        self.strength = strength
        if self._builtin is not None:
            self._builtin = BuiltinEngine(
                BuiltinSpec(
                    self.record.builtin,
                    depth=max(1, self.strength.depth or 2),
                )
            )
        if self._uci is not None:
            self._uci.set_strength(strength)

    def close(self) -> None:
        if self._uci is not None:
            self._uci.close()


# --------------------------------------------------------------------------
# Session state machine


@dataclass
class SessionConfig:
    mode: str = "sandbox"  # sandbox | career
    career_mode: str = "ranked"  # ranked | casual
    opponent_id: str = "stockfish19"
    player_color: str = "white"  # white | black | random
    time_mode: str = "correspondence"
    clock_minutes: float = 0.0
    clock_increment: float = 0.0
    move_reminder: float = 0.0
    start_fen: str = ""
    sandbox: dict[str, Any] | None = None
    player_rating: int | None = None  # optional human rating override
    player_name: str = "human"
    casual_rating: int | None = None  # chosen machine strength in casual career
    engine_strength: dict[str, Any] | None = None  # optional engine overrides in casual
    external: str = "local"  # local | lichess
    lichess_game_id: str = ""  # attach to an ongoing Lichess game
    lichess_challenge: dict[str, Any] | None = None  # or challenge Lichess AI
    lichess_color: str = ""  # optional color hint from a challenge response


class ChessSession:
    """A single live chess game exposed through ``snapshot()`` / ``apply()``."""

    def __init__(
        self,
        store: ProfileStore,
        config: SessionConfig | None = None,
        *,
        on_event: Callable[[str, Any], None] | None = None,
        restore: dict[str, Any] | None = None,
    ) -> None:
        self._store = store
        self._on_event = on_event
        self._lock = threading.RLock()
        chess = require_chess()

        if isinstance(restore, dict):
            restored_config = _config_from_dict(restore.get("config") or {})
            saved_color = restore.get("player_color")
            if saved_color in {"white", "black"}:
                restored_config.player_color = str(saved_color)
            self.config = restored_config
        else:
            self.config = config or SessionConfig()
        self.created_at = now_ms()
        self.session_id = uuid.uuid4().hex
        self.board = chess.Board()
        self.start_fen = START_FEN
        self.clock = ChessClock()
        self.moves: list[str] = []
        self.history: list[dict[str, Any]] = []

        self.mode = self.config.mode if self.config.mode in {"sandbox", "career"} else "sandbox"
        self.career_mode = (
            self.config.career_mode
            if self.config.career_mode in {"ranked", "casual"}
            else "ranked"
        )
        self.player_color: str = "white"
        self.engine_color: str = "black"
        self.players: dict[str, dict[str, Any]] = {}
        self._engine_player: EnginePlayer | None = None
        self._engine_record: EngineRecord | None = None
        self._opponent_rating = DEFAULT_PLAYER_RATING
        self._recommended_rating = DEFAULT_PLAYER_RATING
        self._thinking = False
        self._bot_thread: threading.Thread | None = None
        self._generation = 0
        self._paused = False
        self._game_over = False
        self._game_over_code = ""
        self._game_over_text = ""
        self._result_text = ""
        self._outcome: dict[str, Any] | None = None
        self._rating_applied = False
        self._history_entry: dict[str, Any] | None = None
        self._last_move: dict[str, Any] | None = None
        self._flipped = False
        self._hint: dict[str, Any] | None = None
        self._analysis: dict[str, Any] | None = None
        self._eval_cache: dict[str, dict[str, Any]] = {}
        self._analyzer: PositionAnalyzer | None = None
        self._closed = False
        self._error = ""
        self._last_result: dict[str, Any] | None = None
        self._reminder_at = 0.0
        self._reminder_warned = False
        self._move_started = time.monotonic()
        self._started_mono = time.monotonic()
        self._undos = 0
        self._strength: Strength = Strength()
        self._side_engines: dict[str, EnginePlayer] = {}
        self._pgn = ""
        self._room_for_bot = False
        self._pending_move: dict[str, Any] | None = None

        self._configure_new_game()
        if isinstance(restore, dict):
            self._restore_from_payload(restore)
        self._start_clock_if_running()
        if not self._game_over:
            self._schedule_bot()
        self._persist_active()

    # ------------------------------------------------------------------ setup
    def _configure_new_game(self) -> None:
        chess = require_chess()
        cfg = self.config
        start_fen = (cfg.start_fen or "").strip()
        if start_fen and start_fen != chess.STARTING_FEN:
            try:
                chess.Board(start_fen)
            except ValueError as exc:
                raise ValueError("invalid FEN") from exc
            self.board.set_fen(start_fen)
            self.start_fen = start_fen
        else:
            self.board.reset()
            self.start_fen = START_FEN
        fen_turn = "white" if self.board.turn else "black"
        if cfg.player_color in {"white", "black"}:
            self.player_color = cfg.player_color
        else:
            self.player_color = fen_turn
        self.engine_color = "black" if self.player_color == "white" else "white"
        self._flipped = self.player_color == "black"

        if self.mode == "career":
            record = self._store.get_engine(cfg.opponent_id)
            if record is None:
                record = self._store.engines.get("stockfish19")
            assert record is not None
            self._engine_record = record
            player_rating = cfg.player_rating or self._store.career.rating
            recommended = rating_to_elo(player_rating)
            self._recommended_rating = recommended
            if self.career_mode == "ranked":
                # Machine strength follows the user's rating (clamped to the
                # UCI_Elo window supported by the bundled engine).
                self._opponent_rating = max(
                    STOCKFISH_ELO_MIN,
                    min(STOCKFISH_ELO_MAX, int(round(player_rating))),
                )
                strength = record.strength_obj()
                if record.kind == "uci":
                    strength.target_elo = rating_to_elo(self._opponent_rating)
                self._strength = strength
            else:
                chosen = cfg.casual_rating if cfg.casual_rating is not None else recommended
                self._opponent_rating = max(MIN_ELO_FLOOR, int(chosen))
                strength = record.strength_obj()
                if isinstance(cfg.engine_strength, dict):
                    for key, value in cfg.engine_strength.items():
                        if key in strength.to_dict() and value is not None:
                            setattr(strength, key, value)
                if record.kind == "uci":
                    strength.target_elo = rating_to_elo(self._opponent_rating)
                self._strength = strength
            self.players = {
                self.player_color: {
                    "id": "human",
                    "name": cfg.player_name or "human",
                    "kind": "human",
                    "rating": int(player_rating),
                },
                self.engine_color: {
                    "id": record.id,
                    "name": record.name,
                    "kind": record.kind,
                    "rating": self._opponent_rating,
                },
            }
            self._room_for_bot = True
            self._engine_player = self._build_engine_player(record, self._strength)
        else:
            sandbox = cfg.sandbox or {}
            white = self._parse_side(sandbox.get("white") or "human")
            black = self._parse_side(sandbox.get("black") or "stockfish19")
            self.players = {"white": white, "black": black}
            self.player_color = "white"
            self.engine_color = "black"
            self._flipped = bool(sandbox.get("flipped", False))
            self._engine_player = None
            self._engine_record = None
            self._side_engines: dict[str, EnginePlayer] = {}
            for color, side in (("white", white), ("black", black)):
                if side["kind"] != "human":
                    record = self._store.get_engine(side["id"])
                    if record is not None:
                        strength = side.get("strength") or record.strength_obj().to_dict()
                        obj = record.strength_obj()
                        for key, value in strength.items():
                            if key in obj.to_dict() and value is not None:
                                setattr(obj, key, value)
                        if record.kind == "uci" and strength.get("target_elo") is None:
                            obj.target_elo = None
                        self._side_engines[color] = self._build_engine_player(record, obj)
            self._room_for_bot = False

        time_mode = cfg.time_mode if cfg.time_mode in TIME_MODES else "correspondence"
        realtime = time_mode == "realtime" and float(cfg.clock_minutes) > 0
        self.time_mode = "realtime" if realtime else "correspondence"
        minutes = float(cfg.clock_minutes) if realtime else 0.0
        increment = float(cfg.clock_increment) if realtime else 0.0
        self.clock.reset(minutes=minutes, increment=increment)
        self.move_reminder = max(0.0, float(cfg.move_reminder or 0.0)) if realtime else 0.0
        if realtime and self.move_reminder <= 0 and cfg.move_reminder is None:
            self.move_reminder = 0.0
        if self._analysis_allowed():
            self._ensure_analyzer()
            self._sync_analysis_for_current()
            self._request_analysis(self.board.fen())

    # ------------------------------------------------------- active career save
    def to_save(self) -> dict[str, Any]:
        return {
            "version": 1,
            "kind": "chess_career_active",
            "session_id": self.session_id,
            "created_at": self.created_at,
            "mode": self.mode,
            "career_mode": self.career_mode,
            "config": asdict(self.config),
            "player_color": self.player_color,
            "start_fen": self.start_fen,
            "fen": self.board.fen(),
            "moves_uci": list(self.moves),
            "history": self.history,
            "last_move": self._last_move,
            "flipped": self._flipped,
            "undos": self._undos,
            "opponent_rating": self._opponent_rating,
            "recommended_rating": self._recommended_rating,
            "strength": self._strength.to_dict(),
            "players": self.players,
            "clock": {
                "minutes": self.clock.minutes,
                "increment": self.clock.increment,
                "white_ms": self.clock.remaining_ms(True),
                "black_ms": self.clock.remaining_ms(False),
                "turn": "white" if self.clock.turn else "black",
            },
            "time_mode": self.time_mode,
            "move_reminder": self.move_reminder,
            "hint": self._hint,
            "error": self._error,
        }

    def _restore_from_payload(self, payload: dict[str, Any]) -> None:
        chess = require_chess()
        if payload.get("session_id"):
            self.session_id = str(payload["session_id"])
        if payload.get("created_at"):
            try:
                self.created_at = int(payload["created_at"])
            except (TypeError, ValueError):
                pass
        self.start_fen = str(payload.get("start_fen") or START_FEN)
        moves_uci = [str(item) for item in payload.get("moves_uci") or []]
        try:
            board = chess.Board(self.start_fen)
            for uci in moves_uci:
                move = chess.Move.from_uci(uci)
                if move not in board.legal_moves:
                    raise ValueError("illegal saved move")
                board.push(move)
            self.board = board
        except (ValueError, TypeError):
            try:
                self.board = chess.Board(str(payload.get("fen") or START_FEN))
            except ValueError:
                self.board = chess.Board()
        self.moves = list(moves_uci)
        history = payload.get("history")
        self.history = list(history) if isinstance(history, list) else []
        last_move = payload.get("last_move")
        self._last_move = (
            last_move if isinstance(last_move, dict) else (self.history[-1] if self.history else None)
        )
        self._flipped = bool(payload.get("flipped", self._flipped))
        try:
            self._undos = max(0, int(payload.get("undos") or 0))
            self._opponent_rating = int(
                payload.get("opponent_rating") or self._opponent_rating
            )
            self._recommended_rating = int(
                payload.get("recommended_rating") or self._recommended_rating
            )
        except (TypeError, ValueError):
            pass
        self._paused = False
        self._game_over = False
        self._rating_applied = False
        self._history_entry = None
        self._last_result = None
        self._outcome = None
        self._result_text = ""
        self._hint = payload.get("hint") if isinstance(payload.get("hint"), dict) else None
        self._error = str(payload.get("error") or "")
        players = payload.get("players")
        if isinstance(players, dict) and "white" in players and "black" in players:
            self.players = players
        if isinstance(payload.get("strength"), dict) and self._engine_record is not None:
            temp = EngineRecord(
                id=self._engine_record.id,
                name=self._engine_record.name,
                kind=self._engine_record.kind,
                builtin=self._engine_record.builtin,
                strength=dict(payload["strength"]),
            )
            obj = temp.strength_obj()
            self._strength = obj
            if self._engine_player is not None:
                self._engine_player.set_strength(obj)
            if self.engine_color in self.players:
                self.players[self.engine_color]["rating"] = self._opponent_rating
                self.players[self.engine_color]["strength"] = obj.to_dict()
        clock_data = payload.get("clock") if isinstance(payload.get("clock"), dict) else {}
        self.time_mode = "realtime" if payload.get("time_mode") == "realtime" else "correspondence"
        try:
            self.move_reminder = max(0.0, float(payload.get("move_reminder") or 0.0))
        except (TypeError, ValueError):
            self.move_reminder = 0.0
        if self.time_mode == "realtime":
            minutes = float(clock_data.get("minutes", self.clock.minutes))
            increment = float(clock_data.get("increment", self.clock.increment))
            self.clock.reset(minutes=minutes, increment=increment)
            self.clock.white_ms = max(0, int(clock_data.get("white_ms", self.clock.white_ms)))
            self.clock.black_ms = max(0, int(clock_data.get("black_ms", self.clock.black_ms)))
        else:
            self.clock.reset(minutes=0.0, increment=0.0)
            self.move_reminder = 0.0
        self._pending_move = None
        self._move_started = time.monotonic()
        self._started_mono = time.monotonic()
        self._eval_cache.clear()
        self._analysis = None
        self._sync_analysis_for_current()

    def _persist_active(self) -> None:
        path = self._store.active_game_path
        if self.mode != "career" or self._closed:
            return
        if self._game_over:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass
            return
        try:
            payload = self.to_save()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except (OSError, TypeError, ValueError):
            pass

    # -------------------------------------------------------------- analysis
    def _analysis_allowed(self) -> bool:
        """Career games do not run live engine analysis before the game ends."""
        return self.mode != "career" or self._game_over

    def _ensure_analyzer(self) -> None:
        if self._analyzer is not None or self._closed:
            return
        if not self._analysis_allowed():
            return
        binary = analysis_binary()
        if binary is None:
            return
        try:
            self._analyzer = PositionAnalyzer(binary, self._on_analysis_result)
        except Exception:  # noqa: BLE001 - analysis is optional
            self._analyzer = None

    def _request_analysis(self, fen: str, *, drop_old: bool = True) -> None:
        if self._closed or not fen or not self._analysis_allowed():
            return
        self._ensure_analyzer()
        if self._analyzer is not None and fen not in self._eval_cache:
            self._analyzer.request(fen, drop_old=drop_old)

    @staticmethod
    def _format_analysis(fen: str, result: dict[str, Any] | None) -> dict[str, Any] | None:
        if result is None:
            return None
        if result.get("error"):
            return {"fen": fen, "error": str(result["error"])}
        score: dict[str, Any] | None = None
        if result.get("mate") is not None:
            score = {"type": "mate", "value": int(result["mate"])}
        elif result.get("cp") is not None:
            score = {"type": "cp", "value": int(result["cp"])}
        return {
            "fen": fen,
            "depth": result.get("depth"),
            "score": score,
            "pv": list(result.get("pv") or []),
            "pv_san": list(result.get("pv_san") or []),
            "bestmove": result.get("bestmove"),
            "nodes": result.get("nodes"),
            "terminal": bool(result.get("terminal", False)),
        }

    def _sync_analysis_for_current(self) -> None:
        if not self._analysis_allowed():
            self._analysis = None
            return
        fen = self.board.fen()
        self._analysis = self._format_analysis(fen, self._eval_cache.get(fen))

    def _postgame_analysis(self) -> None:
        """Analyze every position of a finished game so annotations and ACPL
        cover the complete game (including sandbox games)."""
        if not self._game_over or self._closed:
            return
        self._ensure_analyzer()
        if self._analyzer is None:
            return
        fens: list[str] = [self.start_fen]
        for item in self.history:
            fens.append(str(item.get("before_fen") or ""))
            fens.append(str(item.get("fen") or ""))
        for fen in dict.fromkeys(fens):
            if fen:
                self._request_analysis(fen, drop_old=False)

    def _on_analysis_result(self, fen: str, result: dict[str, Any]) -> None:
        with self._lock:
            if self._closed or not self._analysis_allowed():
                return
            if result.get("error"):
                if fen and fen == self.board.fen():
                    self._analysis = {"fen": fen, "error": str(result["error"])}
                    self._emit("session_updated", self.snapshot())
                return
            if fen:
                self._eval_cache[fen] = result
            annotated = self._annotate_available_moves()
            is_current = bool(fen) and fen == self.board.fen()
            if is_current:
                self._analysis = self._format_analysis(fen, result)
            if annotated:
                self._refresh_analysis_stats()
            if annotated or is_current:
                self._emit("session_updated", self.snapshot())

    def _refresh_analysis_stats(self) -> None:
        if not self._game_over or not self._last_result:
            return
        result = str(self._last_result.get("result") or "draw")
        reason = str(self._last_result.get("reason") or self._outcome_reason())
        stats = self._compute_game_stats(result, reason)
        if self.mode == "career" and self._history_entry:
            entry = self._store.update_history_stats(
                str(self._history_entry.get("id")), stats
            )
            if entry is not None:
                self._history_entry = entry.public()
        self._last_result["stats"] = stats

    def _outcome_reason(self) -> str:
        return str((self._outcome or {}).get("reason") or "unknown")

    def _annotate_available_moves(self) -> bool:
        changed = False
        for item in self.history:
            if item.get("annotation") is not None:
                continue
            before = self._eval_cache.get(item.get("before_fen", ""))
            after = self._eval_cache.get(item.get("fen", ""))
            if before is None or after is None:
                continue
            if before.get("error") or after.get("error"):
                continue
            annotation = classify_move(
                before,
                after,
                item["color"],
                item["uci"],
                before.get("bestmove"),
            )
            if annotation is None:
                continue
            item["annotation"] = annotation.to_dict()
            changed = True
        return changed

    def _parse_side(self, raw: Any) -> dict[str, Any]:
        if isinstance(raw, str):
            raw = {"id": raw}
        if not isinstance(raw, dict):
            return {"id": "human", "name": "Human", "kind": "human", "rating": DEFAULT_PLAYER_RATING}
        side_id = str(raw.get("id") or "human")
        if side_id == "human":
            return {
                "id": "human",
                "name": str(raw.get("name") or "Human"),
                "kind": "human",
                "rating": int(raw.get("rating") or DEFAULT_PLAYER_RATING),
                "strength": raw.get("strength"),
            }
        record = self._store.get_engine(side_id)
        if record is None:
            raise ValueError(f"unknown engine: {side_id}")
        return {
            "id": record.id,
            "name": str(raw.get("name") or record.name),
            "kind": record.kind,
            "rating": int(raw.get("rating") or record.rating),
            "strength": raw.get("strength"),
        }

    def _build_engine_player(self, record: EngineRecord, strength: Strength) -> EnginePlayer | None:
        try:
            return EnginePlayer(record, strength=strength)
        except Exception as exc:  # noqa: BLE001 - keep session alive
            self._error = str(exc)
            return None

    def _start_clock_if_running(self) -> None:
        if self._game_over:
            return
        if self.clock.enabled:
            self.clock.set_turn(self.board.turn)
            self.clock.start()
        self._move_started = time.monotonic()
        self._schedule_bot()

    @property
    def side_engines(self) -> dict[str, EnginePlayer]:
        if self.mode == "career":
            return (
                {self.engine_color: self._engine_player}
                if self._engine_player is not None
                else {}
            )
        return getattr(self, "_side_engines", {})

    # ------------------------------------------------------------------ engine
    def _is_engine_turn(self) -> bool:
        color = "white" if self.board.turn else "black"
        side = self.players.get(color, {})
        return side.get("kind") in {"uci", "builtin"}

    def _schedule_bot(self, delay: float = 0.05) -> None:
        if self._game_over or self._paused or not self._is_engine_turn():
            return
        if self._thinking:
            return
        self._generation += 1
        token = self._generation
        self._thinking = True
        self._move_started = time.monotonic()

        def run() -> None:
            applied = False
            try:
                with self._lock:
                    color = "white" if self.board.turn else "black"
                    player = self.side_engines.get(color)
                    if player is None or token != self._generation:
                        return
                    board_copy = self.board.copy()
                if delay > 0:
                    time.sleep(delay / 1000.0)
                if token != self._generation:
                    return
                move = player.choose(board_copy, time_limit=player.strength.time_limit)
                with self._lock:
                    if token != self._generation or self._paused or self._game_over:
                        return
                    if move is None or move not in self.board.legal_moves:
                        legal = list(self.board.legal_moves)
                        if not legal:
                            return
                        move = legal[0]
                        self._error = f"{player.name} returned an illegal move"
                    self._apply_move_internal(move, interactive=False)
                    applied = True
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    if token == self._generation:
                        self._error = str(exc)
            finally:
                with self._lock:
                    if token == self._generation:
                        self._thinking = False
                        if applied and not self._game_over and not self._paused:
                            self._schedule_bot()
                    self._emit("session_updated", self.snapshot())

        self._bot_thread = threading.Thread(target=run, name="chess-bot", daemon=True)
        self._bot_thread.start()

    # ------------------------------------------------------------------ moves
    def _apply_move_internal(self, move: Any, *, interactive: bool) -> dict[str, Any]:
        chess = require_chess()
        self._pending_move = None
        mover_color = "white" if self.board.turn else "black"
        mover_side = mover_color == "white"
        before_fen = self.board.fen()
        san = self.board.san(move)
        piece = self.board.piece_at(move.from_square)
        piece_type = piece.symbol().upper() if piece is not None else "P"
        is_en_passant = self.board.is_en_passant(move)
        castle: str | None = None
        if (
            piece is not None
            and piece.piece_type == chess.KING
            and move.from_square % 8 != move.to_square % 8
        ):
            delta_file = (move.to_square % 8) - (move.from_square % 8)
            if delta_file == 2:
                castle = "kingside"
            elif delta_file == -2:
                castle = "queenside"
        elapsed_ms = max(0, int((time.monotonic() - self._move_started) * 1000))
        captured = None
        capture_square = None
        if self.board.is_capture(move):
            target = move.to_square
            captured_square = target
            if is_en_passant:
                captured_square = target + (-8 if mover_side else 8)
            captured_piece = self.board.piece_at(captured_square)
            if captured_piece is not None:
                captured = captured_piece.symbol()
                capture_square = square_name(captured_square)
        self.board.push(move)
        self.moves.append(move.uci())
        self.history.append(
            {
                "uci": move.uci(),
                "san": san,
                "from": square_name(move.from_square),
                "to": square_name(move.to_square),
                "promotion": chr(move.promotion + ord("a") - 1).lower()
                if move.promotion
                else None,
                "color": mover_color,
                "piece": piece_type,
                "capture": captured,
                "capture_square": capture_square,
                "en_passant": is_en_passant,
                "castle": castle,
                "elapsed_ms": elapsed_ms,
                "fen": self.board.fen(),
                "before_fen": before_fen,
                "check": self.board.is_check(),
                "annotation": None,
                "interactive": interactive,
            }
        )
        self._last_move = self.history[-1]
        self._hint = None
        self.clock.press(mover_side)
        self._move_started = time.monotonic()
        self._reminder_warned = False
        self._error = ""
        self._request_analysis(before_fen)
        self._sync_analysis_for_current()
        self._request_analysis(self.board.fen())
        if not self._check_game_over():
            self._schedule_bot()
        self._persist_active()
        return self.snapshot()

    def _legal_move(self, action: dict[str, Any]) -> Any:
        chess = require_chess()
        raw = action.get("move") or action.get("uci") or action.get("san")
        if raw is None and action.get("from") and action.get("to"):
            promo = action.get("promotion")
            raw = f"{action['from']}{action['to']}{promo or ''}"
        if not isinstance(raw, str):
            raise ValueError("missing move")
        try:
            move = chess.Move.from_uci(raw)
        except ValueError:
            move = None
        if move is not None and move not in self.board.legal_moves:
            move = None
        if move is None:
            parsed = parse_move(self.board, raw)
            if parsed is None:
                raise ValueError(f"illegal move: {raw}")
            move = parsed
        return move

    def _check_game_over(self) -> bool:
        outcome = self.board.outcome(claim_draw=True)
        if outcome is None:
            return False
        self._finish_from_outcome(outcome)
        return True

    def _finish_from_outcome(self, outcome: Any) -> None:
        require_chess()
        self._pending_move = None
        self._game_over = True
        self.clock.stop()
        self._thinking = False
        winner = resolve_winner(outcome)
        reason = self._termination_key(outcome.termination)
        self._outcome = {
            "winner": winner,
            "draw": winner is None,
            "reason": reason,
            "termination": str(outcome.termination),
            "fen": self.board.fen(),
        }
        if winner == "white":
            self._result_text = (
                f"{self.players.get('white', {}).get('name', 'White')} wins · {reason}"
            )
        elif winner == "black":
            self._result_text = (
                f"{self.players.get('black', {}).get('name', 'Black')} wins · {reason}"
            )
        else:
            self._result_text = f"Draw · {reason}"
        self._finalize_result(winner, reason)

    @staticmethod
    def _termination_key(termination: Any) -> str:
        chess = require_chess()
        return {
            chess.Termination.CHECKMATE: "checkmate",
            chess.Termination.STALEMATE: "stalemate",
            chess.Termination.INSUFFICIENT_MATERIAL: "insufficient material",
            chess.Termination.SEVENTYFIVE_MOVES: "75-move rule",
            chess.Termination.FIVEFOLD_REPETITION: "fivefold repetition",
            chess.Termination.FIFTY_MOVES: "50-move rule",
            chess.Termination.THREEFOLD_REPETITION: "threefold repetition",
        }.get(termination, str(termination))

    def _finish_resign(self, color: str, *, engine_name: str | None = None) -> None:
        winner = "black" if color == "white" else "white"
        self._pending_move = None
        self._game_over = True
        self.clock.stop()
        self._thinking = False
        self._generation += 1
        self._outcome = {
            "winner": winner,
            "draw": False,
            "reason": "resignation",
            "fen": self.board.fen(),
        }
        if engine_name:
            side = self.players.get(color, {}).get("name", color)
            self._result_text = f"{side} ({engine_name}) resigned · {self.players.get(winner, {}).get('name', winner)} wins"
        else:
            winner_name = self.players.get(winner, {}).get("name", winner)
            self._result_text = f"{winner_name} wins · opponent resigned"
        self._finalize_result(winner, "resignation")

    def _finish_flag(self, color: str) -> None:
        winner = "black" if color == "white" else "white"
        self._pending_move = None
        self._game_over = True
        self.clock.stop()
        self._thinking = False
        self._generation += 1
        self._outcome = {
            "winner": winner,
            "draw": False,
            "reason": "time forfeit",
            "fen": self.board.fen(),
        }
        winner_name = self.players.get(winner, {}).get("name", winner)
        self._result_text = f"{winner_name} wins · time forfeit"
        self._finalize_result(winner, "time forfeit")

    def _finish_draw(self, reason: str) -> None:
        self._pending_move = None
        self._game_over = True
        self.clock.stop()
        self._thinking = False
        self._generation += 1
        self._outcome = {
            "winner": None,
            "draw": True,
            "reason": reason,
            "fen": self.board.fen(),
        }
        self._result_text = f"Draw · {reason}"
        self._finalize_result(None, reason)

    @staticmethod
    def _material_cp_white(fen: str) -> int:
        chess = require_chess()
        try:
            board = chess.Board(fen)
        except ValueError:
            return 0
        total = 0
        for square in chess.SQUARES:
            piece = board.piece_at(square)
            if piece is None:
                continue
            value = PIECE_VALUE_CP.get(piece.symbol().upper(), 0)
            total += value if piece.color == chess.WHITE else -value
        return total

    def _eval_cp_white_for_fen(self, fen: str) -> int:
        cached = self._eval_cache.get(fen)
        if cached and not cached.get("error"):
            cp = white_cp(cached)
            if cp is not None:
                return max(-10000, min(10000, int(cp)))
        return max(-10000, min(10000, int(self._material_cp_white(fen))))

    def _current_eval_cp_white(self) -> int:
        return self._eval_cp_white_for_fen(self.board.fen())

    def _draw_offer_accepted(self) -> bool:
        """Accept a draw when every engine opponent is not clearly winning."""
        engine_colors = [
            color
            for color in ("white", "black")
            if self.players.get(color, {}).get("kind") != "human"
        ]
        if not engine_colors:
            return True
        white_cp_now = self._current_eval_cp_white()
        for color in engine_colors:
            engine_pov = white_cp_now if color == "white" else -white_cp_now
            if engine_pov > 80:
                return False
        return True

    def _compute_game_stats(self, result: str, reason: str) -> dict[str, Any]:
        player = self.player_color
        stats = empty_career_stats()
        stats["wins_white"] = 0
        stats["wins_black"] = 0
        stats["wins_by_reason"] = {}
        stats["losses_by_reason"] = {}
        stats["draws_by_reason"] = {}
        all_elapsed: list[int] = []
        longest_info: dict[str, Any] | None = None
        shortest_info: dict[str, Any] | None = None
        player_think = 0
        opponent_think = 0
        opponent_moves = 0
        for item in self.history:
            color = str(item.get("color") or "white")
            elapsed = max(0, int(item.get("elapsed_ms") or 0))
            all_elapsed.append(elapsed)
            if elapsed > 0 or longest_info is None:
                if longest_info is None or elapsed > int(longest_info.get("ms") or 0):
                    longest_info = {
                        "san": item.get("san"),
                        "color": color,
                        "ms": elapsed,
                    }
                if shortest_info is None or elapsed < int(shortest_info.get("ms") or 0):
                    shortest_info = {
                        "san": item.get("san"),
                        "color": color,
                        "ms": elapsed,
                    }
            if color == player:
                player_think += elapsed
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
                promotion = item.get("promotion")
                if promotion:
                    promo = str(promotion).upper()
                    if promo not in stats["promotions_by_piece"]:
                        promo = "Q"
                    stats["promotions"] += 1
                    stats["promotions_by_piece"][promo] += 1
                if item.get("check"):
                    stats["checks_given"] += 1
                annotation = item.get("annotation")
                if isinstance(annotation, dict):
                    category = str(annotation.get("category") or "normal")
                    anns = stats["annotations"]
                    anns[category] = int(anns.get(category) or 0) + 1
                    delta = annotation.get("delta_cp")
                    loss_value = annotation.get("loss_cp")
                    loss: int | None = None
                    if loss_value is not None:
                        loss = max(0, int(loss_value))
                    elif delta is not None:
                        loss = max(0, -int(delta))
                    if delta is not None:
                        stats["max_move_gain_cp"] = max(
                            int(stats["max_move_gain_cp"]), int(delta), 0
                        )
                    if loss is not None:
                        stats["cp_loss_total"] += loss
                        stats["cp_loss_samples"] += 1
                        stats["max_move_loss_cp"] = max(
                            int(stats["max_move_loss_cp"]), loss
                        )
            else:
                opponent_think += elapsed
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
        stats["player_think_ms"] = player_think
        stats["opponent_think_ms"] = opponent_think
        stats["opponent_moves"] = opponent_moves
        duration = sum(all_elapsed)
        if duration <= 0:
            duration = max(0, int((time.monotonic() - self._started_mono) * 1000))
        stats["game_duration_ms"] = duration
        if all_elapsed:
            stats["longest_move_ms"] = max(all_elapsed)
            stats["shortest_move_ms"] = min(all_elapsed)
        else:
            stats["longest_move_ms"] = 0
            stats["shortest_move_ms"] = None
        stats["longest_move"] = longest_info
        stats["shortest_move"] = shortest_info
        if stats["moves"] > 0:
            stats["avg_move_time_ms"] = round(player_think / stats["moves"], 1)
        samples = int(stats["cp_loss_samples"])
        if samples > 0:
            stats["avg_cp_loss"] = round(int(stats["cp_loss_total"]) / samples, 2)
        # Evaluation trajectory (player POV) for comeback / blown-lead records.
        fens = [self.start_fen]
        for item in self.history:
            fen = str(item.get("fen") or "")
            if fen:
                fens.append(fen)
        evals: list[int] = []
        for fen in fens:
            cp = self._eval_cp_white_for_fen(fen)
            evals.append(cp if player == "white" else -cp)
        min_eval = min(evals) if evals else 0
        max_eval = max(evals) if evals else 0
        stats["min_eval_cp"] = min_eval
        stats["max_eval_cp"] = max_eval
        stats["comeback_cp"] = (
            min(10000, max(0, -min_eval)) if result == "win" else 0
        )
        stats["blown_lead_cp"] = (
            min(10000, max(0, max_eval)) if result == "loss" else 0
        )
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
        if self._rating_applied:
            return
        self._rating_applied = True
        self._generation += 1
        self._thinking = False
        self.clock.stop()
        if self.mode != "career":
            result = (
                "draw"
                if winner is None
                else ("win" if winner == self.player_color else "loss")
            )
            self._last_result = {
                "mode": self.mode,
                "result": result,
                "rating_delta": 0,
                "rating_before": None,
                "rating_after": None,
                "reason": reason,
                "stats": self._compute_game_stats(result, reason),
            }
            self._postgame_analysis()
            self._persist_active()
            return
        engine_record = self._engine_record or self._store.engines["stockfish19"]
        if winner is None:
            result = "draw"
        elif winner == self.player_color:
            result = "win"
        else:
            result = "loss"
        game_stats = self._compute_game_stats(result, reason)
        entry = self._store.apply_career_result(
            result=result,
            opponent_rating=self._opponent_rating,
            opponent=engine_record,
            player_color=self.player_color,
            moves=list(self.moves),
            reason=reason,
            starting_fen=self.start_fen,
            time_mode=self.time_mode,
            clock_minutes=self.clock.minutes,
            clock_increment=self.clock.increment,
            mode=self.career_mode,
            player_name=self.config.player_name or "human",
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
        self._postgame_analysis()
        self._persist_active()

    # ------------------------------------------------------------------ actions
    def apply(self, action: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(action, dict):
            raise ValueError("action must be an object")
        with self._lock:
            result = self._apply_dispatch(action)
        self._persist_active()
        return result

    def _apply_dispatch(self, action: dict[str, Any]) -> dict[str, Any]:
        kind = action.get("type")
        with self._lock:
            if kind in {"move", "play"}:
                if self._game_over:
                    raise ValueError("game is over")
                if self._thinking or self._paused:
                    raise ValueError("engine is thinking or game is paused")
                if self._pending_move is not None:
                    raise ValueError("a staged move is awaiting confirmation")
                color = "white" if self.board.turn else "black"
                if self.players.get(color, {}).get("kind") != "human":
                    raise ValueError("it is not the human's turn")
                move = self._legal_move(action)
                self._error = ""
                if action.get("defer") or action.get("stage") or action.get("pending"):
                    return self._stage_move(move)
                return self._apply_move_internal(move, interactive=True)
            if kind in {"confirm_move", "confirm"}:
                return self._confirm_move()
            if kind in {"cancel_move", "cancel_move_confirm", "cancel"}:
                return self._cancel_pending_move()
            if kind in {"resign", "resignation"}:
                if self._game_over:
                    return self.snapshot()
                color = str(action.get("color") or self.player_color)
                if color not in {"white", "black"}:
                    raise ValueError("invalid resign color")
                self._finish_resign(color)
                return self.snapshot()
            if kind in {"offer_draw", "draw_offer", "draw"}:
                if self._game_over:
                    return self.snapshot()
                if self._thinking or self._paused:
                    return self.snapshot()
                if self._draw_offer_accepted():
                    self._finish_draw("agreement")
                return self.snapshot()
            if kind in {"pause", "stop"}:
                self._paused = True
                self._thinking = False
                self._generation += 1
                self.clock.stop()
                return self.snapshot()
            if kind in {"resume"}:
                if self._paused and not self._game_over:
                    self._paused = False
                    if self.clock.enabled:
                        self.clock.start()
                    self._schedule_bot()
                return self.snapshot()
            if kind in {"undo"}:
                return self._undo(action)
            if kind == "flip":
                self._flipped = not self._flipped
                return self.snapshot()
            if kind == "clock_tick":
                return self._tick()
            if kind == "set_strength":
                return self._set_strength(action.get("strength") or {})
            if kind == "set_clock":
                return self._set_clock(action)
            if kind == "hint":
                return self._hint_request()
            if kind == "analyse":
                return self._analyse_request(action)
            if kind == "pgn":
                return self._pgn_view()
            if kind == "set_player":
                return self._set_player(action)
            if kind == "rematch":
                return self._rematch(action)
            raise ValueError(f"unknown action type: {kind!r}")

    def _stage_move(self, move: Any) -> dict[str, Any]:
        """Apply a human move to a preview board; commit only on confirm."""
        chess = require_chess()
        if self._pending_move is not None:
            raise ValueError("a staged move is awaiting confirmation")
        preview = self.board.copy()
        if move not in preview.legal_moves:
            raise ValueError("illegal move")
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
        self._hint = None
        self._error = ""
        return self.snapshot()

    def _confirm_move(self) -> dict[str, Any]:
        if self._pending_move is None:
            return self.snapshot()
        if self._game_over:
            raise ValueError("game is over")
        if self._thinking or self._paused:
            raise ValueError("engine is thinking or game is paused")
        pending = self._pending_move
        move = pending.get("move")
        flagged = self.clock.flagged()
        if flagged:
            self._pending_move = None
            self._finish_flag(flagged)
            return self.snapshot()
        self._pending_move = None
        if move is None or move not in self.board.legal_moves:
            raise ValueError("staged move is no longer legal")
        self._error = ""
        return self._apply_move_internal(move, interactive=True)

    def _cancel_pending_move(self) -> dict[str, Any]:
        if self._pending_move is not None:
            self._pending_move = None
            self._error = ""
        return self.snapshot()

    def _preview_board(self) -> Any:
        if self._pending_move is None:
            return self.board
        move = self._pending_move.get("move")
        if move is None or move not in self.board.legal_moves:
            self._pending_move = None
            return self.board
        preview = self.board.copy()
        preview.push(move)
        return preview

    def pending_move_snapshot(self) -> dict[str, Any] | None:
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

    def _undo(self, action: dict[str, Any]) -> dict[str, Any]:
        if self._pending_move is not None:
            # Cancelling an unconfirmed move is not a takeback.
            return self._cancel_pending_move()
        if self._game_over or self._thinking or self._paused or not self.board.move_stack:
            return self.snapshot()
        self._generation += 1
        popped = 0
        # Undo back to the human's turn (one ply in human-vs-human, both the
        # human move and the engine reply against an engine).
        while self.board.move_stack and popped < 4:
            self.board.pop()
            if self.moves:
                self.moves.pop()
            if self.history:
                self.history.pop()
            popped += 1
            turn = "white" if self.board.turn else "black"
            if self.players.get(turn, {}).get("kind") == "human":
                break
        if popped == 0:
            return self.snapshot()
        self._undos += 1
        self._last_move = self.history[-1] if self.history else None
        self._hint = None
        self._error = ""
        self.clock.set_turn(self.board.turn)
        self._move_started = time.monotonic()
        self._sync_analysis_for_current()
        self._request_analysis(self.board.fen())
        if not self._is_engine_turn():
            self._thinking = False
        else:
            self._thinking = False
            self._schedule_bot()
        return self.snapshot()

    def _tick(self) -> dict[str, Any]:
        if self._game_over or self._paused:
            return self.snapshot()
        flagged = self.clock.flagged()
        if flagged:
            self._finish_flag(flagged)
        else:
            elapsed = time.monotonic() - self._move_started
            if (
                self.move_reminder > 0
                and not self._reminder_warned
                and elapsed >= self.move_reminder
            ):
                self._reminder_warned = True
                self._reminder_at = now_ms()
                self._emit(
                    "reminder",
                    {"session_id": self.session_id, "seconds": elapsed, "limit": self.move_reminder},
                )
        return self.snapshot()

    def _set_strength(self, strength: dict[str, Any]) -> dict[str, Any]:
        if self._game_over:
            raise ValueError("game is over")
        if self.mode == "career":
            if self.career_mode == "ranked":
                raise ValueError("ranked games choose strength from your rating")
            if self._engine_record is not None:
                obj = self._engine_record.strength_obj()
                for key in obj.to_dict():
                    if key in strength and key != "rating":
                        setattr(obj, key, strength[key])
                if "rating" in strength and strength["rating"] is not None:
                    self._opponent_rating = max(MIN_ELO_FLOOR, int(strength["rating"]))
                    if self._engine_record.kind == "uci":
                        obj.target_elo = rating_to_elo(self._opponent_rating)
                    if self.engine_color in self.players:
                        self.players[self.engine_color]["rating"] = self._opponent_rating
                self._strength = obj
                if self._engine_player is not None:
                    self._engine_player.set_strength(obj)
        else:
            color = str(strength.get("color") or "black")
            player = self.side_engines.get(color)
            if player is not None:
                base = player.strength.to_dict()
                merged = dict(base)
                for key in base:
                    if key in strength:
                        merged[key] = strength[key]
                temp = EngineRecord(
                    id="temp",
                    name="temp",
                    kind=player.record.kind,
                    builtin=player.record.builtin,
                    strength=merged,
                )
                obj = temp.strength_obj()
                player.set_strength(obj)
                if color in self.players:
                    self.players[color]["strength"] = obj.to_dict()
                    if "target_elo" in strength:
                        if obj.target_elo is None:
                            self.players[color]["rating"] = player.record.rating
                        else:
                            self.players[color]["rating"] = int(obj.target_elo)
        return self.snapshot()

    def _set_clock(self, action: dict[str, Any]) -> dict[str, Any]:
        if self._game_over:
            raise ValueError("game is over")
        if self.clock.enabled or bool(action.get("enabled")):
            minutes = max(0.0, float(action.get("minutes", self.clock.minutes or 10.0)))
            increment = max(0.0, float(action.get("increment", self.clock.increment)))
            self.clock.reset(minutes=minutes, increment=increment)
            self.clock.set_turn(self.board.turn)
            self.clock.start()
            self.time_mode = "realtime"
            self.move_reminder = max(
                0.0,
                float(action.get("reminder", default_reminder(minutes, increment))),
            )
        else:
            self.clock.reset(minutes=0.0, increment=0.0)
            self.time_mode = "correspondence"
            self.move_reminder = 0.0
        return self.snapshot()

    def _set_player(self, action: dict[str, Any]) -> dict[str, Any]:
        if self.mode == "career":
            raise ValueError("sides are fixed in career mode")
        if self._game_over or self.board.move_stack:
            raise ValueError("cannot change sides after moves")
        color = str(action.get("color") or "white")
        if color not in {"white", "black"}:
            raise ValueError("invalid color")
        side = self._parse_side(action.get("player"))
        self.players[color] = side
        if side["kind"] != "human":
            record = self._store.get_engine(side["id"])
            if record is not None:
                obj = record.strength_obj()
                raw_strength = side.get("strength") or {}
                if isinstance(raw_strength, dict):
                    for key, value in raw_strength.items():
                        if key in obj.to_dict() and value is not None:
                            setattr(obj, key, value)
                self._side_engines[color] = self._build_engine_player(record, obj)
        else:
            self._side_engines.pop(color, None)
        self._schedule_bot()
        return self.snapshot()

    def _rematch(self, action: dict[str, Any]) -> dict[str, Any]:
        if not self._game_over and self.mode == "career":
            raise ValueError("game is still in progress")
        if self.mode == "career":
            self.player_color = "black" if self.player_color == "white" else "white"
        self.config.player_color = self.player_color
        return self.reset(action.get("config") or {})

    def reset(self, config: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            self._close_engines()
            if isinstance(config, dict):
                for key in SessionConfig.__dataclass_fields__:
                    if key in config:
                        setattr(self.config, key, config[key])
            if self.mode == "career":
                self.config.player_color = self.player_color
            chess = require_chess()
            self.board = chess.Board()
            self.moves = []
            self.history = []
            self._engine_player = None
            self._engine_record = None
            self._side_engines = {}
            self._thinking = False
            self._generation += 1
            self._paused = False
            self._game_over = False
            self._game_over_code = ""
            self._game_over_text = ""
            self._result_text = ""
            self._outcome = None
            self._rating_applied = False
            self._history_entry = None
            self._last_move = None
            self._hint = None
            self._analysis = None
            self._eval_cache.clear()
            self._error = ""
            self._last_result = None
            self._pending_move = None
            self._reminder_warned = False
            self._pgn = ""
            self._undos = 0
            self._started_mono = time.monotonic()
            self._move_started = time.monotonic()
            self._configure_new_game()
            self._start_clock_if_running()
            self._persist_active()
            return self.snapshot()

    def _close_engines(self) -> None:
        if self._engine_player is not None:
            self._engine_player.close()
            self._engine_player = None
        for player in getattr(self, "_side_engines", {}).values():
            player.close()
        self._side_engines = {}

    # ---------------------------------------------------------------- queries
    def _hint_request(self) -> dict[str, Any]:
        if self.mode == "career":
            raise ValueError("hints are disabled in career mode")
        if self._game_over or self._thinking:
            return self.snapshot()
        color = "white" if self.board.turn else "black"
        player = self.side_engines.get(color)
        if player is None:
            record = self._store.get_engine("stockfish19")
            if record is None:
                raise ValueError("no engine available for hints")
            try:
                player = EnginePlayer(record)
            except Exception as exc:  # noqa: BLE001
                raise ValueError(str(exc)) from exc
            try:
                move = player.choose(self.board, time_limit=0.6)
            finally:
                player.close()
        else:
            move = player.choose(self.board, time_limit=0.6)
        if move is not None and move in self.board.legal_moves:
            self._hint = {
                "uci": move.uci(),
                "san": self.board.san(move),
                "from": square_name(move.from_square),
                "to": square_name(move.to_square),
            }
        return self.snapshot()

    def _analyse_request(self, action: dict[str, Any]) -> dict[str, Any]:
        if self.mode == "career" and not self._game_over:
            raise ValueError("engine analysis is only available after the career game ends")
        deadline = time.monotonic() + 6.0
        depth = max(1, min(30, int(action.get("depth") or 12)))
        lines: list[str] = []
        bestmove = None
        try:
            record = self._store.get_engine("stockfish19")
            if record is None:
                raise ValueError("no engine available for analysis")
            binary = find_engine_binary(record.path or None)
            if binary is None:
                raise ValueError("no UCI engine available for analysis")
            proc = subprocess.Popen(
                [str(binary)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(
                "uci\n"
                f"position fen {self.board.fen()}\n"
                f"go depth {depth}\n"
            )
            proc.stdin.flush()
            while time.monotonic() < deadline:
                line = proc.stdout.readline()
                if not line:
                    break
                text = line.strip()
                if text.startswith("info") and " pv " in text:
                    lines.append(text)
                if text.startswith("bestmove "):
                    parts = text.split()
                    if len(parts) >= 2:
                        bestmove = parts[1]
                    break
            try:
                proc.stdin.write("quit\n")
                proc.stdin.flush()
                proc.wait(timeout=1)
            except Exception:  # noqa: BLE001
                proc.kill()
            score = None
            pv: list[str] = []
            for line in lines[-1:]:
                match = re.search(r"score (cp|mate) (-?\d+)", line)
                if match:
                    kind, value = match.group(1), int(match.group(2))
                    score = {"type": kind, "value": value}
                match = re.search(r"\bpv ((?:[a-h][1-8][a-h][1-8][qrbn]? ?)+)", line)
                if match:
                    pv = match.group(1).split()
            self._analysis = {
                "fen": self.board.fen(),
                "depth": depth,
                "score": score,
                "pv": pv,
                "bestmove": bestmove,
                "lines": lines[-3:],
            }
        except Exception as exc:  # noqa: BLE001
            self._analysis = {"fen": self.board.fen(), "error": str(exc)}
        return self.snapshot()

    def _pgn_view(self) -> dict[str, Any]:
        headers = [
            ("Event", "MindSportsStudio Chess"),
            ("Site", "MindSportsStudio"),
            ("Date", time.strftime("%Y.%m.%d")),
            ("White", self.players.get("white", {}).get("name", "White")),
            ("Black", self.players.get("black", {}).get("name", "Black")),
            ("Result", self._pgn_result()),
            ("Variant", "Standard" if self.start_fen == START_FEN else "From Position"),
        ]
        if self.start_fen != START_FEN:
            headers.append(("SetUp", "1"))
            headers.append(("FEN", self.start_fen))
        text = "\n".join(f'[{key} "{value}"]' for key, value in headers)
        body: list[str] = []
        number = self.board.root().fullmove_number
        for index, move in enumerate(self.history):
            if index % 2 == 0:
                body.append(f"{number}.")
            annotation = move.get("annotation") or {}
            symbol = annotation.get("symbol") or ""
            body.append(f"{move['san']}{symbol}")
            if index % 2 == 1:
                number += 1
        body.append(self._pgn_result())
        self._pgn = (text + "\n\n" + " ".join(body) + "\n").strip()
        return self.snapshot()

    def _pgn_result(self) -> str:
        winner = (self._outcome or {}).get("winner")
        if not self._game_over:
            return "*"
        if winner == "white":
            return "1-0"
        if winner == "black":
            return "0-1"
        return "1/2-1/2"

    def _emit(self, event: str, payload: Any) -> None:
        if self._on_event is not None:
            self._on_event(event, payload)

    def snapshot(self) -> dict[str, Any]:
        require_chess()
        preview = self._preview_board()
        pending = self._pending_move is not None
        in_check = preview.is_check()
        turn = "white" if self.board.turn else "black"
        legal = (
            []
            if self._game_over or self._thinking or pending
            else legal_move_list(self.board)
        ) if (self.players.get(turn, {}).get("kind") == "human") else []
        engine_turn = self._is_engine_turn()
        if self.mode == "career":
            side_for_turn = self.players.get(turn, {})
            can_move = (
                not self._game_over
                and not self._thinking
                and not self._paused
                and not pending
                and side_for_turn.get("kind") == "human"
            )
        else:
            side_for_turn = self.players.get(turn, {})
            can_move = (
                not self._game_over
                and not self._thinking
                and not self._paused
                and not pending
                and side_for_turn.get("kind") == "human"
            )
        return {
            "session_id": self.session_id,
            "fen": preview.fen(),
            "start_fen": self.start_fen,
            "turn": turn,
            "check": in_check,
            "pieces": board_to_snapshot(preview),
            "legal": legal,
            "pending_move": self.pending_move_snapshot(),
            "status": self.status_label(),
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
            "annotations": [
                item.get("annotation") for item in self.history
            ],
            "last_move": self._last_move,
            "hint": self._hint,
            "analysis": self._analysis,
            "flipped": self._flipped,
            "captured": self.captured_pieces(preview),
            "kings": kings(preview),
            "mode": self.mode,
            "career_mode": self.career_mode if self.mode == "career" else None,
            "players": self.players,
            "player_color": self.player_color,
            "engine_color": self.engine_color if self.mode == "career" else None,
            "engine_thinking": self._thinking,
            "paused": self._paused,
            "game_over": self._game_over,
            "outcome": self._outcome,
            "result_text": self._result_text,
            "last_result": self._last_result,
            "history_entry": self._history_entry,
            "rating": self._store.career.rating if self.mode == "career" else None,
            "career": self._store.career_view(),
            "analysis_allowed": self._analysis_allowed(),
            "hint_allowed": self.mode != "career",
            "opponent_rating": self._opponent_rating if self.mode == "career" else None,
            "recommended_rating": (
                self._recommended_rating if self.mode == "career" else None
            ),
            "engine_strength": self._strength.to_dict() if self.mode == "career" else None,
            "clock": self.clock_snapshot(),
            "time_mode": self.time_mode,
            "move_reminder": self.move_reminder,
            "reminder_at": self._reminder_at,
            "pgn": getattr(self, "_pgn", ""),
            "error": self._error,
            "external": False,
            "external_platform": None,
            "external_game_id": None,
            "external_url": None,
            "_meta": {
                "mode": self.mode,
                "career_mode": self.career_mode if self.mode == "career" else None,
                "player_color": self.player_color,
                "engine_color": self.engine_color if self.mode == "career" else None,
                "can_move": can_move,
                "engine_turn": engine_turn,
                "legal_squares": [
                    item["uci"] for item in legal
                ],
                "outcome": self._outcome,
                "result_text": self._result_text,
                "clock": self.clock_snapshot(),
                "pgn": getattr(self, "_pgn", ""),
            },
        }

    def captured_pieces(self, board: Any | None = None) -> dict[str, list[str]]:
        chess = require_chess()
        starting = chess.Board(self.start_fen)
        current = board if board is not None else self.board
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
            now_white = len(current.pieces(piece_type, chess.WHITE))
            now_black = len(current.pieces(piece_type, chess.BLACK))
            missing_white.extend([letter.lower()] * max(0, start_white - now_white))
            missing_black.extend([letter.upper()] * max(0, start_black - now_black))
        return {"white": missing_white, "black": missing_black}

    def clock_snapshot(self) -> dict[str, Any]:
        return {
            "enabled": self.clock.enabled,
            "minutes": self.clock.minutes,
            "increment": self.clock.increment,
            "white_ms": self.clock.remaining_ms(True),
            "black_ms": self.clock.remaining_ms(False),
            "turn": "white" if self.clock.turn else "black",
            "running": self.clock.running,
        }

    def status_label(self) -> str:
        turn = "white" if self.board.turn else "black"
        if self._game_over and self._result_text:
            return self._result_text
        if self._pending_move is not None:
            color = str(self._pending_move.get("color") or turn)
            if self.clock.enabled:
                return f"{color.capitalize()} · move staged, confirm to stop clock"
            return f"{color.capitalize()} · move staged, confirm to complete"
        if self._thinking:
            engine = self.side_engines.get(turn)
            name = engine.name if engine is not None else "Engine"
            return f"{turn.capitalize()} · {name} thinking…"
        if self._paused:
            return "Engine paused"
        if self.players.get(turn, {}).get("kind") == "human":
            label = f"{turn.capitalize()} to move"
            if self.board.is_check():
                label += " · check!"
            return label
        return f"{turn.capitalize()} to move"

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._generation += 1
            analyzer, self._analyzer = self._analyzer, None
            self._close_engines()
            thread = self._bot_thread
        if analyzer is not None:
            analyzer.close()
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.5)


class ChessGame:
    id = "chess"
    title = "国际象棋"

    def __init__(self, store: ProfileStore | None = None) -> None:
        self.store = store or ProfileStore()
        self._sessions: dict[str, ChessSession] = {}
        self._lock = threading.RLock()
        self._on_event: Callable[[str, Any], None] | None = None
        self._lichess_puzzle_state: dict[str, Any] | None = None
        self._lichess_puzzle_solved_ids: list[str] = []
        self._lichess_auth_cache: tuple[str, float, dict[str, Any]] | None = None
        self._restore_active_career()

    def set_event_sink(self, callback: Callable[[str, Any], None] | None) -> None:
        self._on_event = callback
        with self._lock:
            for session in self._sessions.values():
                if hasattr(session, "_on_event"):
                    session._on_event = callback

    def _restore_active_career(self) -> None:
        path = self.store.active_game_path
        if not path.is_file():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        if (
            not isinstance(payload, dict)
            or str(payload.get("mode") or "") != "career"
            or payload.get("game_over")
        ):
            try:
                path.unlink()
            except OSError:
                pass
            return
        try:
            session = ChessSession(self.store, on_event=self._on_event, restore=payload)
        except Exception:  # noqa: BLE001 - corrupt/unsupported save: start clean
            try:
                path.unlink()
            except OSError:
                pass
            return
        with self._lock:
            self._sessions[session.session_id] = session

    def active_career_view(self) -> dict[str, Any] | None:
        with self._lock:
            for session in self._sessions.values():
                if getattr(session, "mode", None) != "career":
                    continue
                if getattr(session, "external", False):
                    continue
                if getattr(session, "_game_over", True) or getattr(session, "_closed", True):
                    continue
                snap = session.snapshot()
                opp_color = session.engine_color
                opponent = snap.get("players", {}).get(opp_color, {})
                return {
                    "session_id": session.session_id,
                    "career_mode": snap.get("career_mode"),
                    "opponent_name": opponent.get("name", "引擎"),
                    "opponent_id": opponent.get("id", ""),
                    "player_color": snap.get("player_color"),
                    "moves": len(snap.get("moves") or []),
                    "turn": snap.get("turn"),
                    "created_at": session.created_at,
                    "time_mode": snap.get("time_mode"),
                    "clock": snap.get("clock"),
                }
        return None

    def create_session(self, config: dict[str, Any] | None = None) -> ChessSession:
        cfg = _config_from_dict(config or {})
        if cfg.mode == "career":
            with self._lock:
                old_ids = [
                    sid
                    for sid, item in self._sessions.items()
                    if getattr(item, "mode", None) == "career"
                ]
            for sid in old_ids:
                self.close_session(sid)
        if cfg.external == "lichess":
            from .external import LichessBoardSession

            session: Any = LichessBoardSession(
                self.store, cfg, on_event=self._on_event
            )
        else:
            session = ChessSession(self.store, cfg, on_event=self._on_event)
        with self._lock:
            self._sessions[session.session_id] = session
        return session

    def get_session(self, session_id: str) -> ChessSession:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError(session_id)
            return session

    def close_session(self, session_id: str) -> None:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is not None:
            session.close()

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.close()

    # ------------------------------------------------------------- profile
    def options(self) -> dict[str, Any]:
        return {
            "engines": self.store.list_engines(),
            "career": self.store.career_view(),
            "history": self.store.history_view(),
            "active_career": self.active_career_view(),
            "time_controls": [
                {
                    "key": time_preset_key(minutes, increment),
                    "minutes": minutes,
                    "increment": increment,
                    "category": time_category(minutes, increment),
                    "reminder": default_reminder(minutes, increment),
                }
                for minutes, increment in TIME_CONTROLS
            ],
            "defaults": {
                "mode": "career",
                "career_mode": "ranked",
                "opponent_id": "stockfish19",
                "time_mode": "correspondence",
                "clock_minutes": DEFAULT_TIME_CONTROL[0],
                "clock_increment": DEFAULT_TIME_CONTROL[1],
                "player_rating": self.store.career.rating,
                "recommended_elo": rating_to_elo(self.store.career.rating),
                "casual_rating": rating_to_elo(self.store.career.rating),
            },
            "stockfish": {
                "available": self.store.engines["stockfish19"].is_available(),
                "bundled": bundled_stockfish_path() is not None,
                "version": "19",
            },
            "analysis": {
                "enabled": analysis_available(),
                "depth": 10,
                "time_limit": 0.35,
            },
            "lichess": {
                "ai_level_estimates": {
                    str(level): estimate
                    for level, estimate in lichess.LICHESS_AI_LEVEL_ESTIMATES.items()
                },
                "ranked_ai_level": lichess.ai_level_for_rating(
                    self.store.career.rating
                ),
                "puzzle_stats": self.store.puzzle_stats_view(),
            },
        }

    def add_engine(self, payload: dict[str, Any]) -> dict[str, Any]:
        record = self.store.add_engine(
            name=str(payload.get("name") or "Custom UCI"),
            path=str(payload.get("path") or ""),
            rating=int(payload.get("rating") or DEFAULT_PLAYER_RATING),
        )
        return record.public()

    def update_engine(self, engine_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        record = self.store.update_engine(
            engine_id,
            name=payload.get("name"),
            path=payload.get("path"),
            rating=int(payload["rating"]) if payload.get("rating") is not None else None,
            strength=payload.get("strength"),
        )
        return record.public()

    def remove_engine(self, engine_id: str) -> bool:
        return self.store.remove_engine(engine_id)

    def measure_engine(
        self,
        engine_id: str,
        *,
        games: int = 8,
        move_time: float = 0.015,
    ) -> dict[str, Any]:
        record = self.store.get_engine(engine_id)
        if record is None:
            raise KeyError(engine_id)
        if record.kind == "builtin":
            return {
                "engine_id": engine_id,
                "rating": record.rating,
                "method": "builtin",
                "games": 0,
            }
        binary = find_engine_binary(record.path or None)
        if binary is None:
            raise ValueError("UCI engine binary not found")
        anchor_binary = find_engine_binary(None)
        if anchor_binary is None:
            raise ValueError("校准对局需要可用的 Stockfish 作为基准引擎")
        result = calibrate_engine_rating(
            binary,
            anchor_binary=anchor_binary,
            initial_rating=record.rating,
            games=games,
            move_time=move_time,
        )
        return {"engine_id": engine_id, **result}

    def reset_career(self) -> dict[str, Any]:
        with self._lock:
            career_ids = [
                sid
                for sid, item in self._sessions.items()
                if getattr(item, "mode", None) == "career"
            ]
        for sid in career_ids:
            self.close_session(sid)
        try:
            self.store.active_game_path.unlink()
        except OSError:
            pass
        self.store.career = CareerRecord()
        self.store.history.clear()
        self.store.save()
        return self.store.career_view()


    def install_stockfish(self) -> dict[str, Any]:
        try:
            target = download_stockfish()
            ok, message = True, str(target)
        except Exception as exc:  # noqa: BLE001
            ok, message = False, str(exc)
        return {
            "ok": ok,
            "message": message,
            "stockfish": {
                "available": self.store.engines["stockfish19"].is_available(),
                "bundled": bundled_stockfish_path() is not None,
                "version": "19",
            },
        }


    # ------------------------------------------------------------- lichess
    def _lichess_token(self) -> str:
        settings = load_settings()
        token = str(settings.get("lichess_api_token") or "").strip()
        if not token:
            token = os.environ.get("MINDSPORTS_LICHESS_TOKEN", "").strip()
        return token

    def _lichess_validate(self, token: str, *, force: bool = False) -> tuple[lichess.LichessClient, dict[str, Any]]:
        token = str(token or "").strip()
        if not token:
            raise ValueError("请先在设置中配置 Lichess API Token")
        now = time.monotonic()
        cache = self._lichess_auth_cache
        if (
            not force
            and cache is not None
            and cache[0] == token
            and now - cache[1] < 120.0
        ):
            return lichess.LichessClient(token), cache[2]
        client = lichess.LichessClient(token)
        account = client.account()
        self._lichess_auth_cache = (token, now, account)
        return client, account

    def _require_lichess(self) -> tuple[lichess.LichessClient, dict[str, Any]]:
        return self._lichess_validate(self._lichess_token())

    def _lichess_status(self, payload: dict[str, Any]) -> dict[str, Any]:
        if "token" in payload:
            token = str(payload.get("token") or "").strip()
            if not token:
                update_settings({"lichess_api_token": ""})
                self._lichess_auth_cache = None
                return {
                    "ok": True,
                    "valid": False,
                    "token_configured": False,
                    "account": None,
                    "error": None,
                }
            try:
                client = lichess.LichessClient(token)
                account = client.account()
            except lichess.LichessError as exc:
                return {
                    "ok": False,
                    "valid": False,
                    "token_configured": bool(self._lichess_token()),
                    "account": None,
                    "error": str(exc),
                }
            update_settings({"lichess_api_token": token})
            self._lichess_auth_cache = (token, time.monotonic(), account)
            return {
                "ok": True,
                "valid": True,
                "token_configured": True,
                "account": lichess.normalize_account(account),
                "error": None,
            }
        token = self._lichess_token()
        if not token:
            return {
                "ok": True,
                "valid": False,
                "token_configured": False,
                "account": None,
                "error": None,
            }
        try:
            _, account = self._lichess_validate(token)
        except lichess.LichessError as exc:
            return {
                "ok": False,
                "valid": False,
                "token_configured": True,
                "account": None,
                "error": str(exc),
            }
        except ValueError as exc:
            return {
                "ok": False,
                "valid": False,
                "token_configured": True,
                "account": None,
                "error": str(exc),
            }
        return {
            "ok": True,
            "valid": True,
            "token_configured": True,
            "account": lichess.normalize_account(account),
            "error": None,
        }

    def _lichess_games(self) -> dict[str, Any]:
        client, account = self._require_lichess()
        raw = client.playing()
        games_raw = raw.get("games") if isinstance(raw, dict) else []
        games = [
            lichess.normalize_game(item)
            for item in (games_raw if isinstance(games_raw, list) else [])
            if isinstance(item, dict)
        ]
        return {
            "ok": True,
            "account": lichess.normalize_account(account),
            "now": raw.get("nowInSeconds") if isinstance(raw, dict) else None,
            "games": games,
        }

    def _lichess_challenge_ai(self, payload: dict[str, Any]) -> dict[str, Any]:
        client, account = self._require_lichess()
        level = max(1, min(8, int(payload.get("level") or 2)))
        minutes = max(0.25, min(60.0, float(payload.get("minutes") or 5.0)))
        increment = max(0.0, min(60.0, float(payload.get("increment") or 0.0)))
        color = str(payload.get("color") or "random").lower()
        if color not in {"white", "black", "random"}:
            color = "random"
        challenge = client.challenge_ai(
            level=level, minutes=minutes, increment=increment, color=color
        )
        games: list[dict[str, Any]] = []
        try:
            raw = client.playing()
            games_raw = raw.get("games") if isinstance(raw, dict) else []
            games = [
                lichess.normalize_game(item)
                for item in (games_raw if isinstance(games_raw, list) else [])
                if isinstance(item, dict)
            ]
        except lichess.LichessError:
            games = []
        return {
            "ok": True,
            "account": lichess.normalize_account(account),
            "challenge": {
                "id": str(challenge.get("id") or ""),
                "url": challenge.get("url"),
                "status": challenge.get("status"),
                "color": challenge.get("color"),
            }
            if isinstance(challenge, dict)
            else {},
            "games": games,
        }

    def _lichess_challenge_user(self, payload: dict[str, Any]) -> dict[str, Any]:
        client, account = self._require_lichess()
        normalized = lichess.normalize_account(account)
        username = str(payload.get("username") or "").strip()
        if not username:
            raise ValueError("missing Lichess username")
        own_names = {
            str(normalized.get("id") or "").lower(),
            str(normalized.get("username") or "").lower(),
        }
        if username.lower() in own_names:
            raise ValueError("不能向自己发起 Lichess 挑战")
        color = str(payload.get("color") or "random").strip().lower()
        if color not in {"white", "black", "random"}:
            color = "random"
        minutes_raw = payload.get("minutes")
        minutes: float | None = None
        if minutes_raw is not None:
            try:
                parsed_minutes = float(minutes_raw)
            except (TypeError, ValueError):
                parsed_minutes = 0.0
            if parsed_minutes > 0:
                minutes = parsed_minutes
        increment = payload.get("increment") or 0
        try:
            increment_value = max(0.0, float(increment))
        except (TypeError, ValueError):
            increment_value = 0.0
        days_raw = payload.get("days")
        days: int | None = None
        if days_raw is not None:
            try:
                days = max(1, min(14, int(days_raw)))
            except (TypeError, ValueError):
                days = None
        challenge = client.challenge_user(
            username,
            minutes=minutes,
            increment=increment_value,
            days=days,
            color=color,
            rated=bool(payload.get("rated", False)),
        )
        games: list[dict[str, Any]] = []
        try:
            raw = client.playing()
            games_raw = raw.get("games") if isinstance(raw, dict) else []
            games = [
                lichess.normalize_game(item)
                for item in (games_raw if isinstance(games_raw, list) else [])
                if isinstance(item, dict)
            ]
        except lichess.LichessError:
            games = []
        return {
            "ok": True,
            "account": normalized,
            "challenge": {
                "id": str(challenge.get("id") or ""),
                "url": challenge.get("url"),
                "status": challenge.get("status"),
                "color": challenge.get("color"),
                "username": username,
            }
            if isinstance(challenge, dict)
            else {"username": username},
            "games": games,
        }

    def _lichess_move(self, payload: dict[str, Any]) -> dict[str, Any]:
        client, _ = self._require_lichess()
        game_id = str(payload.get("game_id") or payload.get("id") or "").strip()
        move = str(payload.get("move") or payload.get("uci") or "").strip().lower()
        if not move and payload.get("from") and payload.get("to"):
            move = f"{payload['from']}{payload['to']}{payload.get('promotion') or ''}".lower()
        if not game_id:
            raise ValueError("missing Lichess game id")
        if not move:
            raise ValueError("missing Lichess move")
        result = client.make_move(game_id, move)
        return {"ok": bool(result.get("ok", True)) if isinstance(result, dict) else True, "game_id": game_id, "move": move}

    def _lichess_resign(self, payload: dict[str, Any]) -> dict[str, Any]:
        client, _ = self._require_lichess()
        game_id = str(payload.get("game_id") or payload.get("id") or "").strip()
        if not game_id:
            raise ValueError("missing Lichess game id")
        result = client.resign(game_id)
        return {"ok": bool(result.get("ok", True)) if isinstance(result, dict) else True, "game_id": game_id}

    def _lichess_puzzle_snapshot(
        self,
        *,
        wrong: bool = False,
        message: str = "",
    ) -> dict[str, Any]:
        state = self._lichess_puzzle_state
        if state is None:
            raise ValueError("no active Lichess puzzle")
        board = state["board"]
        solution = state["solution"]
        index = int(state["index"])
        # ``solved`` must agree with the board: a snapshot that claims done
        # while the puzzle was rolled back to its start (or with moves still
        # remaining) leaves an unplayable locked board, so treat it as live.
        solved = index >= len(solution) and not _puzzle_is_reset_to_start(state)
        turn = "white" if board.turn else "black"
        return {
            "id": state["id"],
            "fen": board.fen(),
            "turn": turn,
            # Orientation of the puzzle board: the colour the solver started
            # with. ``turn`` flips after the last move (and after the forced
            # opponent reply), so the renderer must not derive ``flipped``
            # from it or the whole board rotates 180° on completion.
            "solver_color": state.get("solver_color") or turn,
            "pieces": board_to_snapshot(board),
            "legal": [] if solved else legal_move_list(board),
            "rating": state.get("rating"),
            "themes": list(state.get("themes") or []),
            "plays": state.get("plays"),
            "game_id": state.get("game_id"),
            "solution_length": len(solution),
            "index": index,
            "solved": solved,
            "wrong": wrong,
            "message": message,
            "last_move": state.get("last_move"),
            "last_san": state.get("last_san"),
            "last_capture": bool(state.get("last_capture")),
            "last_piece": state.get("last_piece"),
            "last_color": state.get("last_color"),
            "last_check": bool(state.get("last_check")),
            "check": board.is_check(),
        }

    def _lichess_puzzle_stats(self) -> dict[str, Any]:
        return {"ok": True, "stats": self.store.puzzle_stats_view()}

    def reset_puzzle_stats(self) -> dict[str, Any]:
        with self.store._lock:
            self.store.puzzle_stats = empty_puzzle_stats()
            self.store._write()
        return {"ok": True, "stats": self.store.puzzle_stats_view()}

    def _lichess_puzzle(self, payload: dict[str, Any]) -> dict[str, Any]:
        client, account = self._require_lichess()
        mode = str(payload.get("mode") or "next").lower()
        requested = str(payload.get("difficulty") or "").strip().lower()
        normalized_account = lichess.normalize_account(account)
        account_puzzle_rating = (normalized_account.get("ratings") or {}).get("puzzle")
        custom_rating: int | None = None
        resolved_difficulty = ""
        if mode != "daily":
            if requested == "custom":
                raw_custom = payload.get("custom_rating")
                try:
                    custom_rating = max(
                        400, min(3500, int(round(float(raw_custom))))
                    )
                except (TypeError, ValueError):
                    custom_rating = int(
                        account_puzzle_rating or lichess.DEFAULT_PUZZLE_RATING
                    )
                base_rating = int(
                    account_puzzle_rating or lichess.DEFAULT_PUZZLE_RATING
                )
                resolved_difficulty = lichess.difficulty_for_puzzle_rating(
                    custom_rating, base_rating
                )
            elif requested in {"", "recommended", "auto"}:
                resolved_difficulty = ""
            else:
                resolved_difficulty = lichess.normalize_puzzle_difficulty(requested)
        if mode == "daily":
            raw = client.daily_puzzle()
        else:
            raw = client.next_puzzle(
                difficulty=resolved_difficulty,
                solved_ids=self._lichess_puzzle_solved_ids,
            )
        parsed = lichess.parse_puzzle(raw)
        previous = self._lichess_puzzle_state
        # Remember recently served puzzles so the selector stops repeating them.
        new_id = str(parsed["id"])
        recent = [
            puzzle_id
            for puzzle_id in self._lichess_puzzle_solved_ids
            if puzzle_id != new_id
        ]
        recent.append(new_id)
        self._lichess_puzzle_solved_ids = recent[-PUZZLE_RECALL_LIMIT:]
        if (
            previous is not None
            and str(previous.get("id") or "") == new_id
            and int(previous.get("index", 0)) > 0
            and int(previous.get("index", 0)) < len(previous.get("solution") or [])
        ):
            # Lichess occasionally hands back the same puzzle we were already
            # solving; fetching it again would reset the board back to the
            # initial position for no reason. Keep the in-progress state.
            return {
                "ok": True,
                "puzzle": self._lichess_puzzle_snapshot(),
                "stats": self.store.puzzle_stats_view(),
                "difficulty": {
                    "requested": requested,
                    "resolved": resolved_difficulty or None,
                    "custom_rating": custom_rating,
                    "account_puzzle_rating": account_puzzle_rating,
                },
            }
        if previous is not None:
            old_solution = previous.get("solution") or []
            if int(previous.get("index", 0)) < len(old_solution):
                self.store.record_puzzle_skip()
        self._lichess_puzzle_state = {
            "id": parsed["id"],
            "board": parsed["board"],
            "initial_fen": parsed["board"].fen(),
            # The colour the solver moves first; fixes the board orientation
            # for the whole puzzle regardless of later turn flips.
            "solver_color": "white" if parsed["board"].turn else "black",
            "solution": parsed["solution"],
            "index": 0,
            "rating": parsed.get("rating"),
            "themes": parsed.get("themes"),
            "plays": parsed.get("plays"),
            "game_id": parsed.get("game_id"),
            "last_move": parsed.get("last_move"),
            "last_san": None,
            "last_capture": False,
            "last_piece": None,
            "last_color": None,
            "last_check": False,
            "used_hint": False,
            "viewed_answer": False,
            "wrong_attempts": 0,
            "completed_recorded": False,
        }
        return {
            "ok": True,
            "puzzle": self._lichess_puzzle_snapshot(),
            "stats": self.store.puzzle_stats_view(),
            "difficulty": {
                "requested": requested,
                "resolved": resolved_difficulty or None,
                "custom_rating": custom_rating,
                "account_puzzle_rating": account_puzzle_rating,
            },
        }

    def _lichess_puzzle_move(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._require_lichess()
        state = self._lichess_puzzle_state
        if state is None:
            raise ValueError("no active Lichess puzzle")
        chess = require_chess()
        raw = payload.get("move") or payload.get("uci")
        if raw is None and payload.get("from") and payload.get("to"):
            raw = f"{payload['from']}{payload['to']}{payload.get('promotion') or ''}"
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("missing puzzle move")
        try:
            move = chess.Move.from_uci(raw.strip().lower())
        except ValueError as exc:
            raise ValueError(f"illegal puzzle move: {raw}") from exc
        board = state["board"]
        solution = state["solution"]
        index = int(state["index"])
        if index >= len(solution) and _puzzle_is_reset_to_start(state):
            # The board was rolled back to its start position while the index
            # still says "solved": that state locks the player out, so restore
            # the puzzle to its initial live index.
            index = 0
            state["index"] = 0
            state["completed_recorded"] = False
        if index >= len(solution):
            # Already solved: keep the completed board immutable.
            return {
                "ok": True,
                "puzzle": self._lichess_puzzle_snapshot(
                    message="谜题已完成！点击“下一题”继续",
                ),
                "stats": self.store.puzzle_stats_view(),
            }
        if move not in board.legal_moves:
            raise ValueError(f"illegal puzzle move: {raw}")
        expected = solution[index]
        from_sq = square_name(move.from_square)
        to_sq = square_name(move.to_square)
        last_move = {"from": from_sq or "", "to": to_sq or ""}
        if move.uci() != expected:
            state["wrong_attempts"] = int(state.get("wrong_attempts", 0)) + 1
            self.store.record_puzzle_failed_move()
            return {
                "ok": True,
                "puzzle": self._lichess_puzzle_snapshot(
                    wrong=True,
                    message="这一步与谜题解法不符，请再试一次。",
                ),
                "stats": self.store.puzzle_stats_view(),
            }
        mover_color = "white" if board.turn else "black"
        mover_piece = board.piece_at(move.from_square)
        last_piece = mover_piece.symbol().lower() if mover_piece is not None else ""
        last_color = mover_color
        last_san = board.san(move)
        last_capture = board.is_capture(move)
        board.push(move)
        last_check = board.is_check()
        index += 1
        # Apply the forced opponent reply from the solution automatically.
        if index < len(solution):
            try:
                reply = chess.Move.from_uci(str(solution[index]))
            except ValueError:
                reply = None
            if reply is not None and reply in board.legal_moves:
                reply_color = "white" if board.turn else "black"
                reply_piece = board.piece_at(reply.from_square)
                last_piece = reply_piece.symbol().lower() if reply_piece is not None else ""
                last_color = reply_color
                last_san = board.san(reply)
                last_capture = board.is_capture(reply)
                board.push(reply)
                last_check = board.is_check()
                index += 1
                last_move = {
                    "from": square_name(reply.from_square) or "",
                    "to": square_name(reply.to_square) or "",
                }
        self.store.record_puzzle_success_move()
        state["index"] = index
        state["last_move"] = last_move
        state["last_san"] = last_san
        state["last_capture"] = bool(last_capture)
        state["last_piece"] = last_piece
        state["last_color"] = last_color
        state["last_check"] = bool(last_check)
        solved = index >= len(solution)
        if solved and not state.get("completed_recorded"):
            self.store.record_puzzle_completion(
                state.get("rating"),
                used_hint=bool(state.get("used_hint")),
                viewed_answer=bool(state.get("viewed_answer")),
                had_wrong_move=int(state.get("wrong_attempts", 0)) > 0,
            )
            state["completed_recorded"] = True
        return {
            "ok": True,
            "puzzle": self._lichess_puzzle_snapshot(
                message="谜题已完成！" if solved else "",
            ),
            "stats": self.store.puzzle_stats_view(),
        }

    def _lichess_puzzle_hint(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._require_lichess()
        state = self._lichess_puzzle_state
        if state is None:
            raise ValueError("no active Lichess puzzle")
        stage = str(payload.get("stage") or "piece").strip().lower()
        if stage not in {"piece", "solution"}:
            raise ValueError(f"invalid puzzle hint stage: {stage}")
        board = state["board"]
        solution = state["solution"]
        index = int(state["index"])
        if index >= len(solution):
            return {
                "ok": True,
                "hint": {"stage": stage, "solved": True, "index": index},
                "stats": self.store.puzzle_stats_view(),
            }
        chess = require_chess()
        try:
            move = chess.Move.from_uci(str(solution[index]))
        except ValueError as exc:
            raise ValueError("invalid puzzle solution") from exc
        from_sq = square_name(move.from_square) or ""
        to_sq = square_name(move.to_square) or ""
        piece = board.piece_at(move.from_square)
        piece_type = piece.symbol().lower() if piece is not None else ""
        side = "white" if board.turn else "black"
        if stage == "piece":
            state["used_hint"] = True
            self.store.record_puzzle_hint()
            return {
                "ok": True,
                "hint": {
                    "stage": "piece",
                    "from": from_sq,
                    "piece": piece_type,
                    "color": side,
                    "index": index,
                    "solved": False,
                },
                "stats": self.store.puzzle_stats_view(),
            }
        temp = board.copy()
        line: list[str] = []
        first_san = ""
        for offset in range(index, len(solution)):
            try:
                candidate = chess.Move.from_uci(str(solution[offset]))
            except ValueError:
                break
            if candidate not in temp.legal_moves:
                break
            san = temp.san(candidate)
            if offset == index:
                first_san = san
            line.append(san)
            temp.push(candidate)
        state["viewed_answer"] = True
        self.store.record_puzzle_answer_viewed()
        return {
            "ok": True,
            "hint": {
                "stage": "solution",
                "from": from_sq,
                "to": to_sq,
                "uci": str(solution[index]),
                "san": first_san,
                "line": line,
                "piece": piece_type,
                "color": side,
                "index": index,
                "solved": False,
            },
            "stats": self.store.puzzle_stats_view(),
        }

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("payload must be an object")
        op = payload.get("op") or payload.get("type")
        if op in {"options", "profile"}:
            return {"ok": True, **self.options()}
        if op == "add_engine":
            engine = self.add_engine(payload)
            return {"ok": True, "engine": engine, **self.options()}
        if op == "update_engine":
            engine = self.update_engine(str(payload["id"]), payload)
            return {"ok": True, "engine": engine, **self.options()}
        if op == "remove_engine":
            removed = self.remove_engine(str(payload["id"]))
            return {"ok": True, "removed": removed, **self.options()}
        if op == "measure_engine":
            measured = self.measure_engine(
                str(payload["id"]),
                games=int(payload.get("games") or 8),
                move_time=float(payload.get("move_time") or 0.015),
            )
            store = bool(payload.get("store"))
            if store:
                self.store.remember_measured_rating(measured["engine_id"], measured["rating"])
            measured["stored"] = store
            return {"ok": True, "measurement": measured, **self.options()}
        if op == "reset_career":
            career = self.reset_career()
            return {"ok": True, "career": career, **self.options()}
        if op == "install_stockfish":
            result = self.install_stockfish()
            return {**self.options(), **result}
        if op == "history":
            return {"ok": True, "history": self.store.history_view()}
        if op == "lichess_status":
            return self._lichess_status(payload)
        if op == "lichess_games":
            return self._lichess_games()
        if op == "lichess_challenge_ai":
            return self._lichess_challenge_ai(payload)
        if op == "lichess_challenge_user":
            return self._lichess_challenge_user(payload)
        if op == "lichess_move":
            return self._lichess_move(payload)
        if op == "lichess_resign":
            return self._lichess_resign(payload)
        if op == "lichess_puzzle":
            return self._lichess_puzzle(payload)
        if op == "lichess_puzzle_move":
            return self._lichess_puzzle_move(payload)
        if op == "lichess_puzzle_hint":
            return self._lichess_puzzle_hint(payload)
        if op == "lichess_puzzle_stats":
            return self._lichess_puzzle_stats()
        if op == "reset_puzzle_stats":
            return self.reset_puzzle_stats()
        raise ValueError(f"unknown profile op: {op!r}")


def _config_from_dict(raw: dict[str, Any]) -> SessionConfig:
    if not isinstance(raw, dict):
        raise ValueError("config must be an object")
    mode = str(raw.get("mode") or "sandbox")
    if mode not in {"sandbox", "career"}:
        mode = "sandbox"
    career_mode = str(raw.get("career_mode") or "ranked")
    if career_mode not in {"ranked", "casual"}:
        career_mode = "ranked"
    clock_minutes = float(raw.get("clock_minutes") or 0.0)
    clock_increment = float(raw.get("clock_increment") or 0.0)
    time_mode = str(raw.get("time_mode") or "correspondence")
    if time_mode not in TIME_MODES:
        time_mode = "correspondence"
    reminder_raw = raw.get("move_reminder")
    if reminder_raw is None:
        reminder_raw = 0.0
    return SessionConfig(
        mode=mode,
        career_mode=career_mode,
        opponent_id=str(raw.get("opponent_id") or "stockfish19"),
        player_color=str(raw.get("player_color") or "white"),
        time_mode=time_mode,
        clock_minutes=clock_minutes,
        clock_increment=clock_increment,
        move_reminder=float(reminder_raw),
        start_fen=str(raw.get("start_fen") or ""),
        sandbox=dict(raw.get("sandbox")) if isinstance(raw.get("sandbox"), dict) else None,
        player_rating=(
            int(raw["player_rating"]) if raw.get("player_rating") is not None else None
        ),
        player_name=str(raw.get("player_name") or "human"),
        casual_rating=(
            int(raw.get("casual_rating"))
            if raw.get("casual_rating") is not None
            else (
                int(raw.get("engine_rating"))
                if raw.get("engine_rating") is not None
                else None
            )
        ),
        engine_strength=(
            dict(raw.get("engine_strength"))
            if isinstance(raw.get("engine_strength"), dict)
            else None
        ),
        external=str(raw.get("external") or "local").lower(),
        lichess_game_id=str(raw.get("lichess_game_id") or ""),
        lichess_challenge=(
            dict(raw.get("lichess_challenge"))
            if isinstance(raw.get("lichess_challenge"), dict)
            else None
        ),
        lichess_color=str(raw.get("lichess_color") or ""),
    )
