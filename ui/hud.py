"""Floating Avengers HUD - tkinter (stdlib; ~10-15 MB vs 60+ MB for Qt).

Thread model: tkinter lives on the main thread. Every public method below is thread-safe: it only enqueues a
closure that the Tk thread applies on its next pump (every 100 ms). Blocking calls (confirm/ask) wait on an
Event, and the Kill switch resolves them instantly from any thread.
Look: only the logo, wherever you drop it. A click pops its options out as bubbles round it; text and typing get one
speech bubble beside it (pictures: ui/bubbles.py). An answer to read (Jarvis, Doctor Strange) opens as one glass card next to the logo
(pictures: ui/card.py).
Idle cost: one 100 ms timer; the pulse runs only while listening / working / a question is open.
"""
from __future__ import annotations

import math
import queue
import threading
import time
import tkinter as tk
from pathlib import Path

from .hud_model import ACCENTS, HEALTH_COLORS, MIC_LABELS, NAMES, HudModel, clamp_anchor, load_pos, question, save_pos

KEY = "#010203"            # transparent key colour -> rounded, see-through corners
PANEL, TEXT, DIM = "#0E1116", "#ECEFF1", "#90A4AE"
LOGO = 64                  # logical px; files from ui/prep_assets.py: <agent>_<px>.png for 100/125/150 % DPI
LW = LH = 88               # logo window (logical); everything around the logo is transparent + click-through
LOGO_LINGER_MS = 6000      # an agent's logo stays this long after the result, then the Avengers logo is back
INFO_SEC = 20             # an answer card closes by itself after this; not while the mouse is on it or it is pinned
OPTIONS_SEC = 8            # untouched option bubbles go back in after this
FONT = "Segoe UI"
CARD_SEC = 45              # no answer within this many seconds = NO
KEY_GUARD_SEC = 0.7        # keys pressed right after the card opens are ignored (you may be typing elsewhere)
BADGE_ART = {"spider_man": "spider_man_swing"}   # agent -> icon file stem (others match the agent key)
ICON_DIR = Path(__file__).resolve().parent / "assets" / "icons"


def _default_pos_path():
    try:
        from core.paths import MEMORY_DIR
        return Path(MEMORY_DIR) / "hud_pos.json"
    except Exception:
        return None


def enable_dpi_awareness() -> float:
    """Crisp text on 125%/150% displays: opt in to DPI awareness BEFORE Tk starts; returns the scale factor."""
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # system-DPI aware
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
        return max(1.0, ctypes.windll.user32.GetDpiForSystem() / 96.0)
    except Exception:
        return 1.0


def _real_display():
    from .effects import Win32Display
    return Win32Display()


class HudApp:
    def __init__(self, on_stop=None, on_mic=None, on_command=None, on_send=None, on_discard=None, on_exit=None,
                 on_meeting=None, on_card=None, hotkey: str = "ctrl+shift+a", display_factory=None, model: HudModel | None = None, alpha: float = 0.94, pos_path: Path | None = None):
        self.m = model or HudModel()
        self.cb = dict(stop=on_stop, mic=on_mic, command=on_command, send=on_send, discard=on_discard, exit=on_exit,
                       meeting=on_meeting, card=on_card)
        self.hotkey = "+".join(p.capitalize() for p in hotkey.split("+"))
        self.q: queue.Queue = queue.Queue()
        self._box = None
        self._collapse_job = self._anim_job = None
        self._phase = 0.0
        self.s = enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", alpha)
        self.root.configure(bg=KEY)
        try:
            self.root.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        self.c = tk.Canvas(self.root, bg=KEY, highlightthickness=0, bd=0)
        self.c.pack(fill="both", expand=True)
        self.typer = tk.Toplevel(self.root)                # the entry field inside a speech bubble
        self.typer.withdraw()
        self.typer.overrideredirect(True)
        self.typer.attributes("-topmost", True)
        self.entry = self.modal_entry = tk.Entry(self.typer, bg="#1A1F27", fg=TEXT, insertbackground=TEXT, relief="flat",
                                                 font=(FONT, 10))
        self.entry.pack(fill="both", expand=True)
        self.entry.bind("<Return>", lambda e: self._typed(self.entry.get()))
        self.entry.bind("<Escape>", lambda e: self._typed(None))
        self.menu = tk.Menu(self.root, tearoff=0)          # right click: the same options as a plain menu
        self.c.bind("<Button-3>", self._popup_menu)
        self._sw, self._sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self._right = self._sw - self.k(24)
        self._top = self.k(24)
        self.pos_path = pos_path if pos_path is not None else _default_pos_path()
        saved = load_pos(self.pos_path, self._sw, self._sh) if self.pos_path else None
        if saved:                                          # wherever you last dropped it
            self._right, self._top = saved
        self._drag = self._drag_card = None
        self._card = None                  # the open YES / NO question
        self._display_factory = display_factory or _real_display
        self._icons: dict = {}
        self._bub = None                   # open bubbles: {"kind": options | draft | info | type | ask | caption, ...}
        self._shown: list = []             # every set of bubbles still on screen (also the one going back in)
        self._panel = None                 # the open answer card (ui/card.py)
        self._panels: list = []            # every card still on screen (also the one fading away)
        self._parked: list = []            # reminders another card had to cover: they come back after it
        self._idle = True                  # nobody is active: the Avengers logo
        self._arrived = True               # False while an effect's logo is still flying here
        self._reveal_job = None
        self._place()
        self._render()
        self.root.deiconify()
        self.root.after(100, self._pump)

    # ================================================================== thread-safe API
    def _post(self, fn):
        self.q.put(fn)

    def status(self, text):
        t = (text or "").strip()
        if t and not t.startswith("->"):
            self._post(lambda: (setattr(self.m, "status", t), self.m.recent.append(t), self._render()))

    def show_agent(self, agent, catchphrase, plan):
        self._post(lambda: (self.m.show_agent(agent, catchphrase, plan), self._cancel_collapse(),
                            self._active(), self._render()))

    def show_result(self, agent, ok, message):
        self._post(lambda: (self.m.show_result(agent, ok, message), self._active(), self._render(),
                            self._schedule_collapse(LOGO_LINGER_MS)))

    def idle(self):
        self._post(lambda: (setattr(self.m, "activity", None), self._render(),
                            self._schedule_collapse(LOGO_LINGER_MS)))

    def activity(self, kind):
        label = {"listening": "Listening...", "thinking": "Understanding..."}

        def apply():
            self.m.activity = kind
            if kind in label:
                self.m.status = label[kind]
                self._caption(label[kind], 0)
            elif self._bub and self._bub["kind"] == "caption" and not self._bub["sec"]:
                self._close_bubbles()
            self._render()
        self._post(apply)

    def heard(self, text, conf):
        self._post(lambda: (setattr(self.m, "status", f'Heard: "{text}"  ({conf:.0%})'),
                            self._caption(f'Heard: "{text}"', 3), self._render()))

    def hint(self, text):
        """A short note you should see now ("Didn't catch that.")."""
        self._post(lambda: (setattr(self.m, "status", text), self._caption(text, 3.5), self._render()))

    def tell(self, text):
        """An answer to read (nothing is spoken during a call; Jarvis's lists)."""
        self._post(lambda: (self._caption(text, 9 + 2 * text.count("\n"), 420), self._render()))

    def card(self, card):
        """An answer as a glass card (ui/card.py says what is in it); None closes a card that is still searching."""
        def apply():
            if card is None:
                if self._panel and (self._panel["art"].card.get("busy") or self._panel["art"].card.get("ask")):
                    self._close_panel()
                return
            try:
                self._open_panel(card)
            except Exception as e:                         # no layered windows: the short answer is still readable
                print(f"[HUD] card could not be shown ({e})")
                self._caption("\n".join([t for t in (card.get("headline") or card["title"], card.get("sub")) if t] +
                                        [f"{r['name']}  {r.get('value', '')}" for r in (card.get("rows") or [])[:5]]), 12, 420)
        self._post(apply)

    def meeting(self, app, listening):
        def apply():
            self.m.meeting, self.m.meeting_ok = app, bool(listening)
            if self._bub and self._bub["kind"] == "options":
                self._open_options(pop=False)
            self._render()
        self._post(apply)

    def draft(self, pending):
        def apply():
            self.m.draft_pending = bool(pending)
            if pending and not self.m.modal:
                self._cancel_collapse()
                self._open_options()                       # Send / Discard is a decision: the options come out
            elif self._bub and self._bub["kind"] == "draft":
                self._close_bubbles()
            self._render()
        self._post(apply)

    def health(self, level, sample=None):
        self._post(lambda: (self.m.set_health(level, sample), self._render()))

    def mic_mode(self, mode):
        def apply():
            self.m.mic = mode
            if self._bub and self._bub["kind"] in ("options", "draft"):
                self._open_options(pop=False)              # same bubbles, new label
            self._render()
        self._post(apply)

    def notify(self, text, level="info"):
        def apply():                                       # Vision alert: Vision logo; text on click
            self.m.notice = text
            if not (self.m.modal or self.m.activity):
                self.m.agent, self.m.ok = "vision", True
                self._active()
            self._render()
            self._schedule_collapse(12000)
        self._post(apply)

    # ---- docking: an effect's logo flies into this HUD ------------------------------------------------------
    def logo_anchor(self):
        """(cx, cy, px) on screen where a flying logo should land. Plain int reads -> safe from any thread.
        Follows the HUD wherever it was dragged."""
        k = self.k
        r, t = clamp_anchor(self._right, self._top, k(LW), k(LH), self._sw, self._sh)
        return r - k(LW) / 2, t + k(LH) / 2, k(LOGO)

    def expect_dock(self, agent, timeout_ms=3000):
        """An effect is playing: keep the logo spot empty until its flying logo lands (or timeout_ms)."""
        def apply():
            self._arrived = False
            if self._reveal_job:
                self.root.after_cancel(self._reveal_job)
            self._reveal_job = self.root.after(timeout_ms, self._reveal)
            self._render()
        self._post(apply)

    def docked(self, agent=None):
        self._post(self._reveal)

    def _reveal(self):
        if self._reveal_job:
            try:
                self.root.after_cancel(self._reveal_job)
            except Exception:
                pass
        self._reveal_job = None
        self._arrived = True
        self._render()

    def confirm(self, text, severity="normal", timeout=CARD_SEC) -> bool:
        """A question with a YES and a NO molecule. No answer within `timeout` seconds = NO."""
        return bool(self._blocking("confirm", text, severity, timeout))

    def answer(self, yes: bool):
        """Answer the open YES / NO card from another thread (a spoken 'haan' / 'nahi')."""
        if self._box and self._box["kind"] == "confirm":
            self._resolve(bool(yes), from_any_thread=True)

    def answer_text(self, text: str):
        """A spoken answer for the open text question - ignored once you have started typing."""
        box = self._box

        def put():
            if box and self._box is box and box["kind"] == "ask" and not self.modal_entry.get():
                self._resolve(text)
        self._post(put)

    def ask(self, text, timeout=120):
        return self._blocking("ask", text, "normal", timeout)

    def cancel_modal(self):
        self._resolve(None if self._box and self._box["kind"] == "ask" else False, from_any_thread=True)

    def close(self):
        self._post(self._quit)

    def run(self):
        self.root.mainloop()

    # ================================================================== modal plumbing
    def _blocking(self, kind, text, severity, timeout):
        if threading.current_thread() is threading.main_thread():
            raise RuntimeError("HUD modal must be requested from a worker thread")
        box = {"ev": threading.Event(), "val": None if kind == "ask" else False, "kind": kind}

        def open_():
            if self._box:                                  # only one modal at a time: older one = cancelled
                self._resolve(None if self._box["kind"] == "ask" else False)
            self._box = box
            self.m.open_modal(kind, text, severity)
            self._cancel_collapse()
            if kind == "confirm":
                try:
                    self._open_card(timeout)
                except Exception as e:                      # cannot ask -> never assume yes
                    print(f"[HUD] question could not be shown ({e}) - treated as NO")
                    self._resolve(False)
                    return
                self._render()
                return
            try:
                self._open_speech("ask", text.strip() if "\n" in text.strip() else question(text), typing=True, note="Enter = OK     Esc = cancel")
            except Exception as e:
                print(f"[HUD] question could not be shown ({e}) - treated as no answer")
                self._resolve(None)
            self._render()
        self._post(open_)
        if not box["ev"].wait(timeout):
            self._resolve(box["val"], from_any_thread=True)
        return box["val"]

    def _resolve(self, value, from_any_thread=False):
        box = self._box
        if not box:
            return
        box["val"] = value if value is not None or box["kind"] == "ask" else False
        box["ev"].set()
        self._box = None

        def close_():
            self._close_card(value)
            self.m.close_modal()
            if self._bub and self._bub["kind"] == "ask":
                self._close_bubbles()
            self._draft_back()
            self._render()
        if from_any_thread:
            self._post(close_)
        else:
            close_()

    # ================================================================== YES / NO question
    def _open_card(self, timeout):
        """The question floats as text; YES and NO are two molecules (pictures: ui/molecule.py). Two nearly
        invisible round spots on top of them take the clicks; everywhere else the mouse goes through to your apps.
        N / Esc = NO; Y works only for harmless questions, and keys are ignored for the first moment so that
        half-typed text elsewhere can never answer it."""
        self._close_card(fast=True)
        if self._panel and self._panel["art"].card.get("remind"):
            self._parked.append(self._panel["art"].card)
        self._close_panel()                                # a YES / NO question has the screen for itself
        from .molecule import MoleculeAsk
        from .effects import Stage
        md, m = self.m.modal, self.m
        danger, doom = md.severity == "danger", m.agent == "doom"
        display = self._display_factory()
        stage = Stage(display)
        display.pump = lambda: None                        # Tk's own loop already serves this thread's windows
        details = [t for t in m.recent if t and question(t) != question(md.text)] if doom else [m.plan]
        try:
            art = MoleculeAsk(stage, NAMES.get(m.agent, "AVENGERS"), question(md.text), details[-4:], danger, m.accent[0],
                           None if doom and danger else BADGE_ART.get(m.agent, m.agent),
                           0.52 if doom else 0.42, timeout)
        except Exception:
            stage.dispose(); display.close()
            raise
        top = tk.Toplevel(self.root)
        top.withdraw()
        top.overrideredirect(True)
        top.configure(bg=KEY)
        top.attributes("-topmost", True)
        try:
            top.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        top.attributes("-alpha", 0.02)
        spots = {key: (m_.x, m_.y) for key, m_ in art.spots.items()}
        r = art.D / 2
        x0, y0 = min(x for x, _ in spots.values()) - r, min(y for _, y in spots.values()) - r
        w, h = max(x for x, _ in spots.values()) + r - x0, 2 * r
        top.geometry(f"{int(w)}x{int(h)}+{int(x0)}+{int(y0)}")
        c = tk.Canvas(top, bg=KEY, highlightthickness=0, bd=0, width=int(w), height=int(h), cursor="hand2")
        c.pack()
        for key, (x, y) in spots.items():
            c.create_oval(x - x0 - r, y - y0 - r, x - x0 + r, y - y0 + r, fill="#808080", outline="", tags=(key,))
            c.tag_bind(key, "<Enter>", lambda e, n=key: art.hover(n, True))
            c.tag_bind(key, "<Leave>", lambda e, n=key: art.hover(n, False))
            c.tag_bind(key, "<ButtonRelease-1>", lambda e, n=key: self._resolve(n == "yes"))
        card = self._card = {"top": top, "art": art, "stage": stage, "display": display, "t0": time.monotonic(),
                             "danger": danger, "front": 0.0}

        def key(value):
            if self._card is card and time.monotonic() - card["t0"] > KEY_GUARD_SEC:
                self._resolve(value)
        for seq in ("n", "N", "<Escape>"):
            top.bind(seq, lambda e: key(False))
        if not danger:
            for seq in ("y", "Y"):
                top.bind(seq, lambda e: key(True))
        top.deiconify()
        top.focus_force()
        self._tick_card(card)

    def _tick_card(self, card):
        if card.get("gone"):
            return
        t = time.monotonic() - card["t0"]
        try:
            done = card["art"].frame(t)
            card["stage"].flush()
            if t >= card["front"] and card["art"].t_out is None:             # an effect that starts later never covers it
                card["front"] = t + 0.5
                for p in card["stage"].panes:
                    card["display"].to_front(p.handle)
                card["top"].lift()
        except Exception:                                  # a drawing problem must not leave a question half open
            if self._card is card:
                self._resolve(False)
            done = True
        if done:
            self._drop_card(card)
            return
        lively = t < 0.9 or card["art"].t_out is not None
        self.root.after(30 if lively else 66, self._tick_card, card)         # full speed only while it pops in / out

    def _close_card(self, value=None, fast=False):
        card, self._card = self._card, None
        if not card:
            return
        card["top"].destroy()                              # no more clicks or keys from this moment
        if fast:
            self._drop_card(card)
        else:
            card["art"].leave(time.monotonic() - card["t0"], {True: "yes", False: "no"}.get(value))

    def _drop_card(self, card):
        if not card.get("gone"):
            card["gone"] = True
            card["stage"].dispose()
            card["display"].close()

    # ================================================================== geometry / animation
    def k(self, v) -> int:
        """logical -> physical pixels"""
        return int(round(v * self.s))

    def _place(self):
        w, h = self.k(LW), self.k(LH)
        r, t = clamp_anchor(self._right, self._top, w, h, self._sw, self._sh)
        self.root.geometry(f"{w}x{h}+{r - w}+{t}")
        self.c.config(width=w, height=h)

    def _active(self):
        self._idle = False

    # ================================================================== bubbles round the logo
    def _options(self):
        """[(key, icon, label, colour, action, what it means)] that make sense right now."""
        m, cb, a = self.m, self.cb, ACCENTS["avengers"][0]
        out = []
        if m.draft_pending:
            out += [("send", "send", "Send it", "#22C55E", lambda: cb["send"] and cb["send"](), "Send the text I typed for you"),
                    ("discard", "close", "Don't\nsend", "#94A3B8", lambda: cb["discard"] and cb["discard"](),
                     "Do not send it. The text stays in the window")]
        elif m.mic == "wake" and m.meeting:
            out.append(("mic", "mic", "Stop\nlistening" if m.meeting_ok else "Listen in\nmeeting",
                        "#38BDF8" if m.meeting_ok else "#94A3B8", lambda: cb["meeting"] and cb["meeting"](),
                        "I am listening during this meeting. Click to stop" if m.meeting_ok else
                        f"{m.meeting} is using the mic, so I am not listening. Click to allow it this time"))
        elif m.mic != "off":
            out.append(("mic", "mic", MIC_LABELS.get(m.mic, m.mic.upper()), "#94A3B8" if m.mic == "muted" else "#38BDF8",
                        lambda: cb["mic"] and cb["mic"](), {
                            "ptt": f"Press {self.hotkey}, then speak. Click here to change",
                            "wake": "Say Jarvis or Avengers, then your command. Click here to change",
                            "muted": "I cannot hear you now. Click here to turn the mic on"}.get(m.mic, "")))
        if not m.draft_pending:
            out.append(("type", "type", "Type\nhere", a, lambda: self._open_speech("type", "Type a command", typing=True,
                                                                              note="Enter = go     Esc = close", sec=60),
                        "Write a command instead of speaking"))
        out += [("info", "info", "Laptop\nstatus", "#F59E0B", self._open_info, "Last answer, processor, memory and battery"),
                ("stop", "stop", "Stop\nnow", "#EF4444", self._stop, "Stop whatever is running")]
        if not m.draft_pending:
            out.append(("exit", "exit", "Close\napp", "#94A3B8", self._exit, "Close Avengers completely"))
        return out

    def _open_info(self):
        m = self.m
        self._open_speech("info", "\n".join(t for t in (NAMES.get(m.agent, "AVENGERS") + ": " + (m.notice or m.status)[:260],
                                                        m.health_text) if t), sec=10)

    def _caption(self, text, sec, most=120):
        """Short words beside the logo; never over something you are typing or deciding."""
        if not (self._bub and self._bub["kind"] in ("ask", "type", "draft")):
            try:
                self._open_speech("caption", text[:most], sec=sec)
            except Exception:
                pass                                       # only a caption: the logo pulses anyway

    def _new_bubbles(self, kind, make, sec=0, pop=True):
        self._close_bubbles(fast=True)
        from .effects import Stage
        display = self._display_factory()
        stage = Stage(display)
        display.pump = lambda: None                        # Tk's own loop already serves this thread's windows
        try:
            art = make(stage)
        except Exception:
            stage.dispose(); display.close()
            raise
        b = self._bub = {"kind": kind, "art": art, "stage": stage, "display": display, "top": None, "sec": sec,
                         "t0": time.monotonic() - (0 if pop else 5), "ticking": False, "timer": None}
        self._shown.append(b)
        self._arm(b)
        return b

    def _arm(self, b):
        """(Re)start the countdown after which these bubbles go back in by themselves."""
        if b["timer"]:
            self.root.after_cancel(b["timer"])
        b["timer"] = self.root.after(int(b["sec"] * 1000), self._expire, b) if b["sec"] else None

    def _expire(self, b):
        b["timer"] = None
        if self._bub is b:
            self._close_bubbles()
            self._draft_back()

    def _draft_back(self):
        """A draft still waits for Send / Discard: its bubbles come back after an info / typing bubble."""
        if self.m.draft_pending and not self.m.modal and not self._bub:
            self._open_options()

    def _catcher(self, x, y, w, h):
        """A nearly invisible window that takes the clicks for the pictures; outside its shapes the mouse goes through."""
        top = tk.Toplevel(self.root)
        top.withdraw()
        top.overrideredirect(True)
        top.configure(bg=KEY)
        top.attributes("-topmost", True)
        try:
            top.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        top.attributes("-alpha", 0.02)
        top.geometry(f"{int(w)}x{int(h)}+{int(x)}+{int(y)}")
        c = tk.Canvas(top, bg=KEY, highlightthickness=0, bd=0, width=int(w), height=int(h), cursor="hand2")
        c.pack()
        return top, c

    def _open_options(self, pop=True):
        from .bubbles import Options
        opts = self._options()
        cx, cy, _px = self.logo_anchor()
        draft = self.m.draft_pending
        try:
            b = self._new_bubbles("draft" if draft else "options",
                                  lambda st: Options(st, cx, cy, [o[:4] for o in opts], {o[0]: o[5] for o in opts}), 0 if draft else OPTIONS_SEC, pop)
        except Exception as e:                             # no layered windows: the right-click menu has the same options
            print(f"[HUD] bubbles could not be shown ({e}) - right-click the logo instead")
            return
        art, r = b["art"], b["art"].D / 2
        x0, y0 = min(x for x, _ in art.at) - r, min(y for _, y in art.at) - r
        top, c = self._catcher(x0, y0, max(x for x, _ in art.at) + r - x0, max(y for _, y in art.at) + r - y0)
        b["top"] = top

        def hover(key, on):
            if self._bub is b:
                art.hover(key, on)
                self._arm(b)
                b["stage"].flush()
        for key, _icon, _label, _col, act, _tip in opts:
            x, y = art.spots[key]
            c.create_oval(x - x0 - r, y - y0 - r, x - x0 + r, y - y0 + r, fill="#808080", outline="", tags=(key,))
            c.tag_bind(key, "<Enter>", lambda e, n=key: hover(n, True))
            c.tag_bind(key, "<Leave>", lambda e, n=key: hover(n, False))
            c.tag_bind(key, "<ButtonRelease-1>", lambda e, n=key, fn=act: self._choose(n, fn))
        self._tick(b)
        top.deiconify(); top.lift()

    def _choose(self, key, act):
        if key != "mic":                                   # the mic bubble stays: it shows its new mode
            self._close_bubbles()
        act()

    def _open_speech(self, kind, text, typing=False, note="", sec=0):
        from .bubbles import Speech
        cx, cy, px = self.logo_anchor()
        accent = ACCENTS["avengers"][0] if self._idle else self.m.accent[0]
        b = self._new_bubbles(kind, lambda st: Speech(st, cx, cy, px / 2, text, accent, typing, note), sec)
        if kind == "info":                                 # a click closes it
            top, c = self._catcher(*b["art"].box)
            c.configure(bg="#808080")
            c.bind("<ButtonRelease-1>", lambda e: (self._close_bubbles(), self._draft_back()))
            b["top"] = top
            top.deiconify()
        self._tick(b)
        if typing:
            x, y, w, h = b["art"].field
            self.entry.delete(0, "end")
            self.typer.geometry(f"{w}x{h}+{x}+{y}")
            self.typer.deiconify(); self.typer.lift()
            self.entry.focus_force()

    def _typed(self, text):
        """Enter (text) or Esc (None) in the speech bubble."""
        kind = self._bub["kind"] if self._bub else None
        if kind == "ask":
            self._resolve(text)
        elif kind == "type":
            self._close_bubbles()
            if text and text.strip() and self.cb["command"]:
                self.cb["command"](text.strip())

    def _tick(self, b):
        """Runs only while the bubbles move; a bubble that has popped out costs nothing."""
        b["ticking"] = False
        if b.get("gone"):
            return
        t = time.monotonic() - b["t0"]
        try:
            done, still = b["art"].frame(t), b["art"].still(t)
            b["stage"].flush()
        except Exception:
            done, still = True, False
        if done:
            self._drop_bubbles(b)
        elif not still:
            b["ticking"] = True
            self.root.after(16, self._tick, b)

    def _close_bubbles(self, fast=False):
        b, self._bub = self._bub, None
        if not b:
            return
        if b["timer"]:
            self.root.after_cancel(b["timer"]); b["timer"] = None
        if b["top"] is not None:
            b["top"].destroy()                             # no more clicks from this moment
        self.typer.withdraw()
        if fast:
            self._drop_bubbles(b)
        else:
            b["art"].leave(time.monotonic() - b["t0"])
            if not b["ticking"]:
                self._tick(b)

    def _drop_bubbles(self, b):
        if not b.get("gone"):
            b["gone"] = True
            self._shown.remove(b)
            b["stage"].dispose()
            b["display"].close()

    # ================================================================== the answer card
    def _open_panel(self, card):
        from .card import Card
        from .effects import Stage
        old = self._panel
        if old and card.get("busy") and old["art"].card.get("busy") and old["art"].card["title"] == card["title"]:
            old["art"].update(card)                        # still looking: only the words change
            old["stage"].flush()
            return
        gone = set(card.get("settles") or (card.get("data") if card.get("remind") else None) or ())
        self._parked = [c for c in self._parked if not set(c["data"]) <= gone]      # answered by voice, or shown again
        if card.get("remind") and (self.m.modal or old and (old["art"].card.get("busy") or old["art"].card.get("ask"))):
            self._parked.append(card)                      # you are in the middle of something
            if self.m.modal and not old:
                self.root.after(1500, self._unpark)
            return
        if old and old["art"].card.get("remind") and not set(old["art"].card["data"]) <= gone:
            self._parked.append(old["art"].card)
        if self._bub and self._bub["kind"] in ("caption", "info", "options"):
            self._close_bubbles()
        cx, cy, _px = self.logo_anchor()
        display = self._display_factory()
        stage = Stage(display)
        display.pump = lambda: None                        # Tk's own loop already serves this thread's windows
        try:
            art = Card(stage, card, cx, cy, self._grab, ACCENTS.get(card.get("agent", "jarvis"), ACCENTS["jarvis"])[1],
                       self._card_logo(card.get("agent", "jarvis")), old["art"] if old else None)
        except Exception:
            stage.dispose(); display.close()
            raise
        p = {"art": art, "stage": stage, "display": display, "top": None, "timer": None, "t0": time.monotonic(),
             "ticking": False, "inside": False}
        self._panels.append(p)
        self._panel = p
        top, c = self._catcher(art.x, art.y, art.w, art.h)
        c.configure(bg="#808080", cursor="arrow")
        c.bind("<Motion>", lambda e: self._panel_move(p, c, e))
        c.bind("<Enter>", lambda e: self._panel_in(p, True))
        c.bind("<Leave>", lambda e: (self._panel_in(p, False), self._panel_hot(p, None)))
        c.bind("<MouseWheel>", lambda e: p is self._panel and art.scroll(-2 if e.delta > 0 else 2) and stage.flush())
        c.bind("<ButtonRelease-1>", lambda e: self._panel_click(p, art.hit(e.x_root, e.y_root)))
        p["top"] = top
        self._panel_tick(p)
        top.deiconify(); top.lift()
        if old:
            self._drop_panel(old)                          # the new one already stands in its place
        self._panel_arm(p)

    def _unpark(self):
        if self._parked and not self._panel:
            if self.m.modal:
                self.root.after(1500, self._unpark)
            else:
                self.card(self._parked.pop())

    def _grab(self, box):
        from PIL import ImageGrab
        return ImageGrab.grab(box)                         # behind the card; kept in memory only, never saved

    def _card_logo(self, agent):
        try:
            from .effects import load_sprite_image
            return load_sprite_image(BADGE_ART.get(agent, agent))
        except Exception:
            return None

    def _panel_arm(self, p):
        if p["timer"]:
            self.root.after_cancel(p["timer"])
            p["timer"] = None
        c = p["art"].card
        if p is self._panel and not (p["inside"] or p["art"].pinned or c.get("busy") or c.get("ask")):
            p["timer"] = self.root.after(int(c.get("stay", INFO_SEC) * 1000), lambda: (p.update(timer=None), p is self._panel and self._close_panel()))

    def _panel_in(self, p, inside):
        p["inside"] = inside
        self._panel_arm(p)

    def _panel_move(self, p, c, e):
        key = p["art"].hit(e.x_root, e.y_root)
        c.configure(cursor="hand2" if key else "arrow")
        self._panel_hot(p, key)

    def _panel_hot(self, p, key):
        if p is self._panel and p["art"].hover(key):
            p["stage"].flush()

    def _panel_click(self, p, key):
        if p is not self._panel or key is None:
            return
        art = p["art"]
        if key == "pin":
            art.pin(); p["stage"].flush()
            self._panel_arm(p)
        elif key == "copy":
            self.root.clipboard_clear()
            self.root.clipboard_append(art.text())
            art.update({"foot": "Copied"}); p["stage"].flush()
        elif key == "report":
            self._close_panel()
            if self.cb["command"]:
                self.cb["command"]("Jarvis, open the report")
        elif isinstance(key, tuple):                       # a file in the list that answers "which one?"
            if self._box and self._box["kind"] == "ask":
                self._resolve(str(key[1] + 1))
        elif key not in ("close", "stop"):                 # the card's own buttons
            extra = next((b[3] for b in art.card.get("buttons", []) if b[0] == key and len(b) > 3), None)
            data = art.card.get("data")
            self._close_panel()
            if extra and self.cb["command"]:
                self.cb["command"](extra)
            elif self.cb["card"]:
                threading.Thread(target=self.cb["card"], args=(key, data), daemon=True).start()
        else:                                              # close / stop
            asking = art.card.get("ask") and self._box and self._box["kind"] == "ask"
            busy = art.card.get("busy")
            self._close_panel()
            if asking:
                self._resolve(None)
            elif busy:
                self._stop()

    def _panel_tick(self, p):
        """Runs only while the card opens, closes or searches; a card that just stands there costs nothing."""
        p["ticking"] = False
        if p.get("gone"):
            return
        t = time.monotonic() - p["t0"]
        try:
            done, still = p["art"].frame(t), p["art"].still(t)
            p["stage"].flush()
        except Exception:
            done, still = True, False
        if done:
            self._drop_panel(p)
        elif not still:
            p["ticking"] = True
            self.root.after(33 if p["art"].card.get("busy") else 16, self._panel_tick, p)

    def _close_panel(self, fast=False):
        p, self._panel = self._panel, None
        if not p:
            return
        if p["timer"]:
            self.root.after_cancel(p["timer"]); p["timer"] = None
        if p["top"] is not None:
            p["top"].destroy(); p["top"] = None            # no more clicks from this moment
        if fast:
            self._drop_panel(p)
        else:
            p["art"].leave(time.monotonic() - p["t0"])
            if not p["ticking"]:
                self._panel_tick(p)
            if self._parked:
                self.root.after(600, self._unpark)

    def _drop_panel(self, p):
        if not p.get("gone"):
            p["gone"] = True
            if p is self._panel:
                self._panel = None
            if p["timer"]:
                self.root.after_cancel(p["timer"]); p["timer"] = None
            if p["top"] is not None:
                p["top"].destroy(); p["top"] = None
            self._panels.remove(p)
            p["stage"].dispose()
            p["display"].close()

    def _popup_menu(self, e):
        self.menu.delete(0, "end")
        for _key, _icon, label, _col, act, _tip in self._options():
            self.menu.add_command(label=label.replace("\n", " "), command=act)
        self.menu.tk_popup(e.x_root, e.y_root)

    def _schedule_collapse(self, ms):
        self._cancel_collapse()
        self._collapse_job = self.root.after(ms, self._auto_collapse)

    def _cancel_collapse(self):
        if self._collapse_job:
            self.root.after_cancel(self._collapse_job)
            self._collapse_job = None

    def _auto_collapse(self):
        self._collapse_job = None
        if self.m.modal or self.m.draft_pending or self.m.activity:
            return
        self.m.notice = None
        self._idle = True                                  # back to the Avengers logo
        self._render()

    def _pump(self):
        while True:
            try:
                fn = self.q.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except tk.TclError:
                return                      # window destroyed
            except Exception:
                pass                        # one bad update must never kill the HUD
        if self.m.animating and self._anim_job is None:
            self._anim_job = self.root.after(60, self._animate)
        self.root.after(100, self._pump)

    def _animate(self):
        self._anim_job = None
        if not self.m.animating:
            self._render(); return
        self._phase += 0.35
        r, k = LOGO / 2 + 3 + 4 * (0.5 + 0.5 * math.sin(self._phase)), self.k
        self.c.coords("pulse", k(LW / 2 - r), k(LH / 2 - r), k(LW / 2 + r), k(LH / 2 + r))
        self._anim_job = self.root.after(60, self._animate)

    # ================================================================== agent badge
    def _icon(self, agent, size=LOGO):
        """Agent badge/logo as a Tk PhotoImage at physical size (PNG alpha; cached per agent + size)."""
        if (agent, size) in self._icons:
            return self._icons[(agent, size)]
        want = self.k(size)
        img = None
        name = BADGE_ART.get(agent, agent)
        exact = ICON_DIR / f"{name}_{want}.png"
        try:
            from PIL import Image, ImageTk
            from .effects import solid
            src = exact if exact.exists() else ICON_DIR / f"{name}.png"
            if src.exists():
                with Image.open(src) as im:
                    im = im.convert("RGBA")
                    if im.size != (want, want):
                        im = im.resize((want, want), Image.LANCZOS)
                im = solid(im, name)                       # no holes where the picture is dark
                # Tk's colour-key transparency is all-or-nothing: soft edges would blend with the key colour and show
                # a dark halo on the desktop -> make the edge crisp instead.
                r, g, b, a = im.split()
                im = Image.merge("RGBA", (r, g, b, a.point(lambda v: 255 if v >= 100 else 0)))
                img = ImageTk.PhotoImage(im, master=self.root)
        except Exception:
            img = None
        self._icons[(agent, size)] = img
        return img

    def _draw_logo(self):
        """The logo floating on the desktop: pulse ring, health dot, and a small stop button while an agent works."""
        c, m = self.c, self.m
        if not self._arrived:                              # the agent's logo is still flying in
            return
        agent = "avengers" if self._idle else m.agent
        a1 = ACCENTS["avengers"][0] if self._idle else m.accent[0]                 # amber on errors
        cx, cy = LW / 2, LH / 2
        r = LOGO / 2 + 3
        c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=a1, width=2, tags=("pulse", "bg"))
        img = self._icon(agent)
        if img is not None:
            c.create_image(cx - LOGO / 2, cy - LOGO / 2, image=img, anchor="nw", tags=("bg",))
        else:
            c.create_oval(cx - LOGO / 2, cy - LOGO / 2, cx + LOGO / 2, cy + LOGO / 2, fill=PANEL, outline=a1,
                          width=2, tags=("bg",))
            c.create_text(cx, cy, text=NAMES.get(agent, "?")[:1], fill=a1, font=(FONT, 20, "bold"),
                          tags=("bg",))
        dot, d = HEALTH_COLORS[m.health], 6
        dx, dy = cx + LOGO / 2 - 4, cy + LOGO / 2 - 4
        c.create_oval(dx - d - 2, dy - d - 2, dx + d + 2, dy + d + 2, fill=PANEL, outline="", tags=("bg",))
        c.create_oval(dx - d, dy - d, dx + d, dy + d, fill=dot, outline="", tags=("bg",))
        if m.activity:                                     # one-click Stop while the agent is working
            sx, sy, sr = cx + LOGO / 2 - 4, cy - LOGO / 2 + 4, 9
            c.create_oval(sx - sr, sy - sr, sx + sr, sy + sr, fill="#C62828", outline=PANEL, width=2,
                          tags=("stop_l",))
            c.create_rectangle(sx - 3.5, sy - 3.5, sx + 3.5, sy + 3.5, fill="#FFFFFF", outline="",
                               tags=("stop_l",))
            c.tag_bind("stop_l", "<Button-1>", lambda e: self._stop())
        for ev, fn in (("<ButtonPress-1>", self._press), ("<B1-Motion>", self._motion),
                       ("<ButtonRelease-1>", self._release)):
            c.tag_bind("bg", ev, fn)

    def _render(self):
        self.c.delete("all")
        self._draw_logo()
        self.c.scale("all", 0, 0, self.s, self.s)   # draw in logical units, scale once to physical pixels

    # ================================================================== input handlers
    def _press(self, e):
        r, t = clamp_anchor(self._right, self._top, self.k(LW), self.k(LH), self._sw, self._sh)
        self._drag = (e.x_root, e.y_root, r, t, False)          # start from where it is actually shown

    def _motion(self, e):
        """Drag-and-drop anywhere on the screen (never off it)."""
        if not self._drag:
            return
        x0, y0, r0, t0, _ = self._drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) + abs(dy) > 4:
            self._drag = (x0, y0, r0, t0, True)
            if self._bub and self._bub["kind"] != "ask":
                self._close_bubbles(fast=True)
            if self._panel and not self._drag_card:
                self._drag_card = {**self._panel["art"].card, "_pinned": self._panel["art"].pinned}    # it follows when you let go
                self._close_panel(fast=True)
            self._right, self._top = clamp_anchor(r0 + dx, t0 + dy, self.k(LW), self.k(LH), self._sw, self._sh)
            self._place()

    def _release(self, e):
        moved = self._drag and self._drag[4]
        self._drag = None
        if moved:
            if self.pos_path:
                save_pos(self.pos_path, self._right, self._top)  # remembered across restarts
            back, self._drag_card = self._drag_card, None
            if back and not self._panel and not (back.get("busy") and not self.m.activity):
                self.card(back)
            if self.m.draft_pending:
                self._open_options()
        elif not self.m.modal:
            if self._bub and self._bub["kind"] != "caption":
                self._close_bubbles()
            else:
                self._open_options()

    def _stop(self):
        if self.cb["stop"]:
            threading.Thread(target=self.cb["stop"], daemon=True).start()   # never block the UI thread

    def _exit(self):
        if self.cb["exit"]:
            self.cb["exit"]()
        self._quit()

    def _quit(self):
        self._close_bubbles(fast=True)
        for p in list(self._panels):
            self._drop_panel(p)
        for b in list(self._shown):
            self._drop_bubbles(b)
        self.root.destroy()
