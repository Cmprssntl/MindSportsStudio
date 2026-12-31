"""Minimal stdlib WebSocket + Chrome DevTools Protocol client."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import threading
from typing import Any, Callable
from urllib.parse import urlparse

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class ConnectionClosed(RuntimeError):
    pass


class WebSocket:
    """Tiny RFC 6455 client socket (masked client frames, text messages)."""

    def __init__(self, url: str, timeout: float = 5.0) -> None:
        parsed = urlparse(url)
        if parsed.scheme != "ws":
            raise ValueError(f"unsupported websocket url: {url}")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._buffer = b""
        self._send_lock = threading.Lock()
        self._closed = False
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self._sock.sendall(request.encode("ascii"))
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionClosed("handshake failed: connection closed")
            response += chunk
            if len(response) > 65536:
                raise ConnectionClosed("handshake failed: response too large")
        header, _, rest = response.partition(b"\r\n\r\n")
        self._buffer = rest
        lines = header.decode("latin-1").split("\r\n")
        if not lines or " 101 " not in lines[0]:
            raise ConnectionClosed(f"handshake failed: {lines[0] if lines else 'empty'}")
        expected = base64.b64encode(
            hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        accept = ""
        for line in lines[1:]:
            name, _, value = line.partition(":")
            if name.strip().lower() == "sec-websocket-accept":
                accept = value.strip()
        if accept and accept != expected:
            raise ConnectionClosed("handshake failed: bad accept key")
        self._sock.settimeout(None)

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._closed:
            raise ConnectionClosed("socket closed")
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length <= 0xFFFF:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        with self._send_lock:
            try:
                self._sock.sendall(bytes(header) + masked)
            except OSError as exc:
                raise ConnectionClosed(str(exc)) from exc

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def send_pong(self, payload: bytes) -> None:
        self._send_frame(0xA, payload)

    def close(self) -> None:
        if self._closed:
            return
        try:
            self._send_frame(0x8, b"")
        except (ConnectionClosed, OSError):
            pass
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass

    def _recv_exact(self, count: int) -> bytes:
        while len(self._buffer) < count:
            try:
                chunk = self._sock.recv(max(4096, count - len(self._buffer)))
            except OSError as exc:
                raise ConnectionClosed(str(exc)) from exc
            if not chunk:
                raise ConnectionClosed("connection closed")
            self._buffer += chunk
        data = self._buffer[:count]
        self._buffer = self._buffer[count:]
        return data

    def recv_text(self) -> str:
        fragments: list[bytes] = []
        message_opcode = 0
        while True:
            first, second = self._recv_exact(2)
            fin = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length) if length else b""
            if masked:
                payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
            if opcode == 0x8:
                raise ConnectionClosed("websocket closed by peer")
            if opcode == 0x9:
                self.send_pong(payload)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                message_opcode = opcode
                fragments = [payload]
            elif opcode == 0x0:
                fragments.append(payload)
            else:
                continue
            if fin:
                data = b"".join(fragments)
                if message_opcode == 0x1:
                    return data.decode("utf-8")
                return data.decode("utf-8", "replace")


class CDPClient:
    """Threaded CDP client: request/response plus event callbacks."""

    def __init__(self, ws_url: str) -> None:
        self._ws = WebSocket(ws_url)
        self._lock = threading.Lock()
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._handlers: list[Callable[[str, dict[str, Any]], None]] = []
        self._next_id = 0
        self._closed = threading.Event()
        self._close_error: str | None = None
        self._reader = threading.Thread(target=self._read_loop, name="cdp-reader", daemon=True)
        self._reader.start()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    @property
    def close_error(self) -> str | None:
        return self._close_error

    def add_event_handler(self, handler: Callable[[str, dict[str, Any]], None]) -> None:
        self._handlers.append(handler)

    def _read_loop(self) -> None:
        try:
            while not self._closed.is_set():
                raw = self._ws.recv_text()
                message = json.loads(raw)
                if "id" in message:
                    request_id = message.get("id")
                    with self._lock:
                        entry = self._pending.pop(request_id, None)
                    if entry is not None:
                        event, holder = entry
                        holder.update(message)
                        event.set()
                elif "method" in message:
                    method = str(message["method"])
                    params = message.get("params") or {}
                    for handler in list(self._handlers):
                        try:
                            handler(method, params)
                        except Exception:  # noqa: BLE001 - never kill reader loop
                            pass
        except (ConnectionClosed, OSError, ValueError) as exc:
            self._close_error = str(exc)
        finally:
            self._closed.set()
            with self._lock:
                pending = list(self._pending.values())
                self._pending.clear()
            for event, holder in pending:
                holder["error"] = {"message": "CDP connection closed"}
                event.set()

    def send(self, method: str, params: dict[str, Any] | None = None, timeout: float = 10.0) -> Any:
        if self._closed.is_set():
            raise ConnectionClosed(self._close_error or "CDP connection closed")
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            event = threading.Event()
            holder: dict[str, Any] = {}
            self._pending[request_id] = (event, holder)
        try:
            self._ws.send_text(json.dumps({"id": request_id, "method": method, "params": params or {}}))
        except ConnectionClosed:
            with self._lock:
                self._pending.pop(request_id, None)
            raise
        if not event.wait(timeout):
            with self._lock:
                self._pending.pop(request_id, None)
            raise TimeoutError(f"CDP command timed out: {method}")
        if "error" in holder:
            raise RuntimeError(f"CDP {method} failed: {holder['error']}")
        return holder.get("result", {})

    def post(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Fire a CDP command without waiting for its response (e.g. acks)."""
        if self._closed.is_set():
            return
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
        try:
            self._ws.send_text(json.dumps({"id": request_id, "method": method, "params": params or {}}))
        except (ConnectionClosed, OSError):
            pass

    def close(self) -> None:
        if not self._closed.is_set():
            self._closed.set()
            self._ws.close()
            with self._lock:
                pending = list(self._pending.values())
                self._pending.clear()
            for event, holder in pending:
                holder["error"] = {"message": "CDP connection closed"}
                event.set()
