"""High-level OTA service used by the daemon/control API/installer mode."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .. import paths
from ..lock import AlreadyRunning, SingletonLock
from ..proc import silent_subprocess_kwargs
from .package import (
    OtaError,
    _normalize_digest,
    append_log,
    install_packages,
    restore_chain,
    rollback_pending,
    run_tests,
)
from .state import (
    active_slot,
    atomic_write_json,
    ensure_initialized,
    installer_lock_path,
    read_modified,
    read_pending,
    read_version_info,
    relative_to_root,
    resolve_from_root,
    write_pending,
)
from .updater import (
    check_update,
    download_package,
    fetch_releases,
    plan_update,
    refresh_releases,
)


def _update_status_path() -> Path:
    return paths.ensure_runtime_dir() / "update-status.json"


def write_update_status(payload: dict[str, Any]) -> None:
    payload = dict(payload)
    payload.setdefault("updated_at", time.time())
    try:
        atomic_write_json(_update_status_path(), payload)
    except OSError:
        pass


def read_update_status() -> dict[str, Any]:
    try:
        payload = json.loads(_update_status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _new_txn_dir() -> Path:
    paths.ensure_tmp_dir()
    ota = paths.ota_dir()
    ota.mkdir(parents=True, exist_ok=True)
    txn_id = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    directory = ota / txn_id
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _download_specs(txn_dir: Path, releases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    package_dir = txn_dir / "packages"
    specs: list[dict[str, Any]] = []
    for release in releases:
        append_log(f"downloading {release['version']} from {release.get('url')}", txn_dir)
        archive = download_package(release, package_dir)
        specs.append(
            {
                "version": release["version"],
                "archive": relative_to_root(archive),
                "sha256": _normalize_digest(release.get("sha256")),
            }
        )
    return specs


def installer_main(txn_dir: Path) -> int:
    """Installer-mode daemon entry: validate/unpack/merge/trigger -> pending."""
    txn_dir = Path(txn_dir)
    if not txn_dir.is_absolute():
        txn_dir = paths.ota_dir() / txn_dir
    ensure_initialized()
    lock = SingletonLock(installer_lock_path())
    try:
        lock.acquire()
    except AlreadyRunning as exc:
        append_log(f"installer already running: {exc}", txn_dir)
        sys.stderr.write(f"[installer] already running: {exc}\n")
        return 1
    try:
        lock.update(kind="installer", txn=str(txn_dir))
        job_path = txn_dir / "job.json"
        try:
            job = json.loads(job_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            sys.stderr.write(f"[installer] job.json missing or invalid: {exc}\n")
            return 1
        specs = job.get("packages")
        if not isinstance(specs, list) or not specs:
            sys.stderr.write("[installer] job has no packages\n")
            return 1
        write_update_status(
            {
                "state": "installing",
                "txn_id": txn_dir.name,
                "target_version": job.get("target_version"),
            }
        )
        try:
            install_packages(
                txn_dir,
                specs,
                from_version=str(job.get("from_version") or ""),
                target_version=str(job.get("target_version") or ""),
                active_slot_value=str(job.get("active_slot") or active_slot()),
            )
        except Exception as exc:  # noqa: BLE001
            append_log(f"installer failed: {exc}", txn_dir)
            write_update_status(
                {
                    "state": "error",
                    "txn_id": txn_dir.name,
                    "error": str(exc),
                }
            )
            sys.stderr.write(f"[installer] {exc}\n")
            lock.release("error")
            return 1
        write_update_status(
            {
                "state": "installed",
                "txn_id": txn_dir.name,
                "target_version": job.get("target_version"),
            }
        )
        sys.stdout.write(
            json.dumps(
                {
                    "event": "installed",
                    "txn_id": txn_dir.name,
                    "target_version": job.get("target_version"),
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        lock.release("stopped")
        return 0
    finally:
        try:
            lock.release("stopped")
        except Exception:  # noqa: BLE001
            pass


def _run_installer_process(txn_dir: Path, timeout: float = 300.0) -> tuple[int, str]:
    env = paths.runtime_environment()
    log_file = paths.ensure_runtime_dir() / "installer.log"
    try:
        with open(log_file, "ab") as log:
            proc = subprocess.run(
                [
                    paths.python_executable(),
                    "-m",
                    "mindsports",
                    "daemon",
                    "--install-ota",
                    str(txn_dir),
                ],
                cwd=str(paths.app_root()),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                **silent_subprocess_kwargs(),
            )
    except subprocess.TimeoutExpired:
        return 1, "installer timed out"
    except OSError as exc:
        return 1, f"failed to start installer: {exc}"
    stdout = proc.stdout.decode("utf-8", errors="replace") if proc.stdout else ""
    stderr = proc.stderr.decode("utf-8", errors="replace") if proc.stderr else ""
    try:
        with open(log_file, "ab") as log:
            log.write(stdout.encode("utf-8"))
            log.write(stderr.encode("utf-8"))
    except OSError:
        pass
    message = (stderr or stdout).strip()
    return proc.returncode, message


def _perform_install(
    releases: list[dict[str, Any]],
    *,
    target_version: str,
    from_version: str,
    modified: bool,
    require_confirm: bool,
) -> dict[str, Any]:
    try:
        selected = plan_update(
            from_version,
            target_version,
            modified if require_confirm else True,
            releases=releases,
        )
    except (ValueError, OtaError) as exc:
        return {"ok": False, "error": str(exc)}
    txn_dir = _new_txn_dir()
    try:
        specs = _download_specs(txn_dir, selected)
    except OtaError as exc:
        write_update_status(
            {"state": "error", "txn_id": txn_dir.name, "error": str(exc)}
        )
        return {"ok": False, "error": str(exc), "txn_id": txn_dir.name}
    job = {
        "txn_id": txn_dir.name,
        "from_version": from_version,
        "target_version": target_version,
        "active_slot": active_slot(),
        "packages": specs,
    }
    atomic_write_json(txn_dir / "job.json", job)
    freeze_path = paths.ensure_runtime_dir() / "data.freeze"
    try:
        freeze_path.write_text(txn_dir.name + "\n", encoding="utf-8")
    except OSError:
        pass
    write_update_status(
        {
            "state": "installing",
            "txn_id": txn_dir.name,
            "target_version": target_version,
        }
    )
    code, message = _run_installer_process(txn_dir)
    if code != 0:
        try:
            freeze_path.unlink()
        except FileNotFoundError:
            pass
        write_update_status(
            {
                "state": "error",
                "txn_id": txn_dir.name,
                "target_version": target_version,
                "error": message,
            }
        )
        return {
            "ok": False,
            "error": message or f"installer exited with code {code}",
            "txn_id": txn_dir.name,
        }
    pending = read_pending()
    write_update_status(
        {
            "state": "installed",
            "txn_id": txn_dir.name,
            "target_version": target_version,
            "restart_required": True,
        }
    )
    return {
        "ok": True,
        "restart_required": True,
        "pending": pending,
        "txn_id": txn_dir.name,
    }


def check_for_update(manual: bool = True) -> dict[str, Any]:
    result = refresh_releases(manual=manual)
    if result.get("error") is None:
        write_update_status(
            {
                "state": "checked",
                "update_available": result.get("update_available"),
                "latest_version": result.get("latest_version"),
            }
        )
    elif manual:
        write_update_status({"state": "error", "error": result.get("error")})
    return result


def install_update(
    target_version: str | None = None,
    confirm_overwrite: bool = False,
) -> dict[str, Any]:
    ensure_initialized()
    info = read_version_info()
    current = str(info.get("current_version") or "")
    modified = read_modified()
    if modified and not confirm_overwrite:
        return {
            "ok": False,
            "requires_confirmation": True,
            "error": "firmware partition was modified; confirm overwrite to continue",
        }
    releases = info.get("releases") or []
    if not releases:
        refreshed = refresh_releases(manual=True)
        if refreshed.get("error"):
            return {"ok": False, "error": refreshed["error"]}
        releases = refreshed.get("releases") or []
    if target_version is None:
        summary = check_update(current, releases)
        if not summary.get("update_available"):
            return {"ok": False, "error": "already up to date", "up_to_date": True}
        target_version = str(summary["latest_version"])
    return _perform_install(
        releases,
        target_version=str(target_version),
        from_version=current,
        modified=modified,
        require_confirm=True,
    )


def emergency_repair() -> dict[str, Any]:
    """Download and install the current version's full+incremental chain."""
    ensure_initialized()
    current = str(read_version_info().get("current_version") or "")
    try:
        releases = fetch_releases()
    except OtaError as exc:
        return {"ok": False, "error": str(exc)}
    info = read_version_info()
    info["releases"] = releases
    info["fetched_at"] = time.time()
    from .state import write_version_info

    write_version_info(info)
    return _perform_install(
        releases,
        target_version=current,
        from_version=current,
        modified=True,
        require_confirm=False,
    )
