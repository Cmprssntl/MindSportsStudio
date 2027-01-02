"""GitHub release fetching, package planning and downloading."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .. import paths
from .package import OtaError, _normalize_digest, sha256_file
from .state import read_version_info, write_version_info
from .versioning import (
    is_major_version,
    parse_version,
    select_packages,
)

DEFAULT_REPO = "Cmprssntl/MindSportsStudio"
USER_AGENT = "MindSportsStudio-OTA/1.0"


def github_api_url() -> str:
    override = os.environ.get("MINDSPORTS_GITHUB_API_URL", "").strip()
    if override:
        return override
    repo = os.environ.get("MINDSPORTS_GITHUB_REPO", "").strip() or DEFAULT_REPO
    return f"https://api.github.com/repos/{repo}/releases?per_page=100"


def _http_get_json(url: str, timeout: float = 15.0) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _http_get_text(url: str, timeout: float = 15.0) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def _sha_from_checksum_asset(asset: dict[str, Any], filename: str, timeout: float) -> str | None:
    url = asset.get("browser_download_url")
    if not url:
        return None
    try:
        text = _http_get_text(str(url), timeout=timeout)
    except (OSError, urllib.error.URLError, TimeoutError):
        return None
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) < 2:
            continue
        digest = _normalize_digest(parts[0])
        if not digest:
            continue
        name = parts[-1].lstrip("*").split("/")[-1]
        if name == filename or name.endswith(filename):
            return digest
    return None


def fetch_releases(timeout: float = 15.0) -> list[dict[str, Any]]:
    """Fetch stable GitHub releases and return normalized release entries."""
    url = github_api_url()
    try:
        payload = _http_get_json(url, timeout=timeout)
    except (OSError, urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise OtaError(f"failed to fetch release list: {exc}") from exc
    if not isinstance(payload, list):
        raise OtaError("release list response is not a list")
    releases: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict) or item.get("draft") or item.get("prerelease"):
            continue
        tag = str(item.get("tag_name") or "").strip()
        try:
            parsed = parse_version(tag)
        except ValueError:
            continue
        assets = item.get("assets") if isinstance(item.get("assets"), list) else []
        zip_asset: dict[str, Any] | None = None
        checksum_assets: list[dict[str, Any]] = []
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            lower = name.lower()
            if lower.endswith(".zip") and zip_asset is None:
                zip_asset = asset
            elif "sha256" in lower or "checksum" in lower:
                checksum_assets.append(asset)
        if zip_asset is None:
            continue
        asset_name = str(zip_asset.get("name") or "")
        digest = _normalize_digest(zip_asset.get("digest"))
        if digest is None:
            for checksum_asset in checksum_assets:
                digest = _sha_from_checksum_asset(checksum_asset, asset_name, timeout)
                if digest:
                    break
        release = {
            "version": parsed.text,
            "tag": tag,
            "kind": "full" if is_major_version(parsed.text) else "incremental",
            "name": item.get("name") or tag,
            "asset_name": asset_name,
            "url": zip_asset.get("browser_download_url"),
            "sha256": digest,
            "published_at": item.get("published_at"),
            "prerelease": False,
            "draft": False,
        }
        if not release["url"]:
            continue
        releases.append(release)
    releases.sort(key=lambda rel: parse_version(str(rel["version"])).key)
    return releases


def check_update(
    current_version: str,
    releases: list[dict[str, Any]],
) -> dict[str, Any]:
    current = parse_version(current_version)
    candidates = []
    for release in releases:
        try:
            parsed = parse_version(str(release.get("version") or ""))
        except ValueError:
            continue
        if parsed > current:
            candidates.append((parsed, release))
    latest = max(candidates, key=lambda item: item[0].key)[1] if candidates else None
    return {
        "current_version": current_version,
        "latest_version": latest["version"] if latest else current_version,
        "update_available": latest is not None,
        "release": latest,
    }


def refresh_releases(manual: bool = False, timeout: float = 15.0) -> dict[str, Any]:
    """Fetch release list, store it in bin/version.json, return check summary."""
    info = read_version_info()
    current = str(info.get("current_version") or "")
    try:
        releases = fetch_releases(timeout=timeout)
    except OtaError as exc:
        return {
            "current_version": current,
            "latest_version": current,
            "update_available": False,
            "releases": info.get("releases", []),
            "error": str(exc),
            "manual": manual,
        }
    info["releases"] = releases
    info["fetched_at"] = time.time()
    write_version_info(info)
    summary = check_update(current, releases)
    summary["releases"] = releases
    summary["error"] = None
    summary["manual"] = manual
    return summary


def plan_update(
    current_version: str,
    target_version: str,
    modified: bool,
    releases: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if releases is None:
        releases = read_version_info().get("releases", [])
    return select_packages(releases, current_version, target_version, modified=modified)


def download_package(
    release: dict[str, Any],
    destination_dir: Path,
    timeout: float = 120.0,
) -> Path:
    destination_dir = Path(destination_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    url = str(release.get("url") or "")
    if not url:
        raise OtaError(f"release {release.get('version')} has no download URL")
    version = str(release.get("version") or "package")
    safe_version = re.sub(r"[^A-Za-z0-9._+-]", "_", version)
    filename = f"MindSportsStudio-{safe_version}.zip"
    target = destination_dir / filename
    tmp = target.with_suffix(".zip.tmp")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, open(tmp, "wb") as out:
            shutil.copyfileobj(response, out)
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise OtaError(f"failed to download {version}: {exc}") from exc
    expected = _normalize_digest(release.get("sha256"))
    if expected:
        actual = sha256_file(tmp)
        if actual != expected:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise OtaError(
                f"downloaded archive checksum mismatch for {version}: "
                f"expected {expected}, got {actual}"
            )
    tmp.replace(target)
    return target
