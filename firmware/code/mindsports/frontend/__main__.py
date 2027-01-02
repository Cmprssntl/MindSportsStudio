"""Python frontend process (user layer).

Connects to the running Chromium kernel via CDP. When the kernel is the
bundled headless shell it also opens a Tk window showing the live screencast
and forwards mouse/keyboard input to Chromium; otherwise it only monitors the
renderer target (e.g. a full Chromium `--app` window already displays itself).
"""

from __future__ import annotations

import argparse
import os
import signal
import threading
import time
from pathlib import Path

from ..events import emit
from ..net import backend_healthy, cdp_targets, find_page_target


def _run_window(args: argparse.Namespace, target: dict, stop_event: threading.Event) -> int:
    try:
        from .window import run_window
    except ImportError as exc:
        emit("error", component="frontend", message=f"frontend window unavailable: {exc}")
        return 1

    ready_sent = False

    def on_ready() -> None:
        nonlocal ready_sent
        ready_sent = True
        emit(
            "ready",
            target_id=target.get("id"),
            target_url=target.get("url"),
            window=True,
        )

    try:
        code, error = run_window(
            args.backend_url, target, stop_event, on_ready, args.runtime_dir
        )
    except Exception as exc:  # noqa: BLE001 - report startup failure to boot/daemon
        emit("error", component="frontend", message=f"frontend window failed: {exc}")
        return 1
    if not ready_sent:
        emit("error", component="frontend", message="frontend window did not become ready")
        return 1
    if error:
        emit("error", component="frontend", message=error)
        return code or 1
    return code


def _run_monitor(args: argparse.Namespace, target: dict | None, stop_event: threading.Event) -> int:
    emit(
        "ready",
        target_id=target.get("id") if target else None,
        target_url=target.get("url") if target else None,
    )
    backend_failures = 0
    while not stop_event.is_set():
        if args.runtime_dir is not None:
            try:
                if (args.runtime_dir / "exit.request").exists():
                    return 0
            except OSError:
                pass
        if not backend_healthy(args.backend_url, timeout=1.0):
            backend_failures += 1
            if backend_failures >= 5:
                emit("error", component="frontend", message="backend stopped responding")
                return 1
        else:
            backend_failures = 0
        if not args.no_cdp:
            targets = cdp_targets(args.cdp_url)
            if find_page_target(targets, args.backend_url) is None:
                # Chromium window/target closed by the user: normal shutdown.
                return 0
        time.sleep(args.poll_interval)
    return 0


def run_frontend(args: argparse.Namespace) -> int:
    stop_event = threading.Event()

    def handle_signal(_signum: int, _frame: object) -> None:
        stop_event.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    if not backend_healthy(args.backend_url, timeout=2.0):
        emit("error", component="frontend", message="backend is not reachable")
        return 1

    target = None
    if not args.no_cdp:
        deadline = time.monotonic() + args.ready_timeout
        while time.monotonic() < deadline and not stop_event.is_set():
            target = find_page_target(cdp_targets(args.cdp_url), args.backend_url)
            if target is not None:
                break
            stop_event.wait(0.1)
        if target is None:
            emit("error", component="frontend", message="Chromium renderer target not found")
            return 1

    show_window = (
        args.show_window
        and not args.no_cdp
        and not os.environ.get("MINDSPORTS_NO_FRONTEND_WINDOW")
    )
    if show_window and target is not None:
        return _run_window(args, target, stop_event)
    return _run_monitor(args, target, stop_event)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MindSportsStudio Python frontend")
    parser.add_argument("--backend-url", required=True)
    parser.add_argument("--cdp-url", default="")
    parser.add_argument("--no-cdp", action="store_true")
    parser.add_argument("--show-window", action="store_true")
    parser.add_argument("--runtime-dir", type=Path, default=None)
    parser.add_argument("--ready-timeout", type=float, default=10.0)
    parser.add_argument("--poll-interval", type=float, default=0.5)
    args = parser.parse_args(argv)
    return run_frontend(args)


if __name__ == "__main__":
    raise SystemExit(main())
