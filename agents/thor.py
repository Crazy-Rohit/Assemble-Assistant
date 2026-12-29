"""Thor - universal UI automation & text control for ANY app (Office, editors, browsers, Canva, desktop apps).
Fallback order: keyboard shortcut -> UI Automation -> coordinates. Typing is ALWAYS Draft-First.
"""
from __future__ import annotations

import os

from core import winapi
from core.ui_auto import RealUI, UIController
from core.types import Context, Decision, Result

from .base import Agent, pick_window

EDIT_LABEL = {"copy": "Copying the selection", "cut": "Cutting the selection", "paste": "Pasting the clipboard",
              "copy_all": "Selecting all and copying", "cut_all": "Selecting all and cutting",
              "undo": "Undo (Ctrl+Z)", "redo": "Redo (Ctrl+Y)"}


class Thor(Agent):
    key = "thor"

    def __init__(self, ui=None):
        self.ui = ui or RealUI()
        self.ctrl = UIController(self.ui)

    def describe(self, d, ctx):
        a, tgt = d.args, d.args.get("target") or "a window you pick"
        return {
            "ui.type_draft": f"Typing a DRAFT into {tgt}{' / field ' + repr(a['field']) if a.get('field') else ''}"
                             f" - will not send until you say Send",
            "ui.click": f"Clicking {repr(a.get('name')) if a.get('name') else a.get('xy')} in {tgt}",
            "ui.format": f"Applying {', '.join(a.get('styles') or ['?'])} in {tgt}",
            "ui.select": f"Selecting {a.get('what') or '?'} in {tgt}",
            "ui.inspect": f"Inspecting controls in {tgt} (read-only)",
            "ui.edit": "Reading the clipboard (read-only)" if a.get("op") == "show_clipboard" else
                       f"{EDIT_LABEL.get(a.get('op'), a.get('op'))} in {tgt}",
        }.get(d.action, super().describe(d, ctx))

    def execute(self, d: Decision, ctx: Context) -> Result:
        a, live, act = d.args, ctx.live, d.action
        if act == "ui.generic":
            return Result(True, "Try: 'type \"hi\" in notepad', 'click \"Insert\" in word', 'bold in word', "
                                "'select all in notepad', 'notepad me sab copy karo', 'paste in word', "
                                "'undo in word', 'show clipboard', 'inspect notepad'.")
        if act == "ui.edit" and a.get("op") == "show_clipboard":
            return self._show_clipboard()
        purpose = {"ui.type_draft": "type into", "ui.inspect": "inspect"}.get(act, "work in")
        win = pick_window(ctx.io, self.ui.windows(), a.get("target"), purpose)

        if act == "ui.inspect":
            els = self.ctrl.inspect(win, 40)
            lines = [f"    {e.ctype:<12} {e.name[:60]}" + ("   [password field - never touched]" if e.password else "")
                     for e in els]
            return Result(True, f"{len(els)} controls in '{win.title}':\n" + "\n".join(lines))

        if act == "ui.type_draft":
            text = a.get("text")
            if not text:
                try:
                    text = ctx.io.ask("  What should I type? (blank = cancel): ")
                except (EOFError, KeyboardInterrupt):
                    text = ""
            if not live:  # run every shield (login window, password/submit field) even in dry-run
                self.ctrl.type_into(win, text or "x", a.get("field"), live=False)
            meta = {"win": win, "field": a.get("field"), "send_keys": a.get("send_keys") or ("enter",)}
            return ctx.gate.stage(f"'{win.title[:50]}'", text, meta)

        pre = "[DRY-RUN] would " if not live else ""
        if act == "ui.edit":
            how = self.ctrl.edit(win, a.get("op"), live)
            return Result(True, f"{pre}{EDIT_LABEL.get(a['op'], a['op']).lower()} in '{win.title[:50]}' via {how}.",
                          simulated=not live)
        if act == "ui.click":
            if not a.get("name") and not a.get("xy"):
                raise ValueError("say what to click, e.g. click \"Save\" in notepad, or click at 500,300")
            how = self.ctrl.click(win, a.get("name"), a.get("xy"), live)
            return Result(True, f"{pre}click {a.get('name') or a.get('xy')} in '{win.title[:50]}' via {how}.",
                          simulated=not live)
        if act == "ui.format":
            how = self.ctrl.format(win, a.get("styles") or [], live)
            return Result(True, f"{pre}apply in '{win.title[:50]}': " + "; ".join(how), simulated=not live)
        if act == "ui.select":
            if not a.get("what"):
                raise ValueError("select what? all / line / word / paragraph / column / row")
            how = self.ctrl.select(win, a["what"], live)
            return Result(True, f"{pre}select {a['what']} in '{win.title[:50]}' via {how}.", simulated=not live)
        return super().execute(d, ctx)

    def _show_clipboard(self) -> Result:
        """Read-only peek (text is shortened; nothing leaves the PC)."""
        get_text = getattr(self.ui, "clipboard_text", None) or winapi.get_clipboard_text
        get_files = getattr(self.ui, "clipboard_files", None) or winapi.get_clipboard_files
        files, cut = get_files()
        if files:
            names = ", ".join(os.path.basename(f) for f in files[:5]) + (" ..." if len(files) > 5 else "")
            return Result(True, f"Clipboard has {len(files)} file(s) ({'cut' if cut else 'copied'}): {names}. "
                                f"Say 'paste in Desktop' (or any folder) and Hulk will paste them.")
        text = get_text()
        if not text:
            return Result(True, "The clipboard is empty.")
        short = text if len(text) <= 200 else text[:200] + f"... ({len(text)} characters)"
        return Result(True, f"Clipboard text: {short!r}")
