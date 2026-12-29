"""Universal UI automation for ANY Windows app.

Fallback order for every action:  1) keyboard shortcut  ->  2) UI Automation element (pywinauto, uia)  ->
3) coordinate click (element centre or explicit x,y).

Hard shields (cannot be bypassed by any tier):
  * login / sign-in / 2FA windows: no clicking or typing at all (inspect only)
  * password / PIN / OTP / card fields: never focused, never typed into
  * submit/send controls ("Send", "Sign in", "Pay", Enter...): never clicked; only the DraftGate sends
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from . import safety, winapi
from .sysctl import Keys, Unavailable
from .text import norm

SHORTCUTS = {"bold": ("ctrl", "b"), "italic": ("ctrl", "i"), "underline": ("ctrl", "u"),
             "save": ("ctrl", "s"), "undo": ("ctrl", "z"), "redo": ("ctrl", "y"), "copy": ("ctrl", "c"),
             "cut": ("ctrl", "x"), "paste": ("ctrl", "v"), "select all": ("ctrl", "a"), "find": ("ctrl", "f"),
             "print": ("ctrl", "p"), "new": ("ctrl", "n"), "open": ("ctrl", "o")}
SELECTIONS = {"all": (("ctrl", "a"),), "line": (("home",), ("shift", "end")),
              "word": (("ctrl", "left"), ("ctrl", "shift", "right")),
              "paragraph": (("ctrl", "up"), ("ctrl", "shift", "down")),
              "column": (("ctrl", "space"),), "row": (("shift", "space"),)}
FORMATS = ("bold", "italic", "underline")
EDITS = {"copy": (("ctrl", "c"),), "cut": (("ctrl", "x"),), "paste": (("ctrl", "v"),),
         "copy_all": (("ctrl", "a"), ("ctrl", "c")), "cut_all": (("ctrl", "a"), ("ctrl", "x")),
         "undo": (("ctrl", "z"),), "redo": (("ctrl", "y"),)}
_CTRL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass
class Element:
    name: str
    ctype: str = ""
    auto_id: str = ""
    rect: tuple | None = None      # (left, top, right, bottom)
    password: bool = False
    enabled: bool = True
    ref: object = None             # backend handle

    @property
    def centre(self):
        if not self.rect or self.rect[2] <= self.rect[0] or self.rect[3] <= self.rect[1]:
            return None
        return (self.rect[0] + self.rect[2]) // 2, (self.rect[1] + self.rect[3]) // 2


# ------------------------------------------------------------------ real backend (lazy pywinauto)
class RealUI:
    def __init__(self, keys: Keys | None = None):
        self.keys = keys or Keys()

    windows = staticmethod(winapi.list_windows)
    foreground = staticmethod(winapi.foreground)
    focus_window = staticmethod(winapi.focus)

    def _pw(self):
        try:
            from pywinauto import Desktop
        except ImportError:
            raise Unavailable("UI Automation needs: pip install pywinauto") from None
        return Desktop(backend="uia")

    def _el(self, w) -> Element:
        info = w.element_info
        try:
            r = info.rectangle; rect = (r.left, r.top, r.right, r.bottom)
        except Exception:
            rect = None
        try:
            pw = bool(info.element.CurrentIsPassword)
        except Exception:
            pw = False
        return Element(info.name or "", info.control_type or "", info.automation_id or "", rect, pw,
                       bool(getattr(info, "enabled", True)), w)

    def elements(self, hwnd: int, limit: int = 80) -> list[Element]:
        out = []
        for d in self._pw().window(handle=hwnd).wrapper_object().descendants():
            e = self._el(d)
            if e.name and e.ctype not in ("Pane", "Group", "Text", "Image", "Custom", "Separator"):
                out.append(e)
                if len(out) >= limit:
                    break
        return out

    def find(self, hwnd: int, name: str, ctype: str | None = None) -> Element | None:
        want = name.casefold()
        partial = None
        for d in self._pw().window(handle=hwnd).wrapper_object().descendants():
            e = self._el(d)
            if not e.name or (ctype and e.ctype != ctype) or not e.enabled:
                continue
            if e.name.casefold() == want:
                return e
            if partial is None and want in e.name.casefold():
                partial = e
        return partial

    def invoke(self, el: Element) -> bool:
        for method in ("invoke", "toggle", "select", "expand"):
            try:
                getattr(el.ref, method)()
                return True
            except Exception:
                continue
        return False

    def focus_element(self, el: Element) -> bool:
        try:
            el.ref.set_focus(); return True
        except Exception:
            return False

    def focused_is_password(self) -> bool | None:
        """None = cannot verify (caller must fail closed)."""
        try:
            from pywinauto.uia_defines import IUIA
            return bool(IUIA().iuia.GetFocusedElement().CurrentIsPassword)
        except Exception:
            return None

    def hotkey(self, *keys: str) -> None:
        self.keys.hotkey(*keys)

    def click_xy(self, x: int, y: int) -> None:
        self.keys.click(x, y)

    def paste(self, text: str) -> None:
        """Clipboard paste handles every language/emoji; the user's clipboard text is restored afterwards."""
        old = winapi.get_clipboard_text()
        if not winapi.set_clipboard_text(text):
            raise RuntimeError("clipboard is busy; nothing was typed")
        try:
            self.keys.hotkey("ctrl", "v")
            time.sleep(0.15)
        finally:
            winapi.set_clipboard_text(old if old is not None else "")


# ------------------------------------------------------------------ app-agnostic logic (tested with fakes)
class UIController:
    def __init__(self, backend):
        self.b = backend

    # -- shields
    @staticmethod
    def guard_window(win) -> None:
        if win is None:
            raise LookupError("no target window")
        if safety.looks_like_login(win.title):
            raise safety.SafetyViolation(
                f"'{win.title}' looks like a login/verification screen. I never type passwords, click sign-in "
                f"or submit logins - please do that part yourself.")

    @staticmethod
    def guard_element(el: Element) -> None:
        if safety.is_sensitive_field(el.name, el.password):
            raise safety.SafetyViolation(f"'{el.name or el.ctype}' is a password/secret field - I never touch those.")
        if safety.is_submit_control(el.name):
            raise safety.SafetyViolation(f"'{el.name}' sends/submits. Only the Draft-First gate can do that.")

    def _focus(self, win, live):
        if live and not self.b.focus_window(win.hwnd):
            raise RuntimeError(f"couldn't bring '{win.title}' to the front")

    # -- the fallback chain
    def chain(self, win, label, keys=(), name=None, xy=None, live=False) -> str:
        """keys: sequence of hotkey combos. Returns the tier used. Dry-run decides the tier without acting."""
        self.guard_window(win)
        self._focus(win, live)
        problems = []
        if keys:
            if not live:
                return "keyboard shortcut " + ", ".join("+".join(k) for k in keys)
            try:
                for combo in keys:
                    self.b.hotkey(*combo)
                return "keyboard shortcut " + ", ".join("+".join(k) for k in keys)
            except Unavailable as e:
                problems.append(str(e))
        if name:
            try:
                el = self.b.find(win.hwnd, name)
            except Unavailable as e:
                el = None; problems.append(str(e))
            if el is not None:
                self.guard_element(el)
                if not live:
                    return f"UI Automation ('{el.name}', {el.ctype})"
                if self.b.invoke(el):
                    return f"UI Automation ('{el.name}', {el.ctype})"
                if el.centre:
                    self.b.click_xy(*el.centre)
                    return f"coordinates {el.centre} (centre of '{el.name}')"
            elif not problems:
                problems.append(f"no control named '{name}' in '{win.title}'")
        if xy:
            if live:
                self.b.click_xy(*xy)
            return f"coordinates {tuple(xy)}"
        raise LookupError(f"couldn't {label}: " + ("; ".join(problems) or "nothing to try"))

    # -- reusable actions
    def inspect(self, win, limit=60) -> list[Element]:
        if win is None:
            raise LookupError("no target window")
        return self.b.elements(win.hwnd, limit)  # names/types only; never reads field VALUES

    def click(self, win, name=None, xy=None, live=False) -> str:
        if name and safety.is_submit_control(name):
            raise safety.SafetyViolation(f"'{name}' sends/submits. Draft first, then say 'Send' / 'Bhej do'.")
        keys = (SHORTCUTS[norm(name)],) if name and norm(name) in SHORTCUTS else ()
        return self.chain(win, f"click '{name or xy}'", keys, name, xy, live)

    def format(self, win, styles, live=False) -> list[str]:
        bad = [s for s in styles if s not in FORMATS]
        if bad or not styles:
            raise ValueError(f"supported formatting: {', '.join(FORMATS)}")
        return [f"{s}: " + self.chain(win, s, (SHORTCUTS[s],), s.capitalize(), None, live) for s in styles]

    def edit(self, win, op, live=False) -> str:
        """copy / cut / paste / copy_all / cut_all / undo / redo in any app via its standard shortcuts.
        Never pastes or cuts inside a password field; never presses Enter (nothing is sent)."""
        if op not in EDITS:
            raise ValueError(f"I can: {', '.join(EDITS)}")
        self.guard_window(win)
        self._focus(win, live)
        if live and op in ("paste", "cut", "cut_all") and self.b.focused_is_password():
            raise safety.SafetyViolation("the cursor is in a password field - I never paste into or cut from those.")
        keys = EDITS[op]
        if live:
            for combo in keys:
                self.b.hotkey(*combo)
        return "keyboard shortcut " + ", ".join("+".join(k) for k in keys)

    def select(self, win, what, live=False) -> str:
        if what not in SELECTIONS:
            raise ValueError(f"I can select: {', '.join(SELECTIONS)}")
        return self.chain(win, f"select {what}", SELECTIONS[what], None, None, live)

    def type_into(self, win, text: str, field: str | None = None, live=False) -> str:
        """Types (pastes) only. NEVER presses Enter - sending belongs to the DraftGate."""
        if _CTRL_CHARS.search(text):
            raise ValueError("text contains control characters; refusing to type it")
        self.guard_window(win)
        self._focus(win, live)
        where = f"'{win.title}'"
        if field:
            el = self.b.find(win.hwnd, field)
            if el is None:
                raise LookupError(f"no field named '{field}' in '{win.title}'")
            self.guard_element(el)
            where = f"'{el.name}' in '{win.title}'"
            if live and not self.b.focus_element(el):
                raise RuntimeError(f"couldn't focus '{el.name}'")
        if live:
            pw = self.b.focused_is_password()
            if pw is None:
                raise Unavailable("can't verify the focused field isn't a password (pip install pywinauto); not typing")
            if pw:
                raise safety.SafetyViolation("the focused field is a password field - I never type passwords")
            self.b.paste(text.rstrip("\r\n"))
        return where


class UIDraftBackend:
    """Real DraftGate backend: type now, send ONLY when DraftGate.confirm() calls press_send."""

    def __init__(self, ctrl: UIController):
        self.ctrl = ctrl

    def type_text(self, target: str, text: str, meta: dict | None = None) -> dict:
        meta = dict(meta or {})
        self.ctrl.type_into(meta["win"], text, meta.get("field"), live=True)
        return meta

    def press_send(self, target: str, meta: dict | None = None) -> None:
        win = (meta or {}).get("win")
        if win is None:
            raise RuntimeError("draft has no target window; not sending")
        if not self.ctrl.b.focus_window(win.hwnd):
            raise RuntimeError(f"couldn't refocus '{win.title}'; not sending")
        now = self.ctrl.b.foreground()
        if now is None or now.hwnd != win.hwnd:
            raise RuntimeError("the target window changed since drafting; not sending")
        self.ctrl.guard_window(now)
        self.ctrl.b.hotkey(*(meta.get("send_keys") or ("enter",)))
