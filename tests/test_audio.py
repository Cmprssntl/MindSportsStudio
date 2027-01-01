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

import os
import tempfile
import unittest
from pathlib import Path

from mindsports import audio


class AudioTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.log = root / "played.log"
        self.copy = root / "captured.wav"
        self.player = root / "fake-player.sh"
        self.player.write_text(
            "#!/bin/sh\n"
            'last=""\n'
            'for arg in "$@"; do last="$arg"; done\n'
            'printf "%s\\n" "$last" >> "$MINDSPORTS_TEST_AUDIO_LOG"\n'
            'if [ -n "$MINDSPORTS_TEST_AUDIO_COPY" ]; then '
            'cp "$last" "$MINDSPORTS_TEST_AUDIO_COPY"; fi\n',
            encoding="utf-8",
        )
        self.player.chmod(0o755)
        self._old_env = {
            key: os.environ.get(key)
            for key in (
                "MINDSPORTS_DATA_DIR",
                "MINDSPORTS_RUNTIME_DIR",
                "MINDSPORTS_AUDIO_PLAYER",
                "MINDSPORTS_DISABLE_AUDIO",
                "MINDSPORTS_TEST_AUDIO_LOG",
                "MINDSPORTS_TEST_AUDIO_COPY",
            )
        }
        os.environ["MINDSPORTS_DATA_DIR"] = str(root / "data")
        os.environ["MINDSPORTS_RUNTIME_DIR"] = str(root / "runtime")
        os.environ["MINDSPORTS_AUDIO_PLAYER"] = str(self.player)
        os.environ.pop("MINDSPORTS_DISABLE_AUDIO", None)
        os.environ["MINDSPORTS_TEST_AUDIO_LOG"] = str(self.log)
        os.environ["MINDSPORTS_TEST_AUDIO_COPY"] = str(self.copy)
        audio.wait_until_idle(2.0)

    def tearDown(self) -> None:
        audio.wait_until_idle(5.0)
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_backend_info_lists_bundled_assets(self) -> None:
        info = audio.backend_info()
        self.assertTrue(info["enabled"])
        self.assertIn("move", info["sounds"])
        self.assertIn("capture", info["sounds"])
        self.assertIsNotNone(info["speech_engine"])
        self.assertTrue(info["speech_available"])

    def test_sound_job_plays_bundled_wav(self) -> None:
        result = audio.submit_sound("move")
        self.assertTrue(result["ok"])
        self.assertTrue(result["queued"])
        self.assertTrue(audio.wait_until_idle(5.0))
        played = self.log.read_text(encoding="utf-8").splitlines()
        self.assertTrue(played and played[-1].endswith("move.wav"))
        self.assertTrue(Path(played[-1]).is_file())

    def test_announcement_synthesizes_speech_and_cleans_temp_file(self) -> None:
        result = audio.submit_announcement("白方兵走 e四")
        self.assertTrue(result["ok"])
        self.assertTrue(result["queued"])
        self.assertTrue(audio.wait_until_idle(8.0))
        played = self.log.read_text(encoding="utf-8").splitlines()
        self.assertTrue(played and "announce-" in played[-1])
        self.assertFalse(Path(played[-1]).exists())
        self.assertTrue(self.copy.is_file())
        self.assertGreater(self.copy.stat().st_size, 44)

    def test_invalid_and_disabled_jobs_are_rejected(self) -> None:
        self.assertFalse(audio.submit_sound("bogus")["ok"])
        self.assertFalse(audio.submit_announcement("   ")["ok"])
        os.environ["MINDSPORTS_DISABLE_AUDIO"] = "1"
        disabled = audio.submit_sound("move")
        self.assertTrue(disabled["ok"])
        self.assertFalse(disabled["queued"])


if __name__ == "__main__":
    unittest.main()
