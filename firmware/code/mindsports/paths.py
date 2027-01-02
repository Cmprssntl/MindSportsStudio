"""Central path layout for the A/B firmware distribution and runtime state.

Distribution layout (``MINDSPORTS_ROOT`` / repository root):

    bin/        daemon launcher + persistent state files (lock, hashes, pending)
    lib/        large, rarely-changing external packages (Python runtime,
                Chromium, engines) plus license notices for shipped assets
    firmware/   single firmware payload in the repo:
                  code/       boot.py + first-party Python code
                  resources/  built renderer bundle, images, audio assets/icons
                at runtime firmware/A and firmware/B are the two slots
    data/       user data and editable language files (data/lang/)
    tmp/        runtime logs/JSON/profile (tmp/runtime) and OTA txns (tmp/ota)
    tests/      developer test suite
    scripts/    build/packaging helpers

Every module resolves locations through this file; never hard-code relative
paths or home-directory paths.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path


APP_NAME = "MindSportsStudio"


def app_root() -> Path:
    """Return the distribution root (env override, else nearest root marker)."""
    override = os.environ.get("MINDSPORTS_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    # PyInstaller/frozen daemon executables keep modules in a temporary or
    # internal directory; locate the root from the real executable instead.
    if getattr(sys, "frozen", False):
        start = Path(sys.executable).resolve().parent
        for candidate in (start, *start.parents):
            if (candidate / "firmware").is_dir() and (candidate / "bin").is_dir():
                return candidate
    here = Path(__file__).resolve()
    for candidate in here.parents:
        if (candidate / "firmware").is_dir() and (candidate / "bin").is_dir():
            return candidate
    # Fallback for unusual layouts: locate by the firmware/code or firmware/<slot>/code depth.
    return here.parents[3] if len(here.parents) > 3 else here.parent


def firmware_root() -> Path:
    return app_root() / "firmware"


def payload_code_dir() -> Path:
    """Repository single firmware payload code directory."""
    return firmware_root() / "code"


def payload_resources_dir() -> Path:
    """Repository single firmware payload resources directory."""
    return firmware_root() / "resources"


def current_firmware_dir() -> Path:
    """Firmware directory that owns the running Python modules.

    In the repository this is ``<root>/firmware`` (payload code/resources); in
    an installed distribution it is ``<root>/firmware/A`` or ``.../B``.
    """
    if getattr(sys, "frozen", False):
        return firmware_root()
    return Path(__file__).resolve().parents[2]


def code_dir() -> Path:
    """Directory containing the running mindsports package (on PYTHONPATH)."""
    return Path(__file__).resolve().parents[1]


def resources_dir() -> Path:
    return current_firmware_dir() / "resources"


def renderer_dist_dir() -> Path:
    """Built TypeScript/HTML runtime assets."""
    return resources_dir() / "renderer"


def lib_dir() -> Path:
    """Bundled Python runtime / Chromium / engines and other external packages."""
    return app_root() / "lib"


def vendor_dir() -> Path:
    """Legacy alias: external packages live under ``lib/``."""
    return lib_dir()


def bundled_browser_root() -> Path:
    return lib_dir() / "chrome-headless-shell"


def bundled_stockfish_dir() -> Path:
    return lib_dir() / "stockfish"


def bundled_sounds_dir() -> Path:
    """Open-source board sound effects shipped with the firmware payload."""
    return resources_dir() / "audio" / "sfx"


def bundled_speech_dir() -> Path:
    """Bundled eSpeak NG binary, shared library and voice data in firmware."""
    return resources_dir() / "audio" / "espeak-ng"


def bin_dir() -> Path:
    """Persistent daemon/OTA state directory (``bin/`` by default)."""
    override = os.environ.get("MINDSPORTS_STATE_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return app_root() / "bin"


def tmp_dir() -> Path:
    override = os.environ.get("MINDSPORTS_TMP_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return app_root() / "tmp"


def ota_dir() -> Path:
    return tmp_dir() / "ota"


def ensure_ota_dir() -> Path:
    directory = ota_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _os_data_base() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def default_data_dir() -> Path:
    """Writable user data directory.

    Source distributions are portable: prefer ``<root>/data`` when the
    distribution folder is writable, otherwise fall back to the OS user data
    directory. ``MINDSPORTS_DATA_DIR`` always overrides.
    """
    override = os.environ.get("MINDSPORTS_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    local = app_root() / "data"
    probe = local if local.exists() else app_root()
    if os.access(probe, os.W_OK):
        return local
    return _os_data_base() / APP_NAME


def data_dir() -> Path:
    return default_data_dir()


def ensure_data_dir(path: Path | None = None) -> Path:
    directory = path or default_data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def lang_dir() -> Path:
    """Editable translation files: ``<data>/lang`` (fallback to payload data)."""
    override = os.environ.get("MINDSPORTS_LANG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    candidate = default_data_dir() / "lang"
    if candidate.is_dir():
        return candidate
    return app_root() / "data" / "lang"


def engines_dir() -> Path:
    return default_data_dir() / "engines"


def default_runtime_dir() -> Path:
    """Lock files, process JSON, logs and Chromium profile live under tmp/runtime."""
    override = os.environ.get("MINDSPORTS_RUNTIME_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return tmp_dir() / "runtime"


def ensure_runtime_dir(path: Path | None = None) -> Path:
    directory = path or default_runtime_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def ensure_tmp_dir() -> Path:
    directory = tmp_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def log_path(runtime_dir: Path, name: str) -> Path:
    return runtime_dir / f"{name}.log"


def python_executable() -> str:
    """Interpreter used to launch firmware/child Python processes.

    Preference: ``MINDSPORTS_PYTHON`` override -> bundled ``lib/python`` ->
    current interpreter / PATH.
    """
    override = os.environ.get("MINDSPORTS_PYTHON", "").strip()
    if override:
        return override
    lib = lib_dir()
    for candidate in (
        lib / "python" / "bin" / "python3",
        lib / "python" / "bin" / "python",
        lib / "python" / "python3",
        lib / "python" / "python",
        lib / "python" / "python.exe",
    ):
        if candidate.is_file() and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
            return str(candidate)
    if not getattr(sys, "frozen", False):
        return sys.executable
    for name in ("python3", "python"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError(
        "Python 3 was not found; set MINDSPORTS_PYTHON to the interpreter path"
    )


def runtime_environment(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for child processes so firmware code stays importable."""
    env = dict(os.environ if base is None else base)
    root = app_root()
    env["MINDSPORTS_ROOT"] = str(root)
    env["MINDSPORTS_FIRMWARE_DIR"] = str(current_firmware_dir())
    env["MINDSPORTS_LIB_DIR"] = str(lib_dir())
    env["MINDSPORTS_TMP_DIR"] = str(tmp_dir())
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    code = str(code_dir())
    parts = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
    if code not in parts:
        parts.insert(0, code)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env
