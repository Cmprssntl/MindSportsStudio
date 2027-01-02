"""Version parsing/ordering and OTA package selection.

Version format:
    major release: ``v<A>.<B>``          (e.g. v1.0, v1.1, v2.0)
    small release: ``v<A>.<B>+<C>.<D>``  (e.g. v1.0+0.1, belongs to v1.0)

Ordering: v1.0 < v1.0+0.1 < v1.0+0.2 < v1.1 < v1.1+0.1 < v2.0.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

_VERSION_RE = re.compile(r"^v(?P<a>\d+)\.(?P<b>\d+)(?:\+(?P<c>\d+)\.(?P<d>\d+))?$")


@dataclass(frozen=True)
class Version:
    text: str
    a: int
    b: int
    small: bool
    c: int = 0
    d: int = 0

    @property
    def key(self) -> tuple[int, int, int, int, int]:
        return (self.a, self.b, 1 if self.small else 0, self.c, self.d)

    @property
    def major_text(self) -> str:
        return f"v{self.a}.{self.b}"

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.key < other.key

    def __le__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.key <= other.key

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.key > other.key

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.key >= other.key

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.key == other.key

    def __hash__(self) -> int:
        return hash(self.key)


def parse_version(text: str) -> Version:
    raw = str(text).strip()
    match = _VERSION_RE.match(raw)
    if not match:
        raise ValueError(f"invalid version (expected vA.B or vA.B+C.D): {text!r}")
    a = int(match.group("a"))
    b = int(match.group("b"))
    c_raw = match.group("c")
    small = c_raw is not None
    c = int(c_raw) if c_raw is not None else 0
    d = int(match.group("d")) if small else 0
    return Version(text=raw, a=a, b=b, small=small, c=c, d=d)


def is_major_version(text: str) -> bool:
    return not parse_version(text).small


def major_of(text: str) -> str:
    return parse_version(text).major_text


def _compare(v: Version, op: str, target: Version) -> bool:
    if op == ">=":
        return v >= target
    if op == ">":
        return v > target
    if op == "<=":
        return v <= target
    if op == "<":
        return v < target
    if op in ("==", "="):
        return v == target
    if op == "!=":
        return v != target
    raise ValueError(f"unsupported comparator: {op}")


def _match_single(version: str, condition: Any) -> bool:
    if condition is None:
        return True
    if isinstance(condition, (list, tuple)):
        return any(_match_single(version, item) for item in condition)
    if isinstance(condition, dict):
        return all(_match_single(version, expr) for expr in condition.values())
    if isinstance(condition, bool):
        return condition
    expr = str(condition).strip()
    if not expr or expr in {"*", "any"}:
        return True
    current = parse_version(version)
    # Space or comma separated comparators: ">=v1.0 <v1.1", "v1.0, v1.0+0.1"
    tokens = [tok for tok in re.split(r"[\s,]+", expr) if tok]
    if len(tokens) > 1:
        # Bare version tokens mean equality; all comparators must match.
        for token in tokens:
            if token[0] in "<>=!":
                if not _match_single(version, token):
                    return False
            else:
                if current != parse_version(token):
                    return False
        return True
    op_match = re.match(r"^(>=|<=|==|!=|>|<|=)?\s*(.+)$", expr)
    if not op_match:
        return False
    op = op_match.group(1) or "=="
    target = parse_version(op_match.group(2))
    return _compare(current, op, target)


def version_matches(version: str, condition: Any) -> bool:
    """Evaluate a manifest trigger condition against one version."""
    return _match_single(version, condition)


def trigger_matches(condition: Any, from_version: str, to_version: str) -> bool:
    """Evaluate a trigger ``when`` condition against original and target versions."""
    if not condition:
        return True
    if isinstance(condition, dict):
        for key, expr in condition.items():
            lowered = str(key).lower()
            if lowered in {"from", "from_version", "from_versions", "source"}:
                if not _match_single(from_version, expr):
                    return False
            elif lowered in {"to", "to_version", "to_versions", "target"}:
                if not _match_single(to_version, expr):
                    return False
            elif lowered in {"both", "any", "version"}:
                if not (_match_single(from_version, expr) or _match_single(to_version, expr)):
                    return False
            else:
                # Unknown condition key: fail closed rather than silently running.
                return False
        return True
    # Plain condition/list applies to the original installed version.
    return _match_single(from_version, condition)


def release_kind(release: dict[str, Any]) -> str:
    kind = str(release.get("kind") or "").strip().lower()
    if kind in {"full", "incremental"}:
        return kind
    return "full" if is_major_version(str(release["version"])) else "incremental"


def _release_map(releases: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for release in releases:
        version = str(release.get("version") or release.get("tag") or "").strip()
        if not version:
            continue
        try:
            parse_version(version)
        except ValueError:
            continue
        item = dict(release)
        item["version"] = version
        item["kind"] = release_kind(item)
        result[version] = item
    return result


def select_packages(
    releases: Iterable[dict[str, Any]],
    current_version: str,
    target_version: str,
    modified: bool = False,
) -> list[dict[str, Any]]:
    """Select the ordered full/incremental package chain for an OTA update.

    A modified partition (or a cross-major update) starts from the required
    full package baseline and then applies small-version incrementals in order.
    Passing ``modified=True`` for the current version also performs a same-version
    repair (full baseline + incrementals up to current).
    """
    current = parse_version(current_version)
    target = parse_version(target_version)
    if current > target:
        raise ValueError(f"target version {target_version} is older than {current_version}")
    available = _release_map(releases)
    if target_version not in available:
        raise ValueError(f"target release {target_version} not found in release list")
    same_major = major_of(current_version) == major_of(target_version)
    selected: list[dict[str, Any]] = []

    if same_major and not modified:
        if current == target:
            raise ValueError("already at target version")
        candidates = []
        for version_text, release in available.items():
            parsed = parse_version(version_text)
            if parsed.major_text != major_of(target_version):
                continue
            if current < parsed <= target:
                candidates.append((parsed, release))
        candidates.sort(key=lambda item: item[0].key)
        selected = [release for _, release in candidates]
        if not selected or selected[-1]["version"] != target_version:
            raise ValueError("incremental chain is incomplete for target version")
        for release in selected:
            if release_kind(release) != "incremental":
                raise ValueError(
                    f"expected incremental package for {release['version']}, got full"
                )
        return selected

    base_major = (
        major_of(target_version) if not same_major else major_of(current_version)
    )
    if same_major and current < parse_version(base_major):
        # Only possible if current is before its major baseline, which is invalid.
        raise ValueError("current version precedes its major baseline")
    if base_major not in available:
        raise ValueError(f"full package baseline {base_major} not found in release list")
    base = available[base_major]
    if release_kind(base) != "full":
        raise ValueError(f"baseline {base_major} is not a full package")
    selected.append(base)
    candidates = []
    for version_text, release in available.items():
        parsed = parse_version(version_text)
        if parsed.major_text != base_major:
            continue
        if parse_version(base_major) < parsed <= target:
            candidates.append((parsed, release))
    candidates.sort(key=lambda item: item[0].key)
    for _, release in candidates:
        if release_kind(release) != "incremental":
            raise ValueError(
                f"expected incremental package for {release['version']}, got full"
            )
        selected.append(release)
    if selected[-1]["version"] != target_version:
        raise ValueError("incremental chain is incomplete for target version")
    return selected
