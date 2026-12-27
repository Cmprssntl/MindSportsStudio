#!/usr/bin/env python3
"""Minimal fake Chromium kernel for integration tests.

Serves the CDP `/json/list` endpoint on --remote-debugging-port and stays
alive until SIGTERM or an optional test-triggered exit.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    app_url = ""
    port = 0

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/json/list" or self.path == "/json":
            payload = [
                {
                    "id": "fake-page",
                    "type": "page",
                    "title": "MindSportsStudio",
                    "url": self.app_url,
                    "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/devtools/page/fake-page",
                }
            ]
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


def main() -> int:
    app_url = ""
    port = 0
    args = iter(sys.argv[1:])
    for arg in args:
        if arg.startswith("--app="):
            app_url = arg.split("=", 1)[1]
        elif arg.startswith("--remote-debugging-port="):
            port = int(arg.split("=", 1)[1])
    if not port:
        sys.stderr.write("fake_chromium: missing --remote-debugging-port\n")
        return 2

    Handler.app_url = app_url
    Handler.port = port
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    fail_after = float(os.environ.get("FAKE_CHROMIUM_FAIL_AFTER", "0") or "0")
    exit_after = float(os.environ.get("FAKE_CHROMIUM_EXIT_AFTER", "0") or "0")
    start = time.monotonic()
    while not stop.is_set():
        elapsed = time.monotonic() - start
        if fail_after and elapsed >= fail_after:
            code = int(os.environ.get("FAKE_CHROMIUM_FAIL_CODE", "7"))
            os._exit(code)
        if exit_after and elapsed >= exit_after:
            code = int(os.environ.get("FAKE_CHROMIUM_EXIT_CODE", "0"))
            os._exit(code)
        time.sleep(0.05)
    server.shutdown()
    server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
