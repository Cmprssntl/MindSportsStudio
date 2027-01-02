"""Backend translation helper backed by editable ``data/lang/*.json`` files.

The renderer receives its translations over ``GET /lang/<locale>.json``; the
logic layer, daemon and OTA popups read the same catalogues directly and follow
``data/settings.json``'s ``ui_language`` selection. Keys live under the
``backend`` namespace so translators can proofread all runtime messages in one
file. Blank strings are intentional (no text), not missing translations.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .paths import app_root, data_dir, lang_dir

_DEFAULT_LOCALE = "zh-Hans"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_settings_cache: tuple[str, float, str] | None = None


def _candidate_paths(locale: str) -> list[Path]:
    paths: list[Path] = [lang_dir() / f"{locale}.json"]
    # Fallback to the distribution payload when tests point MINDSPORTS_ROOT at
    # an isolated temporary directory without data/lang.
    paths.append(app_root() / "data" / "lang" / f"{locale}.json")
    return paths


def _catalogue_path(locale: str) -> Path | None:
    return next((item for item in _candidate_paths(locale) if item.is_file()), None)


def _load_catalogue(locale: str) -> dict[str, Any]:
    path = _catalogue_path(locale)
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


def _configured_locale() -> str:
    """Return ``ui_language`` from settings.json, or the zh-Hans default."""
    global _settings_cache
    path = data_dir() / "settings.json"
    key = str(path)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return _DEFAULT_LOCALE
    if _settings_cache and _settings_cache[0] == key and _settings_cache[1] == mtime:
        return _settings_cache[2]
    locale = _DEFAULT_LOCALE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = None
    if isinstance(payload, dict):
        candidate = str(payload.get("ui_language") or "").strip()
        if candidate and candidate != _DEFAULT_LOCALE and _catalogue_path(candidate):
            locale = candidate
    _settings_cache = (key, mtime, locale)
    return locale


def _lookup(locale: str, key: str) -> str | None:
    current: Any = _load_catalogue(locale)
    for part in key.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current if isinstance(current, str) else None


def tr(key: str, **params: object) -> str:
    """Return a translated backend message, falling back to zh-Hans/the key."""
    locale = _configured_locale()
    full_key = f"backend.{key}"
    template = _lookup(locale, full_key)
    if template is None and locale != _DEFAULT_LOCALE:
        template = _lookup(_DEFAULT_LOCALE, full_key)
    if template is None:
        return key
    if not params:
        return template

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        value = params.get(name)
        return match.group(0) if value is None else str(value)

    return _PLACEHOLDER.sub(replace, template)
