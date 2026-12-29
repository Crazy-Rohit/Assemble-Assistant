"""'Mute karo' that silences every OTHER app but leaves the agents audible (Windows per-app volume sessions).

One small thread owns all COM objects. While muted it looks once a second for apps that started playing later.
Only apps WE muted are unmuted again. Windows remembers a per-app mute even after the app closes, so the list is
kept in memory/muted_apps.json: after a crash, or for an app closed while muted, the sound is given back as soon as
that app is seen again. The thread ends by itself when nothing is left to do.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .paths import ROOT

STATE = ROOT / "memory" / "muted_apps.json"


class CoreAudio:
    """Thin comtypes wrapper. Create and use it on ONE thread."""

    def __init__(self):
        import comtypes
        from ctypes import HRESULT, POINTER, c_float, c_int, c_uint32, c_void_p, c_wchar_p
        from comtypes import COMMETHOD, GUID, IUnknown
        self._ct = comtypes
        comtypes.CoInitialize()

        def m(name, *args):
            return COMMETHOD([], HRESULT, name, *args)

        def iface(name, iid, methods, base=IUnknown):
            return type(name, (base,), {"_iid_": GUID(iid), "_methods_": methods})

        out = ["out"]
        Volume = iface("ISimpleAudioVolume", "{87CE5498-68D6-44E5-9215-6DA47EF883D8}", [
            m("SetMasterVolume", (["in"], c_float), (["in"], c_void_p)),
            m("GetMasterVolume", (out, POINTER(c_float))),
            m("SetMute", (["in"], c_int), (["in"], c_void_p)),
            m("GetMute", (out, POINTER(c_int)))])
        # unused slots keep the vtable order right
        Control = iface("IAudioSessionControl2", "{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}", [
            m("GetState", (out, POINTER(c_int))), m("_GetDisplayName"), m("_SetDisplayName"), m("_GetIconPath"),
            m("_SetIconPath"), m("_GetGroupingParam"), m("_SetGroupingParam"), m("_Register"), m("_Unregister"),
            m("GetSessionIdentifier", (out, POINTER(c_void_p))), m("_GetSessionInstanceIdentifier"),
            m("GetProcessId", (out, POINTER(c_uint32)))])
        Sessions = iface("IAudioSessionEnumerator", "{E2F5BB11-0570-40CA-ACDD-3AA01277DEE8}", [
            m("GetCount", (out, POINTER(c_int))),
            m("GetSession", (["in"], c_int), (out, POINTER(POINTER(IUnknown))))])
        Manager = iface("IAudioSessionManager2", "{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}", [
            m("_GetAudioSessionControl"), m("_GetSimpleAudioVolume"),
            m("GetSessionEnumerator", (out, POINTER(POINTER(Sessions))))])
        Endpoint = iface("IAudioEndpointVolume", "{5CDF2C82-841E-4546-9722-0CF74078229A}", [
            m(n) for n in ("_Register", "_Unregister", "_Count", "_SetdB", "_SetScalar", "_GetdB", "_GetScalar",
                           "_SetChdB", "_SetChScalar", "_GetChdB", "_GetChScalar")] + [
            m("SetMute", (["in"], c_int), (["in"], c_void_p)), m("GetMute", (out, POINTER(c_int)))])
        Device = iface("IMMDevice", "{D666063F-1587-4E43-81F1-B948E807363F}", [
            m("Activate", (["in"], POINTER(GUID)), (["in"], c_uint32), (["in"], c_void_p),
              (out, POINTER(POINTER(IUnknown))))])
        Devices = iface("IMMDeviceEnumerator", "{A95664D2-9614-4F35-A746-DE8DB63617E6}", [
            m("_EnumAudioEndpoints"),
            m("GetDefaultAudioEndpoint", (["in"], c_int), (["in"], c_int), (out, POINTER(POINTER(Device))))])
        self._Volume, self._Control, self._Manager, self._Endpoint = Volume, Control, Manager, Endpoint
        self._wstr = c_wchar_p
        self._devices = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), Devices,
                                                  comtypes.CLSCTX_ALL)

    def _activate(self, iface):
        from ctypes import byref
        dev = self._devices.GetDefaultAudioEndpoint(0, 1)          # speakers; asked again each time (headphones)
        return dev.Activate(byref(iface._iid_), self._ct.CLSCTX_ALL, None).QueryInterface(iface)

    def _identifier(self, ctl) -> str:
        from ctypes import cast, windll, c_void_p
        p = ctl.GetSessionIdentifier()
        if not p:
            return ""
        try:
            return cast(p, self._wstr).value or ""
        finally:
            windll.ole32.CoTaskMemFree(c_void_p(p))

    def sessions(self):
        """[(pid, app identifier, volume object)] on the current speakers."""
        en, found = self._activate(self._Manager).GetSessionEnumerator(), []
        for i in range(en.GetCount()):
            try:
                raw = en.GetSession(i)
                ctl = raw.QueryInterface(self._Control)
                found.append((ctl.GetProcessId(), self._identifier(ctl), raw.QueryInterface(self._Volume)))
            except (OSError, self._ct.COMError):                    # the app closed while we were looking
                continue
        return found

    def unmute_speakers(self):
        self._activate(self._Endpoint).SetMute(0, None)

    def close(self):
        self._devices = None
        self._ct.CoUninitialize()


class AppMute:
    def __init__(self, backend=CoreAudio, state: Path = STATE, poll: float = 1.0, own_pid: int | None = None):
        self._backend, self._state, self.poll = backend, Path(state), poll
        self._own = own_pid or os.getpid()
        self._lock, self._wake = threading.Lock(), threading.Event()
        self._thread: threading.Thread | None = None
        self._ack: threading.Event | None = None
        self._quit = self._full_unmute = False
        self.on = False
        self.error: str | None = None
        self._ours: set[str] = self._load()

    # ---------------------------------------------------------------- public (any thread)
    def recover(self) -> None:
        """At startup: give sound back to apps a previous run left muted."""
        if self._ours:
            self._go(False)

    def set(self, on: bool) -> None:
        self._go(on, full=not on)
        if self.error:
            raise RuntimeError(f"could not {'mute' if on else 'unmute'} the apps: {self.error}")

    def close(self) -> None:
        if self.on:
            self._go(False)
        t = self._thread
        self._quit = True
        self._wake.set()
        if t:
            t.join(3)

    # ---------------------------------------------------------------- worker
    def _go(self, on: bool, full: bool = False) -> None:
        ack = threading.Event()
        with self._lock:
            self.on, self.error, self._ack = on, None, ack
            self._full_unmute = full
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="app-mute", daemon=True)
                self._thread.start()
            self._wake.set()
        if not ack.wait(5):
            self.error = "Windows audio did not answer"

    def _run(self):
        api = None
        try:
            while True:
                self._wake.clear()
                with self._lock:
                    ack, self._ack = self._ack, None
                    on, full, self._full_unmute = self.on, self._full_unmute, False
                try:
                    if api is None:
                        api = self._backend()
                    if full:
                        api.unmute_speakers()                       # 'unmute' always means: I want sound
                    self._apply(api, on)
                except Exception as e:                              # no speakers / audio service restarting
                    if ack:
                        self.error = f"{type(e).__name__}: {e}"
                if ack:
                    ack.set()
                with self._lock:
                    if self._ack is None and (self._quit or (not self.on and not self._ours)):
                        self._thread = None
                        return
                self._wake.wait(self.poll if on else self.poll * 5)
        finally:
            if api is not None:
                api.close()

    def _apply(self, api, on: bool) -> None:
        before = set(self._ours)
        for pid, ident, vol in api.sessions():
            if pid == self._own:
                continue
            if on and not vol.GetMute():
                self._ours.add(ident)
                self._save()                                        # remember first, then mute: crash-safe
                vol.SetMute(1, None)
            elif not on and ident in before:
                vol.SetMute(0, None)
                self._ours.discard(ident)
        if self._ours != before:
            self._save()

    def _load(self) -> set[str]:
        try:
            return set(json.loads(self._state.read_text("utf-8")))
        except (OSError, ValueError, TypeError):
            return set()

    def _save(self) -> None:
        try:
            if self._ours:
                self._state.write_text(json.dumps(sorted(self._ours)), "utf-8")
            else:
                self._state.unlink(missing_ok=True)
        except OSError:
            pass
