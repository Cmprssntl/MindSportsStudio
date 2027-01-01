"""Logic-layer HTTP server: REST API, SSE events and static renderer assets."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import queue
import signal
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .. import __version__
from .. import audio as board_audio
from ..control import request_daemon
from ..paths import data_dir, ensure_runtime_dir, lang_dir, renderer_dist_dir
from .registry import GameService, default_service
from .settings import load_settings, save_settings


class EventHub:
    def __init__(self) -> None:
        self._clients: set[queue.Queue[dict[str, Any]]] = set()
        self._lock = threading.Lock()

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        client: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=64)
        with self._lock:
            self._clients.add(client)
        return client

    def unsubscribe(self, client: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._clients.discard(client)

    def publish(self, event_type: str, payload: Any) -> None:
        message = {"type": event_type, "payload": payload}
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            try:
                client.put_nowait(message)
            except queue.Full:
                pass


class BackendHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        *,
        service: GameService,
        hub: EventHub,
        renderer_dir: Path,
        runtime_dir: Path,
    ) -> None:
        super().__init__(address, BackendHandler)
        self.service = service
        self.hub = hub
        self.renderer_dir = renderer_dir
        self.runtime_dir = runtime_dir


class BackendHandler(BaseHTTPRequestHandler):
    server: BackendHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if os.environ.get("MINDSPORTS_VERBOSE"):
            super().log_message(format, *args)

    # -- helpers ---------------------------------------------------------
    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Any:
        length = int(self.headers.get("Content-Length") or "0")
        if length > 1024 * 1024:
            raise ValueError("request body too large")
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8"))

    # -- routing ---------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "service": "backend",
                    "version": __version__,
                    "pid": os.getpid(),
                    "games": len(self.server.service.games),
                },
            )
            return
        if path == "/api/catalog":
            self._send_json(HTTPStatus.OK, {"games": self.server.service.catalog()})
            return
        if path == "/api/settings":
            self._send_json(HTTPStatus.OK, self._read_settings())
            return
        if path == "/api/audio/status":
            self._send_json(HTTPStatus.OK, board_audio.backend_info())
            return
        if path in {"/api/app/update", "/api/app/update/status"}:
            try:
                payload = request_daemon(self.server.runtime_dir, "GET", "/status", timeout=5.0)
                payload["update_status"] = request_daemon(
                    self.server.runtime_dir, "GET", "/update/status", timeout=5.0
                )
                self._send_json(HTTPStatus.OK, payload)
            except RuntimeError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
            return
        if path.startswith("/api/games/") and path.endswith("/options"):
            game_id = path[len("/api/games/") : -len("/options")].strip("/")
            try:
                options = self.server.service.options(game_id)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, options)
            return
        if path == "/api/events":
            self._serve_events()
            return
        if path.startswith("/api/sessions/"):
            session_id = path.split("/api/sessions/", 1)[1].strip("/")
            try:
                payload = self.server.service.get_session(session_id)
            except KeyError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "session not found"})
                return
            self._send_json(HTTPStatus.OK, payload)
            return
        if path.startswith("/api/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        if path.startswith("/lang/"):
            self._serve_lang(path[len("/lang/") :])
            return
        self._serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._read_json()
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        if path == "/api/app/exit":
            try:
                (self.server.runtime_dir / "exit.request").write_text(
                    "quit\n", encoding="utf-8"
                )
            except OSError:
                pass
            self._send_json(HTTPStatus.OK, {"ok": True})
            return
        if (
            path
            not in {
                "/api/app/update/check",
                "/api/app/update/install",
                "/api/audio/play",
            }
            and (self.server.runtime_dir / "data.freeze").exists()
        ):
            self._send_json(
                HTTPStatus.LOCKED,
                {"error": "user data is frozen while an update is pending restart"},
            )
            return
        if path == "/api/settings":
            if not isinstance(body, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "settings must be an object"})
                return
            current = self._read_settings()
            current.update(body)
            try:
                self._write_settings(current)
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, current)
            return
        if path == "/api/audio/play":
            payload = body if isinstance(body, dict) else {}
            kind = str(payload.get("type") or "").strip().lower()
            settings = self._read_settings()
            if kind in {"announce", "speech", "speak"}:
                if settings.get("move_announce_enabled") is False:
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "queued": False, "reason": "disabled"},
                    )
                    return
                result = board_audio.submit_announcement(str(payload.get("text") or ""))
            else:
                name = str(payload.get("name") or payload.get("kind") or "").strip()
                if settings.get("board_sound_enabled") is False:
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "queued": False, "reason": "disabled"},
                    )
                    return
                result = board_audio.submit_sound(name)
            if not result.get("ok", False) and result.get("reason") in {
                "unknown sound",
                "empty announcement",
            }:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": result["reason"]})
                return
            self._send_json(HTTPStatus.OK, result)
            return
        if path == "/api/app/update/check":
            payload = body if isinstance(body, dict) else {}
            try:
                result = request_daemon(
                    self.server.runtime_dir,
                    "POST",
                    "/update/check",
                    {"manual": payload.get("manual", True)},
                    timeout=30.0,
                )
            except RuntimeError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, result)
            return
        if path == "/api/app/update/install":
            payload = body if isinstance(body, dict) else {}
            try:
                result = request_daemon(
                    self.server.runtime_dir,
                    "POST",
                    "/update/install",
                    {
                        "target_version": payload.get("target_version"),
                        "confirm_overwrite": bool(payload.get("confirm_overwrite", False)),
                    },
                    timeout=300.0,
                )
            except RuntimeError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, result)
            return
        if path.startswith("/api/games/") and path.endswith("/sessions"):
            game_id = path[len("/api/games/") : -len("/sessions")].strip("/")
            config = body if isinstance(body, dict) else {}
            if isinstance(config.get("config"), dict):
                config = config["config"]
            try:
                view = self.server.service.create_session(game_id, config)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self.server.hub.publish("session_created", view)
            self._send_json(HTTPStatus.CREATED, view)
            return
        if path.startswith("/api/games/") and path.endswith("/profiles"):
            game_id = path[len("/api/games/") : -len("/profiles")].strip("/")
            try:
                result = self.server.service.call(game_id, body if isinstance(body, dict) else {})
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                return
            except (TypeError, ValueError, RuntimeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self.server.hub.publish("profile_updated", {"game_id": game_id})
            self._send_json(HTTPStatus.OK, result)
            return
        if path.startswith("/api/sessions/") and path.endswith("/actions"):
            session_id = path[len("/api/sessions/") : -len("/actions")].strip("/")
            action = body.get("action") if isinstance(body, dict) else None
            if action is None and isinstance(body, dict):
                action = body
            try:
                view = self.server.service.apply_action(session_id, action)
            except KeyError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "session not found"})
                return
            except (TypeError, ValueError, RuntimeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self.server.hub.publish("session_updated", view)
            self._send_json(HTTPStatus.OK, view)
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_DELETE(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if (self.server.runtime_dir / "data.freeze").exists():
            self._send_json(
                HTTPStatus.LOCKED,
                {"error": "user data is frozen while an update is pending restart"},
            )
            return
        if path.startswith("/api/sessions/"):
            session_id = path[len("/api/sessions/") :].strip("/")
            try:
                self.server.service.close_session(session_id)
            except KeyError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "session not found"})
                return
            self._send_json(HTTPStatus.OK, {"ok": True})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _settings_path(self) -> Path:
        return data_dir() / "settings.json"

    def _read_settings(self) -> dict[str, Any]:
        return load_settings()

    def _write_settings(self, payload: dict[str, Any]) -> None:
        save_settings(payload)

    def _serve_events(self) -> None:
        client = self.server.hub.subscribe()
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self.wfile.write(b"retry: 1000\n\n")
            self.wfile.flush()
            while True:
                try:
                    message = client.get(timeout=15.0)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                data = json.dumps(message, ensure_ascii=False)
                self.wfile.write(f"data: {data}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.server.hub.unsubscribe(client)

    def _send_file(self, candidate: Path) -> None:
        data = candidate.read_bytes()
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if candidate.suffix == ".js":
            content_type = "text/javascript"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _serve_static(self, path: str) -> None:
        root = self.server.renderer_dir.resolve()
        index = root / "index.html"
        if not index.is_file():
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {
                    "error": "renderer not built",
                    "hint": "run: ./scripts/build_renderer.sh",
                    "expected": str(index),
                },
            )
            return
        relative = unquote(path).lstrip("/") or "index.html"
        candidate = (root / relative).resolve()
        if root not in candidate.parents and candidate != root:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
            return
        if not candidate.is_file():
            candidate = index
        self._send_file(candidate)

    def _serve_lang(self, path: str) -> None:
        root = lang_dir().resolve()
        relative = unquote(path).lstrip("/")
        candidate = (root / relative).resolve()
        if root not in candidate.parents and candidate != root:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
            return
        if not candidate.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "translation not found"})
            return
        self._send_file(candidate)


def write_runtime_info(runtime_dir: Path, payload: dict[str, Any]) -> Path:
    path = runtime_dir / "backend.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MindSportsStudio logic backend")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--runtime-dir", type=Path, default=None)
    parser.add_argument("--renderer-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    runtime_dir = ensure_runtime_dir(args.runtime_dir)
    renderer_dir = args.renderer_dir or renderer_dist_dir()
    service = default_service()
    hub = EventHub()
    chess_game = service.games.get("chess")
    if chess_game is not None and hasattr(chess_game, "set_event_sink"):

        def _on_chess_event(event: str, payload: Any) -> None:
            if event == "session_updated" and isinstance(payload, dict):
                hub.publish(
                    event,
                    {
                        "session_id": payload.get("session_id"),
                        "game_id": "chess",
                        "state": payload,
                    },
                )
            else:
                hub.publish(event, payload)

        chess_game.set_event_sink(_on_chess_event)
    server = BackendHTTPServer(
        (args.host, args.port),
        service=service,
        hub=hub,
        renderer_dir=renderer_dir,
        runtime_dir=runtime_dir,
    )
    port = server.server_address[1]
    base_url = f"http://{args.host}:{port}"
    info_path = write_runtime_info(
        runtime_dir,
        {"pid": os.getpid(), "host": args.host, "port": port, "url": base_url},
    )

    stopping = threading.Event()

    def request_shutdown(signum: int, _frame: Any) -> None:
        if stopping.is_set():
            return
        stopping.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, request_shutdown)
    signal.signal(signal.SIGINT, request_shutdown)

    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        for session_id in list(getattr(service, "sessions", {})):
            service.close_session(session_id)
        server.server_close()
        try:
            if info_path.exists():
                current = json.loads(info_path.read_text(encoding="utf-8"))
                if current.get("pid") == os.getpid():
                    info_path.unlink()
        except (OSError, ValueError):
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
