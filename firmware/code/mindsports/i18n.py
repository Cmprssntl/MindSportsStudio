"""Backend translation helper backed by editable ``data/lang/*.json`` files.

The renderer receives its translations over ``GET /lang/<locale>.json``; the
logic layer, daemon and OTA popups read the same Chinese catalogue directly.
Keys live under the ``backend`` namespace so translators can proofread all
runtime messages in one file.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .paths import app_root, lang_dir

_LOCALE = "zh-Hans"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def _candidate_paths() -> list[Path]:
    paths: list[Path] = [lang_dir() / f"{_LOCALE}.json"]
    # Fallback to the distribution payload when tests point MINDSPORTS_ROOT at
    # an isolated temporary directory without data/lang.
    paths.append(app_root() / "data" / "lang" / f"{_LOCALE}.json")
    return paths


def _load_catalogue() -> dict[str, Any]:
    path = next((item for item in _candidate_paths() if item.is_file()), None)
    if path is None:
        return {}
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    cached = _cache.get(str(path))
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return cached[1] if cached else {}
    if not isinstance(payload, dict):
        return {}
    _cache[str(path)] = (mtime, payload)
    return payload


def _lookup(key: str) -> str | None:
    current: Any = _load_catalogue()
    for part in key.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current if isinstance(current, str) else None


def tr(key: str, **params: object) -> str:
    """Return a translated backend message, falling back to the key itself."""
    template = _lookup(f"backend.{key}")
    if template is None:
        return key
    if not params:
        return template

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        value = params.get(name)
        return match.group(0) if value is None else str(value)

    return _PLACEHOLDER.sub(replace, template)
