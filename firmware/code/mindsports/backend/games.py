"""Game plugin interface and the framework's demo game.

Real games (chess, bridge, …) should live in their own modules and register
here; the backend must stay headless and usable without any renderer.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..i18n import tr


class GameSession(ABC):
    session_id: str = ""

    @abstractmethod
    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serialisable state object."""

    @abstractmethod
    def apply(self, action: dict[str, Any]) -> dict[str, Any]:
        """Validate and apply an action, returning the new snapshot."""


class Game(ABC):
    id: str
    title: str

    @abstractmethod
    def create_session(self, config: dict[str, Any] | None = None) -> GameSession:
        """Create a fresh session for this game."""

    def options(self) -> dict[str, Any]:
        """Optional metadata shown by the renderer."""
        return {}


class DemoSession(GameSession):
    def __init__(self) -> None:
        self.counter = 0
        self.moves: list[str] = []

    def snapshot(self) -> dict[str, Any]:
        return {"counter": self.counter, "moves": list(self.moves)}

    def apply(self, action: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(action, dict):
            raise ValueError("action must be an object")
        kind = action.get("type")
        if kind == "increment":
            self.counter += int(action.get("amount", 1))
            self.moves.append("increment")
        elif kind == "reset":
            self.counter = 0
            self.moves.append("reset")
        else:
            raise ValueError(f"unknown action type: {kind!r}")
        return self.snapshot()


class DemoGame(Game):
    id = "demo"
    title = tr("demoTitle")

    def create_session(self, config: dict[str, Any] | None = None) -> GameSession:
        return DemoSession()


class PlannedGame:
    """Catalog placeholder for a game that has not been wired in yet."""

    def __init__(self, game_id: str, title: str, note: str) -> None:
        self.id = game_id
        self.title = title
        self.note = note
        self.available = False
