"""Move quality annotations derived from engine evaluations.

The same thresholds and categories as ChessDual are used so move badges in the
renderer match the original desktop client: ``!`` good, ``!!`` brilliant,
``?!`` inaccuracy, ``?`` mistake, ``??`` blunder.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

INACCURACY_CP = 50
MISTAKE_CP = 150
BLUNDER_CP = 300
BRILLIANT_GAIN_CP = 150
MATE_CP = 10000


@dataclass(frozen=True)
class MoveAnnotation:
    category: str
    symbol: str
    delta_cp: int | None = None
    loss_cp: int | None = None

    @property
    def is_notable(self) -> bool:
        return bool(self.symbol)

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "symbol": self.symbol,
            "delta_cp": self.delta_cp,
            "loss_cp": self.loss_cp,
        }


def _make(
    category: str,
    symbol: str,
    *,
    delta_cp: int | None = None,
    loss_cp: int | None = None,
) -> MoveAnnotation:
    return MoveAnnotation(
        category=category, symbol=symbol, delta_cp=delta_cp, loss_cp=loss_cp
    )


def normal(
    *, delta_cp: int | None = None, loss_cp: int | None = None
) -> MoveAnnotation:
    return _make("normal", "", delta_cp=delta_cp, loss_cp=loss_cp)


def good(
    *, delta_cp: int | None = None, loss_cp: int | None = None
) -> MoveAnnotation:
    return _make("good", "!", delta_cp=delta_cp, loss_cp=loss_cp)


def brilliant(
    *, delta_cp: int | None = None, loss_cp: int | None = None
) -> MoveAnnotation:
    return _make("brilliant", "!!", delta_cp=delta_cp, loss_cp=loss_cp)


def inaccuracy(
    *, delta_cp: int | None = None, loss_cp: int | None = None
) -> MoveAnnotation:
    return _make("inaccuracy", "?!", delta_cp=delta_cp, loss_cp=loss_cp)


def mistake(
    *, delta_cp: int | None = None, loss_cp: int | None = None
) -> MoveAnnotation:
    return _make("mistake", "?", delta_cp=delta_cp, loss_cp=loss_cp)


def blunder(
    *, delta_cp: int | None = None, loss_cp: int | None = None
) -> MoveAnnotation:
    return _make("blunder", "??", delta_cp=delta_cp, loss_cp=loss_cp)


def white_cp(evaluation: dict[str, Any] | None) -> int | None:
    """Convert an evaluation dict (White POV) into centipawns."""
    if not evaluation:
        return None
    mate = evaluation.get("mate")
    if mate is not None:
        magnitude = MATE_CP - min(abs(int(mate)), 100) * 10
        return magnitude if int(mate) > 0 else -magnitude
    cp = evaluation.get("cp")
    if cp is not None:
        return int(cp)
    return None


def classify_move(
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    mover_color: str,
    played_uci: str | None = None,
    best_uci: str | None = None,
) -> MoveAnnotation | None:
    before_cp = white_cp(before)
    after_cp = white_cp(after)
    if before_cp is None or after_cp is None:
        return None
    sign = 1 if mover_color == "white" else -1
    # ``before_cp`` is the engine's optimal-play score from the mover's point
    # of view (the value of the best solution).  ``after_cp`` is the advantage
    # after the move was actually played.  Their gap is the move's centipawn
    # loss used for ACPL.
    optimal_pov = before_cp * sign
    after_pov = after_cp * sign
    delta = after_pov - optimal_pov
    loss = max(0, optimal_pov - after_pov)
    if best_uci is None and before is not None:
        best_uci = before.get("bestmove")
    is_best = bool(played_uci and best_uci and played_uci == best_uci)

    mate_after = after.get("mate") if after is not None else None
    mover_delivers_mate = mate_after is not None and int(mate_after) * sign > 0
    if mover_delivers_mate:
        if is_best or delta >= BRILLIANT_GAIN_CP:
            return brilliant(delta_cp=delta, loss_cp=loss)
        return good(delta_cp=delta, loss_cp=loss)
    if is_best:
        if delta >= BRILLIANT_GAIN_CP and after_pov >= -50:
            return brilliant(delta_cp=delta, loss_cp=loss)
        return good(delta_cp=delta, loss_cp=loss)
    if loss >= BLUNDER_CP:
        return blunder(delta_cp=delta, loss_cp=loss)
    if loss >= MISTAKE_CP:
        return mistake(delta_cp=delta, loss_cp=loss)
    if loss >= INACCURACY_CP:
        return inaccuracy(delta_cp=delta, loss_cp=loss)
    if delta >= BRILLIANT_GAIN_CP:
        return good(delta_cp=delta, loss_cp=loss)
    return normal(delta_cp=delta, loss_cp=loss)
