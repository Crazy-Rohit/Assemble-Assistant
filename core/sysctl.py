"""Real OS controls behind tiny interfaces (so tests can swap in fakes). Heavy libraries are imported lazily,
only when the action is actually used, to keep idle RAM low.
"""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from .paths import LOG_DIR


class Unavailable(RuntimeError):
    """A required optional library is missing -> the message says exactly what to install."""


class Audio:
    """pycaw (exact levels) -> fallback: Windows media keys (2% steps, mute is a toggle)."""

    def __init__(self, app_mute=None):
        self._ev = None
        self.app_mute = app_mute     # core.appmute.AppMute (HUD / voice): mute the other apps, not the agents

    def _endpoint(self):
        if self._ev is None:
            try:
                from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
            except ImportError:
                return None
            dev = AudioUtilities.GetSpeakers()
            ev = getattr(dev, "EndpointVolume", None)  # newer pycaw
            if ev is None:  # older pycaw API
                from ctypes import POINTER, cast
                from comtypes import CLSCTX_ALL
                ev = cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
            self._ev = ev
        return self._ev

    def get(self) -> int | None:
        ev = self._endpoint()
        return round(ev.GetMasterVolumeLevelScalar() * 100) if ev else None

    def set(self, level: int) -> int:
        level = max(0, min(100, int(level)))
        ev = self._endpoint()
        if ev:
            ev.SetMasterVolumeLevelScalar(level / 100, None)
            return level
        from . import winapi  # fallback: 50 x down = 0%, then up in 2% steps
        winapi.tap_key(winapi.VK_VOLUME_DOWN, 50)
        winapi.tap_key(winapi.VK_VOLUME_UP, level // 2)
        return level - level % 2

    def step(self, delta: int) -> int | None:
        cur = self.get()
        if cur is not None:
            return self.set(cur + delta)
        from . import winapi
        winapi.tap_key(winapi.VK_VOLUME_UP if delta > 0 else winapi.VK_VOLUME_DOWN, max(1, abs(delta) // 2))
        return None

    def mute(self, on: bool) -> bool:
        if self.app_mute:
            self.app_mute.set(on)
            return True
        ev = self._endpoint()
        if ev:
            ev.SetMute(1 if on else 0, None)
            return True
        from . import winapi  # media key can only TOGGLE, so we report that honestly
        winapi.tap_key(winapi.VK_VOLUME_MUTE)
        return False


class Display:
    """Laptop screen: Windows itself (WMI). Only an external monitor needs screen-brightness-control."""

    @staticmethod
    def _wmi(cls: str):
        """The built-in screen's WMI object, or None (no built-in screen / not supported)."""
        try:
            import comtypes
            import comtypes.client
            comtypes.CoInitialize()                      # commands run on their own thread
            for o in comtypes.client.CoGetObject(r"winmgmts:\\.\root\WMI", dynamic=True).ExecQuery(f"SELECT * FROM {cls}"):
                return o
        except Exception:
            pass
        return None

    def _sbc(self):
        try:
            import screen_brightness_control as sbc
            return sbc
        except ImportError:
            raise Unavailable("this screen's brightness needs: pip install screen-brightness-control") from None

    def get(self) -> int:
        o = self._wmi("WmiMonitorBrightness")
        if o is not None:
            return int(o.Properties_("CurrentBrightness").Value)
        v = self._sbc().get_brightness(display=0)
        return int(v[0] if isinstance(v, list) else v)

    def set(self, level: int) -> int:
        level = int(level)
        if not 0 <= level <= 100:
            raise ValueError("brightness must be 0-100")
        o = self._wmi("WmiMonitorBrightnessMethods")
        if o is not None:
            args = o.Methods_("WmiSetBrightness").InParameters.SpawnInstance_()
            args.Properties_("Timeout").Value, args.Properties_("Brightness").Value = 0, level
            o.ExecMethod_("WmiSetBrightness", args)
        else:
            self._sbc().set_brightness(level, display=0)
        return level


class Screenshots:
    def capture(self, folder: Path = LOG_DIR) -> Path:
        try:
            import pyautogui
        except ImportError:
            raise Unavailable("screenshots need: pip install pyautogui") from None
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"screenshot_{datetime.now():%Y%m%d_%H%M%S}.png"
        if path.exists():
            time.sleep(1)
            path = folder / f"screenshot_{datetime.now():%Y%m%d_%H%M%S}.png"
        pyautogui.screenshot().save(path)
        return path


class Keys:
    """Keyboard via pyautogui (FAILSAFE stays ON: slam the mouse into a screen corner to abort automation)."""

    def __init__(self):
        self._pg = None

    def _p(self):
        if self._pg is None:
            try:
                import pyautogui
            except ImportError:
                raise Unavailable("keyboard/mouse automation needs: pip install pyautogui") from None
            pyautogui.FAILSAFE = True
            pyautogui.PAUSE = 0.05
            self._pg = pyautogui
        return self._pg

    def hotkey(self, *keys: str) -> None:
        self._p().hotkey(*keys)

    def click(self, x: int, y: int) -> None:
        self._p().click(x, y)

    def screen_size(self) -> tuple[int, int]:
        return tuple(self._p().size())
