from __future__ import annotations

import os as _os
import sys as _sys
from pathlib import Path as _Path

_ROOT = _Path(__file__).resolve().parents[1]
_PROGRAM = _ROOT / "firmware" / "code"
for _path in (_ROOT, _PROGRAM):
    if str(_path) not in _sys.path:
        _sys.path.insert(0, str(_path))
_pythonpath = _os.environ.get("PYTHONPATH", "")
if str(_PROGRAM) not in _pythonpath.split(_os.pathsep):
    _os.environ["PYTHONPATH"] = str(_PROGRAM) + (
        _os.pathsep + _pythonpath if _pythonpath else ""
    )

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mindsports import paths
from mindsports.ota import package as ota_package
from mindsports.ota import service as ota_service
from mindsports.ota import state as ota_state
from mindsports.ota.versioning import (
    is_major_version,
    major_of,
    parse_version,
    select_packages,
    trigger_matches,
    version_matches,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@contextmanager
def temp_distribution():
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name) / "dist"
    try:
        for name in ("bin", "tmp", "data", "lib"):
            (root / name).mkdir(parents=True, exist_ok=True)
        (root / "data" / "lang").mkdir(parents=True, exist_ok=True)
        code = root / "firmware" / "code"
        resources = root / "firmware" / "resources"
        code.mkdir(parents=True, exist_ok=True)
        resources.mkdir(parents=True, exist_ok=True)
        (code / "boot.py").write_text("print('boot')\n", encoding="utf-8")
        (resources / "hello.txt").write_text("hello\n", encoding="utf-8")
        (root / "data" / "lang" / "zh-Hans.json").write_text(
            '{"locale": "zh-Hans"}\n', encoding="utf-8"
        )
        env_keys = {
            "MINDSPORTS_ROOT": str(root),
            "MINDSPORTS_STATE_DIR": str(root / "bin"),
            "MINDSPORTS_TMP_DIR": str(root / "tmp"),
            "MINDSPORTS_RUNTIME_DIR": str(root / "tmp" / "runtime"),
            "MINDSPORTS_DATA_DIR": str(root / "data"),
            "MINDSPORTS_LANG_DIR": str(root / "data" / "lang"),
            "MINDSPORTS_PYTHON": sys.executable,
            "MINDSPORTS_NO_POPUP": "1",
        }
        old = {key: os.environ.get(key) for key in env_keys}
        os.environ.update(env_keys)
        yield root
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        tmp.cleanup()


class VersionTests(unittest.TestCase):
    def test_parse_and_order(self) -> None:
        ordered = ["v1.0", "v1.0+0.1", "v1.0+0.2", "v1.1", "v1.1+0.1", "v2.0"]
        parsed = [parse_version(item) for item in ordered]
        self.assertEqual(parsed, sorted(parsed))
        for left, right in zip(ordered, ordered[1:]):
            self.assertLess(parse_version(left), parse_version(right))
        self.assertTrue(is_major_version("v1.0"))
        self.assertFalse(is_major_version("v1.0+0.1"))
        self.assertEqual(major_of("v1.0+0.2"), "v1.0")
        with self.assertRaises(ValueError):
            parse_version("1.0")
        with self.assertRaises(ValueError):
            parse_version("v1.0+1")

    def test_condition_matching(self) -> None:
        self.assertTrue(version_matches("v1.0", ">=v1.0 <=v1.1"))
        self.assertTrue(version_matches("v1.0+0.1", ">=v1.0 <v1.1"))
        self.assertFalse(version_matches("v1.1", ">=v1.0 <v1.1"))
        self.assertTrue(version_matches("v1.0+0.1", ["v1.0", "v1.0+0.1"]))
        self.assertTrue(
            trigger_matches({"from": "<v1.0+0.2"}, "v1.0+0.1", "v1.0+0.2")
        )
        self.assertFalse(
            trigger_matches({"from": "<v1.0+0.2"}, "v1.0+0.2", "v1.0+0.3")
        )
        self.assertTrue(
            trigger_matches(
                {"from": ">=v1.0", "to": "<=v1.1"}, "v1.0+0.1", "v1.0+0.2"
            )
        )
        self.assertFalse(
            trigger_matches({"from": ">=v1.0", "to": "<=v1.0"}, "v1.0", "v1.1")
        )

    def test_package_selection_rules(self) -> None:
        releases = [
            {"version": "v1.0", "kind": "full", "url": "u10"},
            {"version": "v1.0+0.1", "kind": "incremental", "url": "u101"},
            {"version": "v1.0+0.2", "kind": "incremental", "url": "u102"},
            {"version": "v1.1", "kind": "full", "url": "u11"},
            {"version": "v1.1+0.1", "kind": "incremental", "url": "u111"},
            {"version": "v2.0", "kind": "full", "url": "u20"},
        ]
        self.assertEqual(
            [r["version"] for r in select_packages(releases, "v1.0", "v1.0+0.2")],
            ["v1.0+0.1", "v1.0+0.2"],
        )
        self.assertEqual(
            [r["version"] for r in select_packages(releases, "v1.0+0.1", "v1.0+0.2")],
            ["v1.0+0.2"],
        )
        self.assertEqual(
            [
                r["version"]
                for r in select_packages(
                    releases, "v1.0+0.1", "v1.0+0.2", modified=True
                )
            ],
            ["v1.0", "v1.0+0.1", "v1.0+0.2"],
        )
        self.assertEqual(
            [r["version"] for r in select_packages(releases, "v1.0+0.2", "v1.1+0.1")],
            ["v1.1", "v1.1+0.1"],
        )
        self.assertEqual(
            [r["version"] for r in select_packages(releases, "v1.0+0.2", "v2.0")],
            ["v2.0"],
        )
        # Same-version emergency repair uses full baseline + chain.
        self.assertEqual(
            [
                r["version"]
                for r in select_packages(
                    releases, "v1.0+0.2", "v1.0+0.2", modified=True
                )
            ],
            ["v1.0", "v1.0+0.1", "v1.0+0.2"],
        )
        with self.assertRaises(ValueError):
            select_packages(releases, "v1.1", "v1.0")
        with self.assertRaises(ValueError):
            select_packages(releases, "v1.0", "v1.0")


def build_package(
    base_dir: Path,
    version: str,
    kind: str,
    *,
    firmware_files: dict[str, str] | None = None,
    operations: list[dict] | None = None,
    triggers: dict[str, tuple[str, dict | None]] | None = None,
    restore_body: str | None = None,
    tests: dict[str, str] | None = None,
    base_version: str | None = None,
    active_slot_dir: Path | None = None,
) -> Path:
    """Create a valid ZIP package for tests."""
    staging = base_dir / f"staging-{version}"
    if staging.exists():
        shutil.rmtree(staging)
    package_dir = staging / "package"
    firmware_dir = package_dir / "firmware"
    firmware_dir.mkdir(parents=True)
    files_map: dict[str, str] = {}
    firmware_files = firmware_files or {}
    for rel, content in firmware_files.items():
        target = firmware_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    for path in sorted(p for p in firmware_dir.rglob("*") if p.is_file()):
        rel = path.relative_to(firmware_dir).as_posix()
        files_map[rel] = _sha256(path)

    trigger_entries = []
    for name, (body, condition) in (triggers or {}).items():
        script = package_dir / "triggers" / f"{name}.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(body, encoding="utf-8")
        entry = {"script": f"triggers/{name}.py"}
        if condition is not None:
            entry["when"] = condition
        trigger_entries.append(entry)

    restore_rel = None
    if restore_body is not None:
        restore_script = package_dir / "triggers" / "restore.py"
        restore_script.parent.mkdir(parents=True, exist_ok=True)
        restore_script.write_text(restore_body, encoding="utf-8")
        restore_rel = "triggers/restore.py"

    test_entries = []
    for name, body in (tests or {}).items():
        script = package_dir / "tests" / name
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(body, encoding="utf-8")
        test_entries.append(f"tests/{name}")

    preliminary = {
        "schema": 1,
        "version": version,
        "kind": kind,
        "base_version": base_version,
        "firmware_hash": "",
        "files": files_map,
        "operations": operations or [],
        "triggers": trigger_entries,
        "restore": restore_rel,
        "tests": test_entries,
    }

    # Compute the resulting target partition hash.
    if active_slot_dir is None:
        slot_work = staging / "slot-work"
        slot_work.mkdir(parents=True)
        if kind == "full":
            shutil.copytree(firmware_dir, slot_work, dirs_exist_ok=True)
        else:
            # Caller supplies active slot dir for incremental packages.
            raise AssertionError("incremental test package needs active_slot_dir")
    else:
        slot_work = staging / "slot-work"
        if slot_work.exists():
            shutil.rmtree(slot_work)
        if kind == "full":
            slot_work.mkdir(parents=True)
        else:
            shutil.copytree(active_slot_dir, slot_work)
    if kind == "full":
        # full package payload is copied as partition root
        if active_slot_dir is not None:
            for child in firmware_dir.iterdir():
                target = slot_work / child.name
                if child.is_dir():
                    shutil.copytree(child, target, dirs_exist_ok=True)
                else:
                    shutil.copy2(child, target)
            shutil.rmtree(slot_work)
            shutil.copytree(firmware_dir, slot_work)
    ota_package.apply_operations(package_dir, preliminary, slot_work)
    preliminary["firmware_hash"] = ota_state.compute_tree_hash(slot_work)
    (package_dir / "manifest.json").write_text(
        json.dumps(preliminary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    archive = base_dir / f"MindSportsStudio-{version}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(package_dir.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(package_dir).as_posix())
    return archive


def build_full_package_from_tree(base_dir: Path, version: str, source_slot: Path) -> Path:
    staging = base_dir / f"full-{version}"
    if staging.exists():
        shutil.rmtree(staging)
    package_dir = staging / "package"
    shutil.copytree(
        source_slot,
        package_dir / "firmware",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.tmp"),
    )
    firmware_dir = package_dir / "firmware"
    files_map = {
        path.relative_to(firmware_dir).as_posix(): _sha256(path)
        for path in sorted(p for p in firmware_dir.rglob("*") if p.is_file())
    }
    manifest = {
        "schema": 1,
        "version": version,
        "kind": "full",
        "base_version": None,
        "firmware_hash": ota_state.compute_tree_hash(firmware_dir),
        "files": files_map,
        "operations": [],
        "triggers": [],
        "restore": None,
        "tests": [],
    }
    (package_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    archive = base_dir / f"MindSportsStudio-{version}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(package_dir.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(package_dir).as_posix())
    return archive


def wait_for(predicate, timeout: float = 15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("condition not met before timeout")


class OtaInstallTests(unittest.TestCase):
    def test_full_install_pending_startup_finalize(self) -> None:
        with temp_distribution() as root:
            ota_state.ensure_initialized()
            ota_state.write_version_info(
                {"current_version": "v1.0", "releases": [], "fetched_at": None}
            )
            ota_state.write_firmware_hash(ota_state.compute_tree_hash(ota_state.slot_dir("A")))
            log = root / "data" / "trigger.log"
            archive = build_package(
                root / "tmp" / "pkg",
                "v1.1",
                "full",
                firmware_files={"code/boot.py": "print('new boot')\n"},
                triggers={
                    "migrate": (
                        "import os, pathlib\n"
                        "pathlib.Path(os.environ['MINDSPORTS_DATA_DIR'], 'trigger.log').open('a').write('run\\n')\n",
                        {"from": "<v1.1"},
                    )
                },
                restore_body=(
                    "import os, pathlib\n"
                    "pathlib.Path(os.environ['MINDSPORTS_DATA_DIR'], 'restore.log').open('a').write('r\\n')\n"
                ),
                tests={"test_ok.py": "raise SystemExit(0)\n"},
            )
            txn_dir = root / "tmp" / "ota" / "txn1"
            pending = ota_package.install_packages(
                txn_dir,
                [{"version": "v1.1", "archive": str(archive)}],
                from_version="v1.0",
                target_version="v1.1",
                active_slot_value="A",
            )
            self.assertEqual(pending["target_slot"], "B")
            self.assertEqual(
                (ota_state.slot_dir("B") / "code" / "boot.py").read_text(encoding="utf-8"),
                "print('new boot')\n",
            )
            self.assertTrue(log.is_file())
            self.assertEqual(log.read_text(encoding="utf-8"), "run\n")
            self.assertIsNotNone(ota_state.read_pending())

            ota_package.run_tests(pending)
            ota_package.apply_pending(pending)
            self.assertEqual(ota_state.active_slot(), "B")
            ota_package.finalize_pending(pending)
            self.assertIsNone(ota_state.read_pending())
            self.assertEqual(ota_state.active_slot(), "B")
            self.assertEqual(ota_state.current_version(), "v1.1")
            self.assertEqual(
                ota_state.read_firmware_hash(),
                ota_state.compute_tree_hash(ota_state.slot_dir("B")),
            )
            self.assertEqual(
                ota_state.compute_tree_hash(ota_state.slot_dir("A")),
                ota_state.compute_tree_hash(ota_state.slot_dir("B")),
            )
            self.assertFalse(ota_state.read_modified())
            self.assertFalse(txn_dir.exists())

    def test_incremental_chain_and_failed_restore_order(self) -> None:
        with temp_distribution() as root:
            ota_state.ensure_initialized()
            active = ota_state.slot_dir("A")
            (active / "code" / "base.txt").write_text("base\n", encoding="utf-8")
            ota_state.write_firmware_hash(ota_state.compute_tree_hash(active))
            ota_state.write_version_info(
                {"current_version": "v1.0", "releases": [], "fetched_at": None}
            )
            restore_log = root / "data" / "restore.log"
            restore_body = (
                "import os, pathlib\n"
                "pathlib.Path(os.environ['MINDSPORTS_DATA_DIR'], 'restore.log').open('a').write("
                "os.environ['MINDSPORTS_PACKAGE_VERSION'] + '\\n')\n"
            )
            # Package +0.1: touches existing slot via incremental merge.
            pkg1 = build_package(
                root / "tmp" / "pkg1",
                "v1.0+0.1",
                "incremental",
                base_version="v1.0",
                active_slot_dir=active,
                firmware_files={"code/a.txt": "a\n"},
                operations=[{"op": "merge", "source": "firmware/code", "dest": "code"}],
                restore_body=restore_body,
                triggers={"t1": (f"print('t1')\n", {"from": "v1.0"})},
            )
            # Package +0.2: failing trigger forces rollback and restore chain.
            pkg2 = build_package(
                root / "tmp" / "pkg2",
                "v1.0+0.2",
                "incremental",
                base_version="v1.0+0.1",
                active_slot_dir=root / "tmp" / "pkg1" / "staging-v1.0+0.1" / "slot-work",
                firmware_files={"code/b.txt": "b\n"},
                operations=[{"op": "merge", "source": "firmware/code", "dest": "code"}],
                restore_body=restore_body,
                triggers={"t2": ("raise SystemExit(3)\n", None)},
            )
            txn_dir = root / "tmp" / "ota" / "txn2"
            with self.assertRaises(ota_package.OtaError):
                ota_package.install_packages(
                    txn_dir,
                    [
                        {"version": "v1.0+0.1", "archive": str(pkg1)},
                        {"version": "v1.0+0.2", "archive": str(pkg2)},
                    ],
                    from_version="v1.0",
                    target_version="v1.0+0.2",
                    active_slot_value="A",
                )
            self.assertIsNone(ota_state.read_pending())
            self.assertEqual(
                restore_log.read_text(encoding="utf-8").splitlines(),
                ["v1.0+0.2", "v1.0+0.1"],
            )

    def test_failed_tests_rollback_and_restore(self) -> None:
        with temp_distribution() as root:
            ota_state.ensure_initialized()
            restore_log = root / "data" / "restore.log"
            archive = build_package(
                root / "tmp" / "pkg",
                "v1.1",
                "full",
                firmware_files={"code/boot.py": "print('new')\n"},
                restore_body=(
                    "import os, pathlib\n"
                    "pathlib.Path(os.environ['MINDSPORTS_DATA_DIR'], 'restore.log').open('a').write("
                    "os.environ.get('MINDSPORTS_FAILURE_STAGE', '?') + '\\n')\n"
                ),
                tests={"test_fail.py": "raise SystemExit(2)\n"},
            )
            pending = ota_package.install_packages(
                root / "tmp" / "ota" / "txn3",
                [{"version": "v1.1", "archive": str(archive)}],
                from_version="v1.0",
                target_version="v1.1",
                active_slot_value="A",
            )
            with self.assertRaises(ota_package.OtaError):
                ota_package.run_tests(pending)
            ota_package.rollback_pending(pending, "test")
            self.assertIsNone(ota_state.read_pending())
            self.assertEqual(ota_state.active_slot(), "A")
            self.assertEqual(restore_log.read_text(encoding="utf-8"), "test\n")
            self.assertEqual(
                ota_state.compute_tree_hash(ota_state.slot_dir("A")),
                ota_state.compute_tree_hash(ota_state.slot_dir("B")),
            )

    def test_unsafe_archive_and_bad_hash_rejected(self) -> None:
        with temp_distribution() as root:
            bad_zip = root / "tmp" / "bad.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../evil.txt", "evil")
            with self.assertRaises(ota_package.OtaError):
                ota_package.safe_extract_zip(bad_zip, root / "tmp" / "extract")
            self.assertFalse((root / "tmp" / "evil.txt").exists())

            archive = build_package(
                root / "tmp" / "pkg",
                "v1.0+0.1",
                "full",
                firmware_files={"code/boot.py": "print('x')\n"},
            )
            ota_state.ensure_initialized()
            txn_dir = root / "tmp" / "ota" / "bad-hash"
            with self.assertRaises(ota_package.OtaError):
                ota_package.install_packages(
                    txn_dir,
                    [
                        {
                            "version": "v1.0+0.1",
                            "archive": str(archive),
                            "sha256": "0" * 64,
                        }
                    ],
                    from_version="v1.0",
                    target_version="v1.0+0.1",
                    active_slot_value="A",
                )

    def test_service_check_download_and_installer_mode(self) -> None:
        with temp_distribution() as root:
            ota_state.ensure_initialized()
            archive = build_package(
                root / "tmp" / "pkg",
                "v1.1",
                "full",
                firmware_files={"code/boot.py": "print('v11')\n"},
            )
            archive_bytes = archive.read_bytes()
            archive_sha = hashlib.sha256(archive_bytes).hexdigest()
            api_port: list[int] = []

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, format: str, *args) -> None:  # noqa: A002
                    pass

                def do_GET(self) -> None:  # noqa: N802
                    if self.path == "/releases":
                        base = f"http://127.0.0.1:{api_port[0]}"
                        payload = [
                            {
                                "tag_name": "v1.0",
                                "draft": False,
                                "prerelease": False,
                                "name": "v1.0",
                                "assets": [
                                    {
                                        "name": "MindSportsStudio-v1.0.zip",
                                        "browser_download_url": base + "/assets/v1.0.zip",
                                        "digest": "sha256:" + "1" * 64,
                                    }
                                ],
                            },
                            {
                                "tag_name": "v1.1",
                                "draft": False,
                                "prerelease": False,
                                "name": "v1.1",
                                "assets": [
                                    {
                                        "name": archive.name,
                                        "browser_download_url": base + "/assets/v1.1.zip",
                                        "digest": "sha256:" + archive_sha,
                                    }
                                ],
                            },
                            {
                                "tag_name": "v2.0",
                                "draft": True,
                                "prerelease": False,
                                "name": "draft",
                                "assets": [],
                            },
                        ]
                        body = json.dumps(payload).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    if self.path == "/assets/v1.1.zip":
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(archive_bytes)))
                        self.end_headers()
                        self.wfile.write(archive_bytes)
                        return
                    self.send_response(404)
                    self.end_headers()

            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            api_port.append(server.server_address[1])
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            old_api = os.environ.get("MINDSPORTS_GITHUB_API_URL")
            os.environ["MINDSPORTS_GITHUB_API_URL"] = (
                f"http://127.0.0.1:{server.server_address[1]}/releases"
            )
            try:
                checked = ota_service.check_for_update(manual=True)
                self.assertIsNone(checked.get("error"))
                self.assertTrue(checked["update_available"])
                self.assertEqual(checked["latest_version"], "v1.1")
                result = ota_service.install_update()
                self.assertTrue(result["ok"], result)
                self.assertTrue(result["restart_required"])
                pending = ota_state.read_pending()
                self.assertIsNotNone(pending)
                assert pending is not None
                self.assertEqual(pending["target_slot"], "B")
                self.assertEqual(pending["target_version"], "v1.1")
                self.assertTrue((root / "tmp" / "runtime" / "data.freeze").is_file())
                ota_package.run_tests(pending)
                ota_package.apply_pending(pending)
                ota_package.finalize_pending(pending)
                self.assertEqual(ota_state.current_version(), "v1.1")
            finally:
                if old_api is None:
                    os.environ.pop("MINDSPORTS_GITHUB_API_URL", None)
                else:
                    os.environ["MINDSPORTS_GITHUB_API_URL"] = old_api
                server.shutdown()
                server.server_close()

    def test_daemon_activates_pending_update_on_startup(self) -> None:
        with temp_distribution() as root:
            shutil.copytree(
                _ROOT / "firmware" / "code",
                root / "firmware" / "code",
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            shutil.copytree(
                _ROOT / "firmware" / "resources",
                root / "firmware" / "resources",
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            ota_state.ensure_initialized()
            ota_state.write_version_info(
                {"current_version": "v1.0", "releases": [], "fetched_at": None}
            )
            ota_state.write_firmware_hash(ota_state.compute_tree_hash(ota_state.slot_dir("A")))
            source_copy = root / "tmp" / "src-slot"
            shutil.copytree(ota_state.slot_dir("A"), source_copy)
            (source_copy / "resources" / "version-marker.txt").write_text(
                "v1.1\n", encoding="utf-8"
            )
            archive = build_full_package_from_tree(root / "tmp" / "pkg", "v1.1", source_copy)
            txn_dir = root / "tmp" / "ota" / "txn-daemon"
            ota_package.install_packages(
                txn_dir,
                [{"version": "v1.1", "archive": str(archive)}],
                from_version="v1.0",
                target_version="v1.1",
                active_slot_value="A",
            )
            runtime = root / "tmp" / "runtime"
            env = os.environ.copy()
            env.update(
                {
                    "MINDSPORTS_ROOT": str(root),
                    "MINDSPORTS_STATE_DIR": str(root / "bin"),
                    "MINDSPORTS_TMP_DIR": str(root / "tmp"),
                    "MINDSPORTS_RUNTIME_DIR": str(runtime),
                    "MINDSPORTS_DATA_DIR": str(root / "data"),
                    "MINDSPORTS_LANG_DIR": str(root / "data" / "lang"),
                    "MINDSPORTS_CHROMIUM": str(_ROOT / "tests" / "fakes" / "fake_chromium.py"),
                    "MINDSPORTS_NO_POPUP": "1",
                    "MINDSPORTS_NO_FRONTEND_WINDOW": "1",
                    "PYTHONPATH": str(_ROOT / "firmware" / "code"),
                }
            )
            daemon = subprocess.Popen(
                [sys.executable, "-m", "mindsports", "--runtime-dir", str(runtime)],
                cwd=str(root),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                wait_for(lambda: (runtime / "boot.json").is_file())
                self.assertEqual(ota_state.active_slot(), "B")
                self.assertIsNone(ota_state.read_pending())
                self.assertEqual(ota_state.current_version(), "v1.1")
                self.assertEqual(
                    (ota_state.slot_dir("B") / "resources" / "version-marker.txt").read_text(
                        encoding="utf-8"
                    ),
                    "v1.1\n",
                )
                self.assertEqual(
                    ota_state.compute_tree_hash(ota_state.slot_dir("A")),
                    ota_state.compute_tree_hash(ota_state.slot_dir("B")),
                )
                self.assertFalse(txn_dir.exists())
                daemon.send_signal(signal.SIGTERM)
                self.assertEqual(daemon.wait(timeout=15), 0)
            finally:
                if daemon.poll() is None:
                    daemon.kill()
                    daemon.wait(timeout=5)

    def test_tree_hash_ignores_pycache_and_detects_changes(self) -> None:
        with temp_distribution() as root:
            ota_state.ensure_initialized()
            slot = ota_state.slot_dir("A")
            base = ota_state.compute_tree_hash(slot)
            cache = slot / "code" / "__pycache__"
            cache.mkdir(parents=True)
            (cache / "x.pyc").write_bytes(b"cache")
            self.assertEqual(ota_state.compute_tree_hash(slot), base)
            (slot / "code" / "extra.txt").write_text("changed\n", encoding="utf-8")
            self.assertNotEqual(ota_state.compute_tree_hash(slot), base)


if __name__ == "__main__":
    unittest.main()
