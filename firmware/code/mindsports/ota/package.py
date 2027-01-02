"""OTA package validation, installation, triggers/tests/restore and rollback."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any

from .. import paths
from ..proc import silent_subprocess_kwargs
from .state import (
    active_slot,
    clear_pending,
    clone_slot,
    compute_tree_hash,
    now_timestamp,
    other_slot,
    read_version_info,
    relative_to_root,
    replace_slot_with_tree,
    resolve_from_root,
    slot_dir,
    write_firmware_hash,
    write_modified,
    write_partition,
    write_version_info,
    write_pending,
)
from .versioning import trigger_matches


class OtaError(RuntimeError):
    """An OTA validation/install/rollback error."""


class RestoreError(OtaError):
    """A restore script failed; the old app must not be started automatically."""


_FORBIDDEN_PARTS = {".."}


def _log_path(txn_dir: Path | None = None) -> Path:
    runtime = paths.ensure_runtime_dir()
    base = runtime / "ota.log"
    if txn_dir is not None:
        try:
            txn_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    return base


def append_log(message: str, txn_dir: Path | None = None) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n"
    try:
        with open(_log_path(txn_dir), "a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_digest(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text:
        return None
    if text.startswith("sha256:"):
        text = text[len("sha256:") :]
    if len(text) == 64 and all(ch in "0123456789abcdef" for ch in text):
        return text
    return None


def safe_join(root: Path, relative: str | os.PathLike[str]) -> Path:
    raw = str(relative)
    if "\x00" in raw:
        raise OtaError("path contains NUL byte")
    rel_path = Path(raw)
    if rel_path.is_absolute() or (len(raw) > 1 and raw[1] == ":"):
        raise OtaError(f"absolute path is not allowed: {raw!r}")
    if any(part in _FORBIDDEN_PARTS for part in rel_path.parts):
        raise OtaError(f"path traversal is not allowed: {raw!r}")
    base = root.resolve()
    candidate = (base / rel_path).resolve()
    if candidate != base and base not in candidate.parents:
        raise OtaError(f"path escapes root: {raw!r}")
    return candidate


def _validate_tree_symlinks(root: Path, allowed_root: Path) -> None:
    allowed = allowed_root.resolve()
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        base = Path(dirpath)
        for name in list(dirnames) + list(filenames):
            candidate = base / name
            if not candidate.is_symlink():
                continue
            target = os.readlink(candidate)
            if os.path.isabs(target):
                raise OtaError(f"absolute symlink is not allowed: {candidate}")
            resolved = (candidate.parent / target).resolve()
            if resolved != allowed and allowed not in resolved.parents:
                raise OtaError(f"symlink escapes root: {candidate} -> {target}")
            if candidate in [base / d for d in dirnames]:
                # os.walk should not follow symlinked directories.
                dirnames.remove(name)


def safe_extract_zip(archive: Path, destination: Path) -> None:
    archive = Path(archive)
    destination = Path(destination)
    if not archive.is_file():
        raise OtaError(f"package archive missing: {archive}")
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True)
    dest_root = destination.resolve()
    try:
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if not name or name.endswith("/"):
                    continue
                rel = Path(name)
                if rel.is_absolute() or ".." in rel.parts or (name and name[1:2] == ":"):
                    raise OtaError(f"unsafe path in archive: {info.filename!r}")
                target = (dest_root / rel).resolve()
                if target != dest_root and dest_root not in target.parents:
                    raise OtaError(f"archive path escapes destination: {info.filename!r}")
                mode = (info.external_attr >> 16) & 0o170000
                target.parent.mkdir(parents=True, exist_ok=True)
                if mode == stat.S_IFLNK:
                    link_target = zf.read(info).decode("utf-8")
                    if os.path.isabs(link_target):
                        raise OtaError(f"absolute symlink in archive: {info.filename!r}")
                    resolved = (target.parent / link_target).resolve()
                    if resolved != dest_root and dest_root not in resolved.parents:
                        raise OtaError(f"symlink escapes destination: {info.filename!r}")
                    if target.exists() or target.is_symlink():
                        target.unlink()
                    os.symlink(link_target, target)
                    continue
                with zf.open(info) as source, open(target, "wb") as output:
                    shutil.copyfileobj(source, output)
    except zipfile.BadZipFile as exc:
        raise OtaError(f"invalid zip archive: {archive}") from exc


def load_manifest(package_dir: Path) -> dict[str, Any]:
    path = Path(package_dir) / "manifest.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OtaError(f"manifest.json missing or invalid in {package_dir}") from exc
    if not isinstance(manifest, dict):
        raise OtaError("manifest.json must be an object")
    version = str(manifest.get("version") or "").strip()
    if not version:
        raise OtaError("manifest.version is required")
    from .versioning import parse_version

    try:
        parse_version(version)
    except ValueError as exc:
        raise OtaError(str(exc)) from exc
    kind = str(manifest.get("kind") or "").strip().lower()
    if kind not in {"full", "incremental"}:
        raise OtaError("manifest.kind must be 'full' or 'incremental'")
    if not isinstance(manifest.get("firmware_hash"), str) or not manifest["firmware_hash"]:
        raise OtaError("manifest.firmware_hash is required")
    operations = manifest.get("operations", [])
    if not isinstance(operations, list):
        raise OtaError("manifest.operations must be a list")
    triggers = manifest.get("triggers", [])
    if not isinstance(triggers, list):
        raise OtaError("manifest.triggers must be a list")
    if manifest.get("restore") is not None and not isinstance(manifest.get("restore"), str):
        raise OtaError("manifest.restore must be a script path")
    return manifest


def verify_package_files(package_dir: Path, manifest: dict[str, Any]) -> None:
    package_dir = Path(package_dir)
    firmware_dir = package_dir / "firmware"
    if not firmware_dir.is_dir():
        raise OtaError("package is missing firmware/ directory")
    _validate_tree_symlinks(firmware_dir, package_dir)
    files = manifest.get("files")
    if not files:
        return
    if not isinstance(files, dict):
        raise OtaError("manifest.files must be a mapping")
    for rel, expected_raw in files.items():
        expected = _normalize_digest(expected_raw)
        if expected is None:
            raise OtaError(f"invalid sha256 for {rel!r}")
        rel_text = str(rel)
        rel_path = Path(rel_text)
        if rel_path.is_absolute() or any(part == ".." for part in rel_path.parts):
            raise OtaError(f"unsafe manifest file path: {rel_text!r}")
        candidate: Path | None = None
        for option in (
            Path("firmware") / rel_path,
            rel_path,
        ):
            try:
                resolved = safe_join(package_dir, option)
            except (ValueError, OtaError):
                continue
            if resolved.is_file():
                candidate = resolved
                break
        if candidate is None:
            raise OtaError(f"manifest file missing from package: {rel_text}")
        actual = sha256_file(candidate)
        if actual != expected:
            raise OtaError(f"file hash mismatch for {rel_text}")


def _copy_tree_contents(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        for child in source.iterdir():
            target = destination / child.name
            if child.is_dir() and not child.is_symlink():
                if target.exists() and not target.is_dir():
                    target.unlink()
                shutil.copytree(
                    child,
                    target,
                    symlinks=True,
                    dirs_exist_ok=True,
                )
            elif child.is_symlink():
                if target.exists() or target.is_symlink():
                    if target.is_dir() and not target.is_symlink():
                        shutil.rmtree(target)
                    else:
                        target.unlink()
                os.symlink(os.readlink(child), target)
            else:
                if target.exists() and target.is_dir():
                    shutil.rmtree(target)
                shutil.copy2(child, target)
    else:
        shutil.copy2(source, destination)


def apply_operations(
    package_dir: Path, manifest: dict[str, Any], target_slot: Path
) -> None:
    package_dir = Path(package_dir)
    target_slot = Path(target_slot)
    target_slot.mkdir(parents=True, exist_ok=True)
    for index, op in enumerate(manifest.get("operations", []) or []):
        if not isinstance(op, dict):
            raise OtaError(f"operation #{index} must be an object")
        kind = str(op.get("op") or "").strip().lower()
        if kind == "merge":
            source = safe_join(package_dir, str(op.get("source") or ""))
            dest = safe_join(target_slot, str(op.get("dest") or ""))
            if not source.exists():
                raise OtaError(f"merge source missing: {op.get('source')}")
            if source.is_dir() and not source.is_symlink():
                _copy_tree_contents(source, dest)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.is_dir() and not dest.is_symlink():
                    shutil.rmtree(dest)
                shutil.copy2(source, dest, follow_symlinks=False)
        elif kind == "delete":
            path = safe_join(target_slot, str(op.get("path") or ""))
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
        elif kind == "move":
            source_rel = str(op.get("source") or "")
            dest = safe_join(target_slot, str(op.get("dest") or ""))
            target_source = safe_join(target_slot, source_rel)
            package_source = safe_join(package_dir, source_rel)
            if target_source.exists() or target_source.is_symlink():
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists() or dest.is_symlink():
                    if dest.is_dir() and not dest.is_symlink():
                        shutil.rmtree(dest)
                    else:
                        dest.unlink()
                shutil.move(str(target_source), str(dest))
            elif package_source.exists() or package_source.is_symlink():
                dest.parent.mkdir(parents=True, exist_ok=True)
                if package_source.is_dir() and not package_source.is_symlink():
                    _copy_tree_contents(package_source, dest)
                else:
                    shutil.copy2(package_source, dest, follow_symlinks=False)
            else:
                raise OtaError(f"move source missing: {source_rel}")
        elif kind == "overwrite":
            source = safe_join(package_dir, str(op.get("source") or ""))
            dest = safe_join(target_slot, str(op.get("dest") or ""))
            if not source.is_file():
                raise OtaError(f"overwrite source missing: {op.get('source')}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() and dest.is_dir() and not dest.is_symlink():
                shutil.rmtree(dest)
            shutil.copy2(source, dest)
        else:
            raise OtaError(f"unsupported operation: {kind!r}")
    _validate_tree_symlinks(target_slot, target_slot)


def _script_env(
    *,
    firmware_dir: Path,
    data_dir: Path,
    txn_dir: Path,
    package_dir: Path,
    from_version: str,
    to_version: str,
    package_version: str,
    failure_stage: str | None,
) -> dict[str, str]:
    env = os.environ.copy()
    env["MINDSPORTS_ROOT"] = str(paths.app_root())
    env["MINDSPORTS_DATA_DIR"] = str(data_dir)
    env["MINDSPORTS_TMP_DIR"] = str(paths.tmp_dir())
    env["MINDSPORTS_LIB_DIR"] = str(paths.lib_dir())
    env["MINDSPORTS_FIRMWARE_DIR"] = str(firmware_dir)
    env["MINDSPORTS_FROM_VERSION"] = from_version
    env["MINDSPORTS_TO_VERSION"] = to_version
    env["MINDSPORTS_TXN_DIR"] = str(txn_dir)
    env["MINDSPORTS_PACKAGE_DIR"] = str(package_dir)
    env["MINDSPORTS_PACKAGE_VERSION"] = package_version
    if failure_stage:
        env["MINDSPORTS_FAILURE_STAGE"] = failure_stage
    else:
        env.pop("MINDSPORTS_FAILURE_STAGE", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    code = str(Path(firmware_dir) / "code")
    parts = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
    if code not in parts:
        parts.insert(0, code)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def run_script(
    script: Path,
    *,
    label: str,
    package_dir: Path,
    firmware_dir: Path,
    data_dir: Path,
    txn_dir: Path,
    from_version: str,
    to_version: str,
    package_version: str,
    timeout: float = 120.0,
    failure_stage: str | None = None,
) -> subprocess.CompletedProcess[str]:
    script = Path(script)
    if not script.is_file():
        raise OtaError(f"{label} script not found: {script}")
    env = _script_env(
        firmware_dir=firmware_dir,
        data_dir=data_dir,
        txn_dir=txn_dir,
        package_dir=package_dir,
        from_version=from_version,
        to_version=to_version,
        package_version=package_version,
        failure_stage=failure_stage,
    )
    append_log(
        f"run {label} {script.name} package={package_version} stage={failure_stage or 'install'}",
        txn_dir,
    )
    try:
        result = subprocess.run(
            [paths.python_executable(), str(script)],
            cwd=str(package_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=max(0.1, float(timeout)),
            **silent_subprocess_kwargs(),
        )
    except subprocess.TimeoutExpired as exc:
        append_log(f"timeout {label} {script.name} after {timeout}s", txn_dir)
        raise OtaError(f"{label} script timed out: {script.name}") from exc
    except OSError as exc:
        raise OtaError(f"failed to start {label} script {script.name}: {exc}") from exc
    if result.stdout:
        append_log(f"[{label} stdout] {result.stdout.strip()}", txn_dir)
    if result.stderr:
        append_log(f"[{label} stderr] {result.stderr.strip()}", txn_dir)
    if result.returncode != 0:
        raise OtaError(
            f"{label} script {script.name} exited with code {result.returncode}"
        )
    return result


def _timeouts(manifest: dict[str, Any]) -> dict[str, float]:
    raw = manifest.get("timeouts")
    result = {"trigger": 120.0, "test": 60.0, "test_total": 300.0}
    if isinstance(raw, dict):
        for key in result:
            try:
                if key in raw and raw[key] is not None:
                    result[key] = float(raw[key])
            except (TypeError, ValueError):
                pass
    return result


def run_triggers(
    package_dir: Path,
    manifest: dict[str, Any],
    *,
    firmware_dir: Path,
    data_dir: Path,
    txn_dir: Path,
    from_version: str,
    to_version: str,
) -> None:
    timeouts = _timeouts(manifest)
    version = str(manifest.get("version") or "")
    for index, trigger in enumerate(manifest.get("triggers", []) or []):
        if not isinstance(trigger, dict):
            raise OtaError(f"trigger #{index} must be an object")
        script_rel = trigger.get("script")
        if not isinstance(script_rel, str) or not script_rel:
            raise OtaError(f"trigger #{index} is missing script")
        condition = trigger.get("when", trigger.get("condition"))
        if not trigger_matches(condition, from_version, to_version):
            append_log(
                f"skip trigger {script_rel} (when={condition!r})",
                txn_dir,
            )
            continue
        script = safe_join(package_dir, script_rel)
        run_script(
            script,
            label="trigger",
            package_dir=package_dir,
            firmware_dir=firmware_dir,
            data_dir=data_dir,
            txn_dir=txn_dir,
            from_version=from_version,
            to_version=to_version,
            package_version=version,
            timeout=timeouts["trigger"],
        )


def restore_chain(
    entries: list[dict[str, Any]],
    *,
    firmware_dir: Path,
    data_dir: Path,
    txn_dir: Path,
    from_version: str,
    to_version: str,
    failure_stage: str,
) -> list[str]:
    """Run restore scripts in reverse package order; return error messages."""
    errors: list[str] = []
    for entry in reversed(entries):
        package_dir = resolve_from_root(str(entry["package_dir"]))
        manifest = entry.get("manifest") or {}
        restore_rel = manifest.get("restore") if isinstance(manifest, dict) else None
        if not restore_rel:
            continue
        try:
            script = safe_join(package_dir, str(restore_rel))
            run_script(
                script,
                label="restore",
                package_dir=package_dir,
                firmware_dir=firmware_dir,
                data_dir=data_dir,
                txn_dir=txn_dir,
                from_version=from_version,
                to_version=to_version,
                package_version=str(manifest.get("version") or ""),
                timeout=_timeouts(manifest)["trigger"],
                failure_stage=failure_stage,
            )
        except Exception as exc:  # noqa: BLE001 - collect every restore error
            message = f"{entry.get('version')}: {exc}"
            errors.append(message)
            append_log(f"restore failed: {message}", txn_dir)
    return errors


def _package_dir_for_spec(txn_dir: Path, spec: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    txn_dir = Path(txn_dir)
    version = str(spec.get("version") or "").strip()
    if not version:
        raise OtaError("package spec is missing version")
    if spec.get("package_dir"):
        package_dir = resolve_from_root(str(spec["package_dir"]))
    else:
        archive = Path(str(spec.get("archive") or ""))
        if not archive.is_absolute():
            archive = paths.app_root() / archive
        if not archive.is_file():
            raise OtaError(f"package archive missing: {archive}")
        expected = _normalize_digest(spec.get("sha256"))
        if expected is not None:
            actual = sha256_file(archive)
            if actual != expected:
                raise OtaError(
                    f"package archive sha256 mismatch for {archive.name}: "
                    f"expected {expected}, got {actual}"
                )
        package_dir = txn_dir / "extracted" / version
        safe_extract_zip(archive, package_dir)
    manifest = load_manifest(package_dir)
    if manifest.get("version") != version:
        raise OtaError(
            f"manifest version {manifest.get('version')!r} does not match package spec {version!r}"
        )
    verify_package_files(package_dir, manifest)
    return package_dir, manifest


def install_packages(
    txn_dir: Path,
    specs: list[dict[str, Any]],
    *,
    from_version: str,
    target_version: str,
    active_slot_value: str | None = None,
) -> dict[str, Any]:
    """Install one or more packages into the inactive slot and write pending."""
    txn_dir = Path(txn_dir)
    txn_dir.mkdir(parents=True, exist_ok=True)
    if not specs:
        raise OtaError("no OTA packages to install")
    source_slot = active_slot_value or active_slot()
    target_slot = other_slot(source_slot)
    target_dir = slot_dir(target_slot)
    processed: list[dict[str, Any]] = []
    final_manifest: dict[str, Any] | None = None
    try:
        for index, spec in enumerate(specs):
            package_dir, manifest = _package_dir_for_spec(txn_dir, spec)
            if index == 0:
                if manifest["kind"] == "full":
                    replace_slot_with_tree(package_dir / "firmware", target_dir)
                else:
                    clone_slot(slot_dir(source_slot), target_dir)
            elif manifest["kind"] == "full":
                replace_slot_with_tree(package_dir / "firmware", target_dir)
            apply_operations(package_dir, manifest, target_dir)
            entry = {
                "version": manifest["version"],
                "kind": manifest["kind"],
                "package_dir": relative_to_root(package_dir),
                "manifest": manifest,
            }
            processed.append(entry)
            run_triggers(
                package_dir,
                manifest,
                firmware_dir=target_dir,
                data_dir=paths.data_dir(),
                txn_dir=txn_dir,
                from_version=from_version,
                to_version=target_version,
            )
            final_manifest = manifest
        assert final_manifest is not None
        expected_hash = str(final_manifest["firmware_hash"])
        actual_hash = compute_tree_hash(target_dir)
        if actual_hash != expected_hash:
            raise OtaError(
                f"target firmware hash mismatch: expected {expected_hash}, got {actual_hash}"
            )
        pending = {
            "txn_id": txn_dir.name,
            "from_version": from_version,
            "target_version": target_version,
            "target_slot": target_slot,
            "target_hash": actual_hash,
            "packages": processed,
            "created_at": now_timestamp(),
            "txn_dir": relative_to_root(txn_dir),
        }
        write_pending(pending)
        append_log(
            f"installed packages {[p['version'] for p in processed]} into slot {target_slot}",
            txn_dir,
        )
        return pending
    except Exception as exc:
        append_log(f"install failed: {exc}", txn_dir)
        errors = restore_chain(
            processed,
            firmware_dir=target_dir,
            data_dir=paths.data_dir(),
            txn_dir=txn_dir,
            from_version=from_version,
            to_version=target_version,
            failure_stage="trigger",
        )
        if errors:
            raise RestoreError(
                "restore failed after install error: " + "; ".join(errors)
            ) from exc
        if isinstance(exc, OtaError):
            raise
        raise OtaError(str(exc)) from exc


def _pending_txn_dir(pending: dict[str, Any]) -> Path:
    raw = pending.get("txn_dir")
    if raw:
        return resolve_from_root(str(raw))
    return paths.ota_dir() / str(pending.get("txn_id") or "txn")


def _pending_packages(pending: dict[str, Any]) -> list[dict[str, Any]]:
    entries = pending.get("packages")
    if not isinstance(entries, list) or not entries:
        raise OtaError("pending update has no packages")
    normalized: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise OtaError("invalid pending package entry")
        package_dir = resolve_from_root(str(entry.get("package_dir") or ""))
        manifest = entry.get("manifest")
        if not isinstance(manifest, dict):
            manifest = load_manifest(package_dir)
        normalized.append({**entry, "package_dir_path": package_dir, "manifest": manifest})
    return normalized


def _test_scripts(package_dir: Path, manifest: dict[str, Any]) -> list[Path]:
    listed = manifest.get("tests")
    scripts: list[Path] = []
    if isinstance(listed, list):
        for item in listed:
            if isinstance(item, str) and item:
                scripts.append(safe_join(package_dir, item))
    else:
        tests_dir = package_dir / "tests"
        if tests_dir.is_dir():
            scripts = sorted(
                path for path in tests_dir.iterdir() if path.suffix == ".py" and path.is_file()
            )
    return scripts


def run_tests(pending: dict[str, Any]) -> None:
    txn_dir = _pending_txn_dir(pending)
    entries = _pending_packages(pending)
    final = entries[-1]
    package_dir = final["package_dir_path"]
    manifest = final["manifest"]
    target_dir = slot_dir(str(pending["target_slot"]))
    test_data = txn_dir / "test-data"
    if test_data.exists():
        shutil.rmtree(test_data)
    test_data.mkdir(parents=True, exist_ok=True)
    timeouts = _timeouts(manifest)
    deadline = time.monotonic() + timeouts["test_total"]
    scripts = _test_scripts(package_dir, manifest)
    for script in scripts:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise OtaError("test suite total timeout exceeded")
        run_script(
            script,
            label="test",
            package_dir=package_dir,
            firmware_dir=target_dir,
            data_dir=test_data,
            txn_dir=txn_dir,
            from_version=str(pending.get("from_version") or ""),
            to_version=str(pending.get("target_version") or ""),
            package_version=str(manifest.get("version") or ""),
            timeout=min(timeouts["test"], remaining),
        )


def apply_pending(pending: dict[str, Any]) -> None:
    """Mark the pending target slot as the active slot before first boot."""
    write_partition({"active_slot": str(pending["target_slot"])})


def rollback_pending(pending: dict[str, Any], failure_stage: str) -> None:
    """Restore target slot from the old active slot, run restores and clear pending.

    Raises RestoreError if any restore script fails (caller must not boot).
    """
    txn_dir = _pending_txn_dir(pending)
    target_slot = str(pending["target_slot"])
    old_slot = other_slot(target_slot)
    entries = _pending_packages(pending)
    clone_slot(slot_dir(old_slot), slot_dir(target_slot))
    write_partition({"active_slot": old_slot})
    errors = restore_chain(
        entries,
        firmware_dir=slot_dir(old_slot),
        data_dir=paths.data_dir(),
        txn_dir=txn_dir,
        from_version=str(pending.get("from_version") or ""),
        to_version=str(pending.get("target_version") or ""),
        failure_stage=failure_stage,
    )
    if errors:
        raise RestoreError("rollback restore failed: " + "; ".join(errors))
    clear_pending()


def finalize_pending(pending: dict[str, Any]) -> None:
    """Commit a successful pending update: mirror target->old slot and clear state."""
    txn_dir = _pending_txn_dir(pending)
    target_slot = str(pending["target_slot"])
    old_slot = other_slot(target_slot)
    clone_slot(slot_dir(target_slot), slot_dir(old_slot))
    write_partition({"active_slot": target_slot})
    write_firmware_hash(str(pending["target_hash"]))
    info = read_version_info()
    info["current_version"] = str(pending["target_version"])
    write_version_info(info)
    write_modified(False)
    clear_pending()
    try:
        if txn_dir.resolve().is_relative_to(paths.ota_dir().resolve()) and txn_dir.exists():
            shutil.rmtree(txn_dir)
    except OSError:
        pass
    append_log(
        f"finalized OTA update to {pending.get('target_version')} in slot {target_slot}"
    )
