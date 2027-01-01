"""Session: the single integration hub for --hud / --voice modes (plain CLI mode does not use it).

* ONE command at a time (lock) - voice, HUD box and typed console commands all go through the same router,
  orchestrator and safety rules as Phase 1/2.
* SessionIO decides HOW a confirmation is asked:
      HUD present            -> YES / NO question: spoken aloud, answered by voice or click
      voice command, no HUD  -> spoken answer: high-confidence exact phrase for power/delete
                                ("confirm shutdown", "confirm delete", or the special phrase the gate asks for)
      typed command          -> typed console answer (unchanged)
* kill(): one switch that aborts countdowns, modals, recording, speech, Hulk batches and pending drafts.
"""
from __future__ import annotations

import queue
import re
import threading
import time

from . import heard, langs
from .io import IO
from .logger import get_log
from .roster import spoken_catchphrase
from .text import CONFIRM_WORDS, NO_WORDS, STOP_WORDS, control_of, norm

VOICE_CONFIRM_MIN = 0.5
# Whisper tiny gives a correct "confirm delete" only 0.45-0.61 (short phrase), so 0.75 would refuse nearly every one.
# Enough here because the exact phrase must answer a question that is open on screen, and it only fills the Recycle Bin.
CARD_PHRASE_MIN = 0.4
_NO_START = re.compile(r"^(no|nahi|nahin|nhi|na|don't|dont|do not|cancel|cancelled|stop|ruko|mat)\b")
_SPEAK_LINE = re.compile(r"^(Shutdown|Restart|Sleep) in \d+ seconds", re.I)

_ITEM = re.compile(r"^\s+- (.+?)\s+\(\d+ KB\)")            # Doom's list of files, for the spoken question
_MORE = re.compile(r"^\s+\.\.\. and (\d+) more")


class SessionIO(IO):
    def __init__(self, session: "Session", console: bool = True):
        self.s, self.console = session, console
        super().__init__()

    def say(self, text: str = "") -> None:
        if self.console:
            print(text)
        if self.s.hud:
            tr = self.s.tr(text.strip())
            self.s.hud.status(tr[1] if tr else text)
        if self.s.agent == "doom":
            tr = self.s.tr(text.strip())
            self.s.box(tr[1] if tr else text)  # live lines in Doom's magic box
            item, more = _ITEM.match(text), _MORE.match(text)
            if item:
                self.s.items.append(re.split(r"[\\/]", item.group(1).rstrip("\\/"))[-1])
            elif more:
                self.s.more = int(more.group(1))
        if _SPEAK_LINE.match(text.strip()) and self.s.speaker:
            en, tr = text.strip() + " Say stop, or press the hotkey, to abort.", self.s.tr(text.strip())
            self.s.speaker.say(tr[0], english=en) if tr else self.s.speaker.say(en)

    def ask(self, prompt: str) -> str:
        s = self.s
        if s.hud:
            tr = langs.ask(prompt) if s.lang == "hindi" else None
            ans = self._with_voice(self._voice_ask, (prompt,), lambda: s.hud.ask(tr[1] if tr else prompt.strip()))
            if ans is None:
                raise EOFError
            return ans.strip()
        if s.ctx.source == "voice" and s.voice:
            s.speak(prompt.strip().rstrip(":"))
            tr = s.voice.listen_once()
            if tr is None or not tr.usable:
                raise EOFError
            return tr.text
        return super().ask(prompt)

    def confirm(self, prompt: str, accept=CONFIRM_WORDS) -> bool:
        if self.s.hud and self.s.agent and self.s.agent != "doom" and self.s.ask_only_delete:
            return self._without_asking(accept)
        fx = self.s.effects if self.s.agent == "doom" else None
        if fx:
            fx.hold("doom")                    # emerald/crimson border for exactly as long as this question is open
        try:
            return self._confirm(prompt, accept)
        finally:
            if fx:
                fx.release()

    def _without_asking(self, accept) -> bool:
        """HUD mode asks YES / NO only before a delete ("ask_only_for_delete" in config). Everything else just runs;
        power actions still have their 5 s countdown (Stop aborts). Two power cases are declined instead of asked:
        unsaved work would be lost, or the local model only guessed that you meant it."""
        if accept != CONFIRM_WORDS:
            self._tell("Unsaved work may be open - save or close it, then ask me again.")
            return False
        if self.s.guessed and self.s.action.startswith("power."):
            self._tell("I only guessed that - please say it clearly, e.g. 'shutdown'.")
            return False
        return True

    def _tell(self, text: str) -> None:
        """Shown and spoken: the reason why something will not happen."""
        self.say(text)
        if self.s.speaker:
            tr = self.s.tr(text)
            self.s.speaker.say(tr[0] if tr else text, agent=self.s.agent, clip=False, english=text)

    def _delete_question(self, prompt):
        s = self.s
        return langs.delete_question(prompt, s.items, s.more) if s.lang == "hindi" and s.agent == "doom" else None

    def _need(self, accept):
        """The exact phrase a SPOKEN yes must be, or None when a plain yes / haan is enough."""
        if accept != CONFIRM_WORDS:                               # e.g. 'confirm anyway', 'delete permanently'
            return sorted(accept)[0]
        if self.s.ctx.danger:
            return f"confirm {self.s.ctx.danger}"
        return "confirm delete" if self.s.hud and self.s.agent == "doom" else None

    def _spoken_yes(self, tr, accept) -> bool:
        need, heard = self._need(accept), norm(tr.text)
        if need:
            on_card = self.s.hud and need == "confirm delete"     # a permanent delete keeps the strict limit
            return heard == norm(need) and tr.confidence >= (CARD_PHRASE_MIN if on_card else self.s.min_conf)
        return heard in accept and tr.confidence >= VOICE_CONFIRM_MIN

    def _confirm(self, prompt: str, accept=CONFIRM_WORDS) -> bool:
        s = self.s
        need = self._need(accept)
        if s.hud:
            if self._can_listen():
                s.hud.status(f"'{need or 'haan'}' ya 'nahi' bolein - ya click karein" if s.lang == "hindi" else
                             f"Say '{need or 'yes'}' or 'no' - or click")
            tr = self._delete_question(prompt)
            shown = tr[1] if tr else prompt.strip()
            return bool(self._with_voice(self._voice_card, (prompt, accept), lambda: s.hud.confirm(
                shown, "danger" if need else "normal")))
        if s.ctx.source == "voice" and s.voice:
            s.speak(f"To proceed, say: {need}." if need else "Say yes or haan to proceed.")
            tr = s.voice.listen_once()
            if tr is None or not tr.usable:
                self.say("(no clear spoken answer - treated as NO)")
                return False
            ok = self._spoken_yes(tr, accept)
            if not ok:
                self.say(f"(heard '{tr.text}' at {tr.confidence:.0%} - treated as NO)")
            return ok
        return super().confirm(prompt, accept)

    def _can_listen(self) -> bool:
        return bool(self.s.voice) and getattr(self.s.voice, "mode", "ptt") != "muted"

    def _spoken_question(self, prompt: str, need) -> str:
        from ui.hud_model import question
        s, q = self.s, question(prompt)
        n, names = len(s.items) + s.more, s.items[:2]
        q = q.replace("these 1 item(s)", "this item").replace("item(s)", "items")
        if names and "item" in q:
            rest = n - len(names)
            q += " " + (" and ".join(names) if not rest else f"{', '.join(names)}, and {rest} more") + "."
        how = f"Say {need} very clearly, or click yes. Or say no." if self._can_listen() and need == "delete permanently" \
            else f"Say {need}, or say no." if self._can_listen() and need else \
            "Say yes, or say no." if self._can_listen() else "Click yes or no."
        return f"{q} {how}"

    def _voice_card(self, prompt, accept, closed) -> None:
        """Speaks the open YES / NO question, then listens (however the command was given) until the card closes.
        Anything unclear leaves the card open: click, or it answers NO by itself when its time is up."""
        s, need = self.s, self._need(accept)
        try:
            english, tr = self._spoken_question(prompt, need), self._delete_question(prompt)
            if tr:                                                # question in Hindi, names + phrase in English
                head, _, rest = english.partition("? ")
                s.speak(tr[0], agent=s.agent, english=head + "?")
                if closed.is_set():
                    return
                english = rest
            s.speak(english, agent=s.agent)
            for _ in range(6):
                if closed.is_set() or not self._can_listen():
                    return
                tr = s.voice.listen_once()
                if closed.is_set():
                    return
                if tr is None or not tr.usable:
                    continue
                if norm(tr.text) in NO_WORDS | STOP_WORDS or _NO_START.match(norm(tr.text)):
                    return s.hud.answer(False)
                if self._spoken_yes(tr, accept):
                    return s.hud.answer(True)
                s.hud.status(f"Heard: {tr.text}")
                again = f"Please say {need}, or no." if need else "Please say yes, or no."
                s.speak(again, agent=s.agent)
        except Exception as e:                                    # a mic problem must never decide anything
            s.log.error("card voice: %s", e)
            s.hud.status("Microphone problem - please click YES or NO.")

    def _voice_ask(self, prompt, closed) -> None:
        """Speaks an open question ("Which app?") and takes a spoken answer. Paths for a delete are typed only."""
        s = self.s
        try:
            english = re.sub(r"\s*\([^)]*\)", "", prompt.strip().split("\n")[0]).strip().rstrip(":")
            tr = langs.ask(prompt) if s.lang == "hindi" else None
            s.speak(tr[0] if tr else english, agent=s.agent, english=english)
            for _ in range(3):
                if closed.is_set() or s.agent == "doom" or not self._can_listen():
                    return
                tr = s.voice.listen_once()
                if closed.is_set():
                    return
                if tr is not None and tr.usable:
                    no = norm(tr.text) in NO_WORDS | STOP_WORDS
                    return s.hud.answer_text("" if no else tr.text.strip().rstrip("."))
        except Exception as e:
            s.log.error("ask voice: %s", e)

    def _with_voice(self, talk, args, show):
        """Runs show() (blocks until answered) while talk(*args, closed) speaks and listens beside it."""
        s, closed = self.s, threading.Event()
        s.asking = True
        warm = getattr(s.voice, "warm", None)
        if warm and self._can_listen():
            warm()                                                # load speech-to-text while the question is spoken
        threading.Thread(target=talk, args=(*args, closed), name="card-voice", daemon=True).start()
        try:
            return show()
        finally:
            s.asking = False
            closed.set()                                          # answered: stop talking and close the mic
            if s.speaker:
                s.speaker.stop()
            if s.voice:
                s.voice.cancel()

APP_MIN = 0.5                          # below this an unknown app name was most likely misheard


class Session:
    def __init__(self, orch, ctx, cfg: dict, hud=None, speaker=None, voice=None, console: bool = True,
                 effects=None):
        self.orch, self.ctx, self.cfg = orch, ctx, cfg
        self.hud, self.speaker, self.voice = hud, speaker, voice
        self.effects = effects             # ui.effects.EffectPlayer (non-blocking) or None
        self.agents_muted = False          # 'Avengers chup ho jao': replies are shown but not spoken
        self.ask_only_delete = bool(cfg.get("ask_only_for_delete", True))
        self.action, self.guessed = "", False
        self.talk = cfg.get("talk_language", "english")        # english | hindi | auto (core/langs.py)
        self.lang = "english" if self.talk == "english" else "hindi"      # language of the current reply
        self.meeting = False               # another app uses the mic (a call): replies are written, not spoken
        self.asking = False                # a question is open: its picture stays while the mic listens
        self.carded = None                 # answer card of the current command (Jarvis), shown instead of a bubble
        self.items, self.more = [], 0      # file names Doom listed for the current delete
        self.agent: str | None = None      # agent handling the current command
        self._spoken: dict[str, int] = {}  # replies spoken per agent (rotates primary / alternate catchphrase)
        self.min_conf = float(cfg.get("voice", {}).get("danger_min_confidence", 0.75))
        ctx.io = SessionIO(self, console)
        ctx.events = self._on_event
        self._lock = threading.Lock()
        self._busy = threading.Event()
        self.q: queue.Queue = queue.Queue()
        self.log = get_log()
        self._worker = threading.Thread(target=self._work, name="command-worker", daemon=True)
        self._worker.start()

    # ------------------------------------------------------------------ commands
    @property
    def busy(self) -> bool:
        return self._busy.is_set()

    def submit(self, text: str, source: str = "typed", confidence: float = 1.0) -> None:
        if not self._control(text):
            self.q.put((text, source, confidence))

    # ---- language of the agents
    def tr(self, message: str):
        """(Hindi to speak, Hinglish to show) while talking Hindi, else None."""
        return langs.localize(message) if self.lang == "hindi" else None

    def set_language(self, mode: str) -> None:
        self.talk = mode
        if mode != "auto":
            self.lang = mode
        hi, show, en = {
            "hindi": ("ठीक है, अब हम हिंदी में बात करेंगे।", "Theek hai, ab Hindi me baat karenge.", "Okay, Hindi from now on."),
            "english": ("", "", "Okay, we will speak English from now on."),
            "auto": ("ठीक है, आप जिस भाषा में बोलेंगे, हम उसी में जवाब देंगे।", "Theek hai, aapki language me hi jawab denge.",
                     "Okay, we will answer in the language you use.")}[mode]
        hindi = self.lang == "hindi"
        self.ctx.io.say(show if hindi else en)
        if self.hud:
            self.hud.show_result("avengers", True, show if hindi else en)
        if self.speaker:
            self.speaker.say(hi if hindi else en, agent="avengers", clip=False, english=en)

    def _follow_language(self, text: str) -> None:
        if self.talk == "auto":
            self.lang = langs.detect(text) or self.lang
        if (self.hud or self.voice) and not self.cfg.get("reply_language"):
            self.ctx.cfg = {**self.ctx.cfg, "reply_language": self.lang}          # chat replies of the local model

    def _control(self, text: str) -> bool:
        """Stop / agents mute / agents unmute act at once instead of waiting behind the running command."""
        mode = langs.command(text)
        if mode:
            self.set_language(mode)
            return True
        what = control_of(text) or ("stop" if self.busy and norm(text) in STOP_WORDS else None)
        if what == "stop":
            self.kill()
        elif what:
            self.mute_agents(what == "quiet")
        return what is not None

    def mute_agents(self, on: bool) -> None:
        self.agents_muted = on
        self._hush()
        msg = "Agents muted - still working, just silent." if on else "Agents can speak again."
        self.ctx.io.say(msg)
        if self.speaker and not on:
            tr = self.tr(msg)
            self.speaker.say(tr[0], english=msg) if tr else self.speaker.say(msg)

    def _hush(self) -> None:
        """Silent while you muted the agents, or while you are in a call."""
        quiet = self.agents_muted or self.meeting
        if self.speaker:
            self.speaker.muted = quiet
            if quiet:
                self.speaker.stop()
        if self.effects:
            self.effects.set_sound(not quiet)          # entrance theme

    def _on_meeting(self, app, listening: bool) -> None:
        began, self.meeting = bool(app) and not self.meeting, bool(app)
        self._hush()
        if not self.hud:
            return
        self.hud.meeting(app, listening)
        if getattr(self.voice, "mode", "ptt") == "wake" and (began or listening or not app):
            self.hud.hint("I can hear you again. Say Jarvis or Avengers first." if not app else
                          "Listening during this meeting. My answers will be written, not spoken." if listening else
                          f"{app} is using the mic, so I stopped listening. To change it, click the logo.")

    def box(self, text: str | None, final: bool = False) -> None:
        if self.effects:
            self.effects.note(text, final)

    def run_now(self, text: str, source: str = "typed", confidence: float = 1.0):
        if self._control(text):
            return []
        with self._lock:
            self._follow_language(text)
            self.ctx.source, self.ctx.confidence = source, confidence
            self.ctx.abort_event.clear()
            self._busy.set()
            try:
                return self.orch.handle(text)
            except Exception as e:  # last-resort guard: the worker must survive anything
                self.log.error("session: %s", e)
                return []
            finally:
                self._busy.clear()
                self.agent = None
                self.ctx.source, self.ctx.confidence, self.ctx.danger = "typed", 1.0, None
                if self.hud:
                    if self.carded and (self.carded.get("busy") or self.carded.get("ask")):
                        self.hud.card(None)            # stopped or failed while searching: no card stays behind
                    self.carded = None
                    self.hud.idle()

    def greet(self) -> None:
        """Every start opens with "Avengers Assemble!" (config 'startup_assemble': false turns it off)."""
        if self.cfg.get("startup_assemble", True):
            self.submit("avengers assemble", "startup")

    def _work(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            self.run_now(*item)

    def _drop_queued(self) -> None:
        closing = False
        try:
            while True:
                closing = self.q.get_nowait() is None or closing
        except queue.Empty:
            pass
        if closing:
            self.q.put(None)

    def close(self):
        self.q.put(None)

    # ------------------------------------------------------------------ kill switch
    def kill(self) -> None:
        self.log.warning("KILL switch")
        self._drop_queued()                            # commands still waiting never start
        self.ctx.abort_event.set()                     # power countdown, Hulk batch
        if self.effects:
            self.effects.cancel()                      # any running / held effect disappears now
        if self.speaker:
            self.speaker.stop()
        if self.voice:
            self.voice.cancel()                        # in-progress recording
        if self.hud:
            self.hud.cancel_modal()                    # pending Confirm -> Cancel
        if self.ctx.gate.invalidate():
            if self.hud:
                self.hud.draft(False)
        if self.hud:
            self.hud.show_result("avengers", False, "STOPPED by Kill switch - nothing further will run.")
        print("[KILL] Stopped.")

    # ------------------------------------------------------------------ voice / monitor hooks
    def speak(self, text: str, agent: str | None = None, english: str | None = None) -> None:
        if self.agents_muted or self.meeting:
            print(english or text)                     # a spoken question must still be visible
        if self.speaker:
            self.speaker.say(text, agent=agent, clip=False, english=english)
            self.speaker.wait_idle(20)

    def _meant_for_us(self, text: str) -> bool:
        """Heard after a reply, without a name: only what is clearly a command counts (you may be talking to someone
        else), and never a shutdown, restart or sleep."""
        from .orchestrator import classifier_decision
        from .router import route
        if self._quick(text) or self.ctx.gate.is_send(text) or self.ctx.gate.is_discard(text):
            return True
        d = route(text, self.ctx.cfg.get("wake_word"))
        if d.action == "core.unknown" or d.unsure:
            clf = getattr(self.orch, "classifier", None)
            d = classifier_decision(clf, text, d, self.lang, self.ctx.gate)[0] if clf else None
        return d is not None and (d.explicit_agent or not d.action.startswith("power.")) and d.action not in ("core.unknown", "core.chat")

    def understood(self, text: str, first: bool = False) -> bool:
        """Is this a command as it stands (an app to open must exist)? first=False: the second try, which may never become
        a shutdown, a delete or something to type."""
        from .router import route
        text = heard.fix(text)
        if self._quick(text) or self.ctx.gate.is_send(text) or self.ctx.gate.is_discard(text):
            return first
        d, iron = route(text, self.ctx.cfg.get("wake_word")), getattr(self.orch, "agents", {}).get("iron_man")
        if d.action in ("core.unknown", "core.chat") or d.unsure:
            return False
        if d.action == "os.open_app" and d.args.get("app") and hasattr(iron, "knows") and not iron.knows(d.args["app"], guess=False):
            return False
        return first or not d.action.startswith(("power.", "delete.", "file.", "ui.type", "core."))

    def app_names(self) -> list[str]:
        from . import apps_index
        iron = getattr(self.orch, "agents", {}).get("iron_man")
        return apps_index.spoken_names(apps_index.load(iron.index_path)) if hasattr(iron, "index_path") else []

    def _no_such_app(self, text: str) -> bool:
        from .router import route
        d, iron = route(text, self.ctx.cfg.get("wake_word")), getattr(self.orch, "agents", {}).get("iron_man")
        return d.action == "os.open_app" and not d.explicit_agent and bool(d.args.get("app")) and \
            hasattr(iron, "knows") and not iron.knows(d.args["app"])

    @staticmethod
    def _quick(text: str) -> bool:
        return bool(control_of(text) or langs.command(text) or norm(text) in STOP_WORDS)

    def on_voice_command(self, text: str, confidence: float, via: str):
        """-> False when it was not taken as a command."""
        text = heard.fix(text)                         # "note pad kholo" -> "notepad kholo"
        if via == "follow" and not self._meant_for_us(text):
            return False                               # no message: the window stays open and you may be talking
        if via == "follow" and confidence < APP_MIN and self._no_such_app(text):
            print(f"[voice:{via} {confidence:.0%}] not sure, ignored: {text}")
            if self.hud:
                self.hud.hint("I did not catch the app name. Please say it again.")
            return False                               # half heard and no such app: no agent starts, no error
        print(f"[voice:{via} {confidence:.0%}] {text}")
        if self.hud:
            self.hud.heard(text, confidence)
        self.submit(text, "voice", confidence)

    def on_voice_state(self, kind: str, value) -> None:
        if kind == "meeting":
            self._on_meeting(*value)
            return
        if kind == "listening" and value and value != "follow" and self.effects and not self.asking:
            self.effects.cancel()                      # hotkey pressed -> clear the screen for the user
        if not self.hud:
            if kind == "note":
                print(f"[voice] {value}")
            return
        if kind == "mode":
            self.hud.mic_mode(value)
        elif kind in ("listening", "thinking"):
            self.hud.activity(kind if value else None)
        elif kind == "note":
            self.hud.hint(str(value))

    def on_reminder(self, now_due: list, missed: list) -> None:
        """Doctor Strange's clock: shown as a card and spoken (during a call: only shown)."""
        for _ in range(120):                           # not into the middle of a command or an open question
            if not (self.busy or self.asking):
                break
            time.sleep(0.5)
        card = self.orch.agents["strange"].remind(now_due, missed)
        print(f"[Doctor Strange] {card['say']}")
        if self.hud:
            self.hud.card(card)
        if self.speaker:
            tr = self.tr(card["say"])
            self.speaker.say(tr[0] if tr else card["say"], agent="strange", clip=False, english=card["say"])

    def on_card(self, key: str, data) -> None:
        """A button on a reminder card."""
        msg = self.orch.agents["strange"].action(key, data, self.ctx.live)
        print(f"[Doctor Strange] {msg}")
        if self.hud:
            self.hud.hint(msg)

    def on_health(self, sample: dict) -> None:
        if self.hud:
            self.hud.health(sample.get("level", "green"), sample)

    def on_alert(self, msg: str, sample: dict) -> None:
        print(f"[Vision] {msg}")
        tr = self.tr(msg)
        self._fx("vision", alert=True, level=sample.get("level", "red"))
        if self.hud:
            self.hud.notify(tr[1] if tr else msg, "warning")
        if self.speaker:
            self.speaker.say(tr[0], agent="vision", clip=False, english=msg) if tr else self.speaker.say(msg)

    # ------------------------------------------------------------------ orchestrator events
    def _fx(self, effect: str, dock_as: str | None = None, dock_ms: int = 3000, **kw) -> None:
        """Play an effect; if it will fly a logo into the HUD, the HUD keeps that spot empty until it lands."""
        if self.effects and self.effects.play(effect, **kw):
            if self.hud and getattr(self.effects, "dock_target", None) is not None:
                self.hud.expect_dock(dock_as or effect, dock_ms)

    def _on_event(self, kind: str, **d):
        if kind == "card":                             # -> True: shown, so the agent can keep its words short
            if self.hud:
                self.carded = d["card"]
                self.hud.card(d["card"])
            return bool(self.hud)
        if kind == "start":
            self.agent = d["agent"]
            self.items, self.more = [], 0
            self.action, self.guessed = d.get("action") or "", bool(d.get("guessed"))
            if d.get("action") == "core.assemble":     # "Avengers assemble": the 3.5 s all-hands cinematic
                self._fx("assemble", dock_as="avengers", dock_ms=6000)
            else:
                if d["agent"] == "doom":
                    if self.hud and self.ctx.io._can_listen() and hasattr(self.voice, "warm"):
                        self.voice.warm()              # a question is coming: be ready to hear the answer
                    self.box(None)                     # empty the magic box, then show the plan
                    self.box(d.get("plan", ""))
                self._fx(d["agent"])                   # non-blocking: the agent runs while its effect plays
            if self.hud:
                self.hud.show_agent(d["agent"], d.get("catchphrase", ""), d.get("plan", ""))
        elif kind == "work":                           # Doom, after your confirmation
            self.box(d.get("text", ""))
            self._fx(d["agent"], work=True)
        elif kind == "result":
            tr = self.tr(d["message"])
            card = self.carded if d["ok"] and self.carded and not (self.carded.get("busy") or self.carded.get("ask")) else None
            shown = tr[1] if tr else d["message"]
            if d["agent"] == "doom":
                self.box(shown.split("\n")[0], final=True)
            if not d["ok"]:
                self._fx("avengers", dock_ms=5000, error=True)   # every failure: Avengers, in amber
            if self.hud:
                self.hud.show_result(d["agent"], d["ok"], shown)
                if not card and (self.meeting or (d["agent"] in ("jarvis", "strange") and d["ok"])):   # nothing is spoken / worth reading: show it
                    self.hud.tell("\n".join(shown.split("\n")[:7]))
            if self.speaker:
                from voice.tts import speech_for
                said = (card or {}).get("say") or langs.brief(d["message"])        # the list is on the card: say the short part
                n = self._spoken[d["agent"]] = self._spoken.get(d["agent"], -1) + 1
                cp = spoken_catchphrase(d["agent"], n)          # primary, then the alternate(s), in turn
                # character voice + optional catchphrase clip from voice/sfx/<agent>/ (replaces the spoken catchphrase)
                if not tr and not langs.is_hindi(d["message"]):
                    self.speaker.say(speech_for(cp, said, d["ok"]), agent=d["agent"], catchphrase=cp)
                else:                                           # English dialogue, then the news in Hindi
                    self.speaker.say(cp, agent=d["agent"], catchphrase=cp)
                    self.speaker.say(tr[0] if tr else speech_for(None, said), agent=d["agent"], clip=False,
                                     english=speech_for(None, said))
        elif kind == "draft" and self.hud:
            self.hud.draft(bool(d.get("pending")))
