"""Chess rules adapter: standard python-chess implementation.

The module is pure Python and contains no transport or UI code.  The backend
chess plugin imports it lazily so environments without ``python-chess`` can
still run the demo game and framework tests.
"""

from __future__ import annotations

from typing import Any

PIECE_LETTERS = {
    "p": "P",
    "n": "N",
    "b": "B",
    "r": "R",
    "q": "Q",
    "k": "K",
}
FILES = "abcdefgh"


def _extend_chess_path() -> None:
    """Allow a sibling ChessDual virtualenv to supply python-chess."""
    import os
    import sys
    from pathlib import Path

    from ...paths import app_root

    override = os.environ.get("MINDSPORTS_CHESS_PYTHON_PATH", "").strip()
    candidates = [Path(override)] if override else []
    root = app_root()
    # Bundled lib dependencies plus sibling project checkout used in development.
    candidates.append(root / "lib" / "python" / "site-packages")
    candidates.append(root.parent / "chess" / ".venv")
    candidates.append(root / ".venv")
    for venv in candidates:
        if not venv.is_dir():
            continue
        site = next(iter(sorted(venv.glob("lib*/python*/site-packages"))), None)
        if site is None or not site.is_dir():
            continue
        text = str(site)
        if text not in sys.path:
            sys.path.append(text)


def require_chess():
    try:
        import chess  # type: ignore
    except ImportError:  # pragma: no cover - depends on deployment
        _extend_chess_path()
        try:
            import chess  # type: ignore
        except ImportError as exc2:  # pragma: no cover - depends on deployment
            raise RuntimeError(
                "python-chess is required for the built-in chess game. "
                "Install it with `pip install chess`."
            ) from exc2
    return chess


def _piece_symbol(piece: Any, colors: dict[bool, str] | None = None) -> str:
    color = "w" if piece.color else "b"
    prefix = (colors or {}).get(piece.color, color)
    return f"{prefix}:{PIECE_LETTERS.get(piece.symbol().lower(), letter_of(piece))}"


def letter_of(piece: Any) -> str:
    return PIECE_LETTERS.get(piece.symbol().lower(), "P")


def board_to_snapshot(board: Any, *, legal_for_bot: str | None = None) -> list[dict[str, Any]]:
    """Convert a ``chess.Board`` into the renderer's serialisable grid."""
    chess = require_chess()
    squares: list[dict[str, Any]] = []
    for rank in range(7, -1, -1):
        for file in range(8):
            square = chess.square(file, rank)
            piece = board.piece_at(square)
            if piece is None:
                continue
            squares.append(
                {
                    "square": f"{FILES[file]}{rank + 1}",
                    "color": "white" if piece.color == chess.WHITE else "black",
                    "type": piece.symbol().lower(),
                    "piece": piece.symbol(),
                }
            )
    snapshot: list[dict[str, Any]] = []
    snapshot.extend(sorted(squares, key=lambda item: item["square"]))
    return snapshot


def square_name(square: int | None) -> str | None:
    if square is None:
        return None
    return f"{FILES[square % 8]}{square // 8 + 1}"


def square_from_name(name: str) -> int:
    name = name.strip().lower()
    if len(name) != 2 or name[0] not in FILES or name[1] not in "12345678":
        raise ValueError(f"invalid square: {name!r}")
    return (int(name[1]) - 1) * 8 + FILES.index(name[0])


def parse_move(board: Any, raw: str) -> Any:
    """Parse a UCI (``e2e4``) or SAN (``Nf3``) move; return ``None`` if illegal."""
    chess = require_chess()
    text = (raw or "").strip()
    if not text:
        return None
    try:
        move = chess.Move.from_uci(text)
    except ValueError:
        move = None
    if move is None:
        try:
            return board.parse_san(text)
        except ValueError:
            return None
    if move not in board.legal_moves:
        return None
    return move


def legal_move_list(board: Any) -> list[dict[str, Any]]:
    require_chess()
    result: list[dict[str, Any]] = []
    for move in sorted(board.legal_moves, key=lambda m: m.uci()):
        result.append(
            {
                "uci": move.uci(),
                "san": board.san(move),
                "from": square_name(move.from_square),
                "to": square_name(move.to_square),
                "promotion": chr(move.promotion + ord("a") - 1).lower()
                if move.promotion
                else None,
                "capture": board.is_capture(move),
                "check": _move_gives_check(board, move),
            }
        )
    return result


def _move_gives_check(board: Any, move: Any) -> bool:
    try:
        board.push(move)
        gives = board.is_check()
        board.pop()
        return gives
    except Exception:  # noqa: BLE001 - optional flag
        return False


def kings(board: Any) -> dict[str, str | None]:
    chess = require_chess()
    return {
        "white": square_name(board.king(chess.WHITE)),
        "black": square_name(board.king(chess.BLACK)),
    }


def resolve_winner(outcome: Any) -> str | None:
    if outcome is None:
        return None
    if outcome.winner is True:
        return "white"
    if outcome.winner is False:
        return "black"
    return None


def format_clock_label(minutes: float, increment: float) -> str:
    def fmt(value: float) -> str:
        if abs(value - round(value)) < 1e-9:
            return str(int(round(value)))
        return f"{value:g}"

    return f"{fmt(float(minutes))}+{fmt(float(increment))}"
