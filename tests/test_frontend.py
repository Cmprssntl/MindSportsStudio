from __future__ import annotations

import os as _os
import sys as _sys
from pathlib import Path as _Path
from types import SimpleNamespace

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

import unittest


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def post(self, method: str, params: dict) -> None:
        self.calls.append((method, params))


class FakeRoot:
    def __init__(self, clipboard: str) -> None:
        self.clipboard = clipboard

    def clipboard_get(self, **kwargs):
        if not self.clipboard:
            raise RuntimeError("clipboard empty")
        return self.clipboard


def make_window(clipboard: str = ""):
    from mindsports.frontend.window import RenderWindow

    window = RenderWindow.__new__(RenderWindow)
    window._closing = False
    window.client = FakeClient()
    window.root = FakeRoot(clipboard)
    return window


def key_event(keysym: str, char: str = "", state: int = 0):
    return SimpleNamespace(keysym=keysym, char=char, state=state)


class FrontendKeyTests(unittest.TestCase):
    def test_ctrl_v_pastes_clipboard_through_cdp(self) -> None:
        token = "lip_abcdefghijklmnopqrstuvwxyz0123456789"
        window = make_window(token)
        window._on_key_press(key_event("v", "\x16", state=0x4))
        self.assertEqual(
            window.client.calls,
            [("Input.insertText", {"text": token})],
        )

    def test_paste_virtual_binding_and_shift_insert(self) -> None:
        window = make_window("令牌-123")
        window._on_paste_event(key_event("v", "\x16", state=0x4))
        window._on_key_press(key_event("Insert", "", state=0x1))
        self.assertEqual(
            [params["text"] for method, params in window.client.calls if method == "Input.insertText"],
            ["令牌-123", "令牌-123"],
        )

    def test_ctrl_a_sends_select_all_command(self) -> None:
        window = make_window()
        window._on_key_press(key_event("a", "\x01", state=0x4))
        methods = [method for method, _ in window.client.calls]
        self.assertEqual(methods, ["Input.dispatchKeyEvent", "Input.dispatchKeyEvent"])
        self.assertEqual(window.client.calls[0][1]["commands"], ["selectAll"])
        self.assertEqual(window.client.calls[0][1]["modifiers"], 2)

    def test_regular_text_still_inserted_and_modified_letters_do_not_insert_text(self) -> None:
        window = make_window()
        window._on_key_press(key_event("x", "x", state=0))
        window._on_key_press(key_event("c", "\x03", state=0x4))
        methods = [method for method, _ in window.client.calls]
        self.assertEqual(
            methods,
            ["Input.insertText", "Input.dispatchKeyEvent", "Input.dispatchKeyEvent"],
        )
        self.assertEqual(window.client.calls[0][1], {"text": "x"})


if __name__ == "__main__":
    unittest.main()
