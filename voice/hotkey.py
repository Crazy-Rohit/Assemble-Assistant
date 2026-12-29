"""Global push-to-talk hotkey via Win32 RegisterHotKey.

Zero CPU while idle: the thread sits blocked inside GetMessageW until Windows delivers WM_HOTKEY.
No keyboard hook, no polling, no keylogging - Windows only tells us when THIS exact combo is pressed.
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
MOD_NOREPEAT = 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
_NAMED = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "pause": 0x13, "insert": 0x2D,
          "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, **{f"f{i}": 0x6F + i for i in range(1, 13)}}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """'ctrl+shift+a' -> (modifiers, virtual-key). Requires at least one modifier (bare keys would steal typing)."""
    parts = [p.strip().lower() for p in spec.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    *mods, key = parts
    if not mods or any(m not in MODS for m in mods):
        raise ValueError(f"hotkey '{spec}' needs modifiers from: ctrl, shift, alt, win (e.g. ctrl+shift+a)")
    if len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key in _NAMED:
        vk = _NAMED[key]
    else:
        raise ValueError(f"unknown key '{key}' in hotkey '{spec}'")
    mod = 0
    for m in mods:
        mod |= MODS[m]
    return mod | MOD_NOREPEAT, vk


class HotkeyListener(threading.Thread):
    def __init__(self, spec: str, on_press, hotkey_id: int = 0xA7E):
        super().__init__(name="ptt-hotkey", daemon=True)
        self.mods, self.vk = parse_hotkey(spec)
        self.spec, self.on_press, self.hid = spec, on_press, hotkey_id
        self._tid = None
        self.ready = threading.Event()
        self.error: str | None = None

    def run(self):
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = k.GetCurrentThreadId()
        if not u.RegisterHotKey(None, self.hid, self.mods, self.vk):
            self.error = (f"hotkey {self.spec} is already taken by another app - choose another in "
                          f"memory/config.json -> voice.hotkey")
            self.ready.set()
            return
        self.ready.set()
        msg = wintypes.MSG()
        try:
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:   # blocks: 0% CPU
                if msg.message == WM_HOTKEY and msg.wParam == self.hid:
                    try:
                        self.on_press()
                    except Exception:
                        pass
        finally:
            u.UnregisterHotKey(None, self.hid)

    def stop(self):
        if self._tid:
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
