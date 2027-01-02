"""Local board sound effects and Chinese move announcements.

Headless Chromium (no audio device, no speech synthesis engine, and the
shell previously ran with muted audio) cannot reliably play Web Audio or
SpeechSynthesis. The renderer
therefore asks the logic process to play bundled sound-pack WAVs and to
synthesize announcements with the bundled eSpeak NG engine, then plays the
result through an available system audio player (``pw-play``/``paplay``/
``aplay``/``ffplay``). Jobs run on a single daemon worker so cues do not
overlap and never block HTTP request handling.
"""

from __future__ import annotations

import os
import queue
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from pathlib import Path
from typing import Any

from .paths import bundled_sounds_dir, bundled_speech_dir, ensure_runtime_dir
from .proc import silent_subprocess_kwargs

# Friendly cue names -> files in firmware/resources/audio/sfx (lowercase WAV names).
SOUND_FILES: dict[str, str] = {
    "move": "move.wav",
    "capture": "capture.wav",
    "check": "check.wav",
    "start": "genericnotify.wav",
    "select": "genericnotify.wav",
    "end": "victory.wav",
    "victory": "victory.wav",
    "defeat": "defeat.wav",
    "draw": "draw.wav",
}

_JOBS: "queue.Queue[tuple[str, str]]" = queue.Queue()
_PENDING = 0
_CONDITION = threading.Condition()
_WORKER: threading.Thread | None = None
_LOCK = threading.Lock()


def _enabled() -> bool:
    return os.environ.get("MINDSPORTS_DISABLE_AUDIO", "").strip().lower() not in {
        "1",
        "true",
        "yes",
    }


_WINSOUND_PLAYER = "__winsound__"


def _player_commands() -> list[list[str]]:
    override = os.environ.get("MINDSPORTS_AUDIO_PLAYER", "").strip()
    if override:
        parsed = shlex.split(override)
        return [parsed] if parsed else []
    players: list[list[str]] = []
    if sys.platform == "win32":
        # The standard-library winsound module plays WAV files on Windows,
        # so no external audio player is required.
        players.append([_WINSOUND_PLAYER])
    for name in ("pw-play", "paplay", "aplay", "ffplay"):
        found = shutil.which(name)
        if found:
            players.append([found])
    return players


def _play_command(player: list[str], path: Path) -> list[str]:
    program = Path(player[0]).name.lower()
    if player and "ffplay" in program:
        return [*player, "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)]
    if player and "aplay" in program:
        return [*player, "-q", str(path)]
    return [*player, str(path)]


def _speech_engine() -> Path | None:
    speech_dir = bundled_speech_dir()
    names = (
        ("espeak-ng.exe", "espeak_ng.exe", "espeak-ng")
        if sys.platform == "win32"
        else ("espeak-ng", "espeak_ng")
    )
    for name in names:
        candidate = speech_dir / name
        if candidate.is_file() and (
            sys.platform == "win32" or os.access(candidate, os.X_OK)
        ):
            return candidate
    return None


def backend_info() -> dict[str, Any]:
    sound_dir = bundled_sounds_dir()
    players = _player_commands()
    available_sounds = [
        name
        for name, filename in SOUND_FILES.items()
        if (sound_dir / filename).is_file()
    ]
    engine = _speech_engine()
    return {
        "enabled": _enabled(),
        "sound_dir": str(sound_dir),
        "sounds": available_sounds,
        "player": players[0][0] if players else None,
        "players": [
            "winsound" if item[0] == _WINSOUND_PLAYER else item[0] for item in players
        ],
        "speech_engine": str(engine) if engine else None,
        "speech_available": bool(engine and players),
    }


def _ensure_worker() -> None:
    global _WORKER
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(
            target=_worker_loop, name="mindsports-audio", daemon=True
        )
        _WORKER.start()


def _enqueue(kind: str, value: str) -> None:
    global _PENDING
    _ensure_worker()
    with _CONDITION:
        _PENDING += 1
    _JOBS.put((kind, value))


def _worker_loop() -> None:
    global _PENDING
    while True:
        kind, value = _JOBS.get()
        try:
            if kind == "sound":
                _perform_sound(value)
            elif kind == "announce":
                _perform_announcement(value)
        except Exception:
            # Audio is best-effort and must never break the backend.
            pass
        finally:
            _JOBS.task_done()
            with _CONDITION:
                _PENDING = max(0, _PENDING - 1)
                _CONDITION.notify_all()


def _wav_timeout(path: Path) -> float:
    override = os.environ.get("MINDSPORTS_AUDIO_TIMEOUT", "").strip()
    if override:
        try:
            return max(0.2, float(override))
        except ValueError:
            pass
    try:
        with wave.open(str(path), "rb") as handle:
            frames = handle.getnframes()
            rate = handle.getframerate()
            duration = frames / rate if rate else 0.0
        return max(3.0, min(30.0, duration + 3.0))
    except (OSError, wave.Error, EOFError):
        return 12.0


def _run_player(path: Path) -> bool:
    players = _player_commands()
    if not players or not path.is_file():
        return False
    timeout = _wav_timeout(path)
    for player in players:
        if player[0] == _WINSOUND_PLAYER:
            try:
                import winsound

                winsound.PlaySound(
                    str(path), winsound.SND_FILENAME | winsound.SND_NODEFAULT
                )
                return True
            except Exception:  # noqa: BLE001 - audio is best-effort
                continue
        try:
            completed = subprocess.run(
                _play_command(player, path),
                timeout=timeout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                **silent_subprocess_kwargs(),
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if completed.returncode == 0:
            return True
    return False


def _perform_sound(name: str) -> None:
    filename = SOUND_FILES.get(name)
    if not filename:
        return
    _run_player(bundled_sounds_dir() / filename)


def _synthesize_speech(text: str, destination: Path) -> bool:
    engine = _speech_engine()
    if engine is None:
        return False
    speech_dir = bundled_speech_dir()
    env = dict(os.environ)
    env["ESPEAK_DATA_PATH"] = str(speech_dir)
    library_parts = [part for part in env.get("LD_LIBRARY_PATH", "").split(os.pathsep) if part]
    if str(speech_dir) not in library_parts:
        library_parts.insert(0, str(speech_dir))
    env["LD_LIBRARY_PATH"] = os.pathsep.join(library_parts)
    try:
        completed = subprocess.run(
            [
                str(engine),
                "-v",
                "cmn",
                "-s",
                "160",
                "-w",
                str(destination),
                text,
            ],
            env=env,
            timeout=10,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            **silent_subprocess_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if completed.returncode != 0:
        return False
    try:
        return destination.is_file() and destination.stat().st_size > 44
    except OSError:
        return False


def _perform_announcement(text: str) -> None:
    audio_dir = ensure_runtime_dir() / "audio"
    try:
        audio_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    fd, raw_path = tempfile.mkstemp(prefix="announce-", suffix=".wav", dir=str(audio_dir))
    os.close(fd)
    path = Path(raw_path)
    try:
        if _synthesize_speech(text, path):
            _run_player(path)
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def submit_sound(name: str) -> dict[str, Any]:
    normalized = str(name or "").strip().lower()
    filename = SOUND_FILES.get(normalized)
    if not filename:
        return {"ok": False, "queued": False, "reason": "unknown sound"}
    if not _enabled():
        return {"ok": True, "queued": False, "reason": "disabled"}
    if not (bundled_sounds_dir() / filename).is_file():
        return {"ok": False, "queued": False, "reason": "sound asset missing"}
    if not _player_commands():
        return {"ok": False, "queued": False, "reason": "no audio player available"}
    _enqueue("sound", normalized)
    return {"ok": True, "queued": True, "type": "sound", "name": normalized}


def submit_announcement(text: str) -> dict[str, Any]:
    clean = " ".join(str(text or "").split())
    if not clean:
        return {"ok": False, "queued": False, "reason": "empty announcement"}
    if len(clean) > 500:
        clean = clean[:500]
    if not _enabled():
        return {"ok": True, "queued": False, "reason": "disabled"}
    if _speech_engine() is None:
        return {"ok": False, "queued": False, "reason": "speech engine missing"}
    if not _player_commands():
        return {"ok": False, "queued": False, "reason": "no audio player available"}
    _enqueue("announce", clean)
    return {"ok": True, "queued": True, "type": "announce", "text": clean}


def wait_until_idle(timeout: float = 5.0) -> bool:
    """Wait until queued audio jobs finish (used by tests)."""
    with _CONDITION:
        return _CONDITION.wait_for(lambda: _PENDING == 0, timeout=timeout)
