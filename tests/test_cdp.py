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
from pathlib import Path

from mindsports import browser
from mindsports.cdp import CDPClient
from mindsports.net import allocate_port

ROOT = Path(__file__).resolve().parents[1]
BUNDLED = browser.bundled_browser_path(ROOT)


@unittest.skipUnless(BUNDLED is not None, "bundled headless Chromium not installed")
class CDPIntegrationTests(unittest.TestCase):
    def test_screencast_and_runtime_evaluate(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        runtime = Path(tmp.name)
        env = os.environ.copy()
        env["MINDSPORTS_DATA_DIR"] = str(runtime / "data")
        backend = subprocess.Popen(
            [sys.executable, "-m", "mindsports.backend", "--runtime-dir", str(runtime)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        chrome = None
        client = None
        try:
            url = ""
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                info_file = runtime / "backend.json"
                if info_file.is_file():
                    try:
                        url = json.loads(info_file.read_text(encoding="utf-8"))["url"] + "/"
                        break
                    except (OSError, ValueError, KeyError):
                        pass
                time.sleep(0.05)
            self.assertTrue(url, "backend did not start")

            cdp_port = allocate_port()
            args = browser.build_chromium_args(
                url, cdp_port, runtime / "profile", headless=True
            )
            chrome = browser.launch_chromium(str(BUNDLED), args, runtime / "chromium.log")
            target = browser.wait_for_cdp(cdp_port, url, timeout=10.0, process=chrome)
            ws_url = target.get("webSocketDebuggerUrl")
            self.assertTrue(ws_url)

            client = CDPClient(str(ws_url))
            frames: list[int] = []

            def on_event(method: str, params: dict) -> None:
                if method == "Page.screencastFrame":
                    frames.append(len(str(params.get("data", ""))))
                    client.post(
                        "Page.screencastFrameAck", {"sessionId": params.get("sessionId")}
                    )

            client.add_event_handler(on_event)
            client.send("Page.enable")
            client.send(
                "Emulation.setDeviceMetricsOverride",
                {"width": 1000, "height": 700, "deviceScaleFactor": 1, "mobile": False},
            )
            client.send("Page.startScreencast", {"format": "png", "everyNthFrame": 1})

            deadline = time.monotonic() + 5
            while not frames and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(frames, "no screencast frame received")

            expression = (
                'document.title + " | " + '
                '(document.querySelector(".title-card h1")?.textContent || "") + " | " + '
                '(document.querySelector("[data-app-action=open-general-settings]")?.textContent || "")'
            )
            value = ""
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                result = client.send(
                    "Runtime.evaluate", {"expression": expression, "returnByValue": True}
                )
                value = str(result.get("result", {}).get("value", ""))
                if "MindSportsStudio" in value and "通用设置" in value:
                    break
                time.sleep(0.1)
            self.assertIn("MindSportsStudio", value)
            self.assertIn("通用设置", value)
        finally:
            if client is not None:
                client.close()
            if chrome is not None and chrome.poll() is None:
                chrome.terminate()
                try:
                    chrome.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    chrome.kill()
            if backend.poll() is None:
                backend.send_signal(signal.SIGTERM)
                try:
                    backend.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    backend.kill()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
