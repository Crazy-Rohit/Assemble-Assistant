"""Fake OS / UI / browser backends: they RECORD what would happen and never touch the real system."""
from __future__ import annotations

from core.sysctl import Unavailable
from core.ui_auto import Element
from core.winapi import Win

NOTEPAD = Win(101, 11, "notepad.exe", r"C:\Windows\notepad.exe", "notes.txt - Notepad")
WORD = Win(102, 12, "winword.exe", r"C:\Office\WINWORD.EXE", "Doc1 - Word")
VSCODE = Win(103, 13, "code.exe", r"C:\VSCode\Code.exe", "main.py - Visual Studio Code")
CHROME = Win(104, 14, "chrome.exe", r"C:\Chrome\chrome.exe", "YouTube - Google Chrome")
TERMINAL = Win(105, 15, "windowsterminal.exe", r"C:\WT\WindowsTerminal.exe", "avengers> ")
EXPLORER = Win(106, 16, "explorer.exe", r"C:\Windows\explorer.exe", "Downloads")
LOGIN = Win(107, 17, "chrome.exe", r"C:\Chrome\chrome.exe", "Sign in - Google Accounts - Google Chrome")
DEFAULT_WINDOWS = [TERMINAL, NOTEPAD, WORD, VSCODE, CHROME, EXPLORER]


class FakeWin:
    def __init__(self, windows=None, fg=None):
        self.windows = list(DEFAULT_WINDOWS if windows is None else windows)
        self.fg = fg
        self.calls = []

    def list_windows(self):
        return list(self.windows)

    def foreground(self):
        return self.fg

    def focus(self, hwnd):
        self.calls.append(("focus", hwnd))
        self.fg = next((w for w in self.windows if w.hwnd == hwnd), self.fg)
        return True

    def show(self, hwnd, cmd):
        self.calls.append(("show", hwnd, cmd)); return True

    def close(self, hwnd):
        self.calls.append(("close", hwnd)); return True

    def snap(self, hwnd, side):
        self.calls.append(("snap", hwnd, side)); return True


class FakeLevel:
    def __init__(self, level=50):
        self.level, self.muted, self.calls = level, False, []

    def get(self):
        return self.level

    def set(self, v):
        self.calls.append(("set", v)); self.level = v; return v

    def step(self, d):
        return self.set(self.level + d)

    def mute(self, on):
        self.calls.append(("mute", on)); self.muted = on; return True


class FakeShots:
    def __init__(self):
        self.calls = 0

    def capture(self):
        self.calls += 1
        return "logs/screenshot_test.png"


class FakeKeys:
    def __init__(self):
        self.calls = []

    def hotkey(self, *keys):
        self.calls.append(keys)


class FakeUI:
    """UIController backend. elements: {hwnd: [Element]}."""

    def __init__(self, windows=None, elements=None, password_focus=False, hotkey_unavailable=False,
                 invoke_ok=True, fg_after_focus=None):
        self.win = FakeWin(windows)
        self.els = elements or {}
        self.password_focus = password_focus
        self.hotkey_unavailable = hotkey_unavailable
        self.invoke_ok = invoke_ok
        self.fg_after_focus = fg_after_focus
        self.calls = []

    def windows(self):
        return self.win.list_windows()

    def foreground(self):
        return self.fg_after_focus or self.win.fg

    def focus_window(self, hwnd):
        self.calls.append(("focus", hwnd))
        return self.win.focus(hwnd)

    def elements(self, hwnd, limit=80):
        return self.els.get(hwnd, [])[:limit]

    def find(self, hwnd, name, ctype=None):
        self.calls.append(("find", name))
        for e in self.els.get(hwnd, []):
            if e.name.casefold() == name.casefold():
                return e
        return next((e for e in self.els.get(hwnd, []) if name.casefold() in e.name.casefold()), None)

    def invoke(self, el):
        self.calls.append(("invoke", el.name)); return self.invoke_ok

    def focus_element(self, el):
        self.calls.append(("focus_el", el.name)); return True

    def focused_is_password(self):
        return self.password_focus

    def hotkey(self, *keys):
        if self.hotkey_unavailable:
            raise Unavailable("pyautogui missing")
        self.calls.append(("hotkey",) + keys)

    def click_xy(self, x, y):
        self.calls.append(("click", x, y))

    def paste(self, text):
        self.calls.append(("paste", text))

    def did(self, kind):
        return [c for c in self.calls if c[0] == kind]


def el(name, ctype="Button", rect=(0, 0, 100, 40), password=False):
    return Element(name, ctype, "", rect, password)
