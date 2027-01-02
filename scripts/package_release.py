#!/usr/bin/env python3
"""Build self-contained release packages for MindSportsStudio.

Produces four artifacts under ``dist/release`` by default:

- Windows installer (``*-windows-x64-setup.exe``, NSIS, per-user install)
- Windows portable ZIP (``*-windows-x64-portable.zip``)
- Debian package (``mindsportsstudio_*_amd64.deb``)
- Linux portable tarball (``*-linux-x64-portable.tar.xz``)

Every package bundles its own Python interpreter (with Tk and python-chess),
Chromium headless shell, Stockfish 19 and eSpeak NG.  Only the daemon is a
native executable; first-party code stays in the A/B firmware slots.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "firmware" / "code"
if str(CODE) not in sys.path:
    sys.path.insert(0, str(CODE))

from mindsports import __version__ as APP_VERSION  # noqa: E402
from mindsports.ota.state import compute_tree_hash  # noqa: E402

DEFAULT_WORK = ROOT / "tmp" / "packaging"
DEFAULT_OUTPUT = ROOT / "dist" / "release"

PYTHON_VERSION = "3.12.13"
PYTHON_WINDOWS_VERSION = "3.12.10"
CHROMIUM_WIN_VERSION = "156.0.8078.80"
CHESS_VERSION = "2.1.0"

DOWNLOADS = {
    "chess": (
        f"chess-{CHESS_VERSION}-py3-none-any.whl",
        "https://files.pythonhosted.org/packages/b1/b3/"
        "a0b579601946fc2730d32f0685cbd9516ab03934a853830d2dc4c9cef813/"
        f"chess-{CHESS_VERSION}-py3-none-any.whl",
    ),
    "chromium-win64": (
        "cft-win64.zip",
        "https://storage.googleapis.com/chrome-for-testing-public/"
        f"{CHROMIUM_WIN_VERSION}/win64/chrome-headless-shell-win64.zip",
    ),
    "stockfish-win64": (
        "stockfish-win.zip",
        "https://github.com/official-stockfish/Stockfish/releases/download/"
        "sf_19/stockfish-windows-x86-64-universal.zip",
    ),
    "stockfish-linux64": (
        "stockfish-linux.tar.gz",
        "https://github.com/official-stockfish/Stockfish/releases/download/"
        "sf_19/stockfish-linux-x86-64-universal.tar.gz",
    ),
    "espeak-win": (
        "espeak-ng.msi",
        "https://github.com/espeak-ng/espeak-ng/releases/download/"
        "1.52.0/espeak-ng.msi",
    ),
    "python-win": (
        f"python-{PYTHON_WINDOWS_VERSION}-amd64.exe",
        f"https://www.python.org/ftp/python/{PYTHON_WINDOWS_VERSION}/"
        f"python-{PYTHON_WINDOWS_VERSION}-amd64.exe",
    ),
}

DEB_DEPENDS = (
    "libc6 (>= 2.35), libgcc-s1, libstdc++6, zlib1g, libbz2-1.0, "
    "liblzma5, libzstd1, liblz4-1, libdouble-conversion3, "
    "libpng16-16t64 | libpng16-16, libexpat1, libfontconfig1, "
    "libfreetype6, libharfbuzz0b, libgraphite2-3, liblcms2-2, "
    "libopenjp2-7, libbrotli1, libx11-6, libx11-xcb1, libxau6, "
    "libxdmcp6, libxcb1, libxext6, libxrender1, libxcomposite1, "
    "libxdamage1, libxfixes3, libxrandr2, libxi6, libxkbcommon0, "
    "libxft2, libxss1, libxnvctrl0, libbsd0, libmd0, "
    "libglib2.0-0t64 | libglib2.0-0, libffi8, libpcre2-8-0, "
    "libselinux1, libmount1, libblkid1, libcap2, libapparmor1, "
    "libdbus-1-3, libsystemd0, libudev1, libgcrypt20, libgpg-error0, "
    "libgbm1, libdrm2, libnss3, libnspr4, "
    "libatk1.0-0t64 | libatk1.0-0, "
    "libatk-bridge2.0-0t64 | libatk-bridge2.0-0, libatspi2.0-0t64 | libatspi2.0-0, "
    "libcairo2, libpango-1.0-0, "
    "libasound2t64 | libasound2, libcups2t64 | libcups2, libpulse0, "
    "libasyncns0, libflac12t64 | libflac12 | libflac8, libogg0, libvorbis0a, "
    "libvorbisenc2, libopus0, libmpg123-0t64 | libmpg123-0, "
    "libmp3lame0, libsndfile1"
)

IGNORE_NAMES = {"__pycache__"}
IGNORE_SUFFIXES = (".pyc", ".tmp")


def log(message: str) -> None:
    print(f"[package] {message}", flush=True)


def run(command: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    log("run: " + " ".join(str(item) for item in command))
    program = Path(str(command[0])).name.lower()
    if program in {"wine", "wine64"}:
        # Wine's Python cannot initialize std streams when stdout is a regular
        # file, so capture through a pipe and forward the output ourselves.
        completed = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
        if completed.stdout:
            sys.stdout.write(completed.stdout)
            sys.stdout.flush()
        if completed.returncode != 0:
            raise subprocess.CalledProcessError(completed.returncode, command)
        return
    subprocess.run(command, cwd=str(cwd) if cwd else None, env=env, check=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(cache: Path, key: str) -> Path:
    filename, url = DOWNLOADS[key]
    target = cache / filename
    if target.is_file() and target.stat().st_size > 0:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    log(f"downloading {filename} ...")
    tmp = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "MindSportsStudio-Packager/1.0"})
    with urllib.request.urlopen(request, timeout=120) as response, open(tmp, "wb") as output:
        shutil.copyfileobj(response, output)
    tmp.replace(target)
    return target


def _ignore_build_artifacts(_directory: str, names: list[str]) -> set[str]:
    return {
        name
        for name in names
        if name in IGNORE_NAMES or name.endswith(IGNORE_SUFFIXES)
    }


def copy_tree(source: Path, destination: Path, *, ignore_artifacts: bool = True) -> None:
    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        source,
        destination,
        symlinks=True,
        ignore=_ignore_build_artifacts if ignore_artifacts else None,
    )


def extract_chess(destination: Path, wheel: Path) -> None:
    """Install the pure-Python chess package into a Python site-packages dir."""
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(wheel) as archive:
            for member in archive.namelist():
                if member.startswith("chess/"):
                    archive.extract(member, root)
        copy_tree(root / "chess", destination / "chess", ignore_artifacts=True)
    license_member = None
    with zipfile.ZipFile(wheel) as archive:
        for member in archive.namelist():
            if member.endswith("licenses/LICENSE.txt"):
                license_member = member
                break
        if license_member:
            target = ROOT / "lib" / "licenses" / "python-chess"
            target.mkdir(parents=True, exist_ok=True)
            (target / "LICENSE.txt").write_bytes(archive.read(license_member))


def find_linux_python() -> Path:
    override = os.environ.get("MINDSPORTS_LINUX_PYTHON", "").strip()
    if override:
        path = Path(override).expanduser()
        if (path / "bin" / "python3").exists():
            return path
    home = Path.home()
    patterns = ["cpython-3.12*-linux-x86_64-gnu"]
    roots = [
        home / ".local" / "share" / "uv" / "python",
        Path("/opt/python"),
    ]
    for root in roots:
        if not root.is_dir():
            continue
        for pattern in patterns:
            matches = sorted(root.glob(pattern), reverse=True)
            for candidate in matches:
                if (candidate / "bin" / "python3").exists():
                    return candidate
    uv = shutil.which("uv")
    if uv:
        log("installing relocatable Linux Python with uv ...")
        run([uv, "python", "install", "3.12"])
        for candidate in sorted((home / ".local/share/uv/python").glob("cpython-3.12*-linux-x86_64-gnu"), reverse=True):
            if (candidate / "bin" / "python3").exists():
                return candidate
    raise RuntimeError(
        "relocatable Linux Python 3.12 not found; set MINDSPORTS_LINUX_PYTHON"
    )


def prepare_linux_python(source: Path, destination: Path, wheel: Path) -> None:
    copy_tree(source, destination, ignore_artifacts=True)
    for relative in (
        "include",
        "share",
        "lib/pkgconfig",
        "lib/python3.12/idlelib",
        "lib/python3.12/ensurepip",
        "lib/python3.12/test",
    ):
        path = destination / relative
        if path.is_dir():
            shutil.rmtree(path)
    # Drop pip/setuptools from the runtime; only python-chess is needed.
    site_packages = destination / "lib" / "python3.12" / "site-packages"
    if site_packages.is_dir():
        for entry in list(site_packages.iterdir()):
            if entry.name.lower() == "chess":
                continue
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()
    extract_chess(site_packages, wheel)
    extract_chess(destination / "site-packages", wheel)
    # Remove development/launcher entries not needed at runtime.
    bin_dir = destination / "bin"
    for entry in list(bin_dir.iterdir()):
        if entry.name.startswith(("2to3", "idle", "pip", "pydoc", "python3.12-config", "python3-config")):
            if entry.is_symlink() or entry.is_file():
                entry.unlink()
    for entry in list(destination.rglob("__pycache__")):
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)
    for script in bin_dir.iterdir():
        if script.is_file() or script.is_symlink():
            try:
                script.chmod(script.stat().st_mode | 0o111)
            except OSError:
                pass


def ensure_win_python_build(work: Path) -> Path:
    override = os.environ.get("MINDSPORTS_WIN_PYTHON_BUILD", "").strip()
    if override and (Path(override) / "python.exe").is_file():
        return Path(override)
    candidate = work / "win-python-build"
    if (candidate / "python.exe").is_file() and (
        candidate / "Lib/site-packages/PyInstaller"
    ).is_dir():
        return candidate
    installer = download(work / "downloads", "python-win")
    wine = shutil.which("wine")
    if not wine:
        raise RuntimeError(
            "Windows Python build runtime missing; provide MINDSPORTS_WIN_PYTHON_BUILD"
        )
    prefix = work / "wineprefix"
    env = os.environ.copy()
    env["WINEPREFIX"] = str(prefix)
    env["WINEDEBUG"] = "-all"
    env.setdefault("DISPLAY", ":1")
    log("initializing Wine prefix for Windows build ...")
    run(["wineboot", "-i"], env=env)
    run(
        [
            wine,
            str(installer),
            "/quiet",
            "InstallAllUsers=0",
            "PrependPath=0",
            "Include_launcher=0",
            "Include_test=0",
            "Include_doc=0",
            "Include_pip=1",
            "TargetDir=C:\\Python312",
        ],
        env=env,
    )
    installed = prefix / "drive_c" / "Python312"
    if not (installed / "python.exe").is_file():
        raise RuntimeError("Wine Python installation did not create C:\\Python312")
    copy_tree(installed, candidate, ignore_artifacts=False)
    run(
        [
            wine,
            str(candidate / "python.exe"),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "-q",
            "pyinstaller",
        ],
        env=env,
    )
    return candidate


def prepare_windows_python(source: Path, destination: Path, wheel: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    root_files = (
        "python.exe",
        "pythonw.exe",
        "python3.dll",
        "python312.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "LICENSE.txt",
    )
    for name in root_files:
        item = source / name
        if item.is_file():
            shutil.copy2(item, destination / name)
    copy_tree(source / "DLLs", destination / "DLLs", ignore_artifacts=True)
    for name in ("tcl",):
        copy_tree(source / name, destination / name, ignore_artifacts=True)

    lib_destination = destination / "Lib"
    lib_destination.mkdir(parents=True, exist_ok=True)
    skip_dirs = {"site-packages", "test", "idlelib", "ensurepip", "tkinter/test", "__pycache__"}
    for entry in (source / "Lib").iterdir():
        if entry.name in skip_dirs:
            continue
        if entry.is_dir():
            copy_tree(entry, lib_destination / entry.name, ignore_artifacts=True)
        elif entry.is_file() and not entry.name.endswith(IGNORE_SUFFIXES):
            shutil.copy2(entry, lib_destination / entry.name)
    site_packages = lib_destination / "site-packages"
    extract_chess(site_packages, wheel)
    extract_chess(destination / "site-packages", wheel)
    for entry in list(destination.rglob("__pycache__")):
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)


def prepare_linux_chromium(destination: Path) -> None:
    source = ROOT / "lib" / "chrome-headless-shell"
    if not (source / "linux64" / "chromium-headless-shell").is_file():
        raise RuntimeError("bundled Linux Chromium missing under lib/chrome-headless-shell/linux64")
    copy_tree(source / "linux64", destination / "linux64", ignore_artifacts=False)
    for name in ("README.md", "VERSION"):
        shutil.copy2(source / name, destination / name)
    copy_tree(source / "licenses", destination / "licenses", ignore_artifacts=False)
    binary = destination / "linux64" / "chromium-headless-shell"
    binary.chmod(binary.stat().st_mode | 0o111)


def prepare_windows_chromium(destination: Path, cache: Path) -> None:
    archive = download(cache, "chromium-win64")
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(tmp)
        extracted = next(Path(tmp).glob("chrome-headless-shell-*"))
        copy_tree(extracted, destination / "win64", ignore_artifacts=False)
    source = ROOT / "lib" / "chrome-headless-shell"
    copy_tree(source / "licenses", destination / "licenses", ignore_artifacts=False)
    shutil.copy2(source / "README.md", destination / "README.md")
    shutil.copy2(source / "VERSION", destination / "VERSION")
    (destination / "VERSION.win64").write_text(CHROMIUM_WIN_VERSION, encoding="utf-8")
    license_file = destination / "win64" / "LICENSE.headless_shell"
    if license_file.is_file():
        shutil.copy2(
            license_file,
            destination / "licenses" / "chrome-for-testing-headless-shell.LICENSE",
        )


def prepare_stockfish(destination: Path, platform_name: str, cache: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    if platform_name == "windows":
        archive = download(cache, "stockfish-win64")
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(tmp)
            binary = next(Path(tmp).rglob("stockfish-windows-x86-64-universal.exe"))
            target = destination / "stockfish.exe"
            shutil.copy2(binary, target)
    else:
        binary = ROOT / "lib" / "stockfish" / "stockfish"
        if binary.is_file():
            target = destination / "stockfish"
            shutil.copy2(binary, target)
        else:
            import tarfile

            archive = download(cache, "stockfish-linux64")
            with tempfile.TemporaryDirectory() as tmp:
                with tarfile.open(archive) as tf:
                    tf.extractall(tmp)
                candidates = [
                    path
                    for path in Path(tmp).rglob("*")
                    if path.is_file() and path.name.startswith("stockfish")
                ]
                binary = max(candidates, key=lambda path: path.stat().st_size)
                target = destination / "stockfish"
                shutil.copy2(binary, target)
    target.chmod(target.stat().st_mode | 0o111)


def prepare_windows_espeak(resources: Path, cache: Path) -> None:
    speech = resources / "audio" / "espeak-ng"
    for name in (
        "espeak-ng",
        "espeak-ng.exe",
        "espeak_ng.exe",
        "libespeak-ng.so.1",
        "libespeak-ng.so.1.52.0.1",
        "libespeak-ng.dll",
        "libespeak_ng.dll",
    ):
        path = speech / name
        if path.is_symlink() or path.is_file():
            path.unlink()
    archive = download(cache, "espeak-win")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        seven_zip = shutil.which("7z") or shutil.which("7za")
        if seven_zip:
            run([seven_zip, "x", f"-o{root}", str(archive)])
        else:  # fallback: extract the MSI/CAB with bsdtar if available
            run(["bsdtar", "-xf", str(archive), "-C", str(root)])
        sources: dict[str, Path] = {}
        for name in ("espeak_ng.exe", "libespeak_ng.dll"):
            source = root / name
            if not source.is_file():
                matches = list(root.rglob(name))
                if not matches:
                    raise RuntimeError(f"Windows eSpeak file missing from MSI: {name}")
                source = matches[0]
            sources[name] = source
        # The MSI installs these under long names expected by the binary's
        # import table (espeak_ng.exe imports libespeak-ng.dll).  Keep the
        # underscore copy as well for older layouts.
        shutil.copy2(sources["espeak_ng.exe"], speech / "espeak-ng.exe")
        shutil.copy2(sources["libespeak_ng.dll"], speech / "libespeak-ng.dll")
        shutil.copy2(sources["libespeak_ng.dll"], speech / "libespeak_ng.dll")
    # Voice/dictionary data (espeak-ng-data/) is platform independent and is
    # already part of the firmware payload.


def _venv_uses_python(venv: Path, python_root: Path) -> bool:
    executable = venv / "bin" / "python"
    if not executable.is_file():
        return False
    try:
        completed = subprocess.run(
            [str(executable), "-c", "import sys; print(sys.base_prefix)"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return (
        completed.returncode == 0
        and completed.stdout.strip() == str(python_root.resolve())
    )


def build_daemon_linux(work: Path, output: Path, linux_python: Path) -> Path:
    venv = work / "pyinstaller-venv"
    if not _venv_uses_python(venv, linux_python):
        if venv.exists():
            shutil.rmtree(venv)
        uv = shutil.which("uv")
        if not uv:
            raise RuntimeError("uv is required to prepare the PyInstaller build environment")
        run([uv, "venv", "--python", str(linux_python / "bin" / "python3"), str(venv)])
        run([uv, "pip", "install", "--python", str(venv / "bin/python"), "pyinstaller"])
    entry = work / "daemon-entry" / "daemon_entry.py"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(
        "from mindsports.daemon import main\n\n"
        "if __name__ == '__main__':\n"
        "    raise SystemExit(main())\n",
        encoding="utf-8",
    )
    dist = work / "daemon-linux-dist"
    spec = work / "pyinstaller-linux-spec"
    build = work / "pyinstaller-linux-build"
    for path in (dist, spec, build):
        if path.exists():
            shutil.rmtree(path)
    run(
        [
            str(venv / "bin/python"),
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--name",
            "MindSportsStudioDaemon",
            "--paths",
            str(CODE),
            "--distpath",
            str(dist),
            "--workpath",
            str(build),
            "--specpath",
            str(spec),
            str(entry),
        ]
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    result = output / "MindSportsStudioDaemon"
    shutil.copy2(dist / "MindSportsStudioDaemon", result)
    result.chmod(0o755)
    return result


def build_daemon_windows(work: Path, output: Path, win_python: Path) -> Path:
    entry = work / "daemon-entry" / "daemon_entry.py"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(
        "from mindsports.daemon import main\n\n"
        "if __name__ == '__main__':\n"
        "    raise SystemExit(main())\n",
        encoding="utf-8",
    )
    wine = shutil.which("wine")
    if not wine:
        raise RuntimeError("wine is required to build the Windows daemon executable")
    env = os.environ.copy()
    env.setdefault("WINEPREFIX", str(Path.home() / ".wine"))
    env["WINEDEBUG"] = "-all"
    dist = work / "daemon-win-dist"
    spec = work / "pyinstaller-win-spec"
    build = work / "pyinstaller-win-build"
    for path in (dist, spec, build):
        if path.exists():
            shutil.rmtree(path)

    def win_path(path: Path) -> str:
        resolved = path.resolve()
        text = str(resolved)
        return "Z:" + text.replace("/", "\\")

    run(
        [
            wine,
            str(win_python / "python.exe"),
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--windowed",
            "--name",
            "MindSportsStudioDaemon",
            "--paths",
            win_path(CODE),
            "--distpath",
            win_path(dist),
            "--workpath",
            win_path(build),
            "--specpath",
            win_path(spec),
            win_path(entry),
        ],
        env=env,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    result = output / "MindSportsStudioDaemon.exe"
    shutil.copy2(dist / "MindSportsStudioDaemon.exe", result)
    return result


def write_state(bin_dir: Path, version: str) -> None:
    slot_a = bin_dir.parent / "firmware" / "A"
    payload = {
        "active_slot": "A",
    }
    (bin_dir / "partition.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (bin_dir / "firmware.hash").write_text(
        json.dumps({"hash": compute_tree_hash(slot_a)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (bin_dir / "modified").write_text(
        json.dumps({"modified": False}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    major = f"v{version.split('.')[0]}.{version.split('.')[1]}"
    (bin_dir / "version.json").write_text(
        json.dumps(
            {"current_version": major, "releases": [], "fetched_at": None},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def build_stage(
    platform_name: str,
    stage_root: Path,
    *,
    work: Path,
    win_python_build: Path | None,
    linux_python: Path | None,
    wheel: Path,
) -> Path:
    if stage_root.exists():
        shutil.rmtree(stage_root)
    app = stage_root / "MindSportsStudio"
    (app / "bin").mkdir(parents=True)
    (app / "data").mkdir(parents=True)
    (app / "lib").mkdir(parents=True)
    (app / "firmware").mkdir(parents=True)
    (app / "tmp").mkdir(parents=True)

    if not (ROOT / "firmware" / "resources" / "renderer" / "index.html").is_file():
        raise RuntimeError(
            "renderer build missing; run ./scripts/build_renderer.sh before packaging"
        )
    cache = work / "downloads"
    # Firmware payload.
    copy_tree(ROOT / "firmware" / "code", app / "firmware" / "code")
    copy_tree(ROOT / "firmware" / "resources", app / "firmware" / "resources")
    if platform_name == "windows":
        prepare_windows_espeak(app / "firmware" / "resources", cache)
    # Seed both A/B slots from the packaged payload.
    for slot in ("A", "B"):
        copy_tree(app / "firmware" / "code", app / "firmware" / slot / "code")
        copy_tree(
            app / "firmware" / "resources",
            app / "firmware" / slot / "resources",
        )

    # Editable language files.
    copy_tree(ROOT / "data" / "lang", app / "data" / "lang")
    # Root self-description / license / design notes.
    for name in ("README.md", "LICENSE", "DESIGN.md"):
        source = ROOT / name
        if source.is_file():
            shutil.copy2(source, app / name)

    # Shared external programs.
    prepare_stockfish(app / "lib" / "stockfish", platform_name, cache)

    if platform_name == "windows":
        assert win_python_build is not None
        prepare_windows_python(win_python_build, app / "lib" / "python", wheel)
        prepare_windows_chromium(app / "lib" / "chrome-headless-shell", cache)
        daemon = build_daemon_windows(work, app / "bin", win_python_build)
        # Top-level launcher is the same frozen daemon executable.
        shutil.copy2(daemon, app / "MindSportsStudio.exe")
    else:
        assert linux_python is not None
        prepare_linux_python(linux_python, app / "lib" / "python", wheel)
        prepare_linux_chromium(app / "lib" / "chrome-headless-shell")
        daemon = build_daemon_linux(work, app / "bin", linux_python)
        launcher = app / "MindSportsStudio"
        try:
            launcher.symlink_to(Path("bin") / "MindSportsStudioDaemon")
        except OSError:
            shutil.copy2(daemon, launcher)
            launcher.chmod(0o755)
        run_script = ROOT / "run.sh"
        if run_script.is_file():
            shutil.copy2(run_script, app / "run.sh")
            (app / "run.sh").chmod(0o755)

    # License notices (copy after python-chess extraction so its license is
    # always present even in a fresh checkout).
    copy_tree(ROOT / "lib" / "licenses", app / "lib" / "licenses")
    write_state(app / "bin", APP_VERSION)
    return app


def package_windows_portable(app: Path, output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    zip_bin = shutil.which("zip")
    if zip_bin:
        run([zip_bin, "-qr", "-6", str(output), app.name], cwd=app.parent)
    else:
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for path in sorted(app.rglob("*")):
                arcname = path.relative_to(app.parent).as_posix()
                if path.is_dir():
                    zf.writestr(arcname + "/", b"")
                else:
                    zf.write(path, arcname)
    return output


def package_windows_installer(app: Path, output: Path, *, work: Path, version: str) -> Path:
    nsis_root = work / "nsis"
    makensis = shutil.which("makensis")
    nsis_dir = None
    if makensis is None:
        candidate = nsis_root / "usr" / "bin" / "makensis"
        if not candidate.is_file():
            # Obtain Ubuntu/Debian NSIS without requiring root.
            apt = shutil.which("apt-get")
            dpkg_deb = shutil.which("dpkg-deb")
            if not apt or not dpkg_deb:
                raise RuntimeError("makensis or apt-get is required to build the installer")
            nsis_root.mkdir(parents=True, exist_ok=True)
            run([apt, "download", "nsis", "nsis-common"], cwd=nsis_root)
            for deb in nsis_root.glob("*.deb"):
                run([dpkg_deb, "-x", str(deb), str(nsis_root)])
            candidate = nsis_root / "usr" / "bin" / "makensis"
        makensis = str(candidate)
        nsis_dir = str(nsis_root / "usr" / "share" / "nsis")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    env = os.environ.copy()
    if nsis_dir:
        env["NSISDIR"] = nsis_dir
    script = ROOT / "scripts" / "windows_installer.nsi"
    run(
        [
            makensis,
            f"-DAPP_VERSION={version}",
            f"-DAPP_SOURCE={app.resolve()}",
            f"-DOUTPUT_FILE={output.resolve()}",
            str(script),
        ],
        env=env,
    )
    return output


def package_linux_portable(app: Path, output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    env = os.environ.copy()
    env["XZ_OPT"] = "-6 -T0"
    run(
        ["tar", "-C", str(app.parent), "-cJf", str(output), app.name],
        env=env,
    )
    return output


def directory_size_kb(root: Path) -> int:
    total = 0
    for item in root.rglob("*"):
        if item.is_file() and not item.is_symlink():
            total += item.stat().st_size
    return max(1, (total + 1023) // 1024)


def package_deb(app: Path, output: Path, *, work: Path, version: str) -> Path:
    root = work / "deb-root"
    if root.exists():
        shutil.rmtree(root)
    opt = root / "opt" / "mindsportsstudio"
    opt.parent.mkdir(parents=True)
    copy_tree(app, opt, ignore_artifacts=False)

    (root / "usr" / "bin").mkdir(parents=True)
    launcher = root / "usr" / "bin" / "mindsportsstudio"
    launcher.write_text(
        """#!/bin/sh
set -eu
APP_ROOT=/opt/mindsportsstudio
USER_DATA="${XDG_DATA_HOME:-$HOME/.local/share}/MindSportsStudio"
USER_ROOT="$USER_DATA/runtime"
APP_VERSION="$(cat "$APP_ROOT/.package-version" 2>/dev/null || echo unknown)"
CURRENT_VERSION="$(cat "$USER_ROOT/.package-version" 2>/dev/null || echo "")"
if [ ! -x "$USER_ROOT/bin/MindSportsStudioDaemon" ] || [ "$CURRENT_VERSION" != "$APP_VERSION" ]; then
  mkdir -p "$USER_ROOT/bin" "$USER_ROOT/data" "$USER_ROOT/tmp"
  rm -rf "$USER_ROOT/firmware"
  cp -a "$APP_ROOT/firmware" "$USER_ROOT/firmware"
  cp -a "$APP_ROOT/bin/." "$USER_ROOT/bin/"
  if [ ! -d "$USER_ROOT/data/lang" ]; then
    cp -a "$APP_ROOT/data/lang" "$USER_ROOT/data/lang"
  fi
  for doc in README.md LICENSE DESIGN.md; do
    if [ -f "$APP_ROOT/$doc" ]; then cp -a "$APP_ROOT/$doc" "$USER_ROOT/$doc"; fi
  done
  ln -sfn "$APP_ROOT/lib" "$USER_ROOT/lib"
  printf '%s' "$APP_VERSION" > "$USER_ROOT/.package-version"
fi
export MINDSPORTS_ROOT="$USER_ROOT"
export MINDSPORTS_DATA_DIR="$USER_ROOT/data"
export MINDSPORTS_TMP_DIR="$USER_ROOT/tmp"
export MINDSPORTS_STATE_DIR="$USER_ROOT/bin"
export MINDSPORTS_RUNTIME_DIR="$USER_ROOT/tmp/runtime"
exec "$USER_ROOT/bin/MindSportsStudioDaemon" "$@"
""",
        encoding="utf-8",
    )
    launcher.chmod(0o755)

    applications = root / "usr" / "share" / "applications"
    applications.mkdir(parents=True)
    (applications / "mindsportsstudio.desktop").write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=MindSportsStudio\n"
        "Comment=Multi-mind-sport desktop platform (Chess, Bridge, ...)\n"
        "Exec=/usr/bin/mindsportsstudio\n"
        "Icon=mindsportsstudio\n"
        "Terminal=false\n"
        "Categories=Game;BoardGame;\n"
        "Keywords=chess;bridge;mind sports;stockfish;lichess;\n",
        encoding="utf-8",
    )
    icons = root / "usr" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    icons.mkdir(parents=True)
    icon = ROOT / "firmware" / "resources" / "chess" / "icon.svg"
    if icon.is_file():
        shutil.copy2(icon, icons / "mindsportsstudio.svg")

    docs = root / "usr" / "share" / "doc" / "mindsportsstudio"
    docs.mkdir(parents=True)
    for name, target_name in (("README.md", "README.md"), ("LICENSE", "copyright")):
        source = ROOT / name
        if source.is_file():
            shutil.copy2(source, docs / target_name)

    control_dir = root / "DEBIAN"
    control_dir.mkdir()
    installed_size = directory_size_kb(root)
    (control_dir / "control").write_text(
        "Package: mindsportsstudio\n"
        f"Version: {version}\n"
        "Section: games\n"
        "Priority: optional\n"
        "Architecture: amd64\n"
        "Maintainer: Cmprssntl <cmprssntl@users.noreply.github.com>\n"
        f"Installed-Size: {installed_size}\n"
        f"Depends: {DEB_DEPENDS}\n"
        "Homepage: https://github.com/Cmprssntl/MindSportsStudio\n"
        "Description: Multi-mind-sport desktop platform with local engines\n"
        " MindSportsStudio integrates chess and other mind sports in a\n"
        " desktop application with a bundled Python runtime, Chromium\n"
        " headless shell, Stockfish 19, eSpeak NG and editable language\n"
        " files.  User data is stored in the XDG data directory and the\n"
        " A/B firmware slots support OTA updates.\n",
        encoding="utf-8",
    )
    (control_dir / "control").chmod(0o644)
    (control_dir / "postinst").write_text(
        "#!/bin/sh\n"
        "set -e\n"
        "if command -v update-desktop-database >/dev/null 2>&1; then\n"
        "  update-desktop-database -q /usr/share/applications || true\n"
        "fi\n"
        "if command -v gtk-update-icon-cache >/dev/null 2>&1; then\n"
        "  gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (control_dir / "postrm").write_text(
        "#!/bin/sh\n"
        "set -e\n"
        "if command -v update-desktop-database >/dev/null 2>&1; then\n"
        "  update-desktop-database -q /usr/share/applications || true\n"
        "fi\n"
        "if command -v gtk-update-icon-cache >/dev/null 2>&1; then\n"
        "  gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (control_dir / "postinst").chmod(0o755)
    (control_dir / "postrm").chmod(0o755)
    (opt / ".package-version").write_text(version, encoding="utf-8")

    # md5sums
    checksums: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(root).as_posix()
        if relative.startswith("DEBIAN/"):
            continue
        checksums.append(f"{hashlib.md5(path.read_bytes()).hexdigest()}  {relative}")
    (control_dir / "md5sums").write_text("\n".join(checksums) + "\n", encoding="utf-8")

    for path in root.rglob("*"):
        if path.is_dir():
            path.chmod(0o755)
        elif path.is_file() and not path.is_symlink():
            if path.stat().st_mode & 0o111:
                path.chmod(0o755)
            else:
                path.chmod(0o644)

    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    run(
        [
            "dpkg-deb",
            "--root-owner-group",
            "-Zxz",
            "-z6",
            "--build",
            str(root),
            str(output),
        ]
    )
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=APP_VERSION)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK)
    parser.add_argument(
        "--targets",
        choices=("all", "windows", "linux", "windows-portable", "windows-installer", "deb", "linux-portable"),
        default="all",
    )
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="reuse staged trees under --work-dir when packaging",
    )
    args = parser.parse_args(argv)
    work = args.work_dir.resolve()
    output_dir = args.output_dir.resolve()
    cache = work / "downloads"
    work.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    version = args.version
    artifacts: list[Path] = []

    need_windows = args.targets in {
        "all",
        "windows",
        "windows-portable",
        "windows-installer",
    }
    need_linux = args.targets in {"all", "linux", "deb", "linux-portable"}
    wheel = download(cache, "chess")

    if need_windows:
        win_python_build = ensure_win_python_build(work)
        stage = work / "stage-windows"
        app = stage / "MindSportsStudio"
        if not args.skip_build or not (app / "MindSportsStudio.exe").is_file():
            log("staging Windows release tree ...")
            app = build_stage(
                "windows",
                stage,
                work=work,
                win_python_build=win_python_build,
                linux_python=None,
                wheel=wheel,
            )
        else:
            log("reusing existing Windows staging tree")
        if args.targets in {"all", "windows", "windows-portable"}:
            log("building Windows portable archive ...")
            artifacts.append(
                package_windows_portable(
                    app,
                    output_dir / f"MindSportsStudio-{version}-windows-x64-portable.zip",
                )
            )
        if args.targets in {"all", "windows", "windows-installer"}:
            log("building Windows installer ...")
            artifacts.append(
                package_windows_installer(
                    app,
                    output_dir / f"MindSportsStudio-{version}-windows-x64-setup.exe",
                    work=work,
                    version=version,
                )
            )

    if need_linux:
        linux_python = find_linux_python()
        stage = work / "stage-linux"
        app = stage / "MindSportsStudio"
        if not args.skip_build or not (app / "bin" / "MindSportsStudioDaemon").is_file():
            log("staging Linux release tree ...")
            app = build_stage(
                "linux",
                stage,
                work=work,
                win_python_build=None,
                linux_python=linux_python,
                wheel=wheel,
            )
        else:
            log("reusing existing Linux staging tree")
        if args.targets in {"all", "linux", "linux-portable"}:
            log("building Linux portable archive ...")
            artifacts.append(
                package_linux_portable(
                    app,
                    output_dir / f"MindSportsStudio-{version}-linux-x64-portable.tar.xz",
                )
            )
        if args.targets in {"all", "linux", "deb"}:
            log("building Debian package ...")
            artifacts.append(
                package_deb(
                    app,
                    output_dir / f"mindsportsstudio_{version}_amd64.deb",
                    work=work,
                    version=version,
                )
            )

    sums = output_dir / "SHA256SUMS"
    lines = []
    for artifact in artifacts:
        digest = sha256_file(artifact)
        lines.append(f"{digest}  {artifact.name}")
        log(f"{artifact.name}: {artifact.stat().st_size / (1024 * 1024):.1f} MiB  sha256={digest}")
    if lines:
        sums.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
