"""Python frontend window: display a headless Chromium screencast via Tk."""

from __future__ import annotations

import base64
import threading
import tkinter as tk
from typing import Any, Callable

from ..cdp import CDPClient, ConnectionClosed
from ..net import backend_healthy

_SPECIAL_KEYS: dict[str, tuple[str, str, int]] = {
    "Return": ("Enter", "Enter", 13),
    "KP_Enter": ("Enter", "Enter", 13),
    "BackSpace": ("Backspace", "Backspace", 8),
    "Tab": ("Tab", "Tab", 9),
    "Escape": ("Escape", "Escape", 27),
    "Delete": ("Delete", "Delete", 46),
    "Left": ("ArrowLeft", "ArrowLeft", 37),
    "Up": ("ArrowUp", "ArrowUp", 38),
    "Right": ("ArrowRight", "ArrowRight", 39),
    "Down": ("ArrowDown", "ArrowDown", 40),
    "Home": ("Home", "Home", 36),
    "End": ("End", "End", 35),
    "Prior": ("PageUp", "PageUp", 33),
    "Next": ("PageDown", "PageDown", 34),
    "space": (" ", "Space", 32),
}


def _modifiers(state: int) -> int:
    # Tk state masks: Shift=1, Control=4, Mod1(Alt)=8, Mod4(Super)=64.
    # CDP modifiers: Alt=1, Ctrl=2, Meta=4, Shift=8.
    bits = 0
    if state & 0x8:
        bits |= 1
    if state & 0x4:
        bits |= 2
    if state & 0x40:
        bits |= 4
    if state & 0x1:
        bits |= 8
    return bits


class RenderWindow:
    def __init__(
        self,
        backend_url: str,
        target: dict[str, Any],
        stop_event: threading.Event,
        on_ready: Callable[[], None],
        runtime_dir: Any = None,
    ) -> None:
        self.backend_url = backend_url
        self.target = target
        self.stop_event = stop_event
        self.on_ready = on_ready
        self.runtime_dir = runtime_dir
        self._closing = False
        self._quit_requested = False
        self._exit_code = 0
        self._error: str | None = None
        self._health_error: str | None = None
        self._resize_job: str | None = None
        self._pending_size: tuple[int, int] = (0, 0)
        self._frame_lock = threading.Lock()
        self._frame_ready = threading.Event()
        self._frame_data: str | None = None
        self._photo: tk.PhotoImage | None = None
        self._image_item: int | None = None
        self._frame_w = 0
        self._frame_h = 0
        self._off_x = 0
        self._off_y = 0
        self._last_click = (0.0, "", 0.0, 0.0, 1)

        ws_url = str(target.get("webSocketDebuggerUrl") or "")
        if not ws_url:
            raise RuntimeError("Chromium target has no webSocketDebuggerUrl")
        self.client = CDPClient(ws_url)
        self.client.add_event_handler(self._on_cdp_event)

        self.root = tk.Tk()
        self.root.title("MindSportsStudio")
        self.root.geometry("1360x900")
        self.root.minsize(900, 650)
        self.root.configure(bg="#11151c")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.canvas = tk.Canvas(
            self.root, bg="#11151c", highlightthickness=0, width=1360, height=900
        )
        self.canvas.pack(fill="both", expand=True)
        self.canvas.focus_set()
        self.canvas.bind("<ButtonPress-1>", lambda event: self._on_pointer(event, "left", True))
        self.canvas.bind("<ButtonRelease-1>", lambda event: self._on_pointer(event, "left", False))
        self.canvas.bind("<ButtonPress-3>", lambda event: self._on_pointer(event, "right", True))
        self.canvas.bind("<ButtonRelease-3>", lambda event: self._on_pointer(event, "right", False))
        self.canvas.bind("<ButtonPress-2>", lambda event: self._on_pointer(event, "middle", True))
        self.canvas.bind("<ButtonRelease-2>", lambda event: self._on_pointer(event, "middle", False))
        self.canvas.bind("<B1-Motion>", lambda event: self._on_motion(event, 1))
        self.canvas.bind("<B2-Motion>", lambda event: self._on_motion(event, 4))
        self.canvas.bind("<B3-Motion>", lambda event: self._on_motion(event, 2))
        self.canvas.bind("<Button-4>", lambda event: self._on_wheel(event, -120))
        self.canvas.bind("<Button-5>", lambda event: self._on_wheel(event, 120))
        self.canvas.bind("<MouseWheel>", lambda event: self._on_wheel(event, int(event.delta)))
        self.canvas.bind("<Configure>", self._on_configure)
        self.root.bind("<KeyPress>", self._on_key_press)
        self.root.bind("<KeyRelease>", self._on_key_release)
        self.canvas.bind("<Control-v>", self._on_paste_event)
        self.root.bind("<Control-v>", self._on_paste_event)

        self.root.update_idletasks()
        width = max(320, self.canvas.winfo_width())
        height = max(240, self.canvas.winfo_height())
        self.client.send("Page.enable")
        try:
            self.client.send("Page.bringToFront")
        except Exception:  # noqa: BLE001
            pass
        self._set_viewport(width, height)
        self.client.send("Page.startScreencast", {"format": "png", "everyNthFrame": 1})
        self.root.update()
        self._health_thread = threading.Thread(
            target=self._health_loop, name="frontend-health", daemon=True
        )
        self._health_thread.start()
        self.on_ready()
        self.root.after(16, self._tick)

    def _health_loop(self) -> None:
        failures = 0
        while not self.stop_event.is_set() and not self._closing:
            if self.runtime_dir is not None:
                try:
                    if (self.runtime_dir / "exit.request").exists():
                        self._quit_requested = True
                        return
                except OSError:
                    pass
            if backend_healthy(self.backend_url, timeout=1.0):
                failures = 0
            else:
                failures += 1
                if failures >= 5:
                    self._health_error = "backend stopped responding"
                    return
            if self.stop_event.wait(1.0):
                return

    def _set_viewport(self, width: int, height: int) -> None:
        try:
            self.client.send(
                "Emulation.setDeviceMetricsOverride",
                {
                    "width": width,
                    "height": height,
                    "deviceScaleFactor": 1,
                    "mobile": False,
                },
                timeout=5.0,
            )
        except Exception:  # noqa: BLE001
            pass

    def _on_cdp_event(self, method: str, params: dict[str, Any]) -> None:
        if method == "Page.screencastFrame":
            data = str(params.get("data", ""))
            if data:
                with self._frame_lock:
                    self._frame_data = data
                self._frame_ready.set()
            session_id = params.get("sessionId")
            if session_id is not None:
                self.client.post("Page.screencastFrameAck", {"sessionId": session_id})
        elif method == "Page.javascriptDialogOpening":
            self.client.post("Page.handleJavaScriptDialog", {"accept": True})

    def _on_configure(self, event: Any) -> None:
        if event.widget is not self.canvas:
            return
        width, height = int(event.width), int(event.height)
        if width < 10 or height < 10:
            return
        self._pending_size = (width, height)
        if self._resize_job is None:
            self._resize_job = self.root.after(80, self._apply_resize)

    def _apply_resize(self) -> None:
        self._resize_job = None
        width, height = self._pending_size
        if width >= 10 and height >= 10 and not self._closing:
            self._set_viewport(width, height)

    def _to_page(self, x: int, y: int) -> tuple[float, float] | None:
        if self._frame_w <= 0 or self._frame_h <= 0:
            return None
        px = x - self._off_x
        py = y - self._off_y
        if px < 0 or py < 0 or px >= self._frame_w or py >= self._frame_h:
            return None
        return float(px), float(py)

    def _on_pointer(self, event: Any, button: str, pressed: bool) -> None:
        self.canvas.focus_set()
        point = self._to_page(event.x, event.y)
        if point is None or self._closing:
            return
        x, y = point
        now = float(event.time)
        if pressed:
            last_time, last_button, last_x, last_y, _count = self._last_click
            if (
                button == last_button
                and now - last_time < 400
                and abs(x - last_x) < 6
                and abs(y - last_y) < 6
            ):
                click_count = 2
            else:
                click_count = 1
            self._last_click = (now, button, x, y, click_count)
        else:
            click_count = int(self._last_click[4]) if button == self._last_click[1] else 1
        params = {
            "type": "mousePressed" if pressed else "mouseReleased",
            "x": x,
            "y": y,
            "button": button,
            "buttons": ({"left": 1, "right": 2, "middle": 4}[button] if pressed else 0),
            "clickCount": click_count,
            "modifiers": _modifiers(int(event.state)),
        }
        self.client.post("Input.dispatchMouseEvent", params)

    def _on_motion(self, event: Any, buttons: int) -> None:
        point = self._to_page(event.x, event.y)
        if point is None or self._closing:
            return
        self.client.post(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseMoved",
                "x": point[0],
                "y": point[1],
                "buttons": buttons,
                "modifiers": _modifiers(int(event.state)),
            },
        )

    def _on_wheel(self, event: Any, delta_y: int) -> None:
        point = self._to_page(event.x, event.y)
        if point is None or self._closing:
            return
        self.client.post(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseWheel",
                "x": point[0],
                "y": point[1],
                "deltaX": 0,
                "deltaY": delta_y,
                "modifiers": _modifiers(int(event.state)),
            },
        )

    def _read_clipboard(self) -> str:
        """Read text from the system clipboard (X11/Windows/macOS via Tk)."""
        for target in ("UTF8_STRING", "STRING"):
            try:
                value = self.root.clipboard_get(type=target)
            except Exception:  # noqa: BLE001 - unsupported selection type
                continue
            if isinstance(value, str) and value:
                return value
        try:
            value = self.root.clipboard_get()
            if isinstance(value, str):
                return value
        except Exception:  # noqa: BLE001 - empty/unavailable clipboard
            pass
        return ""

    def _dispatch_key_shortcut(self, event: Any, key: str, code: str, vk: int, modifiers: int, commands: list[str] | None = None) -> None:
        params: dict[str, Any] = {
            "type": "keyDown",
            "key": key,
            "code": code,
            "windowsVirtualKeyCode": vk,
            "nativeVirtualKeyCode": vk,
            "modifiers": modifiers,
        }
        if commands:
            params["commands"] = commands
        self.client.post("Input.dispatchKeyEvent", params)
        self.client.post(
            "Input.dispatchKeyEvent",
            {
                "type": "keyUp",
                "key": key,
                "code": code,
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
                "modifiers": modifiers,
            },
        )

    def _on_key_press(self, event: Any) -> None:
        if self._closing:
            return
        modifiers = _modifiers(int(event.state))
        keysym = str(event.keysym)
        control = bool(modifiers & 0x2)
        shift = bool(modifiers & 0x8)
        if control or (shift and keysym in {"Insert", "Delete"}):
            lower = keysym.lower()
            paste = (control and lower == "v") or (shift and keysym == "Insert")
            if paste:
                text = self._read_clipboard()
                if text:
                    self.client.post("Input.insertText", {"text": text})
                return
            copy = (control and lower == "c") or (control and keysym == "Insert")
            if copy:
                self._dispatch_key_shortcut(event, "c", "KeyC", 67, modifiers, ["copy"])
                return
            cut = (control and lower == "x") or (shift and keysym == "Delete")
            if cut:
                self._dispatch_key_shortcut(event, "x", "KeyX", 88, modifiers, ["cut"])
                return
            if control and lower == "a":
                self._dispatch_key_shortcut(event, "a", "KeyA", 65, modifiers, ["selectAll"])
                return
            if len(keysym) == 1 and keysym.isalpha():
                upper = keysym.upper()
                vk = ord(upper)
                self._dispatch_key_shortcut(
                    event, lower, f"Key{upper}", vk, modifiers
                )
                return
        if keysym in _SPECIAL_KEYS:
            key, code, vk = _SPECIAL_KEYS[keysym]
            params: dict[str, Any] = {
                "type": "keyDown",
                "key": key,
                "code": code,
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
                "modifiers": modifiers,
            }
            if key in (" ", "Enter"):
                params["text"] = " " if key == " " else "\r"
            self.client.post("Input.dispatchKeyEvent", params)
            return
        char = str(event.char or "")
        if len(char) == 1 and ord(char) >= 32 and not (modifiers & 0x3):
            self.client.post("Input.insertText", {"text": char})

    def _on_paste_event(self, event: Any) -> str:
        if self._closing:
            return "break"
        text = self._read_clipboard()
        if text:
            self.client.post("Input.insertText", {"text": text})
        return "break"

    def _on_key_release(self, event: Any) -> None:
        if self._closing:
            return
        keysym = str(event.keysym)
        if keysym not in _SPECIAL_KEYS:
            return
        key, code, vk = _SPECIAL_KEYS[keysym]
        self.client.post(
            "Input.dispatchKeyEvent",
            {
                "type": "keyUp",
                "key": key,
                "code": code,
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
                "modifiers": _modifiers(int(event.state)),
            },
        )

    def _tick(self) -> None:
        if self._closing:
            return
        if self.stop_event.is_set() or self._quit_requested:
            self._finish(0)
            return
        if self._health_error:
            self._error = self._health_error
            self._finish(1)
            return
        if self.client.closed:
            self._error = f"Chromium connection closed: {self.client.close_error or 'unknown'}"
            self._finish(1)
            return
        if self._frame_ready.is_set():
            with self._frame_lock:
                data = self._frame_data
                self._frame_data = None
            self._frame_ready.clear()
            if data:
                self._show_frame(data)
        self.root.after(16, self._tick)

    def _show_frame(self, data: str) -> None:
        try:
            photo = tk.PhotoImage(data=base64.b64decode(data))
        except Exception:  # noqa: BLE001 - malformed/duplicate frame
            return
        self._photo = photo
        self._frame_w = photo.width()
        self._frame_h = photo.height()
        canvas_w = max(1, self.canvas.winfo_width())
        canvas_h = max(1, self.canvas.winfo_height())
        self._off_x = max(0, (canvas_w - self._frame_w) // 2)
        self._off_y = max(0, (canvas_h - self._frame_h) // 2)
        if self._image_item is None:
            self._image_item = self.canvas.create_image(
                self._off_x, self._off_y, anchor="nw", image=self._photo
            )
        else:
            self.canvas.coords(self._image_item, self._off_x, self._off_y)
            self.canvas.itemconfigure(self._image_item, image=self._photo)

    def _on_close(self) -> None:
        self._finish(0)

    def _finish(self, code: int) -> None:
        if self._closing:
            return
        self._closing = True
        self._exit_code = code
        try:
            self.client.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def run(self) -> tuple[int, str | None]:
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            self._finish(0)
        return self._exit_code, self._error


def run_window(
    backend_url: str,
    target: dict[str, Any],
    stop_event: threading.Event,
    on_ready: Callable[[], None],
    runtime_dir: Any = None,
) -> tuple[int, str | None]:
    """Create and run the Tk screencast window.

    Raises RuntimeError/ImportError if Tk or the CDP connection cannot start.
    """
    try:
        window = RenderWindow(backend_url, target, stop_event, on_ready, runtime_dir)
    except ConnectionClosed as exc:
        raise RuntimeError(str(exc)) from exc
    return window.run()
