#!/usr/bin/env python3
"""Verify the project-vendored chromium-headless-shell distribution.

The Linux x86_64 kernel and its license files are shipped directly under
`resources/vendor/chrome-headless-shell/`; nothing is downloaded at startup.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = ROOT / "program"
if str(PROGRAM) not in sys.path:
    sys.path.insert(0, str(PROGRAM))

from mindsports.browser import (  # noqa: E402
    CHROME_HEADLESS_SHELL_VERSION,
    bundled_browser_path,
    bundled_platform_key,
)


def bundle_root(root: Path | None = None) -> Path:
    base = Path(root) if root is not None else ROOT
    return base / "resources" / "vendor" / "chrome-headless-shell"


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
            "restore resources/vendor/chrome-headless-shell from the distribution\n"
        )
        return 1
    licenses = bundle_root(base) / "licenses" / "chromium-headless-shell.copyright"
    if not licenses.is_file():
        sys.stderr.write(f"[ERROR] bundled Chromium license file missing: {licenses}\n")
        return 1
    version_file = bundle_root(base) / "VERSION"
    version = (
        version_file.read_text(encoding="utf-8").strip()
        if version_file.is_file()
        else CHROME_HEADLESS_SHELL_VERSION
    )
    print(f"Bundled Chromium ready: {path} (Debian chromium-headless-shell {version})")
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
