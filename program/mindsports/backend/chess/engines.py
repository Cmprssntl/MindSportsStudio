"""Engine discovery, UCI subprocess wrapper, built-ins and ELO estimator."""

from __future__ import annotations

import math
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ...paths import app_root, bundled_stockfish_dir, data_dir as _paths_data_dir, engines_dir
from . import parse_move, require_chess

STOCKFISH_RELEASE = "sf_19"

# Lower/upper bounds of the built-in Stockfish UCI_Elo option.  The wrapper
# clamps requested strength into this window; harmless for non-SF engines.
STOCKFISH_ELO_MIN = 1320
STOCKFISH_ELO_MAX = 3190

# Strength presets fixed in the rating-based matchmaking model.  A requested
# player rating is mapped onto the bundled Stockfish UCI_Elo range.
DEFAULT_PLAYER_RATING = 1500

_RATING_RE = re.compile(r"Estimated rating:\s*(\d+)")


def data_dir() -> Path:
    """User data directory for downloaded engines and the profile database."""
    return _paths_data_dir()


def bundled_stockfish_path(root: Path | None = None) -> Path | None:
    """Locate a bundled Stockfish binary under ``resources/vendor/stockfish``."""
    binary_name = "stockfish.exe" if sys.platform == "win32" else "stockfish"
    if root is None:
        bundled_dir = bundled_stockfish_dir()
    else:
        bundled_dir = Path(root) / "resources" / "vendor" / "stockfish"
    candidates = [
        bundled_dir / binary_name,
        bundled_dir / "stockfish",
        bundled_dir / "stockfish.exe",
        engines_dir() / binary_name,
    ]
    for candidate in candidates:
        if candidate.is_file() and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
            return candidate.resolve()
    return None


def write_bundled_stockfish(target: Path) -> bool:
    """Copy the bundled Stockfish binary into the user data engines folder.

    The binary is intentionally not committed to git (it is large) and lives
    in ``resources/vendor/stockfish/`` in a prepared distribution. When present
    we mirror it into the writable data directory so the backend can report the
    built-in engine as available without touching read-only resources.
    """
    target = target.resolve()
    if target.is_file():
        return True
    for source in (
        bundled_stockfish_dir() / "stockfish",
        bundled_stockfish_dir() / "stockfish.exe",
        app_root() / "resources" / "vendor" / "stockfish" / "stockfish",
    ):
        if source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            if sys.platform != "win32":
                target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            return True
    return False


def find_engine_binary(custom_path: str | None = None) -> Path | None:
    """Resolve a custom UCI path, or the built-in Stockfish binary.

    An explicitly supplied custom path never silently falls back to the
    bundled engine: if it is missing the custom engine is reported unavailable.
    """
    if custom_path:
        path = Path(custom_path).expanduser()
        if path.is_file() and (sys.platform == "win32" or os.access(path, os.X_OK)):
            return path.resolve()
        return None
    override = os.environ.get("MINDSPORTS_STOCKFISH", "").strip()
    if override:
        path = Path(override).expanduser()
        if path.is_file():
            return path.resolve()
    installed = engines_dir() / ("stockfish.exe" if sys.platform == "win32" else "stockfish")
    if installed.is_file():
        return installed
    bundled = bundled_stockfish_path()
    if bundled is not None:
        return bundled
    found = shutil.which("stockfish")
    if found:
        return Path(found).resolve()
    return None


def default_asset() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "linux" and machine in {"x86_64", "amd64"}:
        return "stockfish-linux-x86-64-universal.tar.gz"
    if system == "linux" and machine in {"aarch64", "arm64"}:
        return "stockfish-linux-arm64-universal.tar.gz"
    if system == "darwin":
        return "stockfish-macos-universal.tar.gz"
    if system == "windows" and machine in {"x86_64", "amd64"}:
        return "stockfish-windows-x86-64-universal.zip"
    raise RuntimeError(f"Unsupported platform: {system} {machine}; download manually.")


def download_stockfish(dest_dir: Path | None = None, *, version: str | None = None) -> Path:
    """Download and install the bundled Stockfish release for this platform."""
    target_dir = dest_dir or engines_dir()
    version = version or os.environ.get("STOCKFISH_VERSION", STOCKFISH_RELEASE)
    asset = os.environ.get("STOCKFISH_ASSET", default_asset())
    url = (
        "https://github.com/official-stockfish/Stockfish/releases/download/"
        f"{version}/{asset}"
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / asset
        urllib.request.urlretrieve(url, archive)
        if asset.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(tmp)
        else:
            with tarfile.open(archive) as tf:
                tf.extractall(tmp)
        binaries = [
            item
            for item in Path(tmp).rglob("*")
            if item.is_file()
            and "stockfish" in item.name.lower()
            and not item.name.lower().endswith((".md", ".txt", ".nnue"))
        ]
        if not binaries:
            raise RuntimeError("No Stockfish binary found in the archive.")
        binary = max(binaries, key=lambda item: item.stat().st_size)
        target = target_dir / ("stockfish.exe" if sys.platform == "win32" else "stockfish")
        target.write_bytes(binary.read_bytes())
        target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return target


def rating_to_elo(rating: int) -> int:
    """Map an abstract player rating onto Stockfish's UCI_Elo window."""
    return max(STOCKFISH_ELO_MIN, min(STOCKFISH_ELO_MAX, int(round(rating))))


def estimate_stockfish_rating(binary: Path | str, *, nodes: int = 100_000) -> int:
    """Estimate an engine's strength for the sandbox rating helper.

    Some engines expose a self-estimated rating line; otherwise a short
    calibrated match against the built-in Minimax player is used.  The result
    is only a reference value and the user can always edit it manually.
    """
    try:
        proc = subprocess.run(
            [str(binary)],
            input=(
                "uci\n"
                "setoption name UCI_Elo 2000\n"
                "position startpos\n"
                f"go nodes {int(nodes)}\n"
                "quit\n"
            ),
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"could not run engine: {exc}") from exc
    match = _RATING_RE.search(proc.stdout or "")
    if match:
        return int(match.group(1))
    return estimate_elo_from_matches(binary)


def estimate_elo_from_matches(
    binary: Path | str, *, games: int = 4, time_limit: float = 0.04
) -> int:
    """Calibrated mini-match against built-in Minimax (depth 2, anchor ~1500)."""
    from .players import BuiltinEngine, BuiltinSpec

    engine = UCIEngine(binary)
    builtin = BuiltinEngine(BuiltinSpec("minimax", depth=2))
    chess = require_chess()
    anchor = 1500
    score = 0.0
    played = 0
    try:
        for index in range(max(1, games)):
            board = chess.Board()
            engine_color = chess.WHITE if index % 2 == 0 else chess.BLACK
            while not board.is_game_over(claim_draw=True) and board.ply() < 60:
                if board.turn == engine_color:
                    move = engine.choose_move(board, time_limit=time_limit, depth=4)
                else:
                    move = builtin.choose_move(board, time_limit=time_limit, depth=2)
                if move is None or move not in board.legal_moves:
                    break
                board.push(move)
            outcome = board.outcome(claim_draw=True)
            played += 1
            if outcome is None:
                score += 0.5
            elif outcome.winner == engine_color:
                score += 1.0
    finally:
        engine.close()
    if played == 0:
        return anchor
    fraction = max(0.05, min(0.95, score / played))
    return int(round(anchor + 400.0 * math.log10(fraction / (1.0 - fraction))))


@dataclass
class Strength:
    """Configurable engine strength sent to UCI engines."""

    skill_level: int = 20
    target_elo: int | None = None
    depth: int = 0
    time_limit: float = 0.8
    threads: int = 1
    hash_mb: int = 128
    auto_resign_cp: int = 1500

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_level": self.skill_level,
            "target_elo": self.target_elo,
            "depth": self.depth,
            "time_limit": self.time_limit,
            "threads": self.threads,
            "hash_mb": self.hash_mb,
            "auto_resign_cp": self.auto_resign_cp,
        }


class UCIEngine:
    """Minimal synchronous UCI wrapper with reusable engine process state."""

    def __init__(
        self,
        binary: Path | str,
        *,
        name: str = "Stockfish",
        strength: Strength | None = None,
    ) -> None:
        self.binary = Path(binary).expanduser().resolve()
        self.name = name
        self.strength = strength or Strength()
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.RLock()
        self._info: dict[str, Any] = {}

    def _ensure(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        if not self.binary.is_file():
            raise RuntimeError(f"UCI engine not found: {self.binary}")
        try:
            proc = subprocess.Popen(
                [str(self.binary)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            raise RuntimeError(f"could not start engine {self.binary}: {exc}") from exc
        self._proc = proc
        self._configure()
        return proc

    def _send(self, line: str) -> None:
        proc = self._ensure()
        assert proc.stdin is not None
        proc.stdin.write(line + "\n")
        proc.stdin.flush()

    def _read_until(self, predicate, timeout: float = 15.0) -> None:
        proc = self._ensure()
        assert proc.stdout is not None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            text = line.strip()
            if predicate(text):
                return

    def _configure(self) -> None:
        self._send("uci")
        options: set[str] = set()
        info_name: str | None = None

        def on_line(text: str) -> bool:
            nonlocal info_name
            if text.startswith("id name "):
                info_name = text[len("id name ") :].strip()
            if text.startswith("option name "):
                options.add(text[len("option name ") :].split(" type ", 1)[0].strip())
            return text == "uciok"

        self._read_until(on_line)
        if info_name:
            self.name = info_name
        self._info = {"name": info_name or self.name, "options": sorted(options)}
        setup: list[str] = []
        if "Threads" in options:
            setup.append(f"setoption name Threads value {max(1, int(self.strength.threads))}")
        if "Hash" in options:
            setup.append(f"setoption name Hash value {max(16, int(self.strength.hash_mb))}")
        if self.strength.target_elo is not None and "UCI_Elo" in options:
            elo = rating_to_elo(self.strength.target_elo)
            setup.append("setoption name UCI_LimitStrength value true")
            setup.append(f"setoption name UCI_Elo value {elo}")
            if "Skill Level" in options:
                setup.append("setoption name Skill Level value 20")
        else:
            if "Skill Level" in options:
                skill = max(0, min(20, int(self.strength.skill_level)))
                setup.append(f"setoption name Skill Level value {skill}")
            if "UCI_LimitStrength" in options:
                setup.append("setoption name UCI_LimitStrength value false")
        for command in setup:
            self._send(command)
        self._send("isready")
        self._read_until(lambda text: text == "readyok")

    def set_strength(self, strength: Strength) -> None:
        with self._lock:
            self.strength = strength
            if self._proc is None or self._proc.poll() is not None:
                return
            proc = self._proc
            assert proc.stdin is not None
            if strength.target_elo is not None:
                self._send("setoption name UCI_LimitStrength value true")
                self._send(f"setoption name UCI_Elo value {rating_to_elo(strength.target_elo)}")
                self._send("setoption name Skill Level value 20")
            else:
                self._send("setoption name UCI_LimitStrength value false")
                self._send(f"setoption name Skill Level value {max(0, min(20, strength.skill_level))}")
            self._send(f"setoption name Threads value {max(1, int(strength.threads))}")
            self._send(f"setoption name Hash value {max(16, int(strength.hash_mb))}")
            self._send("isready")
            self._read_until(lambda text: text == "readyok")

    def choose_move(
        self,
        board: Any,
        *,
        time_limit: float | None = None,
        depth: int | None = None,
    ) -> Any:
        """Search the position and return a legal ``chess.Move`` (or ``None``)."""
        with self._lock:
            require_chess()
            self._ensure()
            self._send("ucinewgame")
            self._send(f"position fen {board.fen()}")
            limit_depth = depth if depth is not None else self.strength.depth
            limit_time = (
                time_limit if time_limit is not None else self.strength.time_limit
            )
            go = "go"
            if limit_depth and int(limit_depth) > 0:
                go += f" depth {int(limit_depth)}"
            if limit_time and float(limit_time) > 0:
                go += f" movetime {max(1, int(round(float(limit_time) * 1000)))}"
            self._send(go)
            best: str | None = None
            try:
                proc = self._ensure()
                assert proc.stdout is not None
                deadline = time.monotonic() + max(5.0, float(limit_time or 1.0) * 4 + 5)
                while time.monotonic() < deadline:
                    line = proc.stdout.readline()
                    if not line:
                        break
                    text = line.strip()
                    if text.startswith("bestmove "):
                        parts = text.split()
                        if len(parts) >= 2 and parts[1] not in {"(none)", "0000"}:
                            best = parts[1]
                        break
            except (OSError, ValueError):
                best = None
            if not best:
                return None
            try:
                return parse_move(board, best)
            except Exception:  # noqa: BLE001
                return None

    def ping(self) -> tuple[bool, str]:
        try:
            with self._lock:
                self._ensure()
            return True, f"{self.name} ready"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)

    def close(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.write("quit\n")
                proc.stdin.flush()
            proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        finally:
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stdin is not None:
                    proc.stdin.close()
            except Exception:  # noqa: BLE001
                pass
