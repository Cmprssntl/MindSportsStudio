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

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition not met before timeout")


def request_json(url: str, *, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=2) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


class BackendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime = Path(self.tmp.name)
        env = os.environ.copy()
        env.setdefault("MINDSPORTS_DATA_DIR", str(self.runtime / "data"))
        env.setdefault("MINDSPORTS_DISABLE_ANALYSIS", "1")
        self.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "mindsports.backend",
                "--runtime-dir",
                str(self.runtime),
                "--renderer-dir",
                str(ROOT / "firmware" / "resources" / "renderer"),
            ],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def info_file():
            path = self.runtime / "backend.json"
            if not path.is_file():
                return None
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                return None

        self.info = wait_until(info_file)
        self.base = self.info["url"]

    def tearDown(self) -> None:
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        self.tmp.cleanup()

    def test_health_catalog_and_demo_session(self) -> None:
        status, health = request_json(self.base + "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["pid"], self.proc.pid)

        _, catalog = request_json(self.base + "/api/catalog")
        ids = [game["id"] for game in catalog["games"]]
        self.assertEqual(ids, ["demo", "chess", "bridge"])
        self.assertEqual(catalog["games"][0]["available"], True)
        chess_available = catalog["games"][1]["available"]
        self.assertIsInstance(chess_available, bool)

        status, session = request_json(
            self.base + "/api/games/demo/sessions", method="POST", body={}
        )
        self.assertEqual(status, 201)
        self.assertEqual(session["state"]["counter"], 0)

        sid = session["session_id"]
        _, updated = request_json(
            self.base + f"/api/sessions/{sid}/actions",
            method="POST",
            body={"action": {"type": "increment", "amount": 2}},
        )
        self.assertEqual(updated["state"]["counter"], 2)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            request_json(
                self.base + f"/api/sessions/{sid}/actions",
                method="POST",
                body={"action": {"type": "bogus"}},
            )
        self.assertEqual(ctx.exception.code, 400)

        if chess_available:
            status, chess = request_json(
                self.base + "/api/games/chess/options"
            )
            self.assertEqual(status, 200)
            self.assertIn("engines", chess)
            status, chess_session = request_json(
                self.base + "/api/games/chess/sessions",
                method="POST",
                body={
                    "mode": "sandbox",
                    "sandbox": {
                        "white": {"id": "human", "name": "Player"},
                        "black": {"id": "builtin:minimax"},
                    },
                },
            )
            self.assertEqual(status, 201)
            self.assertEqual(
                chess_session["session_id"],
                chess_session["state"]["session_id"],
            )
            chess_sid = chess_session["session_id"]
            _, moved = request_json(
                self.base + f"/api/sessions/{chess_sid}/actions",
                method="POST",
                body={"action": {"type": "move", "move": "e2e4"}},
            )
            self.assertEqual(moved["state"]["moves"][0]["san"], "e4")
            with urllib.request.urlopen(
                urllib.request.Request(
                    self.base + f"/api/sessions/{chess_sid}", method="DELETE"
                ),
                timeout=2,
            ) as response:
                self.assertEqual(response.status, 200)
        else:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                request_json(
                    self.base + "/api/games/chess/sessions", method="POST", body={}
                )
            self.assertEqual(ctx.exception.code, 400)

    def test_static_renderer_served(self) -> None:
        with urllib.request.urlopen(self.base + "/", timeout=2) as response:
            html = response.read().decode("utf-8")
        self.assertIn("MindSportsStudio", html)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.base + "/../../README.md", timeout=2)
        self.assertEqual(ctx.exception.code, 403)

    def test_editable_lang_files_served(self) -> None:
        with urllib.request.urlopen(self.base + "/lang/zh-Hans.json", timeout=2) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["locale"], "zh-Hans")
        self.assertIn("catalog", payload)
        with urllib.request.urlopen(self.base + "/lang/en.json", timeout=2) as response:
            english = json.loads(response.read().decode("utf-8"))
        self.assertEqual(english["locale"], "en")
        self.assertEqual(english["general"]["language"], "Language")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.base + "/lang/../../README.md", timeout=2)
        self.assertEqual(ctx.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.base + "/lang/missing.json", timeout=2)
        self.assertEqual(ctx.exception.code, 404)

    def test_app_settings_persist(self) -> None:
        status, payload = request_json(self.base + "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {})
        status, saved = request_json(
            self.base + "/api/settings",
            method="POST",
            body={
                "ui_scale": 130,
                "animation_ms": 650,
                "ui_theme": "dark",
                "ui_language": "en",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(saved["ui_scale"], 130)
        self.assertEqual(saved["animation_ms"], 650)
        self.assertEqual(saved["ui_theme"], "dark")
        self.assertEqual(saved["ui_language"], "en")
        status, loaded = request_json(self.base + "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(loaded["ui_scale"], 130)
        self.assertEqual(loaded["animation_ms"], 650)
        self.assertEqual(loaded["ui_theme"], "dark")
        self.assertEqual(loaded["ui_language"], "en")
        settings_file = self.runtime / "data" / "settings.json"
        self.assertTrue(settings_file.is_file())

    def test_app_exit_request(self) -> None:
        status, payload = request_json(
            self.base + "/api/app/exit", method="POST", body={}
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        request_file = self.runtime / "exit.request"
        self.assertTrue(request_file.is_file())
        request_file.unlink()

    def test_audio_status_and_settings_gate(self) -> None:
        status, info = request_json(self.base + "/api/audio/status")
        self.assertEqual(status, 200)
        self.assertIn("move", info["sounds"])
        self.assertIn("speech_engine", info)
        request_json(
            self.base + "/api/settings",
            method="POST",
            body={"board_sound_enabled": False, "move_announce_enabled": False},
        )
        status, sound = request_json(
            self.base + "/api/audio/play",
            method="POST",
            body={"type": "sound", "name": "move"},
        )
        self.assertEqual(status, 200)
        self.assertFalse(sound["queued"])
        self.assertEqual(sound["reason"], "disabled")
        status, speech = request_json(
            self.base + "/api/audio/play",
            method="POST",
            body={"type": "announce", "text": "白方走 e四"},
        )
        self.assertEqual(status, 200)
        self.assertFalse(speech["queued"])
        self.assertEqual(speech["reason"], "disabled")

    def test_sigterm_cleans_runtime_file(self) -> None:
        self.proc.send_signal(signal.SIGTERM)
        self.assertEqual(self.proc.wait(timeout=5), 0)
        self.assertFalse((self.runtime / "backend.json").exists())


if __name__ == "__main__":
    unittest.main()
