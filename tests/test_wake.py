"""Hands-free listening: names, one-breath commands, the follow-up window and silence during calls. No microphone."""
import threading
import time
import unittest
from array import array
from types import SimpleNamespace as NS

from tests.test_phase3 import FakeHotkey
from voice.engine import VoiceEngine, without_name
from voice.mic_use import MicWatch, friendly, others
from voice.stt import Transcript
from voice.wake import FRAME, MAX_FRAMES, WakeListener, after_name


class TestNames(unittest.TestCase):
    def test_names_as_the_wake_model_writes_them(self):
        for heard, want in (("jarvis", ("jarvis", "")), ("hey jarvis", ("jarvis", "")), ("a ventures", ("avengers", "")),
                            ("a ventures assemble", ("avengers", "")), ("avenger is a symbol", ("avengers", "")),
                            ("jarvis volume forty", ("jarvis", "volume forty")),
                            ("a ventures open no pad", ("avengers", "open no pad"))):
            self.assertEqual(after_name(heard, "avengers assemble"), want, heard)

    def test_ordinary_talk_does_not_wake(self):
        for heard in ("java is a language", "the service is very good", "the adventure starts now", "he told jarvis to stop",
                      "travis is here", "let us assemble the table", "adventure", "venture capital", "", "i like the avengers"):
            self.assertIsNone(after_name(heard, "avengers assemble"), heard)

    def test_name_is_taken_off_the_command(self):
        self.assertEqual(without_name("Avengers, open notepad.", "avengers"), "open notepad.")
        self.assertEqual(without_name("Javis, find my resume", "jarvis"), "Jarvis find my resume")
        self.assertEqual(without_name("volume 40", "jarvis"), "Jarvis volume 40")
        self.assertEqual(without_name("Jarvis.", "jarvis"), "")


def tone(level):
    return array("h", [level, -level] * (FRAME // 2)).tobytes()


class TestListener(unittest.TestCase):
    def hear(self, text, loud=20, own=False):
        rec = NS(AcceptWaveform=lambda c: None, FinalResult=lambda: '{"text": "%s"}' % text)
        woke, stops = [], []
        w = WakeListener("avengers assemble", lambda *a: woke.append(a), lambda: stops.append(1), speaking=lambda: own)
        chunks = iter([tone(20)] * 20 + [tone(6000)] * loud + [tone(20)] * 40)
        w.listen(lambda: next(chunks, None), rec)
        return w, woke, stops

    def test_one_breath_passes_the_sound_on(self):
        w, woke, _ = self.hear("jarvis volume forty")
        name, rest, pcm, own = woke[0]
        self.assertEqual((name, rest, own), ("jarvis", "volume forty", False))
        self.assertGreaterEqual(len(pcm), 20 * FRAME * 2); self.assertTrue(w.paused.is_set())

    def test_stop_talk_and_long_noise(self):
        self.assertEqual(self.hear("stop")[1:], ([], [1]))
        self.assertEqual(self.hear("good morning everyone")[1:], ([], []))
        self.assertEqual(self.hear("jarvis and so on", loud=MAX_FRAMES + 5)[1], [])
        self.assertTrue(self.hear("a ventures assemble", own=True)[1][0][3])


class Ear:
    """Fake wake listener."""
    def __init__(self, phrase, on_wake, on_stop, names=(), speaking=None):
        self.paused = threading.Event()

    @staticmethod
    def available(model_dir):
        return None

    def is_alive(self): return True
    def start(self): pass
    def stop(self): pass


class TestHandsFree(unittest.TestCase):
    def engine(self, texts, answer=lambda *a: None):
        self.got, self.states, self.rec = [], [], []
        said = list(texts)

        def record(stop_event=None, **kw):
            self.rec.append(kw)
            return b"\0\0" if said else None              # nothing more is said: silence

        def command(*a):
            self.got.append(a)
            return answer(*a)
        e = VoiceEngine({"mode": "wake"}, command, lambda: False, lambda: None, on_state=lambda *a: self.states.append(a),
                        stt=NS(transcribe=lambda a: Transcript(said.pop(0), 0.9)), recorder=NS(record=record),
                        decode=lambda p: p, hotkey_factory=FakeHotkey, wake_factory=Ear, watch_factory=None)
        e.start()
        self.addCleanup(e.cancel)
        return e

    def until(self, ok, sec=5):
        end = time.monotonic() + sec
        while not ok() and time.monotonic() < end:
            time.sleep(0.02)
        self.assertTrue(ok())

    def test_one_breath_then_follow_up_without_a_name(self):
        e = self.engine(["Jarvis, volume 40", "brightness 50"])
        e._on_wake("jarvis", "volume forty", b"\0\0", False)
        self.until(lambda: len(self.got) == 2 and len(self.rec) >= 2 and not e._capture.locked())
        self.assertEqual(self.got, [("Jarvis volume 40", 0.9, "wake"), ("brightness 50", 0.9, "follow")])
        self.assertEqual(self.rec[0], {"start_timeout_ms": self.rec[0]["start_timeout_ms"]})
        self.assertAlmostEqual(self.rec[0]["start_timeout_ms"], 30000, delta=300)
        self.assertFalse(any("Didn't catch" in str(s) for s in self.states))
        self.assertFalse(e.wake.paused.is_set())                  # listening for the name again

    def test_talk_that_was_not_a_command_keeps_the_window_open(self):
        e = self.engine(["volume 40", "so I told him", "brightness 50"], lambda t, c, via: "told" not in t)
        e.follow_sec = 2.0
        e.capture("wake"); self.until(lambda: len(self.got) == 3)
        self.assertLess(self.rec[2]["start_timeout_ms"], 2001)                  # the clock keeps running
        e.follow_sec = 0; self.until(lambda: not e._capture.locked())

    def test_only_the_name_then_silence_still_opens_the_window(self):
        e = self.engine(["volume 40"]); first = [None]
        real = e.recorder.record
        e.recorder.record = lambda stop_event=None, **kw: first.pop() if first else real(stop_event, **kw)
        e.capture("wake"); self.until(lambda: self.got)
        self.assertEqual(self.got[0][2], "follow")

    def test_a_call_or_the_mic_button_closes_the_window_at_once(self):
        for close in (lambda e: e._on_mic_use("Zoom"), lambda e: e.set_mode("ptt")):
            e = self.engine(["volume 40"]); real = e.recorder.record

            def record(stop_event=None, **kw):
                return (stop_event.wait(10), None)[1] if kw else real(stop_event)
            e.recorder.record = record
            e.capture("wake"); self.until(lambda: e._via == "follow"); time.sleep(0.1)
            e.on_hotkey(); self.assertEqual(e._via, "follow")                   # already listening: not a STOP
            close(e); self.until(lambda: e._via == "", 1)

    def test_quiet_during_a_call_until_allowed(self):
        e = self.engine(["volume 40"])
        e._on_mic_use("Chrome"); self.assertTrue(e.wake.paused.is_set())
        e.capture("hotkey"); time.sleep(0.8)
        self.assertEqual(len(self.rec), 1); self.assertTrue(e.wake.paused.is_set())      # no follow-up window either
        self.assertTrue(e.toggle_meeting()); self.assertFalse(e.wake.paused.is_set())
        self.assertFalse(e.toggle_meeting()); self.assertTrue(e.wake.paused.is_set())
        e.toggle_meeting(); e._on_mic_use(None); self.assertFalse(e.wake.paused.is_set())
        e._on_mic_use("Zoom"); self.assertTrue(e.wake.paused.is_set())                   # the next call asks again

    def test_mic_off_stays_off_after_a_call(self):
        e = self.engine([]); e.set_mode("muted"); self.assertTrue(e.wake.paused.is_set())
        e._on_mic_use("Zoom"); e._on_mic_use(None); self.assertTrue(e.wake.paused.is_set())

    def test_a_question_does_not_leave_it_deaf(self):
        e = self.engine(["yes"]); e.listen_once(); self.assertFalse(e.wake.paused.is_set())


class TestMicUse(unittest.TestCase):
    def test_who_has_the_mic(self):
        rows = [("C:#x#chrome.exe", 50, 0), ("C:#x#Zoom.exe", 50, 60), ("C:#py#python.exe", 50, 0), ("C:#x#obs64.exe", 5, 0),
                ("5319275A.WhatsAppDesktop_cv1g1g", 70, 0)]
        self.assertEqual(others(rows, boot=10, own={"c:\\py\\python.exe"}), ["Chrome", "WhatsAppDesktop"])
        self.assertEqual(friendly("MSTeams_8wekyb3d8bbwe"), "Teams")

    def test_watch_reports_start_and_real_end_once(self):
        now, seen = [], []
        w = MicWatch(seen.append, look=lambda: list(now))
        w.step(); now[:] = ["Chrome"]; w.step(); w.step(); now.clear(); w.step(); now[:] = ["Chrome"]; w.step()
        self.assertEqual(seen, ["Chrome"])
        now.clear(); w.step(); w.step(); self.assertEqual(seen, ["Chrome", None])


class TestSessionInACall(unittest.TestCase):
    def session(self):
        from tests.test_effects import FakeHud, fx_session
        hud = FakeHud(); hud.shown = []
        hud.meeting = lambda *a: hud.shown.append(a)
        hud.tell = hud.hint = lambda t: hud.shown.append(t)
        s, f = fx_session(hud=hud, voice=NS(mode="wake", cancel=lambda: None))
        s.speaker.stop = lambda: None
        return s, hud

    def test_answers_are_written_not_spoken(self):
        s, hud = self.session()
        s.on_voice_state("meeting", ("Chrome", False)); self.assertTrue(s.speaker.muted)
        s.run_now("volume 40"); self.assertTrue([t for t in hud.shown if "olume" in str(t)])
        s.on_voice_state("meeting", (None, False)); self.assertFalse(s.speaker.muted)
        s.mute_agents(True); s.on_voice_state("meeting", ("Zoom", False)); s.on_voice_state("meeting", (None, False))
        self.assertTrue(s.speaker.muted)                          # you muted them: the end of a call changes nothing

    def test_only_clear_commands_without_a_name(self):
        s, _ = self.session()
        s.submit = lambda *a: None
        for text, ok in (("volume 40", True), ("stop", True), ("chrome kholo", True), ("shutdown the pc", False),
                         ("kal office me milte hain", False), ("i will call you later", False)):
            self.assertEqual(s.on_voice_command(text, 0.9, "follow") is not False, ok, text)


if __name__ == "__main__":
    unittest.main()
