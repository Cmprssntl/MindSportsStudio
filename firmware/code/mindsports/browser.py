"""Chromium kernel discovery, bundled headless shell, launch args and CDP checks."""

from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .net import cdp_targets, find_page_target
from .paths import bundled_browser_root
from .proc import silent_subprocess_kwargs


# Debian 12 (bookworm) chromium-headless-shell package build shipped in
# lib/chrome-headless-shell/linux64 (see its README/licenses). Windows uses
# the matching Chrome for Testing headless shell in .../win64.
CHROME_HEADLESS_SHELL_VERSION = "156.0.8078.159-1~deb12u1"
CHROME_HEADLESS_SHELL_WINDOWS_VERSION = "156.0.8078.80"

_LINUX_PLATFORMS = {
    "x86_64": "linux64",
    "amd64": "linux64",
}
_WINDOWS_PLATFORMS = {
    "x86_64": "win64",
    "amd64": "win64",
    "arm64": "win64",
}


def bundled_platform_key() -> str | None:
    """Return the vendor platform directory for this host, if one is bundled."""
    machine = platform.machine().lower()
    if sys.platform.startswith("linux"):
        return _LINUX_PLATFORMS.get(machine)
    if sys.platform == "win32":
        return _WINDOWS_PLATFORMS.get(machine)
    return None


def bundled_browser_version(platform_key: str | None = None) -> str:
    key = platform_key or bundled_platform_key()
    if key == "win64":
        return CHROME_HEADLESS_SHELL_WINDOWS_VERSION
    return CHROME_HEADLESS_SHELL_VERSION


def browser_binary_names() -> tuple[str, ...]:
    if sys.platform == "win32":
        return ("chrome-headless-shell.exe",)
    return ("chromium-headless-shell", "chrome-headless-shell")


def browser_binary_name() -> str:
    return browser_binary_names()[0]


def bundled_browser_path(root: Path | None = None) -> Path | None:
    """Path to the project-bundled headless Chromium shell, if installed."""
    platform_key = bundled_platform_key()
    if platform_key is None:
        return None
    if root is None:
        base = bundled_browser_root() / platform_key
    else:
        base = Path(root) / "lib" / "chrome-headless-shell" / platform_key
    for name in browser_binary_names():
        binary = base / name
        if not binary.is_file():
            continue
        if sys.platform != "win32" and not os.access(binary, os.X_OK):
            continue
        return binary
    return None


def is_headless_shell(path: str | Path) -> bool:
    name = Path(path).name.lower()
    return "chrome-headless-shell" in name or "chromium-headless-shell" in name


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


def chromium_environment(
    chromium: str | Path, base: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Environment for launching Chromium, including bundled runtime libraries."""
    environment = dict(os.environ if base is None else base)
    # Chromium helpers inherit this; keeps the profile/state inside runtime dir.
    environment.setdefault("MINDSPORTS_CHROMIUM_ACTIVE", "1")
    if sys.platform != "win32":
        binary_dir = str(Path(chromium).expanduser().resolve().parent)
        parts = [part for part in environment.get("LD_LIBRARY_PATH", "").split(os.pathsep) if part]
        if binary_dir not in parts:
            parts.insert(0, binary_dir)
        environment["LD_LIBRARY_PATH"] = os.pathsep.join(parts)
    return environment


def launch_chromium(chromium: str, args: list[str], log_path: Path) -> subprocess.Popen[bytes]:
    environment = chromium_environment(chromium)
    with open(log_path, "ab") as log:
        return subprocess.Popen(
            [chromium, *args],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            env=environment,
            **silent_subprocess_kwargs(),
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
