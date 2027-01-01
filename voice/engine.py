"""VoiceEngine: ties hotkey, optional wake word, mic capture, STT and TTS together.

Mic modes (HUD toggle cycles them):
  ptt   - default. Mic is OFF until you press the hotkey (0% CPU, nothing listening).
  wake  - wake word listener on (needs vosk + model); hotkey still works. After a reply you have follow_sec to say the
          next command without a name.
  muted - no capture at all; the hotkey only works as the Kill switch.
While another app uses the mic (a call), the wake listener and the follow-up window rest, unless you allow it for that call
(toggle_meeting); the permission ends with the call. The hotkey always works: pressing it is your decision.
The hotkey pressed while a command is running = STOP (aborts countdowns, modals, speech, recording).
"""
from __future__ import annotations

import re
import threading
import time

from core.logger import get_log

from .audio import MicRecorder, pcm16_to_float
from .hotkey import HotkeyListener
from .stt import Transcript, WhisperSTT, app_prompt
from .mic_use import MicWatch
from .wake import DEFAULT_MODEL, WakeListener

FOLLOW_SEC = 30
# the speech model's spellings of a name at the start -> how the router knows it
_CALLED = re.compile(r"^\W*(?:(?:hey|hi|hello|ok|okay)\W+)?(?:(jarvis\w*|jervis\w*|jarves|jarwis|javis|jar vis|charvis|chavis)|"
                     r"(?:the )?avengers?|a ?vengers?|adventurers?)(?:\W+assembled?)?\b[\s,.!?-]*", re.I)


def without_name(text: str, name: str) -> str:
    """'Javis, find my resume' -> 'Jarvis find my resume'; 'Avengers open notepad' -> 'open notepad'."""
    rest = _CALLED.sub("", text, count=1).strip()
    return f"{'Jarvis ' if name == 'jarvis' else ''}{rest}" if rest else ""


_ABOUT_APPS = re.compile(r"\b(?:open|launch|start|close|khol\w*|chalu|band)\b", re.I)
MODES = ("ptt", "wake", "muted")


class VoiceEngine:
    def __init__(self, vcfg: dict, on_command, is_busy, on_kill, speaker=None, on_state=None,
                 stt=None, recorder=None, decode=pcm16_to_float, hotkey_factory=HotkeyListener,
                 wake_factory=WakeListener, wake_model=DEFAULT_MODEL, watch_factory=MicWatch,
                 understood=None, app_names=None):
        self.cfg = vcfg
        self.on_command, self.is_busy, self.on_kill = on_command, is_busy, on_kill
        self.speaker, self.on_state = speaker, on_state or (lambda *a: None)
        self.stt = stt or WhisperSTT(size=vcfg.get("stt_model", "tiny"), idle_unload_sec=vcfg.get("idle_unload_sec", 120),
                                     language=vcfg.get("stt_language", "en"))
        self.recorder, self.decode = recorder or MicRecorder(), decode
        self._hotkey_factory, self._wake_factory, self.wake_model = hotkey_factory, wake_factory, wake_model
        self.mode = vcfg.get("mode", "ptt") if vcfg.get("mode") in MODES else "ptt"
        self.understood, self.app_names = understood, app_names or (lambda: [])      # for the second try
        self._pcm = None
        self._capture = threading.Lock()
        self._cancel = threading.Event()
        self.hotkey = self.wake = self.watch = None
        self._watch_factory = watch_factory
        self.meeting: str | None = None        # the other app that is using the mic
        self.meeting_ok = False                # you allowed listening during this call
        self.follow_sec = min(120.0, max(0.0, float(vcfg.get("follow_sec", FOLLOW_SEC))))
        self._via = ""                         # what the open recording is for
        self._turn = 0                         # a newer command ends the older one's follow-up window
        self.log = get_log()

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> list[str]:
        notes = []
        self.hotkey = self._hotkey_factory(self.cfg.get("hotkey", "ctrl+shift+a"), self.on_hotkey)
        self.hotkey.start()
        if hasattr(self.hotkey, "ready"):
            self.hotkey.ready.wait(2)
        if getattr(self.hotkey, "error", None):
            notes.append(self.hotkey.error)
        if self.mode == "wake":
            why = self._start_wake()
            if why:
                notes.append(f"{why} - falling back to push-to-talk"); self.mode = "ptt"
        if self.mode == "wake":
            self.warm()                    # loading the speech model can take long on a full laptop: not on your first command
        self.on_state("mode", self.mode)
        if self.cfg.get("quiet_in_meetings", True) and self._watch_factory:
            self.watch = self._watch_factory(self._on_mic_use)
            self.watch.start()
        return notes

    def stop(self):
        for t in (self.hotkey, self.wake, self.watch):
            if t:
                t.stop()
        if isinstance(self.wake, threading.Thread) and self.wake.is_alive():
            self.wake.join(2)              # Python may not shut the audio library while this thread still reads the mic

    def wake_available(self) -> str | None:
        fn = getattr(self._wake_factory, "available", None)
        return fn(self.wake_model) if fn else None

    def _start_wake(self) -> str | None:
        why = self.wake_available()
        if why:
            return why
        if self.wake is None or not self.wake.is_alive():
            self.wake = self._wake_factory(self.cfg.get("wake_word", "avengers assemble"),
                                           self._on_wake, self.on_kill, names=self.cfg.get("wake_names") or
                                           ("avengers", "jarvis"), speaking=lambda: self._own_voice(0.3))
            self.wake.start()
        self.mode = "wake"
        self._resume()
        return None

    # ---- another app has the mic
    @property
    def hands_free(self) -> bool:
        """May we listen without being asked right now?"""
        return self.mode == "wake" and (self.meeting is None or self.meeting_ok)

    def _resume(self) -> None:
        if self.wake:
            (self.wake.paused.clear if self.hands_free else self.wake.paused.set)()

    def _on_mic_use(self, app: str | None) -> None:
        self.log.info("microphone used by another app: %s", bool(app))
        self.meeting, self.meeting_ok = app, False
        self._turn += 1
        self._end_follow()
        if not self._capture.locked():                    # else capture() does this when it ends
            self._resume()
        self.on_state("meeting", (app, self.meeting_ok))

    def toggle_meeting(self) -> bool:
        """'Listen in meeting' on / off. Only for the call that is running now."""
        self.meeting_ok = bool(self.meeting) and not self.meeting_ok
        if not self._capture.locked():
            self._resume()
        self.on_state("meeting", (self.meeting, self.meeting_ok))
        return self.meeting_ok

    def _end_follow(self) -> None:
        """Closes an open follow-up window at once (a call began, or you changed the mic)."""
        if self._via == "follow" and not self.hands_free:
            self._cancel.set()

    def _own_voice(self, sec: float = 2.0) -> bool:
        return bool(self.speaker) and self.speaker.just_spoke(sec)

    def set_mode(self, mode: str) -> str:
        if mode not in MODES:
            raise ValueError(mode)
        if mode == "wake":
            why = self._start_wake()
            if why:
                self.on_state("note", why)
                mode = "ptt"
        self.mode = mode
        self._turn += 1
        self._end_follow()
        if not self._capture.locked():
            self._resume()                # not "wake": stream closed -> mic released
        if mode == "muted":
            self.cancel()
        self.on_state("mode", mode)
        return mode

    def cycle_mode(self) -> str:
        order = ["ptt", "wake", "muted"] if not self.wake_available() else ["ptt", "muted"]
        nxt = order[(order.index(self.mode) + 1) % len(order)] if self.mode in order else "ptt"
        return self.set_mode(nxt)

    # ------------------------------------------------------------------ triggers
    def on_hotkey(self):
        self.log.info("voice hotkey pressed (mode=%s busy=%s)", self.mode, self.is_busy())
        if self._via == "follow" and not self.is_busy():
            return                         # already listening to you
        if self.is_busy() or self._capture.locked():
            self.on_kill()                 # hotkey while something runs = STOP
            return
        if self.mode == "muted":
            self.on_state("note", "Mic is muted - unmute it on the HUD to talk")
            return
        if self.speaker:
            self.speaker.stop()            # you want to talk: cut the reply instead of waiting for it
        self._spawn("hotkey")

    def _on_wake(self, name: str = "", rest: str = "", pcm: bytes | None = None, own: bool | None = None):
        if self._own_voice() if own is None else own:      # "Avengers Assemble!" was our own dialogue
            self._resume()
            return
        if rest and pcm:                                   # "Jarvis, volume 40" in one breath
            threading.Thread(target=self.capture, args=("wake", pcm, name), name="voice-capture", daemon=True).start()
        else:
            self._spawn("wake")

    def _spawn(self, via: str):
        threading.Thread(target=self.capture, args=(via,), name="voice-capture", daemon=True).start()

    def cancel(self):
        self._cancel.set()
        if self.speaker:
            self.speaker.stop()

    # ------------------------------------------------------------------ capture
    def listen(self, follow: float = 0) -> Transcript | None:
        """Record one utterance and transcribe it (never while Avengers itself is speaking)."""
        self._cancel.clear()
        if self.speaker:
            self.speaker.wait_idle(10)
        self.on_state("listening", "follow" if follow else True)
        try:
            pcm = self.recorder.record(stop_event=self._cancel, **({"start_timeout_ms": int(follow * 1000)} if follow else {}))
        finally:
            self.on_state("listening", False)
        if not pcm or self._cancel.is_set():
            return None
        return self._understand(pcm)

    def _understand(self, pcm) -> Transcript | None:
        self.on_state("thinking", True)
        self._pcm = pcm
        try:
            return self.stt.transcribe(self.decode(pcm))
        finally:
            self.on_state("thinking", False)

    def _second_try(self, tr: Transcript, via: str, name: str = "") -> Transcript:
        """Not a command as it was heard: the same sound once more, this time with the names of your apps in mind. Taken
        only if that gives a command (never a dangerous one). Talk after a reply is tried again only if it was about an app."""
        if not self.understood or self._pcm is None or self._cancel.is_set() or self.understood(tr.text, first=True) or \
                (via == "follow" and not _ABOUT_APPS.search(tr.text)):
            return tr
        self.on_state("thinking", True)
        try:
            new = self.stt.transcribe(self.decode(self._pcm), prompt=app_prompt(self.app_names()))
        finally:
            self.on_state("thinking", False)
        said = without_name(new.text, name) if name else new.text
        return Transcript(said, new.confidence, new.no_speech) if new.usable and said and self.understood(said) else tr

    def capture(self, via: str = "hotkey", pcm: bytes | None = None, name: str = "", sec: float = 0) -> str:
        """Hear one command. pcm = it was already said together with the name. -> "sent", "ignored" (something was said,
        but not to us) or "" (nothing)."""
        if not self._capture.acquire(blocking=False):
            self._resume()
            return ""
        if via != "follow":
            self._turn += 1
        turn, sent, t0 = self._turn, False, time.monotonic()
        self._via = via
        if self.wake:
            self.wake.paused.set()                         # one listener at a time
        try:
            if pcm:
                self._cancel.clear()
                tr = self._understand(pcm)
                if tr.usable:
                    said = without_name(tr.text, name)
                    if not said:                           # only the name after all: now the command
                        tr = self.listen()
                    else:
                        tr = Transcript(said, tr.confidence, tr.no_speech)
            else:
                tr = self.listen(follow=sec)
            if self._cancel.is_set() and (pcm or via == "follow"):
                return ""
            if via == "follow" and tr is not None and self._own_voice(time.monotonic() - t0):
                return "ignored"                           # one of the agents spoke meanwhile: that was not you
            if tr is None or not tr.usable:
                self.log.info("voice via=%s not caught: %s", via, "cancelled" if self._cancel.is_set() else
                              "no speech loud enough" if tr is None else f"unclear, conf={tr.confidence:.2f}")
                if via == "wake" and tr is None and not self._cancel.is_set() and self.follow_sec and self.hands_free:
                    sent = True                            # only the name so far: take your time
                elif via != "follow":                      # there you did not have to say anything more
                    self.on_state("note", "Didn't catch that.")
                return "" if tr is None else "ignored"
            tr = self._second_try(tr, via, name if pcm else "")
            self.log.info("voice via=%s conf=%.2f", via, tr.confidence)   # text not logged (privacy)
            sent = self.on_command(tr.text, tr.confidence, via) is not False
            return "sent" if sent else "ignored"
        except Exception as e:
            self.on_state("note", f"Voice problem: {e}")
            self.log.error("voice capture: %s", e)
            return ""
        finally:
            self._via, self._pcm = "", None
            self._capture.release()
            self._resume()
            if sent and self.follow_sec and self.hands_free and turn == self._turn:
                threading.Thread(target=self._follow, args=(turn,), name="voice-follow", daemon=True).start()

    def _follow(self, turn: int, give_up: float = 90.0) -> None:
        """Once the reply is over: follow_sec for the next command, without a name. Talk that was not for us does not
        close the window."""
        end, calm = time.monotonic() + give_up, 0
        while time.monotonic() < end:
            time.sleep(0.15)
            if turn != self._turn or not self.hands_free or self._cancel.is_set():
                return
            calm = 0 if self.is_busy() or self._own_voice(0.2) else calm + 1
            if calm >= 3:
                break
        else:
            return
        end = time.monotonic() + self.follow_sec
        while turn == self._turn and self.hands_free and end - time.monotonic() > 0.5:
            if self.capture("follow", sec=end - time.monotonic()) != "ignored":
                return

    def warm(self):
        def load():
            try:
                self.stt.warm()
            except Exception as e:                 # listen_once() will report the same problem
                self.log.info("speech model not preloaded: %s", e)
        if hasattr(self.stt, "warm") and not getattr(self.stt, "loaded", False):
            threading.Thread(target=load, name="stt-warm", daemon=True).start()

    def listen_once(self) -> Transcript | None:
        """For spoken confirmations/answers (called from the command worker)."""
        if self.mode == "muted":
            return None
        with self._capture:
            if self.wake:
                self.wake.paused.set()
            try:
                return self.listen()
            finally:
                self._resume()
