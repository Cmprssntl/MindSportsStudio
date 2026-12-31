"""Persistent bin/ state files and A/B firmware slot management."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from .. import paths

DEFAULT_VERSION = "v1.0"
_SKIP_DIRS = {"__pycache__"}
_TEMP_SUFFIXES = (".tmp", ".pyc")


# ---------------------------------------------------------------------------
# low-level JSON state helpers
# ---------------------------------------------------------------------------


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def read_json_file(path: Path, default: Any = None) -> Any:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return payload


def _bin_path(name: str) -> Path:
    return paths.bin_dir() / name


def firmware_hash_path() -> Path:
    return _bin_path("firmware.hash")


def modified_path() -> Path:
    return _bin_path("modified")


def pending_path() -> Path:
    return _bin_path("pending.json")


def partition_path() -> Path:
    return _bin_path("partition.json")


def version_info_path() -> Path:
    return _bin_path("version.json")


def daemon_lock_path() -> Path:
    return _bin_path("daemon.lock")


def installer_lock_path() -> Path:
    return _bin_path("installer.lock")


def read_firmware_hash() -> str | None:
    payload = read_json_file(firmware_hash_path())
    if isinstance(payload, dict):
        value = payload.get("hash")
        if isinstance(value, str) and value:
            return value
    return None


def write_firmware_hash(value: str) -> None:
    atomic_write_json(firmware_hash_path(), {"hash": str(value)})


def read_modified() -> bool:
    payload = read_json_file(modified_path())
    if isinstance(payload, dict):
        return bool(payload.get("modified"))
    return False


def write_modified(value: bool) -> None:
    atomic_write_json(modified_path(), {"modified": bool(value)})


def read_pending() -> dict[str, Any] | None:
    payload = read_json_file(pending_path())
    return payload if isinstance(payload, dict) and payload else None


def write_pending(payload: dict[str, Any]) -> None:
    atomic_write_json(pending_path(), payload)


def clear_pending() -> None:
    try:
        pending_path().unlink()
    except FileNotFoundError:
        pass


def read_partition() -> dict[str, Any]:
    payload = read_json_file(partition_path())
    if isinstance(payload, dict) and payload.get("active_slot") in {"A", "B"}:
        return payload
    return {"active_slot": "A"}


def write_partition(payload: dict[str, Any]) -> None:
    atomic_write_json(partition_path(), payload)


def active_slot() -> str:
    slot = read_partition().get("active_slot", "A")
    return "B" if slot == "B" else "A"


def inactive_slot() -> str:
    return "B" if active_slot() == "A" else "A"


def other_slot(slot: str) -> str:
    return "B" if slot == "A" else "A"


def read_version_info() -> dict[str, Any]:
    payload = read_json_file(version_info_path())
    if not isinstance(payload, dict):
        payload = {}
    payload.setdefault("current_version", DEFAULT_VERSION)
    releases = payload.get("releases")
    if not isinstance(releases, list):
        payload["releases"] = []
    payload.setdefault("fetched_at", None)
    return payload


def write_version_info(payload: dict[str, Any]) -> None:
    atomic_write_json(version_info_path(), payload)


def current_version() -> str:
    return str(read_version_info().get("current_version") or DEFAULT_VERSION)


def slot_dir(slot: str) -> Path:
    slot_upper = "B" if str(slot).upper() == "B" else "A"
    return paths.firmware_root() / slot_upper


# ---------------------------------------------------------------------------
# hashing and cloning
# ---------------------------------------------------------------------------


def _ignored_path(path: Path) -> bool:
    if any(part in _SKIP_DIRS for part in path.parts):
        return True
    name = path.name
    return any(name.endswith(suffix) for suffix in _TEMP_SUFFIXES)


def compute_tree_hash(directory: Path) -> str:
    """Deterministic SHA-256 tree hash of a firmware partition."""
    root = Path(directory)
    if not root.is_dir():
        raise FileNotFoundError(f"firmware directory missing: {root}")
    digest = hashlib.sha256()
    entries: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name not in _SKIP_DIRS)
        base = Path(dirpath)
        for name in sorted(filenames):
            entries.append(base / name)
        # os.walk puts directory symlinks in dirnames; handle them as entries.
        for name in list(dirnames):
            candidate = base / name
            if candidate.is_symlink():
                entries.append(candidate)
                dirnames.remove(name)
    entries.sort(key=lambda p: p.relative_to(root).as_posix())
    for path in entries:
        rel = path.relative_to(root).as_posix()
        if _ignored_path(path.relative_to(root)):
            continue
        encoded = rel.encode("utf-8")
        if path.is_symlink():
            target = os.readlink(path)
            digest.update(b"L\0" + encoded + b"\0" + target.encode("utf-8") + b"\0")
        elif path.is_file():
            digest.update(b"F\0" + encoded + b"\0")
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            digest.update(b"\0")
    return digest.hexdigest()


def clone_slot(source: str | Path, destination: str | Path) -> None:
    src = Path(source)
    dst = Path(destination)
    if src.resolve() == dst.resolve():
        raise ValueError("source and destination firmware slots are the same")
    if not src.is_dir():
        raise FileNotFoundError(f"source firmware slot missing: {src}")
    if dst.exists() or dst.is_symlink():
        if dst.is_symlink() or dst.is_file():
            dst.unlink()
        else:
            shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        symlinks=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.tmp"),
    )


def replace_slot_with_tree(tree: Path, destination: Path) -> None:
    """Wipe destination slot and copy a package firmware/ payload as its root."""
    if destination.exists() or destination.is_symlink():
        if destination.is_symlink() or destination.is_file():
            destination.unlink()
        else:
            shutil.rmtree(destination)
    if tree.is_dir():
        shutil.copytree(tree, destination, symlinks=True)
    else:
        destination.mkdir(parents=True, exist_ok=True)


def ensure_initialized(initial_version: str | None = None) -> None:
    """Create bin state + A/B slots from the repo payload on first run."""
    payload_code = paths.payload_code_dir()
    payload_resources = paths.payload_resources_dir()
    slots = [slot_dir("A"), slot_dir("B")]
    need_seed = (
        not partition_path().is_file()
        or not all((slot / "code").is_dir() for slot in slots)
    )
    if need_seed:
        if not payload_code.is_dir():
            raise RuntimeError(
                f"firmware payload missing: expected {payload_code} "
                "(source checkout or distribution payload)"
            )
        for slot in slots:
            if slot.exists():
                shutil.rmtree(slot)
            slot.mkdir(parents=True, exist_ok=True)
            shutil.copytree(
                payload_code,
                slot / "code",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.tmp"),
            )
            if payload_resources.is_dir():
                shutil.copytree(
                    payload_resources,
                    slot / "resources",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.tmp"),
                )
            else:
                (slot / "resources").mkdir(parents=True, exist_ok=True)
        if not partition_path().is_file():
            write_partition({"active_slot": "A"})
        active = active_slot()
        write_firmware_hash(compute_tree_hash(slot_dir(active)))
        if not modified_path().is_file():
            write_modified(False)
        info = read_version_info()
        if not version_info_path().is_file():
            info["current_version"] = (
                initial_version
                or os.environ.get("MINDSPORTS_INITIAL_VERSION", "").strip()
                or DEFAULT_VERSION
            )
            info["releases"] = []
            info["fetched_at"] = None
            write_version_info(info)
    else:
        # Make sure the remaining state files exist on partially initialized roots.
        if not firmware_hash_path().is_file():
            write_firmware_hash(compute_tree_hash(slot_dir(active_slot())))
        if not modified_path().is_file():
            write_modified(False)
        if not version_info_path().is_file():
            write_version_info(
                {
                    "current_version": initial_version
                    or os.environ.get("MINDSPORTS_INITIAL_VERSION", "").strip()
                    or DEFAULT_VERSION,
                    "releases": [],
                    "fetched_at": None,
                }
            )


def relative_to_root(path: Path) -> str:
    try:
        return path.resolve().relative_to(paths.app_root().resolve()).as_posix()
    except ValueError:
        return str(path)


def resolve_from_root(rel: str) -> Path:
    candidate = Path(rel)
    if candidate.is_absolute():
        return candidate
    return paths.app_root() / candidate


def now_timestamp() -> float:
    return time.time()
