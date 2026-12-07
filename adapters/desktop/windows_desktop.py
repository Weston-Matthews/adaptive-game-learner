# adapters/desktop/windows_desktop.py

from __future__ import annotations

import ctypes
from ctypes import wintypes
import time
from typing import Iterable

import mss
from PIL import Image

from adapters.base import ActionOutcome, GameAdapter

user32 = ctypes.windll.user32

# --- DPI Awareness (CRITICAL for 125%/150% Windows scaling) ---
def enable_dpi_awareness() -> None:
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            user32.SetProcessDPIAware()


enable_dpi_awareness()

# --- Win32 Structs & Signatures (64-bit safe) ---
class CURSORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hCursor", wintypes.HANDLE),
        ("ptScreenPos", wintypes.POINT),
    ]


user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.mouse_event.argtypes = [
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t
]
user32.keybd_event.argtypes = [
    wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t
]
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
EXTENDED_VKS = {0x25, 0x26, 0x27, 0x28}  # Arrow keys

STD_CURSORS = {
    "ARROW": 32512,
    "IBEAM": 32513,
    "WAIT": 32514,
    "CROSS": 32515,
    "HAND": 32649,
}

VK_MAP = {
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "tab": 0x09, "backspace": 0x08,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
}
for ch in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[ch] = ord(ch.upper())
for ch in "0123456789":
    VK_MAP[ch] = ord(ch)


def list_visible_windows() -> list[tuple[int, str]]:
    results: list[tuple[int, str]] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
                if title:
                    results.append((int(hwnd), title))
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return results


def _standard_cursor_handles() -> dict[int, str]:
    handles: dict[int, str] = {}
    for name, res_id in STD_CURSORS.items():
        try:
            h = user32.LoadCursorW(None, ctypes.c_void_p(res_id))
            if h:
                handles[int(h)] = name
        except Exception:
            pass
    return handles


def get_cursor_label(std_handles: dict[int, str]) -> tuple[int, str]:
    ci = CURSORINFO()
    ci.cbSize = ctypes.sizeof(CURSORINFO)
    if not user32.GetCursorInfo(ctypes.byref(ci)):
        return 0, "UNKNOWN"
    h = int(ci.hCursor or 0)
    if h in std_handles:
        return h, std_handles[h]
    return h, f"CUSTOM(0x{h & 0xFFFF:04X})"


class WindowsDesktopAdapter(GameAdapter):
    """Captures and drives any visible Windows desktop game window."""

    def __init__(self, window_query: str, settle_s: float = 0.45):
        self.window_query = window_query
        self.settle_s = settle_s
        self.std_handles = _standard_cursor_handles()
        self.hwnd, self.window_title = self._find_window(window_query)
        self._sct = mss.mss()

    def _find_window(self, query: str) -> tuple[int, str]:
        q = query.lower()
        windows = list_visible_windows()
        exact = [(h, t) for h, t in windows if t.strip().lower() == q]
        matches = exact or [(h, t) for h, t in windows if q in t.lower()]
        if not matches:
            available = "\n".join(f"  - {t}" for _, t in list_visible_windows()[:20])
            raise RuntimeError(
                f"No visible window matching '{query}'. Open the game first.\n"
                f"Visible windows:\n{available}"
            )
        return matches[0]

    def _client_rect(self) -> tuple[int, int, int, int]:
        rect = wintypes.RECT()
        user32.GetClientRect(self.hwnd, ctypes.byref(rect))
        pt = wintypes.POINT(0, 0)
        user32.ClientToScreen(self.hwnd, ctypes.byref(pt))
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w <= 10 or h <= 10:
            raise RuntimeError(
                f"Window '{self.window_title}' has size {w}x{h} (is it minimized?)."
            )
        return pt.x, pt.y, w, h

    def viewport_size(self) -> tuple[int, int]:
        _, _, w, h = self._client_rect()
        return w, h

    def focus_window(self) -> None:
        if user32.IsIconic(self.hwnd):
            user32.ShowWindow(self.hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(self.hwnd)
        time.sleep(0.08)

    def norm_to_screen(self, nx: int, ny: int) -> tuple[int, int]:
        nx = max(0, min(1000, nx))
        ny = max(0, min(1000, ny))
        left, top, w, h = self._client_rect()
        sx = left + int(round((nx / 1000.0) * (w - 1)))
        sy = top + int(round((ny / 1000.0) * (h - 1)))
        return sx, sy

    def capture(self) -> Image.Image:
        left, top, w, h = self._client_rect()
        raw = self._sct.grab({"left": left, "top": top, "width": w, "height": h})
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    def _move(self, nx: int, ny: int) -> tuple[int, str]:
        sx, sy = self.norm_to_screen(nx, ny)
        user32.SetCursorPos(sx, sy)
        user32.mouse_event(MOUSEEVENTF_MOVE, 1, 0, 0, 0)
        user32.SetCursorPos(sx, sy)
        time.sleep(0.18)  # Let engine process WM_MOUSEMOVE and swap cursor
        return get_cursor_label(self.std_handles)

    def _left_click(self, nx: int, ny: int) -> str:
        _, label = self._move(nx, ny)
        user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.05)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        return label

    def _right_click(self, nx: int | None = None, ny: int | None = None) -> str:
        if nx is not None and ny is not None:
            _, label = self._move(nx, ny)
        else:
            _, label = get_cursor_label(self.std_handles)
        user32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
        time.sleep(0.07)
        user32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
        return label

    def _drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 18) -> None:
        self._move(x1, y1)
        sx1, sy1 = self.norm_to_screen(x1, y1)
        sx2, sy2 = self.norm_to_screen(x2, y2)
        user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.08)
        for i in range(1, max(2, steps) + 1):
            t = i / max(2, steps)
            cx = int(round(sx1 + (sx2 - sx1) * t))
            cy = int(round(sy1 + (sy2 - sy1) * t))
            user32.SetCursorPos(cx, cy)
            # Zero-delta move triggers WM_MOUSEMOVE in Unity without overshooting SetCursorPos
            user32.mouse_event(MOUSEEVENTF_MOVE, 0, 0, 0, 0)
            time.sleep(0.02)
        time.sleep(0.08)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)

    def _scroll(self, clicks: int) -> None:
        delta = ctypes.c_uint32(clicks * 120).value
        user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, delta, 0)

    def _press_key(self, key_name: str, hold_s: float = 0.08) -> None:
        vk = VK_MAP.get(key_name.lower())
        if vk is None:
            raise ValueError(f"Unsupported key '{key_name}'.")
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        user32.keybd_event(vk, scan, flags, 0)
        time.sleep(hold_s)
        user32.keybd_event(vk, scan, flags | KEYEVENTF_KEYUP, 0)

    def execute(self, commands: Iterable[str]) -> ActionOutcome:
        cmds = [c.strip() for c in commands if c.strip()]
        outcome = ActionOutcome()
        if not cmds:
            return outcome

        self.focus_window()
        # Measure baseline cursor near top-left corner if hovering/clicking
        for raw in cmds:
            parts = raw.split()
            op = parts[0].lower()

            if op == "click" and len(parts) == 3:
                nx, ny = int(parts[1]), int(parts[2])
                cur = self._left_click(nx, ny)
                outcome.executed.append(f"click {nx} {ny}")
                outcome.cursor_events.append(f"({nx},{ny})->{cur}")
                outcome.last_point_norm = (nx, ny)
                time.sleep(self.settle_s)

            elif op == "dclick" and len(parts) == 3:
                nx, ny = int(parts[1]), int(parts[2])
                cur = self._left_click(nx, ny)
                time.sleep(0.08)
                self._left_click(nx, ny)
                outcome.executed.append(f"dclick {nx} {ny}")
                outcome.cursor_events.append(f"({nx},{ny})->{cur}")
                outcome.last_point_norm = (nx, ny)
                time.sleep(self.settle_s)

            elif op == "rclick" and len(parts) in (1, 3):
                if len(parts) == 3:
                    nx, ny = int(parts[1]), int(parts[2])
                    cur = self._right_click(nx, ny)
                    outcome.executed.append(f"rclick {nx} {ny}")
                    outcome.cursor_events.append(f"({nx},{ny})->{cur}")
                    outcome.last_point_norm = (nx, ny)
                else:
                    cur = self._right_click()
                    outcome.executed.append("rclick")
                    outcome.cursor_events.append(f"(in-place)->{cur}")
                time.sleep(self.settle_s)

            elif op == "hover" and len(parts) == 3:
                nx, ny = int(parts[1]), int(parts[2])
                _, cur = self._move(nx, ny)
                outcome.executed.append(f"hover {nx} {ny}")
                outcome.cursor_events.append(f"({nx},{ny})->{cur}")
                outcome.last_point_norm = (nx, ny)
                time.sleep(0.15)

            elif op == "drag" and len(parts) in (5, 6):
                x1, y1, x2, y2 = map(int, parts[1:5])
                steps = min(max(int(parts[5]), 4), 40) if len(parts) == 6 else 18
                self._drag(x1, y1, x2, y2, steps=steps)
                outcome.executed.append(f"drag {x1} {y1} -> {x2} {y2}")
                outcome.last_point_norm = (x2, y2)
                time.sleep(self.settle_s)

            elif op == "scroll" and len(parts) >= 2:
                direction = parts[1].lower()
                amount = int(parts[2]) if len(parts) >= 3 else 3
                clicks = amount if direction == "up" else -amount if direction == "down" else int(direction)
                self._scroll(clicks)
                outcome.executed.append(f"scroll {clicks}")
                time.sleep(0.25)

            elif op == "key" and len(parts) >= 2:
                key_name = parts[1].lower()
                if len(parts) == 4 and parts[2].lower() == "hold":
                    hold_s = min(max(float(parts[3]), 0.05), 3.0)
                    self._press_key(key_name, hold_s=hold_s)
                    outcome.executed.append(f"key {key_name} hold {hold_s:.2f}s")
                    time.sleep(self.settle_s)
                else:
                    repeat = int(parts[2][1:]) if len(parts) == 3 and parts[2].lower().startswith("x") else 1
                    for _ in range(min(repeat, 15)):
                        self._press_key(key_name)
                        time.sleep(0.22)
                    outcome.executed.append(f"key {key_name}" + (f" x{repeat}" if repeat > 1 else ""))

            elif op == "wait":
                sec = float(parts[1]) if len(parts) >= 2 else self.settle_s
                time.sleep(min(sec, 10.0))
                outcome.executed.append(f"wait {sec:.2f}s")

            else:
                outcome.notes.append(f"Skipped invalid command: '{raw}'")

        return outcome