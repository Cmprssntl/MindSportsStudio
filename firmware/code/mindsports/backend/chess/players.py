"""Dependency-free built-in engines (random, greedy, minimax)."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass

from . import require_chess

PIECE_VALUES = {"p": 100, "n": 320, "b": 330, "r": 500, "q": 900, "k": 0}

PAWN_TABLE = [
    0, 0, 0, 0, 0, 0, 0, 0,
    50, 50, 50, 50, 50, 50, 50, 50,
    10, 10, 20, 30, 30, 20, 10, 10,
    5, 5, 10, 25, 25, 10, 5, 5,
    0, 0, 0, 20, 20, 0, 0, 0,
    5, -5, -10, 0, 0, -10, -5, 5,
    5, 10, 10, -20, -20, 10, 10, 5,
    0, 0, 0, 0, 0, 0, 0, 0,
]
KNIGHT_TABLE = [
    -50, -40, -30, -30, -30, -30, -40, -50,
    -40, -20, 0, 0, 0, 0, -20, -40,
    -30, 0, 10, 15, 15, 10, 0, -30,
    -30, 5, 15, 20, 20, 15, 5, -30,
    -30, 0, 15, 20, 20, 15, 0, -30,
    -30, 5, 10, 15, 15, 10, 5, -30,
    -40, -20, 0, 5, 5, 0, -20, -40,
    -50, -40, -30, -30, -30, -30, -40, -50,
]
BISHOP_TABLE = [
    -20, -10, -10, -10, -10, -10, -10, -20,
    -10, 0, 0, 0, 0, 0, 0, -10,
    -10, 0, 5, 10, 10, 5, 0, -10,
    -10, 5, 5, 10, 10, 5, 5, -10,
    -10, 0, 10, 10, 10, 10, 0, -10,
    -10, 10, 10, 10, 10, 10, 10, -10,
    -10, 5, 0, 0, 0, 0, 5, -10,
    -20, -10, -10, -10, -10, -10, -10, -20,
]
KING_TABLE = [
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -20, -30, -30, -40, -40, -30, -30, -20,
    -10, -20, -20, -20, -20, -20, -20, -10,
    20, 20, 0, 0, 0, 0, 20, 20,
    20, 30, 10, 0, 0, 10, 30, 20,
]


@dataclass(frozen=True)
class BuiltinSpec:
    kind: str  # random | greedy | minimax
    depth: int = 2
    seed: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {"kind": self.kind, "depth": self.depth, "seed": self.seed}


def evaluate(board: object) -> int:
    """Static evaluation in centipawns from White's point of view."""
    chess = require_chess()
    outcome = board.outcome()
    if outcome is not None:
        if outcome.winner is True:
            return 100_000
        if outcome.winner is False:
            return -100_000
        return 0
    tables = {
        chess.PAWN: PAWN_TABLE,
        chess.KNIGHT: KNIGHT_TABLE,
        chess.BISHOP: BISHOP_TABLE,
        chess.KING: KING_TABLE,
    }
    score = 0
    for square, piece in board.piece_map().items():
        value = PIECE_VALUES[piece.symbol().lower()]
        table = tables.get(piece.piece_type)
        if table is not None:
            index = square if piece.color == chess.WHITE else chess.square_mirror(square)
            value += table[index]
        elif piece.piece_type == chess.ROOK:
            value += 10 if chess.square_file(square) in (3, 4) else 0
        elif piece.piece_type == chess.QUEEN:
            value += 5
        score += value if piece.color == chess.WHITE else -value
    mobility = board.legal_moves.count()
    score += mobility if board.turn == chess.WHITE else -mobility
    return score


class BuiltinEngine:
    def __init__(self, spec: BuiltinSpec) -> None:
        self.spec = spec
        self.name = {
            "random": "Random",
            "greedy": "Greedy",
            "minimax": f"Minimax (depth {spec.depth})",
        }.get(spec.kind, spec.kind)
        self._rng = random.Random(spec.seed)

    def choose_move(
        self,
        board: object,
        *,
        time_limit: float | None = None,
        depth: int | None = None,
    ) -> object | None:
        chess = require_chess()
        moves = list(board.legal_moves)
        if not moves:
            return None
        if self.spec.kind == "random":
            return self._rng.choice(moves)
        if self.spec.kind == "greedy":
            sign = 1 if board.turn == chess.WHITE else -1
            scored = []
            for move in moves:
                board.push(move)
                scored.append((evaluate(board) * sign, move))
                board.pop()
            best = max(value for value, _ in scored)
            return self._rng.choice([move for value, move in scored if value == best])
        search_depth = max(1, min(4, int(depth if depth is not None else self.spec.depth)))
        sign = 1 if board.turn == chess.WHITE else -1
        ordered = sorted(
            moves,
            key=lambda m: (board.is_capture(m), m.promotion is not None),
            reverse=True,
        )
        scored = []
        for move in ordered:
            board.push(move)
            value = self._search(board, search_depth - 1, -10**9, 10**9) * sign
            board.pop()
            scored.append((value, move))
        best = max(value for value, _ in scored)
        return self._rng.choice([move for value, move in scored if value == best])

    def _search(self, board: object, depth: int, alpha: int, beta: int) -> int:
        chess = require_chess()
        if depth <= 0 or board.is_game_over():
            return evaluate(board)
        moves = sorted(
            board.legal_moves,
            key=lambda m: (board.is_capture(m), m.promotion is not None),
            reverse=True,
        )
        if board.turn == chess.WHITE:
            value = -10**9
            for move in moves:
                board.push(move)
                value = max(value, self._search(board, depth - 1, alpha, beta))
                board.pop()
                alpha = max(alpha, value)
                if alpha >= beta:
                    break
            return value
        value = 10**9
        for move in moves:
            board.push(move)
            value = min(value, self._search(board, depth - 1, alpha, beta))
            board.pop()
            beta = min(beta, value)
            if alpha >= beta:
                break
        return value

    def ping(self) -> tuple[bool, str]:
        return True, f"{self.name} ready"

    def close(self) -> None:
        return None


def elapsed() -> float:
    return time.perf_counter()
