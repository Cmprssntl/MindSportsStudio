"""Central path layout for source distributions and runtime state.

Distribution layout (``MINDSPORTS_ROOT`` / repository root):

    program/    first-party source code (Python package + TypeScript renderer source)
    resources/  read-only runtime resources (built renderer, chess icons, bundled vendor binaries)
    lang/       editable translation JSON files
    data/       writable user data and runtime state (portable default)
    bin/        packaged launcher artifacts (e.g. compiled daemon executable)
    scripts/    build/install helpers
    tests/      test suite

Every module should resolve locations through this file rather than guessing
parent directories, so moving the distribution folder or pointing
``MINDSPORTS_ROOT`` somewhere else keeps working.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path


APP_NAME = "MindSportsStudio"


def app_root() -> Path:
    """Return the distribution root (env override, else checkout root)."""
    override = os.environ.get("MINDSPORTS_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    # program/mindsports/paths.py -> program/mindsports -> program -> root
    return Path(__file__).resolve().parents[2]


def program_dir() -> Path:
    return app_root() / "program"


def resources_dir() -> Path:
    return app_root() / "resources"


def renderer_dist_dir() -> Path:
    """Built TypeScript/HTML runtime assets."""
    return resources_dir() / "renderer"


def lang_dir() -> Path:
    """User-editable translation files (``lang/<BCP47>.json``)."""
    return app_root() / "lang"


def vendor_dir() -> Path:
    """Bundled third-party binaries (headless browser, bundled engines)."""
    return resources_dir() / "vendor"


def bundled_browser_root() -> Path:
    return vendor_dir() / "chrome-headless-shell"


def bundled_stockfish_dir() -> Path:
    return vendor_dir() / "stockfish"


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


def engines_dir() -> Path:
    return default_data_dir() / "engines"


def default_runtime_dir() -> Path:
    """Lock files, process JSON, logs and Chromium profile live under data/runtime."""
    override = os.environ.get("MINDSPORTS_RUNTIME_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return default_data_dir() / "runtime"


def ensure_runtime_dir(path: Path | None = None) -> Path:
    directory = path or default_runtime_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def log_path(runtime_dir: Path, name: str) -> Path:
    return runtime_dir / f"{name}.log"


def python_executable() -> str:
    """Interpreter used to launch Python child processes from source files."""
    override = os.environ.get("MINDSPORTS_PYTHON", "").strip()
    if override:
        return override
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
    """Environment for child processes so ``program/`` stays importable."""
    env = dict(os.environ if base is None else base)
    root = app_root()
    env["MINDSPORTS_ROOT"] = str(root)
    program = str(program_dir())
    parts = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
    if program not in parts:
        parts.insert(0, program)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env
