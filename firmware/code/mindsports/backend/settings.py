"""Shared read/write access to the user settings file (data/settings.json)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..paths import data_dir


def settings_path() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict[str, Any]:
    path = settings_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return payload


def update_settings(values: dict[str, Any]) -> dict[str, Any]:
    current = load_settings()
    current.update(values)
    return save_settings(current)
