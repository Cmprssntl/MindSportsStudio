"""Chromium kernel discovery, bundled headless shell, launch args and CDP checks."""

from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .net import cdp_targets, find_page_target
from .paths import bundled_browser_root


# Pinned Chrome for Testing headless shell version (see scripts/install_browser.py).
CHROME_HEADLESS_SHELL_VERSION = "159.0.8154.112"

# (sys.platform, machine) -> (Chrome-for-Testing platform key, extracted dir name)
_PLATFORM_MAP: dict[tuple[str, str], tuple[str, str]] = {
    ("linux", "x86_64"): ("linux64", "chrome-headless-shell-linux64"),
    ("linux", "amd64"): ("linux64", "chrome-headless-shell-linux64"),
    ("linux", "aarch64"): ("linux-arm64", "chrome-headless-shell-linux-arm64"),
    ("linux", "arm64"): ("linux-arm64", "chrome-headless-shell-linux-arm64"),
    ("darwin", "x86_64"): ("mac-x64", "chrome-headless-shell-mac-x64"),
    ("darwin", "arm64"): ("mac-arm64", "chrome-headless-shell-mac-arm64"),
    ("win32", "amd64"): ("win64", "chrome-headless-shell-win64"),
    ("win32", "x86"): ("win32", "chrome-headless-shell-win32"),
    ("win32", "arm64"): ("win64", "chrome-headless-shell-win64"),
}


def platform_info() -> tuple[str, str] | None:
    """Return (CfT platform key, zip root folder name) for this host."""
    machine = platform.machine().lower()
    return _PLATFORM_MAP.get((sys.platform, machine))


def browser_binary_name() -> str:
    return "chrome-headless-shell.exe" if sys.platform == "win32" else "chrome-headless-shell"


def bundled_browser_path(root: Path | None = None) -> Path | None:
    """Path to the project-bundled headless Chromium shell, if installed."""
    info = platform_info()
    if info is None:
        return None
    platform_key, _ = info
    if root is None:
        base = bundled_browser_root() / platform_key
    else:
        base = Path(root) / "resources" / "vendor" / "chrome-headless-shell" / platform_key
    binary = base / browser_binary_name()
    if not binary.is_file():
        return None
    if sys.platform != "win32" and not os.access(binary, os.X_OK):
        return None
    return binary


def is_headless_shell(path: str | Path) -> bool:
    return "chrome-headless-shell" in Path(path).name.lower()


def find_chromium() -> str | None:
    """Resolve browser precedence: env override -> bundled headless -> system."""
    override = os.environ.get("MINDSPORTS_CHROMIUM", "").strip()
    candidates: list[str] = [override] if override else []
    bundled = bundled_browser_path()
    if bundled is not None:
        candidates.append(str(bundled))
    if sys.platform == "darwin":
        candidates.extend(
            [
                "chromium",
                "google-chrome",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            ]
        )
    elif sys.platform == "win32":  # pragma: no cover - Windows only
        candidates.extend(
            [
                "chromium.exe",
                "chrome.exe",
                "msedge.exe",
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            ]
        )
    else:
        candidates.extend(
            [
                "chromium",
                "chromium-browser",
                "google-chrome",
                "google-chrome-stable",
                "microsoft-edge",
                "microsoft-edge-stable",
            ]
        )
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        if path.is_file() and (sys.platform == "win32" or os.access(path, os.X_OK)):
            return str(path)
        found = shutil.which(candidate)
        if found:
            return found
    return None


def build_chromium_args(
    app_url: str,
    cdp_port: int,
    profile_dir: Path,
    *,
    headless: bool = False,
) -> list[str]:
    common = [
        f"--user-data-dir={profile_dir}",
        f"--remote-debugging-port={cdp_port}",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--disable-dev-shm-usage",
    ]
    if headless:
        # chrome-headless-shell takes the URL positionally and has no window;
        # `--app=` is a full Chromium flag and is ignored there.
        args = [
            app_url,
            *common,
            "--hide-scrollbars",
            "--mute-audio",
            "--window-size=1280,800",
            "--disable-gpu",
            # Ubuntu 23.10+ AppArmor often blocks unprivileged user namespaces,
            # making Chromium's setuid/userns sandbox unusable. The renderer is
            # our trusted loopback app, so disable the sandbox like ChemViz3D.
            "--no-sandbox",
        ]
    else:
        args = [f"--app={app_url}", *common]
    extra = os.environ.get("MINDSPORTS_CHROMIUM_ARGS", "").strip()
    if extra:
        args.extend(extra.split())
    return args


def launch_chromium(chromium: str, args: list[str], log_path: Path) -> subprocess.Popen[bytes]:
    environment = os.environ.copy()
    # Chromium helpers inherit this; keeps the profile/state inside runtime dir.
    environment.setdefault("MINDSPORTS_CHROMIUM_ACTIVE", "1")
    with open(log_path, "ab") as log:
        return subprocess.Popen(
            [chromium, *args],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            env=environment,
        )


def wait_for_cdp(
    cdp_port: int,
    app_url: str,
    *,
    timeout: float = 15.0,
    process: subprocess.Popen[Any] | None = None,
) -> dict[str, Any]:
    cdp_url = f"http://127.0.0.1:{cdp_port}"
    deadline = time.monotonic() + timeout
    last_error = "CDP endpoint not ready"
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"Chromium exited early with code {process.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", cdp_port), timeout=0.3):
                pass
        except OSError as exc:
            last_error = str(exc)
            time.sleep(0.1)
            continue
        targets = cdp_targets(cdp_url, timeout=1.0)
        target = find_page_target(targets, app_url)
        if target is not None:
            return target
        last_error = "renderer page target not found"
        time.sleep(0.1)
    raise TimeoutError(f"Chromium kernel did not become ready: {last_error}")
