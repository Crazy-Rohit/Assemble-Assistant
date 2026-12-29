"""Zero-dependency Win32 window layer (ctypes): enumerate, focus, min/max/restore, snap, graceful close, clipboard.

Close is ALWAYS a polite WM_CLOSE (the app can still show its own "Save changes?" prompt). Never TerminateProcess.
"""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from dataclasses import dataclass


@dataclass(frozen=True)
class Win:
    hwnd: int
    pid: int
    exe: str      # basename, lower-case, e.g. "chrome.exe"
    path: str     # full image path ("" if unknown)
    title: str


SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE = 6, 3, 9
WM_CLOSE = 0x0010
_IS_WIN = os.name == "nt"

if _IS_WIN:
    _u, _k = ctypes.windll.user32, ctypes.windll.kernel32
    _k.OpenProcess.restype = wintypes.HANDLE
    _k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k.CloseHandle.argtypes = [wintypes.HANDLE]
    _k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                              ctypes.POINTER(wintypes.DWORD)]
    _u.GetForegroundWindow.restype = wintypes.HWND
    _u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wintypes.UINT]
    _k.GlobalAlloc.restype = wintypes.HGLOBAL
    _k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _k.GlobalLock.restype = ctypes.c_void_p
    _k.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _u.GetClipboardData.restype = wintypes.HANDLE
    _u.SetClipboardData.restype = wintypes.HANDLE
    _u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _u.GetClipboardData.argtypes = [wintypes.UINT]
    _u.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    _u.RegisterClipboardFormatW.restype = wintypes.UINT


def _image_path(pid: int) -> str:
    h = _k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(520), wintypes.DWORD(520)
        return buf.value if _k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        _k.CloseHandle(h)


def _win(hwnd) -> Win | None:
    n = _u.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return None
    t = ctypes.create_unicode_buffer(n + 1)
    _u.GetWindowTextW(hwnd, t, n + 1)
    pid = wintypes.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    path = _image_path(pid.value)
    return Win(int(hwnd), pid.value, os.path.basename(path).lower() or "?", path, t.value)


def list_windows() -> list[Win]:
    """Visible, titled top-level windows in Z-order (topmost first)."""
    if not _IS_WIN:
        return []
    out: list[Win] = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if _u.IsWindowVisible(hwnd) and not _u.GetWindow(hwnd, 4):  # 4 = GW_OWNER: skip owned popups
            w = _win(hwnd)
            if w and w.title not in ("Program Manager",):
                out.append(w)
        return True
    _u.EnumWindows(proc(cb), 0)
    return out


def foreground() -> Win | None:
    if not _IS_WIN:
        return None
    h = _u.GetForegroundWindow()
    return _win(h) if h else None


def focus(hwnd: int) -> bool:
    """Bring a window to the front. Windows blocks focus-stealing; a synthetic Alt tap is the documented workaround."""
    if not _IS_WIN or not _u.IsWindow(hwnd):
        return False
    if _u.IsIconic(hwnd):
        _u.ShowWindow(hwnd, SW_RESTORE)
    _u.keybd_event(0x12, 0, 0, 0); _u.keybd_event(0x12, 0, 2, 0)  # Alt down/up
    _u.SetForegroundWindow(hwnd)
    for _ in range(10):
        if _u.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.03)
    return _u.GetForegroundWindow() == hwnd


def show(hwnd: int, cmd: int) -> bool:
    return bool(_IS_WIN and _u.IsWindow(hwnd) and (_u.ShowWindow(hwnd, cmd) or True))


def close(hwnd: int) -> bool:
    return bool(_IS_WIN and _u.IsWindow(hwnd) and _u.PostMessageW(hwnd, WM_CLOSE, 0, 0))


def snap(hwnd: int, side: str) -> bool:
    """Left/right half of the primary monitor's work area (taskbar excluded)."""
    if not _IS_WIN or side not in ("left", "right") or not _u.IsWindow(hwnd):
        return False
    r = wintypes.RECT()
    _u.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
    w, h = (r.right - r.left) // 2, r.bottom - r.top
    _u.ShowWindow(hwnd, SW_RESTORE)
    x = r.left if side == "left" else r.left + w
    return bool(_u.SetWindowPos(hwnd, 0, x, r.top, w, h, 0x0040 | 0x0004))  # SHOWWINDOW | NOZORDER


# ------------------------------------------------------------------ clipboard (text only)
def get_clipboard_text() -> str | None:
    if not _IS_WIN or not _u.OpenClipboard(0):
        return None
    try:
        h = _u.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return None
        p = _k.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else None
        finally:
            _k.GlobalUnlock(h)
    finally:
        _u.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    if not _IS_WIN:
        return False
    for _ in range(10):  # another app may hold the clipboard briefly
        if _u.OpenClipboard(0):
            break
        time.sleep(0.03)
    else:
        return False
    try:
        _u.EmptyClipboard()
        data = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(data)
        h = _k.GlobalAlloc(0x0002, size)  # GMEM_MOVEABLE
        p = _k.GlobalLock(h)
        ctypes.memmove(p, data, size)
        _k.GlobalUnlock(h)
        return bool(_u.SetClipboardData(13, h))
    finally:
        _u.CloseClipboard()


# ------------------------------------------------------------------ clipboard (files, shared with Explorer)
CF_HDROP = 15
DROPEFFECT_COPY, DROPEFFECT_MOVE = 1, 2


def _open_clipboard() -> bool:
    for _ in range(10):  # another app may hold the clipboard briefly
        if _u.OpenClipboard(0):
            return True
        time.sleep(0.03)
    return False


def get_clipboard_files() -> tuple[list[str], bool]:
    """Files on the Windows clipboard (e.g. Ctrl+C / Ctrl+X in Explorer) -> (paths, was_cut). Read-only."""
    if not _IS_WIN or not _open_clipboard():
        return [], False
    try:
        h = _u.GetClipboardData(CF_HDROP)
        if not h:
            return [], False
        sh = ctypes.windll.shell32
        sh.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        sh.DragQueryFileW.restype = wintypes.UINT
        n = sh.DragQueryFileW(h, 0xFFFFFFFF, None, 0)
        paths = []
        for i in range(min(n, 5000)):
            size = sh.DragQueryFileW(h, i, None, 0) + 1
            buf = ctypes.create_unicode_buffer(size)
            sh.DragQueryFileW(h, i, buf, size)
            paths.append(buf.value)
        cut = False
        fmt = _u.RegisterClipboardFormatW("Preferred DropEffect")
        e = _u.GetClipboardData(fmt) if fmt else None
        if e:
            p = _k.GlobalLock(e)
            if p:
                cut = bool(ctypes.c_uint32.from_address(p).value & DROPEFFECT_MOVE)
                _k.GlobalUnlock(e)
        return paths, cut
    finally:
        _u.CloseClipboard()


def set_clipboard_files(paths: list[str], cut: bool = False) -> bool:
    """Put files on the Windows clipboard exactly like Explorer's Ctrl+C / Ctrl+X (Explorer can paste them)."""
    if not _IS_WIN or not paths or not _open_clipboard():
        return False
    try:
        _u.EmptyClipboard()
        files = ("\0".join(paths) + "\0\0").encode("utf-16-le")
        header = (20).to_bytes(4, "little") + bytes(12) + (1).to_bytes(4, "little")  # DROPFILES, fWide=1
        blob = header + files
        h = _k.GlobalAlloc(0x0042, len(blob))            # GMEM_MOVEABLE | GMEM_ZEROINIT
        p = _k.GlobalLock(h)
        ctypes.memmove(p, blob, len(blob))
        _k.GlobalUnlock(h)
        ok = bool(_u.SetClipboardData(CF_HDROP, h))
        fmt = _u.RegisterClipboardFormatW("Preferred DropEffect")
        if fmt:
            h2 = _k.GlobalAlloc(0x0042, 4)
            p2 = _k.GlobalLock(h2)
            ctypes.c_uint32.from_address(p2).value = DROPEFFECT_MOVE if cut else DROPEFFECT_COPY
            _k.GlobalUnlock(h2)
            _u.SetClipboardData(fmt, h2)
        return ok
    finally:
        _u.CloseClipboard()


# ------------------------------------------------------------------ media keys (no-dependency volume fallback)
VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF


def tap_key(vk: int, times: int = 1) -> None:
    for _ in range(times):
        _u.keybd_event(vk, 0, 0, 0); _u.keybd_event(vk, 0, 2, 0)
