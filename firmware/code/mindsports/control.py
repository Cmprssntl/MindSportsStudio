"""Loopback HTTP JSON control API (plus file-queue fallback) for the daemon."""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import paths
from .ota import service as ota_service


class DaemonControlServer:
    def __init__(
        self,
        runtime_dir: Path,
        status_provider: Callable[[], dict[str, Any]],
        actions: dict[str, Callable[[dict[str, Any]], Any]] | None = None,
    ) -> None:
        self.runtime_dir = Path(runtime_dir)
        self.status_provider = status_provider
        self.actions = {
            "update/check": self._action_check,
            "update/install": self._action_install,
            "update/status": lambda payload: ota_service.read_update_status(),
            "status": lambda payload: self.status_provider(),
        }
        if actions:
            self.actions.update(actions)
        self.token = secrets.token_hex(24)
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._file_thread: threading.Thread | None = None
        self.url = ""

    # -- actions ---------------------------------------------------------
    def _action_check(self, payload: dict[str, Any]) -> Any:
        manual = bool(payload.get("manual", True))
        return ota_service.check_for_update(manual=manual)

    def _action_install(self, payload: dict[str, Any]) -> Any:
        return ota_service.install_update(
            target_version=payload.get("target_version") or None,
            confirm_overwrite=bool(payload.get("confirm_overwrite", False)),
        )

    def dispatch(self, action: str, payload: dict[str, Any] | None = None) -> Any:
        handler = self.actions.get(action)
        if handler is None:
            raise KeyError(f"unknown action: {action}")
        return handler(payload or {})

    # -- http server -----------------------------------------------------
    def start(self) -> "DaemonControlServer":
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                if os.environ.get("MINDSPORTS_VERBOSE"):
                    super().log_message(format, *args)

            def _send_json(self, status: int, payload: Any) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self) -> bool:
                token = self.headers.get("X-MindSports-Token", "")
                if token != outer.token:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
                    return False
                return True

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or "0")
                if length > 1024 * 1024:
                    raise ValueError("request body too large")
                raw = self.rfile.read(length) if length else b"{}"
                value = json.loads(raw.decode("utf-8"))
                return value if isinstance(value, dict) else {}

            def do_GET(self) -> None:  # noqa: N802
                if not self._authorized():
                    return
                path = urlparse(self.path).path.rstrip("/") or "/"
                try:
                    if path == "/status":
                        result = outer.status_provider()
                    elif path == "/update/status":
                        result = ota_service.read_update_status()
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                        return
                    self._send_json(HTTPStatus.OK, result)
                except Exception as exc:  # noqa: BLE001
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

            def do_POST(self) -> None:  # noqa: N802
                if not self._authorized():
                    return
                path = urlparse(self.path).path.strip("/")
                action = {
                    "update/check": "update/check",
                    "update/install": "update/install",
                }.get(path)
                if action is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                    return
                try:
                    payload = self._read_json()
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                try:
                    result = outer.dispatch(action, payload)
                    self._send_json(HTTPStatus.OK, result)
                except Exception as exc:  # noqa: BLE001
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, name="daemon-control", daemon=True
        )
        self.thread.start()
        self._write_info()
        self._file_thread = threading.Thread(
            target=self._file_queue_loop, name="daemon-control-files", daemon=True
        )
        self._file_thread.start()
        return self

    def _write_info(self) -> None:
        payload = {
            "pid": os.getpid(),
            "url": self.url,
            "token": self.token,
            "started_at": time.time(),
        }
        path = self.runtime_dir / "daemon.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def stop(self) -> None:
        self._stop.set()
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:  # noqa: BLE001
                pass
            self.httpd = None
        try:
            (self.runtime_dir / "daemon.json").unlink()
        except FileNotFoundError:
            pass

    # -- file queue fallback --------------------------------------------
    def _file_queue_loop(self) -> None:
        base = self.runtime_dir / "control"
        requests_dir = base / "requests"
        responses_dir = base / "responses"
        while not self._stop.is_set():
            try:
                requests_dir.mkdir(parents=True, exist_ok=True)
                responses_dir.mkdir(parents=True, exist_ok=True)
                for request_path in sorted(requests_dir.glob("*.json")):
                    try:
                        payload = json.loads(request_path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        request_path.unlink(missing_ok=True)
                        continue
                    request_id = str(payload.get("id") or request_path.stem)
                    action = str(payload.get("action") or "status")
                    try:
                        result = self.dispatch(action, payload.get("payload") or {})
                        response = {"id": request_id, "ok": True, "result": result}
                    except Exception as exc:  # noqa: BLE001
                        response = {"id": request_id, "ok": False, "error": str(exc)}
                    tmp = responses_dir / f"{request_id}.json.tmp"
                    tmp.write_text(json.dumps(response, ensure_ascii=False), encoding="utf-8")
                    tmp.replace(responses_dir / f"{request_id}.json")
                    request_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._stop.wait(0.2)


def request_daemon(
    runtime_dir: Path,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Call the daemon control API from backend/UI layer."""
    info_path = Path(runtime_dir) / "daemon.json"
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError("daemon control endpoint is not available") from exc
    url = str(info.get("url") or "").rstrip("/") + path
    token = str(info.get("token") or "")
    data = None
    headers = {"X-MindSports-Token": token}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict) and parsed.get("error"):
                raise RuntimeError(str(parsed["error"])) from exc
        except ValueError:
            pass
        raise RuntimeError(body or f"daemon control HTTP {exc.code}") from exc
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"daemon control request failed: {exc}") from exc
