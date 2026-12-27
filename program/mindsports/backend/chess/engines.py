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

_SCORE_RE = re.compile(r"\bscore (cp|mate) (-?\d+)")
_CALIBRATION_OPENINGS: tuple[tuple[str, ...], ...] = (
    ("e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6"),
    ("e2e4", "c7c5", "g1f3", "d7d6", "d2d4", "c5d4"),
    ("d2d4", "d7d5", "c2c4", "e7e6", "b1c3", "g8f6"),
    ("e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5"),
    ("e2e4", "e7e6", "d2d4", "d7d5", "b1c3", "g8f6"),
    ("d2d4", "g8f6", "c2c4", "g7g6", "b1c3", "d7d5"),
    ("e2e4", "c7c6", "d2d4", "d7d5", "b1c3", "d5e4"),
    ("c2c4", "e7e5", "b1c3", "g8f6", "g2g3", "d7d5"),
)
_CALIBRATION_RATING_MIN = 100
_CALIBRATION_RATING_MAX = 3600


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


def _calibration_anchor(rating: float) -> tuple[int, str]:
    """Pick the nearest known-strength anchor for the current estimate.

    Stockfish can be limited to any UCI_Elo between 1320 and 3190.  For weaker
    engines the built-in Random (400), Greedy (800) and Minimax (1200) players
    provide lower anchors.
    """
    candidates: list[tuple[int, str]] = [
        (400, "random"),
        (800, "greedy"),
        (1200, "minimax"),
    ]
    stockfish_rating = max(
        STOCKFISH_ELO_MIN,
        min(STOCKFISH_ELO_MAX, int(round(rating))),
    )
    candidates.append((stockfish_rating, "stockfish"))
    return min(candidates, key=lambda item: (abs(item[0] - rating), item[1] != "stockfish"))


def _fit_rating(
    observations: list[tuple[int, float]],
    *,
    fallback: float,
    lo: float = _CALIBRATION_RATING_MIN,
    hi: float = _CALIBRATION_RATING_MAX,
) -> int:
    """Maximum-likelihood Elo estimate from match scores against anchors."""
    if not observations:
        return int(round(fallback))
    if all(score >= 0.999 for _, score in observations):
        return int(round(min(hi, max(anchor for anchor, _ in observations) + 400)))
    if all(score <= 0.001 for _, score in observations):
        return int(round(max(lo, min(anchor for anchor, _ in observations) - 400)))

    def log_likelihood(rating: float) -> float:
        total = 0.0
        for anchor, score in observations:
            exponent = max(-12.0, min(12.0, (anchor - rating) / 400.0))
            probability = 1.0 / (1.0 + 10.0 ** exponent)
            probability = max(1e-6, min(1.0 - 1e-6, probability))
            total += score * math.log(probability) + (1.0 - score) * math.log(1.0 - probability)
        return total

    best_rating = float(fallback)
    best_value = -1e18
    coarse = range(int(lo), int(hi) + 1, 25)
    for candidate in coarse:
        value = log_likelihood(float(candidate))
        if value > best_value:
            best_value = value
            best_rating = float(candidate)
    for candidate in range(max(int(lo), int(best_rating) - 25), min(int(hi), int(best_rating) + 25) + 1):
        value = log_likelihood(float(candidate))
        if value > best_value:
            best_value = value
            best_rating = float(candidate)
    return int(round(best_rating))


def _play_calibration_game(
    target: "UCIEngine",
    anchor: Any,
    *,
    target_is_white: bool,
    opening: tuple[str, ...],
    move_time: float,
    max_plies: int,
    evaluator: "UCIEngine",
) -> float:
    """Play one short game and return the target's score (1 / 0.5 / 0)."""
    chess = require_chess()
    board = chess.Board()
    for uci in opening:
        try:
            board.push(chess.Move.from_uci(uci))
        except ValueError:
            break
    target_color = chess.WHITE if target_is_white else chess.BLACK
    target_new_game = True
    anchor_new_game = True
    failed_mover: bool | None = None
    while not board.is_game_over(claim_draw=True) and board.ply() < max_plies:
        mover_is_target = board.turn == target_color
        engine = target if mover_is_target else anchor
        try:
            if mover_is_target:
                move = engine.choose_move(
                    board,
                    time_limit=move_time,
                    depth=0,
                    new_game=target_new_game,
                )
                target_new_game = False
            elif isinstance(engine, UCIEngine):
                move = engine.choose_move(
                    board,
                    time_limit=move_time,
                    depth=0,
                    new_game=anchor_new_game,
                )
                anchor_new_game = False
            else:
                move = engine.choose_move(board, time_limit=move_time)
        except Exception:  # noqa: BLE001 - broken engine loses the game
            move = None
        if move is None or move not in board.legal_moves:
            failed_mover = mover_is_target
            break
        board.push(move)
    if failed_mover is not None:
        return 0.0 if failed_mover else 1.0
    outcome = board.outcome(claim_draw=True)
    if outcome is not None:
        if outcome.winner is None:
            return 0.5
        return 1.0 if outcome.winner == target_color else 0.0
    # Adjudicate long games with a full-strength Stockfish evaluation.
    cp_white = evaluator.evaluate_white(board, depth=7)
    if cp_white is None:
        return 0.5
    target_cp = cp_white if target_color == chess.WHITE else -cp_white
    if target_cp >= 150:
        return 1.0
    if target_cp <= -150:
        return 0.0
    return 0.5


def calibrate_engine_rating(
    binary: Path | str,
    *,
    anchor_binary: Path | str,
    initial_rating: int = DEFAULT_PLAYER_RATING,
    games: int = 8,
    move_time: float = 0.015,
    max_plies: int = 70,
) -> dict[str, Any]:
    """Calibrate an engine by playing games against known-strength anchors.

    The candidate plays short games (alternating colours and varied openings)
    against Stockfish limited to known UCI_Elo strengths (or the built-in
    lower anchors).  Its rating is estimated from the match score and the
    anchors are adjusted each round near the current estimate.
    """
    from .players import BuiltinEngine, BuiltinSpec

    chess = require_chess()
    target_binary = Path(binary).expanduser().resolve()
    anchor_path = Path(anchor_binary).expanduser().resolve()
    if not target_binary.is_file():
        raise ValueError("UCI engine binary not found")
    if not anchor_path.is_file():
        raise ValueError("calibration anchor engine not found (install Stockfish)")

    total_games = max(2, min(20, int(games) // 2 * 2))
    move_time = max(0.005, min(0.5, float(move_time)))
    max_plies = max(20, min(140, int(max_plies)))

    target = UCIEngine(
        target_binary,
        name="Candidate",
        strength=Strength(
            skill_level=20,
            target_elo=None,
            depth=0,
            time_limit=move_time,
            threads=1,
            hash_mb=16,
        ),
    )
    anchor_uci: UCIEngine | None = None
    evaluator: UCIEngine | None = None
    observations: list[tuple[int, float]] = []
    anchor_stats: dict[tuple[int, str], dict[str, Any]] = {}
    wins = draws = losses = 0
    estimate = float(max(STOCKFISH_ELO_MIN, min(STOCKFISH_ELO_MAX, int(initial_rating))))
    try:
        ready, message = target.ping()
        if not ready:
            raise RuntimeError(f"候选引擎无法启动：{message}")
        evaluator = UCIEngine(
            anchor_path,
            name="CalibrationEvaluator",
            strength=Strength(
                skill_level=20,
                target_elo=None,
                depth=0,
                time_limit=move_time + 0.05,
                threads=1,
                hash_mb=16,
            ),
        )
        for round_index in range(total_games // 2):
            anchor_rating, anchor_kind = _calibration_anchor(estimate)
            if anchor_kind == "stockfish":
                if anchor_uci is None:
                    anchor_uci = UCIEngine(
                        anchor_path,
                        name="Anchor Stockfish",
                        strength=Strength(
                            target_elo=anchor_rating,
                            depth=0,
                            time_limit=move_time,
                            threads=1,
                            hash_mb=16,
                        ),
                    )
                else:
                    anchor_uci.set_strength(
                        Strength(
                            target_elo=anchor_rating,
                            depth=0,
                            time_limit=move_time,
                            threads=1,
                            hash_mb=16,
                        )
                    )
                anchor_engine: Any = anchor_uci
                anchor_name = "Stockfish"
            else:
                anchor_engine = BuiltinEngine(
                    BuiltinSpec(anchor_kind, depth=2 if anchor_kind == "minimax" else 0)
                )
                anchor_name = {
                    "random": "Random",
                    "greedy": "Greedy",
                    "minimax": "Minimax",
                }.get(anchor_kind, anchor_kind)
            for pair_index in range(2):
                game_index = round_index * 2 + pair_index
                opening = _CALIBRATION_OPENINGS[game_index % len(_CALIBRATION_OPENINGS)]
                score = _play_calibration_game(
                    target,
                    anchor_engine,
                    target_is_white=(game_index % 2 == 0),
                    opening=opening,
                    move_time=move_time,
                    max_plies=max_plies,
                    evaluator=evaluator,
                )
                observations.append((anchor_rating, score))
                if score >= 0.999:
                    wins += 1
                elif score <= 0.001:
                    losses += 1
                else:
                    draws += 1
                key = (anchor_rating, anchor_kind)
                stat = anchor_stats.setdefault(
                    key,
                    {
                        "rating": anchor_rating,
                        "engine": anchor_name,
                        "games": 0,
                        "wins": 0,
                        "draws": 0,
                        "losses": 0,
                    },
                )
                stat["games"] += 1
                if score >= 0.999:
                    stat["wins"] += 1
                elif score <= 0.001:
                    stat["losses"] += 1
                else:
                    stat["draws"] += 1
            estimate = float(
                _fit_rating(observations, fallback=estimate, lo=_CALIBRATION_RATING_MIN, hi=_CALIBRATION_RATING_MAX)
            )
    finally:
        if anchor_uci is not None:
            anchor_uci.close()
        if evaluator is not None:
            evaluator.close()
        target.close()

    played = len(observations)
    score_total = sum(score for _, score in observations)
    rating = _fit_rating(
        observations,
        fallback=estimate,
        lo=_CALIBRATION_RATING_MIN,
        hi=_CALIBRATION_RATING_MAX,
    )
    anchors = sorted(anchor_stats.values(), key=lambda item: item["rating"])
    return {
        "rating": int(rating),
        "method": "match_vs_anchor",
        "games": played,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "score": round(score_total, 2),
        "anchors": anchors,
        "move_time": move_time,
    }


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

    def evaluate_white(self, board: Any, *, depth: int = 7) -> int | None:
        """Return a quick Stockfish evaluation in centipawns (White's view)."""
        with self._lock:
            chess = require_chess()
            self._ensure()
            self._send(f"position fen {board.fen()}")
            self._send(f"go depth {max(1, int(depth))}")
            proc = self._ensure()
            assert proc.stdout is not None
            score: int | None = None
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                line = proc.stdout.readline()
                if not line:
                    break
                text = line.strip()
                match = _SCORE_RE.search(text)
                if match:
                    kind, raw_value = match.group(1), int(match.group(2))
                    if kind == "cp":
                        score = raw_value
                    else:
                        score = 100_000 if raw_value > 0 else -100_000
                if text.startswith("bestmove "):
                    break
            if score is None:
                return None
            if board.turn == chess.BLACK:
                score = -score
            return score

    def choose_move(
        self,
        board: Any,
        *,
        time_limit: float | None = None,
        depth: int | None = None,
        new_game: bool = True,
    ) -> Any:
        """Search the position and return a legal ``chess.Move`` (or ``None``)."""
        with self._lock:
            require_chess()
            self._ensure()
            if new_game:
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
