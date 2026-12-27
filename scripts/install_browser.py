#!/usr/bin/env python3
"""Fetch the pinned, project-bundled chrome-headless-shell binary.

Installs into `resources/vendor/chrome-headless-shell/<platform>/` (gitignored).
The binary is Google's Chrome for Testing `chrome-headless-shell`, a lightweight
headless Chromium kernel with CDP support.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = ROOT / "program"
if str(PROGRAM) not in sys.path:
    sys.path.insert(0, str(PROGRAM))

from mindsports.browser import (  # noqa: E402
    CHROME_HEADLESS_SHELL_VERSION,
    browser_binary_name,
    bundled_browser_path,
    platform_info,
)

DEFAULT_VERSION = CHROME_HEADLESS_SHELL_VERSION
BASE_URL = "https://storage.googleapis.com/chrome-for-testing-public"


def download_url(version: str, platform_key: str) -> str:
    zip_name = f"chrome-headless-shell-{platform_key}.zip"
    return f"{BASE_URL}/{version}/{platform_key}/{zip_name}"


def check() -> int:
    path = bundled_browser_path(ROOT)
    if path is None:
        return 1
    print(path)
    return 0


def install(version: str, force: bool = False) -> int:
    info = platform_info()
    if info is None:
        sys.stderr.write(
            f"[ERROR] unsupported platform: {sys.platform}/{os.uname().machine if hasattr(os, 'uname') else '?'}\n"
        )
        return 1
    platform_key, zip_root = info
    vendor_root = ROOT / "resources" / "vendor" / "chrome-headless-shell"
    target_dir = vendor_root / platform_key
    version_marker = target_dir / ".version"

    if not force and bundled_browser_path(ROOT) is not None:
        marker = version_marker.read_text(encoding="utf-8").strip() if version_marker.is_file() else ""
        if marker in ("", version):
            print(f"Bundled headless Chromium ready: {bundled_browser_path(ROOT)}")
            return 0

    url = download_url(version, platform_key)
    vendor_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".download-", dir=vendor_root) as tmp_name:
        tmp = Path(tmp_name)
        archive = tmp / "browser.zip"
        print(f"Downloading chrome-headless-shell {version} ({platform_key})...")
        print(f"  {url}")
        try:
            with urllib.request.urlopen(url, timeout=60) as response, open(archive, "wb") as handle:
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                last_report = 0
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    handle.write(chunk)
                    done += len(chunk)
                    if total and done - last_report >= 20 * 1024 * 1024:
                        last_report = done
                        print(f"  {done // (1024 * 1024)} / {total // (1024 * 1024)} MiB")
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"[ERROR] download failed: {exc}\n")
            return 1

        extract_dir = tmp / "extract"
        try:
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(extract_dir)
        except (OSError, zipfile.BadZipFile) as exc:
            sys.stderr.write(f"[ERROR] invalid archive: {exc}\n")
            return 1

        extracted_root = extract_dir / zip_root
        if not extracted_root.is_dir():
            sys.stderr.write(f"[ERROR] expected directory missing in archive: {zip_root}\n")
            return 1

        binary = extracted_root / browser_binary_name()
        if not binary.is_file():
            sys.stderr.write(f"[ERROR] browser binary missing in archive: {binary.name}\n")
            return 1
        if sys.platform != "win32":
            for candidate in (binary, *extracted_root.glob("chrome*")):
                if candidate.is_file():
                    candidate.chmod(candidate.stat().st_mode | 0o111)

        staging = vendor_root / (platform_key + ".new")
        if staging.exists():
            shutil.rmtree(staging)
        shutil.move(str(extracted_root), str(staging))
        (staging / ".version").write_text(version + "\n", encoding="utf-8")
        if target_dir.exists():
            shutil.rmtree(target_dir)
        staging.rename(target_dir)

    path = bundled_browser_path(ROOT)
    if path is None:
        sys.stderr.write("[ERROR] browser installed but executable not found\n")
        return 1
    print(f"Installed bundled headless Chromium: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=DEFAULT_VERSION)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--check", action="store_true", help="exit 0 if bundled browser is installed")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    return install(args.version, args.force)


if __name__ == "__main__":
    raise SystemExit(main())
