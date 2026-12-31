"""Background Stockfish analysis for live evaluation and move annotations.

One lightweight worker thread owns a Stockfish process and analyses requested
positions in order (dropping the oldest pending positions when a game moves
faster than the engine can keep up).  Results are delivered through a callback;
the session stores them and emits normal snapshot updates.
"""

from __future__ import annotations

import os
import threading
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import require_chess
from .engines import find_engine_binary


def analysis_enabled() -> bool:
    return os.environ.get("MINDSPORTS_DISABLE_ANALYSIS", "").strip().lower() not in {
        "1",
        "true",
        "yes",
    }


def analysis_binary() -> Path | None:
    if not analysis_enabled():
        return None
    return find_engine_binary(None)


def analysis_available() -> bool:
    return analysis_binary() is not None


class PositionAnalyzer:
    """Serial background analysis worker using Stockfish via python-chess."""

    def __init__(
        self,
        binary: Path | str,
        callback: Callable[[str, dict[str, Any]], None],
        *,
        depth: int = 10,
        time_limit: float = 0.35,
    ) -> None:
        self.binary = str(binary)
        self.callback = callback
        self.depth = depth
        self.time_limit = time_limit
        self._cond = threading.Condition()
        self._queue: deque[str] = deque()
        self._queued: set[str] = set()
        self._stop = False
        self._thread = threading.Thread(
            target=self._run, name="chess-analysis", daemon=True
        )
        self._thread.start()

    def request(self, fen: str, *, drop_old: bool = True) -> None:
        with self._cond:
            if self._stop or fen in self._queued:
                return
            self._queue.append(fen)
            self._queued.add(fen)
            if drop_old:
                while len(self._queue) > 6:
                    dropped = self._queue.popleft()
                    self._queued.discard(dropped)
            self._cond.notify()

    def close(self) -> None:
        with self._cond:
            self._stop = True
            self._queue.clear()
            self._queued.clear()
            self._cond.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=2.5)

    # ------------------------------------------------------------------ worker
    def _run(self) -> None:
        engine = None
        chess = None
        try:
            import importlib

            chess = require_chess()
            chess_engine = importlib.import_module("chess.engine")

            while True:
                with self._cond:
                    while not self._queue and not self._stop:
                        self._cond.wait(timeout=0.5)
                    if self._stop:
                        return
                    fen = self._queue.popleft()
                    self._queued.discard(fen)
                try:
                    board = chess.Board(fen)
                except ValueError as exc:
                    self.callback(fen, {"fen": fen, "error": f"invalid FEN: {exc}"})
                    continue
                if board.is_game_over(claim_draw=True):
                    result = self._terminal_result(board, fen)
                    self.callback(fen, result)
                    continue
                try:
                    if engine is None:
                        engine = chess_engine.SimpleEngine.popen_uci(self.binary)
                        try:
                            options = engine.options
                            config: dict[str, Any] = {}
                            if "Threads" in options:
                                config["Threads"] = 1
                            if "Hash" in options:
                                config["Hash"] = 64
                            if config:
                                engine.configure(config)
                        except Exception:  # noqa: BLE001 - optional options
                            pass
                    info = engine.analyse(
                        board,
                        chess_engine.Limit(depth=self.depth, time=self.time_limit),
                    )
                    result = self._format_info(board, info, fen, chess)
                    self.callback(fen, result)
                except Exception as exc:  # noqa: BLE001
                    if engine is not None:
                        try:
                            engine.close()
                        except Exception:  # noqa: BLE001
                            pass
                        engine = None
                    self.callback(fen, {"fen": fen, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - dependency/import failure
            self.callback("", {"fen": "", "error": str(exc)})
        finally:
            if engine is not None:
                try:
                    engine.close()
                except Exception:  # noqa: BLE001
                    pass

    @staticmethod
    def _terminal_result(board: Any, fen: str) -> dict[str, Any]:
        outcome = board.outcome(claim_draw=True)
        if outcome is not None and outcome.winner is not None:
            mate = 1 if outcome.winner else -1
            return {
                "fen": fen,
                "cp": None,
                "mate": mate,
                "bestmove": None,
                "pv": [],
                "pv_san": [],
                "depth": 0,
                "terminal": True,
            }
        return {
            "fen": fen,
            "cp": 0,
            "mate": None,
            "bestmove": None,
            "pv": [],
            "pv_san": [],
            "depth": 0,
            "terminal": True,
        }

    def _format_info(
        self, board: Any, info: dict[str, Any], fen: str, chess: Any
    ) -> dict[str, Any]:
        score = info.get("score")
        cp: int | None = None
        mate: int | None = None
        if score is not None:
            white_score = score.white()
            if white_score.is_mate():
                mate = white_score.mate()
            else:
                cp = white_score.score()
        pv_moves = list(info.get("pv") or [])
        pv_uci = [move.uci() for move in pv_moves[:8]]
        pv_san: list[str] = []
        replay = board.copy(stack=False)
        for uci in pv_uci:
            try:
                move = chess.Move.from_uci(uci)
                if move not in replay.legal_moves:
                    break
                pv_san.append(replay.san(move))
                replay.push(move)
            except Exception:  # noqa: BLE001
                break
        return {
            "fen": fen,
            "cp": cp,
            "mate": mate,
            "bestmove": pv_uci[0] if pv_uci else None,
            "pv": pv_uci,
            "pv_san": pv_san,
            "depth": info.get("depth"),
            "nodes": info.get("nodes"),
            "terminal": False,
        }
