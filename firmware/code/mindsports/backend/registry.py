"""Registry + session service for games, independent of HTTP."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

from ..i18n import tr
from .games import DemoGame, Game, GameSession, PlannedGame


def _make_chess_game() -> Game | None:
    try:
        from .chess.session import ChessGame
    except ImportError as exc:
        _CHESS_IMPORT_ERROR = str(exc)
        return None
    return ChessGame()


_CHESS_IMPORT_ERROR: str | None = None


@dataclass
class Session:
    id: str
    game_id: str
    game: GameSession


@dataclass
class GameService:
    games: dict[str, Game] = field(default_factory=dict)
    planned: list[PlannedGame] = field(default_factory=list)
    sessions: dict[str, Session] = field(default_factory=dict)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def catalog(self) -> list[dict[str, Any]]:
        entries = [
            {"id": game.id, "title": game.title, "available": True}
            for game in self.games.values()
        ]
        entries.extend(
            {"id": item.id, "title": item.title, "available": False, "note": item.note}
            for item in self.planned
        )
        return entries

    def create_session(
        self, game_id: str, config: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        with self._lock:
            game = self.games.get(game_id)
            if game is None:
                raise ValueError(f"unknown or unavailable game: {game_id!r}")
            try:
                session_game = game.create_session(config)
            except TypeError as exc:
                if config:
                    raise ValueError(str(exc)) from exc
                session_game = game.create_session()
            except ValueError:
                raise
            except Exception as exc:  # noqa: BLE001 - surface as a bad request
                raise ValueError(str(exc)) from exc
            session_id = getattr(session_game, "session_id", "") or uuid.uuid4().hex
            session_game.session_id = session_id  # type: ignore[attr-defined]
            session = Session(id=session_id, game_id=game_id, game=session_game)
            self.sessions[session_id] = session
            return self._view(session)

    def get_session(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            session = self.sessions.get(session_id)
            if session is None:
                raise KeyError(session_id)
            return self._view(session)

    def apply_action(self, session_id: str, action: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            session = self.sessions.get(session_id)
            if session is None:
                raise KeyError(session_id)
            session.game.apply(action)
            return self._view(session)

    def _view(self, session: Session) -> dict[str, Any]:
        return {
            "session_id": session.id,
            "game_id": session.game_id,
            "state": session.game.snapshot(),
        }

    def options(self, game_id: str) -> dict[str, Any]:
        with self._lock:
            game = self.games.get(game_id)
            if game is None:
                raise ValueError(f"unknown or unavailable game: {game_id!r}")
            return game.options()

    def call(self, game_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Game-specific profile/configuration operations (chess engines…)."""
        with self._lock:
            game = self.games.get(game_id)
            if game is None:
                raise ValueError(f"unknown or unavailable game: {game_id!r}")
            handler = getattr(game, "handle", None)
            if handler is None:
                raise ValueError(f"game {game_id!r} has no profile operations")
            return handler(payload)

    def close_session(self, session_id: str) -> None:
        with self._lock:
            session = self.sessions.pop(session_id, None)
        if session is not None:
            closer = getattr(session.game, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:  # noqa: BLE001
                    pass


def default_service() -> GameService:
    service = GameService()
    service.games["demo"] = DemoGame()
    chess = _make_chess_game()
    if chess is not None:
        service.games["chess"] = chess
    else:
        service.planned.append(
            PlannedGame("chess", tr("chessTitle"), tr("chessNote"))
        )
    service.planned.extend(
        [
            PlannedGame("bridge", tr("bridgeTitle"), tr("bridgeNote")),
        ]
    )
    return service
