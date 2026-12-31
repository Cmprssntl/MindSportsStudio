"""Small loopback HTTP helpers shared by boot/frontend."""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from typing import Any


def allocate_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def get_json(url: str, timeout: float = 2.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def backend_healthy(base_url: str, timeout: float = 1.0) -> bool:
    try:
        payload = get_json(base_url.rstrip("/") + "/api/health", timeout=timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return False
    return isinstance(payload, dict) and payload.get("status") == "ok"


def cdp_targets(cdp_url: str, timeout: float = 1.0) -> list[dict[str, Any]]:
    try:
        payload = get_json(cdp_url.rstrip("/") + "/json/list", timeout=timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return []
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


def find_page_target(targets: list[dict[str, Any]], app_url: str) -> dict[str, Any] | None:
    """Pick the renderer page target; tolerate trailing-slash differences."""
    normalized = app_url.rstrip("/")
    for target in targets:
        if target.get("type") not in (None, "page"):
            continue
        url = str(target.get("url", ""))
        if url.rstrip("/") == normalized or url.startswith(normalized + "/") or url.startswith(normalized + "?"):
            return target
    return None
