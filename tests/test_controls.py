"""Stop / mute controls, per-app mute and the magic box. Audio and display are fakes: nothing is muted or shown."""
import tempfile
import threading
import time
import unittest
from pathlib import Path

from core.appmute import AppMute
from core.router import route
from core.text import control_of
from tests.test_effects import fx_session, player
from tests.test_phase3 import FakeHud, FakeVoice
from ui import effects as fx
from ui.hud_model import question
from voice.stt import Transcript
from voice.tts import Speaker


class TestPhrases(unittest.TestCase):
    def test_controls(self):
        for want, phrases in {
            "stop": ("stop", "Stop.", "ruko", "ruk jao", "avengers stop", "Avengers, ruk jao!", "stop karo", "रुको"),
            "quiet": ("avengers mute", "Avengers chup ho jao", "avengers mute aur avengers chup ho jao", "chup",
                      "chup ho jao", "agents ko mute karo", "mute avengers", "चुप हो जाओ"),
            "talk": ("avengers unmute", "avengers bolo", "unmute avengers", "avengers unmute karo"),
        }.items():
            for p in phrases:
                self.assertEqual(control_of(p), want, p)

    def test_normal_commands_are_untouched(self):
        for p in ("mute", "mute karo", "unmute karo", "stop chrome", "open chrome", "volume 40", "shutdown", "",
                  "avengers assemble", "avengers shutdown", "mute karo aur avengers chup ho jao", "cancel"):
            self.assertIsNone(control_of(p), p)
        self.assertEqual(route("mute karo").args["op"], "mute")
        self.assertEqual(route("unmute karo").args["op"], "unmute")


class TestSessionControls(unittest.TestCase):
    def test_stop_overtakes_the_running_command_and_drops_the_queue(self):
        s, f = fx_session(hud=FakeHud())
        started, ran = threading.Event(), []

        def handle(text):
            ran.append(text); started.set(); s.ctx.abort_event.wait(3)
        s.orch.handle = handle
        s.submit("long job"); self.assertTrue(started.wait(2))
        s.submit("next job")
        t = time.monotonic(); s.submit("ruk jao", "voice", 0.9)
        self.assertLess(time.monotonic() - t, 0.5)
        time.sleep(0.2)
        self.assertEqual(ran, ["long job"]); self.assertFalse(s.busy); self.assertIn(("cancel",), f.calls)

    def test_every_start_opens_with_avengers_assemble(self):
        for on in (True, False):
            s, f = fx_session(hud=FakeHud())
            s.cfg = {**s.cfg, "startup_assemble": on}
            s.greet(); time.sleep(0.3)
            self.assertEqual("assemble" in str(f.calls), on, f.calls)

    def test_agents_mute_keeps_working_silently(self):
        s, f = fx_session(hud=FakeHud())
        s.submit("avengers chup ho jao")
        self.assertTrue(s.speaker.muted); self.assertFalse(f.sound)
        self.assertTrue(s.run_now("volume 40")[0].ok)
        s.submit("avengers bolo")
        self.assertFalse(s.speaker.muted); self.assertTrue(f.sound)

    def test_muted_speaker_queues_nothing(self):
        sp = Speaker(backend_factory=lambda: None)
        sp.muted = True; sp.say("hello"); self.assertTrue(sp.q.empty()); self.assertTrue(sp.wait_idle(0))


class Vol:
    def __init__(self, m=0): self.m = m
    def GetMute(self): return self.m
    def SetMute(self, on, _): self.m = on


class TestAppMute(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "m.json"
        self.apps = [(1, "agents", Vol()), (2, "browser", Vol()), (3, "quiet-game", Vol(1))]
        test = self

        class Api:
            speakers = 0
            def sessions(self): return list(test.apps)
            def unmute_speakers(self): Api.speakers += 1
            def close(self): pass
        self.Api = Api
        self.am = AppMute(Api, self.state, poll=0.02, own_pid=1)
        self.addCleanup(self.am.close)

    def m(self): return [v.m for _p, _i, v in self.apps]

    def test_other_apps_only_and_new_apps_too(self):
        self.am.set(True); self.assertEqual(self.m(), [0, 1, 1])
        self.apps.append((4, "music", Vol())); time.sleep(0.15); self.assertEqual(self.m(), [0, 1, 1, 1])
        self.am.set(False)
        self.assertEqual(self.m(), [0, 0, 1, 0])                  # an app YOU had muted stays muted
        self.assertEqual(self.Api.speakers, 1); self.assertFalse(self.state.exists())

    def test_recovers_after_a_crash(self):
        self.am.set(True); self.assertTrue(self.state.exists())
        am2 = AppMute(self.Api, self.state, poll=0.02, own_pid=1)
        self.am.on = False; self.am._ours.clear()
        am2.recover(); self.assertEqual(self.m(), [0, 0, 1]); am2.close()

    def test_app_closed_while_muted_gets_sound_when_it_returns(self):
        self.am.set(True); app = self.apps.pop(1); self.am.set(False)
        self.assertEqual(app[2].m, 1); self.apps.append(app); time.sleep(0.3); self.assertEqual(app[2].m, 0)

    def test_close_restores(self):
        self.am.set(True); self.am.close(); self.assertEqual(self.m(), [0, 0, 1])


class TestMagicBox(unittest.TestCase):
    def test_centre(self):
        for a in ("vision", "doom"):
            self.assertEqual(fx.EFFECT_CONFIG["agents"][a]["center"], (0.5, 0.5))

    def test_live_text_reaches_the_box_and_work_ends(self):
        p, ds = player(scale=3.0)
        p.note(None); p.note("Items to delete (2)"); p.play("doom", work=True)
        time.sleep(0.2); p.note("Done", final=True)
        self.assertTrue(p.wait_idle(3)); self.assertEqual(p.errors, []); self.assertEqual(ds[0].live, 0); p.close()


class CardHud(FakeHud):
    """A card nobody clicks: it answers only when answer() is called, else NO after a moment."""
    def __init__(self):
        super().__init__(); self.ev, self.val = threading.Event(), False

    def confirm(self, text, severity="normal"):
        self.calls.append(("confirm", text, severity)); self.ev.wait(0.6); return self.val

    def answer(self, yes):
        self.val = yes; self.ev.set()


class TestPermissionCard(unittest.TestCase):
    def ask(self, said, conf=0.9, source="voice", danger=None):
        v = FakeVoice([Transcript(said, conf, 0.0)])
        s, _f = fx_session(hud=CardHud(), voice=v)
        s.ctx.source, s.ctx.danger = source, danger
        return s.ctx.io.confirm("Proceed?"), v

    def test_spoken_answers(self):
        self.assertTrue(self.ask("haan")[0]); self.assertFalse(self.ask("nahi")[0])
        self.assertFalse(self.ask("kya")[0])                          # unclear -> card times out -> NO

    def test_danger_needs_the_exact_phrase_clearly(self):
        self.assertFalse(self.ask("haan", danger="delete")[0])
        self.assertFalse(self.ask("confirm delete", conf=0.35, danger="delete")[0])
        self.assertTrue(self.ask("confirm delete", conf=0.9, danger="delete")[0])

    def test_typed_commands_can_be_answered_by_voice_too(self):
        self.assertTrue(self.ask("haan", source="typed")[0])

    def test_opening_the_mic_for_an_answer_keeps_doom_on_screen(self):
        s, f = fx_session(hud=CardHud()); n = []
        f.cancel = lambda: n.append(1)
        s.asking = True; s.on_voice_state("listening", True); self.assertEqual(n, [])
        s.asking = False; s.on_voice_state("listening", True); self.assertEqual(n, [1])

    def test_muted_mic_stays_closed(self):
        v = FakeVoice([Transcript("haan", 0.9, 0.0)]); v.mode = "muted"
        s, _f = fx_session(hud=CardHud(), voice=v)
        self.assertFalse(s.ctx.io.confirm("Proceed?")); self.assertEqual(len(v.replies), 1)

    def test_delete_question_is_spoken_with_names_and_needs_the_phrase(self):
        for said, ok in (("confirm delete", True), ("haan", False), ("don't confirm delete", False)):
            s, _f = fx_session(hud=CardHud(), voice=FakeVoice([Transcript(said, 0.9, 0.0)]))
            s.agent = "doom"
            for line in ("    - C:\\Temp\\old one.txt  (12 KB)", "    - C:\\Temp\\b.txt  (1 KB)", "    ... and 3 more"):
                s.ctx.io.say(line)
            self.assertEqual(s.ctx.io.confirm("  Type 'confirm' to move to the Recycle Bin these 5 item(s) (anything else cancels): "), ok, said)
            text = s.speaker.said[0]
            for part in ("5 items", "old one.txt, b.txt, and 3 more", "Say confirm delete"):
                self.assertIn(part, text)
            self.assertNotIn("Temp", text)

    def test_permanent_delete_keeps_the_strict_limit(self):
        for conf, ok in ((0.6, False), (0.8, True)):
            s, _f = fx_session(hud=CardHud(), voice=FakeVoice([Transcript("delete permanently", conf, 0.0)]))
            s.agent = "doom"
            self.assertEqual(s.ctx.io.confirm("PERMANENT & unrecoverable. Type 'delete permanently' to proceed: ",
                                              frozenset({"delete permanently"})), ok)

    def test_question_text(self):
        self.assertEqual(question("  Type 'confirm' to move to the Recycle Bin these 3 item(s) (anything else cancels): "),
                         "Move to the Recycle Bin these 3 item(s)?")
        self.assertEqual(question('I understood "open chrome". Do it? (yes/no): '), 'I understood "open chrome". Do it?')

    def test_repeat_is_shorter_and_fullscreen_is_quiet(self):
        p, _ds = player(scale=2.0)
        took = []
        for _ in range(2):
            t = time.perf_counter(); p.play("jarvis"); p.wait_idle(5); took.append(time.perf_counter() - t)
        self.assertLess(took[1], took[0] * 0.85)
        p._quiet = lambda: True
        self.assertFalse(p.play("thor")); self.assertTrue(p.hold("doom")); p.release(); p.close()


class TestMolecules(unittest.TestCase):
    def test_shape_time_and_break_up(self):
        from ui import molecule as M
        self.assertEqual((len(M.ATOMS), len(M.BONDS)), (12, 30))
        d = fx.MemoryDisplay(); st = fx.Stage(d)
        c = M.MoleculeAsk(st, "DR. DOOM", "Move " + "C:/very/long/" * 20 + "?", ["- a.txt"], timeout=30)
        c.frame(1.0); st.flush(); self.assertEqual(c.spots["no"].lit, 12)
        c.frame(20.0); self.assertEqual(c.spots["no"].lit, 4)
        c.leave(21.0, "no"); self.assertFalse(c.frame(21.1)); self.assertTrue(c.frame(21.6))
        st.dispose(); self.assertEqual(d.live, 0)


class TestVoiceColour(unittest.TestCase):
    def test_loudness_order_no_clipping_and_every_agent_differs(self):
        import io, wave
        import numpy as np
        from voice import voicefx, tts_profiles as tp
        sr = 22050; n = np.arange(sr)
        x = (0.3 * np.sin(2 * np.pi * 70 * n / sr) * 32767).astype("<i2")
        b = io.BytesIO()
        with wave.open(b, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(x.tobytes())

        def out(**kw):
            with wave.open(io.BytesIO(voicefx.colour(b.getvalue(), **kw))) as w:
                return np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768
        loud, quiet = out(level=4, body=1), out(level=-4)
        self.assertGreater(loud.std(), quiet.std() * 2); self.assertLess(abs(loud).max(), 0.96)
        heard = lambda y: np.abs(np.fft.rfft(y))[180:500].max()          # what a small speaker can play
        self.assertGreater(heard(out(body=1)), 10 * heard(out()))
        self.assertGreater(len(out(echo=0.5)), len(x))
        looks = {(p.sapi_voice, p.pitch, p.level, p.body, p.echo) for p in tp.PROFILES.values()}
        self.assertEqual(len(looks), len(tp.PROFILES))


class TestOnlyDeleteAsks(unittest.TestCase):
    def ask(self, agent, accept=None, action="", guessed=False, **cfg):
        hud = FakeHud(confirms=[False])
        s, _f = fx_session(hud=hud)
        s.agent, s.action, s.guessed = agent, action, guessed
        for k, v in cfg.items():
            setattr(s, k, v)
        a = (accept,) if accept else ()
        return s.ctx.io.confirm("Proceed?", *a), len(hud.did("confirm"))

    def test_rules(self):
        self.assertEqual(self.ask("doom"), (False, 1))                                 # delete: asked
        self.assertEqual(self.ask("hulk"), (True, 0))                                  # others: just run
        self.assertEqual(self.ask("avengers", action="power.shutdown"), (True, 0))
        self.assertEqual(self.ask("avengers", frozenset({"confirm anyway"}), "power.shutdown"), (False, 0))
        self.assertEqual(self.ask("avengers", action="power.shutdown", guessed=True), (False, 0))
        self.assertEqual(self.ask("hulk", ask_only_delete=False), (False, 1))


class TestHeard(unittest.TestCase):
    def test_common_mishearings_become_the_command(self):
        from core.heard import fix
        for said, want in (("Note pad kholo.", "notepad kholo"), ("open noepad", "open notepad"), ("new te kholo", "new tab kholo"),
                           ("Anadu karo", "undo karo"), ("green shot lo", "screenshot lo"), ("Avengers assembled.", "avengers assemble"),
                           ("new kado", "mute kar do"), ("Switch to Vimdi", "switch to hindi")):
            self.assertEqual(fix(said), want)

    def test_never_into_power_or_delete_and_dictation_is_left_alone(self):
        from core.heard import _FIX, fix
        from core.router import route
        for _rx, to in _FIX:
            self.assertFalse(route(to).action.startswith(("power.", "delete.")), to)
        for same in ("delete no pad", "PC band kar do", "type I have no pad", "volume 40", "open new folder", "new tip video"):
            self.assertEqual(fix(same), same)


if __name__ == "__main__":
    unittest.main()
