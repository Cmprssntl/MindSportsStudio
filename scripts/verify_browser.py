#!/usr/bin/env python3
"""Verify the project-vendored chromium-headless-shell distribution.

Release packages ship the Linux x86_64 kernel and its license files directly under
`lib/chrome-headless-shell/`; the large runtime directories are excluded from git
history. Nothing is downloaded at startup.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "firmware" / "code"
if str(CODE) not in sys.path:
    sys.path.insert(0, str(CODE))

from mindsports.browser import (  # noqa: E402
    bundled_browser_path,
    bundled_browser_version,
    bundled_platform_key,
)


def bundle_root(root: Path | None = None) -> Path:
    base = Path(root) if root is not None else ROOT
    return base / "lib" / "chrome-headless-shell"


def check(root: Path | None = None) -> int:
    base = Path(root) if root is not None else ROOT
    platform_key = bundled_platform_key()
    if platform_key is None:
        sys.stderr.write(
            "[ERROR] no bundled Chromium build for this platform; "
            "install Chromium/Chrome or set MINDSPORTS_CHROMIUM\n"
        )
        return 1
    path = bundled_browser_path(base)
    if path is None:
        sys.stderr.write(
            f"[ERROR] bundled Chromium missing at "
            f"{bundle_root(base) / platform_key / 'chromium-headless-shell'}; "
            "restore lib/chrome-headless-shell/linux64 from a release package\n"
        )
        return 1
    licenses = bundle_root(base) / "licenses" / "chromium-headless-shell.copyright"
    if not licenses.is_file():
        sys.stderr.write(f"[ERROR] bundled Chromium license file missing: {licenses}\n")
        return 1
    version_file = bundle_root(base) / (
        "VERSION.win64" if platform_key == "win64" else "VERSION"
    )
    version = (
        version_file.read_text(encoding="utf-8").strip()
        if version_file.is_file()
        else bundled_browser_version(platform_key)
    )
    label = "Chrome for Testing headless shell" if platform_key == "win64" else "Debian chromium-headless-shell"
    print(f"Bundled Chromium ready: {path} ({label} {version})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 0 if the bundled browser and license metadata are present",
    )
    parser.parse_args(argv)
    return check()


if __name__ == "__main__":
    raise SystemExit(main())
