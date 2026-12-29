"""Phase 3: voice pipeline, mic safety, Kill switch, Vision monitor, HUD state. Audio, STT, TTS and the HUD
window are all FAKES here - no microphone is opened, nothing is spoken, no window appears."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from agents.vision import AlertPolicy, HealthMonitor, health_level
from core import config, fileops, sysinfo
from core.session import Session
from core.sysctl import Unavailable
from tests.test_phase1 import make
from ui.hud_model import ACCENTS, ERROR_ACCENT, HudModel
from voice.audio import Endpointer
from voice.engine import VoiceEngine
from voice.hotkey import MOD_NOREPEAT, parse_hotkey
from voice.stt import Transcript, WhisperSTT, clean, confidence_of, words_to_digits
from voice.tts import Speaker, speech_for
from voice.wake import is_stop, matches_wake


# ---------------------------------------------------------------- fakes
class FakeHud:
    def __init__(self, confirms=(), answers=()):
        self.confirms, self.answers, self.calls = list(confirms), list(answers), []

    def __getattr__(self, name):          # status / show_agent / show_result / draft / health / notify / ...
        return lambda *a, **k: self.calls.append((name,) + a)

    def confirm(self, text, severity="normal"):
        self.calls.append(("confirm", text, severity))
        return self.confirms.pop(0) if self.confirms else False

    def ask(self, text):
        self.calls.append(("ask", text))
        return self.answers.pop(0) if self.answers else None

    def did(self, name):
        return [c for c in self.calls if c[0] == name]


class FakeSpeaker:
    def __init__(self):
        self.said, self.stopped, self.meta = [], 0, []

    def say(self, t, **kw):                 # kw: agent / catchphrase (Phase 5 character voices)
        self.said.append(t)
        self.meta.append(kw)

    def stop(self):
        self.stopped += 1

    def wait_idle(self, timeout=0):
        return True


class FakeVoice:
    def __init__(self, replies=()):
        self.replies, self.cancelled = list(replies), 0

    def listen_once(self):
        return self.replies.pop(0) if self.replies else None

    def cancel(self):
        self.cancelled += 1


def session(answers=(), hud=None, voice=None, live=True, **opts):
    orch, _io, ctx = make(answers, live=live, **opts)
    cfg = {**ctx.cfg, "voice": config.voice_cfg(ctx.cfg)}
    ctx.cfg = cfg
    sp = FakeSpeaker()
    return Session(orch, ctx, cfg, hud=hud, speaker=sp, voice=voice, console=False), ctx, sp


# ================================================================ mic safety
class TestMicSafety(unittest.TestCase):
    def test_low_confidence_voice_power_refused_outright(self):
        calls = []
        s, ctx, sp = session(executor=calls.append, voice=FakeVoice([Transcript("confirm shutdown", 0.99)]))
        r = s.run_now("PC shutdown kar do", "voice", 0.55)[0]
        self.assertFalse(r.ok); self.assertIn("Captain America", r.message)
        self.assertEqual(calls, []); self.assertEqual(len(s.voice.replies), 1)  # never even asked

    def test_voice_power_needs_exact_high_confidence_phrase(self):
        for reply, executed in [(Transcript("confirm shutdown", 0.92), True),
                                (Transcript("haan", 0.99), False),          # generic yes is NOT enough
                                (Transcript("yes", 0.99), False),
                                (Transcript("confirm shutdown", 0.62), False),  # phrase right, too unclear
                                (Transcript("confirm restart", 0.95), False),   # wrong action
                                (None, False)]:                                 # silence
            calls = []
            s, ctx, sp = session(executor=calls.append, voice=FakeVoice([reply]))
            s.run_now("shutdown the pc", "voice", 0.93)
            self.assertEqual(bool(calls), executed, reply)

    def test_voice_unsaved_work_needs_its_special_phrase(self):
        wins = lambda: [("winword.exe", "Report - Word")]
        calls = []
        s, *_ = session(executor=calls.append, windows=wins, voice=FakeVoice([Transcript("confirm shutdown", 0.95)]))
        s.run_now("shutdown", "voice", 0.95); self.assertEqual(calls, [])
        s, *_ = session(executor=calls.append, windows=wins, voice=FakeVoice([Transcript("confirm anyway", 0.95)]))
        s.run_now("shutdown", "voice", 0.95); self.assertEqual(calls, ["shutdown"])

    def test_hud_power_runs_unasked_unless_ask_only_delete_is_off(self):
        calls = []
        hud = FakeHud(confirms=[True])
        s, *_ = session(executor=calls.append, hud=hud)
        s.run_now("restart", "voice", 0.9)
        self.assertEqual(calls, ["restart"]); self.assertEqual(hud.did("confirm"), [])   # only a delete asks
        calls.clear()
        hud = FakeHud(confirms=[False])
        s, *_ = session(executor=calls.append, hud=hud); s.ask_only_delete = False
        s.run_now("restart", "voice", 0.9); self.assertEqual(calls, [])
        self.assertEqual(hud.did("confirm")[0][2], "danger")

    def test_voice_delete_low_confidence_never_reaches_doom(self):
        d = tempfile.mkdtemp(); f = os.path.join(d, "keep.txt"); Path(f).write_text("x")
        hud = FakeHud(confirms=[True, True])
        s, *_ = session(hud=hud)
        r = s.run_now(f'delete "{f}"', "voice", 0.4)[0]
        self.assertFalse(r.ok); self.assertTrue(os.path.exists(f)); self.assertEqual(hud.did("confirm"), [])

    def test_voice_send_needs_confidence(self):
        s, ctx, sp = session()
        s.run_now('type "hello" in notepad', "typed")
        s.run_now("bhej do", "voice", 0.4)
        self.assertTrue(ctx.gate.has_pending)                       # noise-level 'bhej do' did nothing
        s.run_now("bhej do", "voice", 0.9)
        self.assertFalse(ctx.gate.has_pending)

    def test_typed_commands_unchanged(self):
        calls = []
        s, *_ = session(executor=calls.append)
        s.ctx.io.confirm = lambda *a, **k: True                     # console 'confirm'
        s.run_now("shutdown", "typed"); self.assertEqual(calls, ["shutdown"])

    def test_danger_floor_cannot_be_disabled(self):
        self.assertEqual(config.voice_cfg({"voice": {"danger_min_confidence": 0.1}})["danger_min_confidence"], 0.6)
        self.assertEqual(config.voice_cfg({})["mode"], "ptt")       # default: no background listening


# ================================================================ kill switch
class TestKillSwitch(unittest.TestCase):
    def test_kill_aborts_power_countdown_from_another_thread(self):
        calls, out = [], {}
        s, ctx, sp = session(executor=calls.append, hud=FakeHud(confirms=[True]), sleep=lambda t: time.sleep(0.01))
        th = threading.Thread(target=lambda: out.setdefault("r", s.run_now("shutdown", "ui")))
        th.start(); time.sleep(0.15)
        self.assertTrue(s.busy)
        s.kill(); th.join(3)
        self.assertEqual(calls, []); self.assertIn("ABORTED", out["r"][0].message)
        self.assertGreaterEqual(sp.stopped, 1)

    def test_kill_cancels_draft_modal_voice(self):
        voice, hud = FakeVoice(), FakeHud()
        s, ctx, sp = session(hud=hud, voice=voice)
        s.run_now('type "x" in notepad', "typed")
        self.assertTrue(ctx.gate.has_pending)
        s.kill()
        self.assertFalse(ctx.gate.has_pending); self.assertEqual(voice.cancelled, 1)
        self.assertTrue(hud.did("cancel_modal")); self.assertIn(("draft", False), hud.calls)

    def test_kill_stops_hulk_batch_midway(self):
        d = Path(tempfile.mkdtemp())
        moves = []
        for i in range(5):
            (d / f"f{i}.txt").write_text("x")
            moves.append(fileops.Move(str(d / f"f{i}.txt"), str(d / f"g{i}.txt")))
        n = {"c": 0}

        def stop_after_two():
            n["c"] += 1
            return n["c"] > 2
        done, skipped, _ = fileops.execute(moves, Path(tempfile.mkdtemp()), stop_after_two)
        self.assertEqual(len(done), 2); self.assertIn("Kill switch", skipped[-1][1])

    def test_new_command_clears_old_abort(self):
        s, ctx, sp = session()
        ctx.abort_event.set()
        s.run_now("volume 30", "typed")
        self.assertFalse(ctx.abort_event.is_set())


# ================================================================ events -> HUD + speech
class TestSessionEvents(unittest.TestCase):
    def test_reply_is_spoken_and_shown(self):
        hud = FakeHud()
        s, ctx, sp = session(hud=hud)
        s.run_now("Iron Man volume 40", "voice", 0.9)
        self.assertEqual(hud.did("show_agent")[0][1], "iron_man")
        self.assertTrue(sp.said[-1].startswith("I'm Iron Man."))

    def test_failures_are_avengers_amber(self):
        hud = FakeHud()
        s, ctx, sp = session(hud=hud)
        s.run_now("open blorpzilla", "typed")
        agent, ok = hud.did("show_result")[-1][1:3]
        self.assertEqual((agent, ok), ("avengers", False)); self.assertTrue(sp.said[-1].startswith("Avengers Assemble!"))

    def test_draft_pending_shows_send_buttons(self):
        hud = FakeHud()
        s, *_ = session(hud=hud)
        s.run_now('type "hi" in notepad', "typed")
        self.assertIn(("draft", True), hud.calls)

    def test_vision_alert_spoken_and_shown(self):
        hud = FakeHud()
        s, ctx, sp = session(hud=hud)
        s.on_alert("Vision here: battery is at 12%.", {})
        self.assertTrue(hud.did("notify")); self.assertIn("battery", sp.said[-1])

    def test_speech_is_concise(self):
        self.assertEqual(speech_for("Hulk smash!", "[DRY-RUN] would apply 3 change(s). No file was touched."),
                         "Hulk smash! Dry run: would apply 3 change(s).")
        s = speech_for("Doom awaits your decree.", r"REFUSED 'C:\Windows\System32': system folder.")
        self.assertNotIn("System32", s)
        self.assertLessEqual(len(speech_for("X", "word " * 200)), 160)


# ================================================================ Vision monitor
class TestVisionMonitor(unittest.TestCase):
    def test_health_levels(self):
        self.assertEqual(health_level({"ram": 50, "cpu": 10}), "green")
        self.assertEqual(health_level({"ram": 80, "cpu": 10}), "yellow")
        self.assertEqual(health_level({"ram": 92, "cpu": 10}), "red")
        self.assertEqual(health_level({"ram": 40, "cpu": 5, "battery": 8, "charging": False}), "red")
        self.assertEqual(health_level({"ram": 40, "cpu": 5, "battery": 8, "charging": True}), "green")

    def test_ram_alert_needs_sustained_high_and_respects_cooldown(self):
        t = [0.0]
        p = AlertPolicy(ram_sustain=3, cooldown_sec=600, clock=lambda: t[0])
        self.assertEqual([p.evaluate({"ram": r}) for r in (90, 91, 50, 90, 90)], [[], [], [], [], []])  # spike reset
        self.assertTrue(p.evaluate({"ram": 92}))           # 3rd in a row
        self.assertEqual(p.evaluate({"ram": 93}), [])      # cooldown
        t[0] = 601
        self.assertTrue(p.evaluate({"ram": 93}))

    def test_battery_alert_once_with_hysteresis(self):
        p = AlertPolicy()
        seq = [p.evaluate({"battery": b, "charging": c}) for b, c in
               [(20, False), (14, False), (13, False), (16, False), (12, False), (12, True), (14, False)]]
        self.assertEqual([bool(x) for x in seq], [False, True, False, False, False, False, True])

    def test_monitor_step_and_real_sampler_is_cheap(self):
        alerts = []
        m = HealthMonitor(on_alert=lambda msg, s: alerts.append(msg), sampler=lambda n: {"ram": 95, "cpu": 5},
                          policy=AlertPolicy(ram_sustain=1))
        self.assertEqual(m.step(0)["level"], "red"); self.assertEqual(len(alerts), 1)
        cpu = sysinfo.CpuSampler(); time.sleep(0.05)
        t0 = time.perf_counter()
        for _ in range(20):
            s = sysinfo.health_sample(cpu, with_disk=False)
        per = (time.perf_counter() - t0) / 20
        self.assertLess(per, 0.005, f"sample took {per * 1000:.2f} ms")  # 5 s interval -> <0.1% CPU
        self.assertTrue(0 <= (s["cpu"] or 0) <= 100); self.assertIn("ram", s)

    def test_monitor_thread_stops(self):
        m = HealthMonitor(sampler=lambda n: {"ram": 10}, interval=0.01)
        m.start(); time.sleep(0.05); m.stop(); m.join(1)
        self.assertFalse(m.is_alive())


# ================================================================ HUD state
class TestHudModel(unittest.TestCase):
    def test_accents_and_error_amber(self):
        m = HudModel()
        for agent in ("iron_man", "thor", "spider_man", "hulk", "doom"):
            m.show_agent(agent, "x", "y"); self.assertEqual(m.accent, ACCENTS[agent])
        self.assertEqual(ACCENTS["iron_man"], ("#00F0FF", "#FACC15"))
        m.show_result("hulk", False, "boom")
        self.assertEqual(m.accent, ERROR_ACCENT); self.assertEqual(m.accent[0], "#F59E0B")
        self.assertEqual(m.catchphrase, "Standing by.")

    def test_animation_only_when_active(self):
        m = HudModel()
        self.assertFalse(m.animating)
        m.show_agent("thor", "Bring me the task!", "typing"); self.assertTrue(m.animating)
        m.show_result("thor", True, "done"); self.assertFalse(m.animating)
        m.open_modal("confirm", "Shutdown?", "danger"); self.assertTrue(m.animating)
        m.close_modal(); self.assertFalse(m.animating)

    def test_health_text_and_history(self):
        m = HudModel()
        m.set_health("purple", {"cpu": 12.4, "ram": 61, "battery": 80, "charging": True})
        self.assertEqual(m.health, "green"); self.assertEqual(m.health_text, "Processor 12%  Memory 61%  Battery 80% (charging)")
        for i in range(30):
            m.show_result("thor", True, str(i))
        self.assertEqual(len(m.history), 20)


# ================================================================ voice pipeline
class FakeSTT:
    def __init__(self, tr):
        self.tr, self.n = tr, 0

    def transcribe(self, audio):
        self.n += 1
        return self.tr


class FakeRecorder:
    def __init__(self, pcm=b"\x01\x00" * 100):
        self.pcm, self.n = pcm, 0

    def record(self, stop_event=None, **kw):
        self.n += 1
        return None if stop_event is not None and stop_event.is_set() else self.pcm


class FakeHotkey:
    def __init__(self, spec, cb):
        self.spec, self.cb, self.ready, self.error = spec, cb, threading.Event(), None
        self.ready.set()

    def start(self):
        pass

    def stop(self):
        pass


class NoWake:
    @staticmethod
    def available(model_dir):
        return "wake-word model missing"


class TestVoicePipeline(unittest.TestCase):
    def engine(self, tr=Transcript("volume badhao", 0.9), busy=False):
        self.got, self.kills, self.states = [], [], []
        return VoiceEngine({"mode": "ptt", "hotkey": "ctrl+shift+a"},
                           on_command=lambda *a: self.got.append(a), is_busy=lambda: busy,
                           on_kill=lambda: self.kills.append(1), on_state=lambda *a: self.states.append(a),
                           stt=FakeSTT(tr), recorder=FakeRecorder(), decode=lambda p: p,
                           hotkey_factory=FakeHotkey, wake_factory=NoWake)

    def test_push_to_talk_capture(self):
        e = self.engine(); e.start(); e.capture("hotkey")
        self.assertEqual(self.got, [("volume badhao", 0.9, "hotkey")])
        self.assertIn(("listening", True), self.states)

    def test_hotkey_while_busy_is_stop(self):
        e = self.engine(busy=True); e.start(); e.on_hotkey()
        self.assertEqual(self.kills, [1]); self.assertEqual(self.got, [])

    def test_muted_never_records(self):
        e = self.engine(); e.start(); e.set_mode("muted"); e.on_hotkey()
        self.assertEqual(e.recorder.n, 0); self.assertEqual(e.listen_once(), None)

    def test_unclear_audio_is_dropped(self):
        e = self.engine(Transcript("", 0.0, 0.9)); e.start(); e.capture()
        self.assertEqual(self.got, []); self.assertTrue(any("Didn't catch" in str(s) for s in self.states))

    def test_mode_cycle_without_wake_model(self):
        e = self.engine(); e.start()
        self.assertEqual(e.cycle_mode(), "muted"); self.assertEqual(e.cycle_mode(), "ptt")
        self.assertEqual(e.set_mode("wake"), "ptt")               # unavailable -> stays push-to-talk

    def test_hotkey_parsing(self):
        self.assertEqual(parse_hotkey("ctrl+shift+a"), (0x2 | 0x4 | MOD_NOREPEAT, ord("A")))
        self.assertEqual(parse_hotkey("Ctrl + Space")[1], 0x20)
        for bad in ("a", "space", "ctrl+", "hyper+a", "ctrl+banana"):
            with self.assertRaises(ValueError):
                parse_hotkey(bad)

    def test_endpointer(self):
        ep = Endpointer(silence_ms=90, start_timeout_ms=150, calib_ms=60)
        states = [ep.feed(lvl) for lvl in [100, 100, 120, 2000, 2500, 100, 100, 100]]
        self.assertEqual(states[:2], ["calibrating", "calibrating"]); self.assertEqual(states[-1], "done")
        ep = Endpointer(start_timeout_ms=90, calib_ms=30)
        self.assertEqual([ep.feed(50) for _ in range(4)][-1], "timeout")

    def test_text_cleanup(self):
        self.assertEqual(words_to_digits("volume forty five"), "volume 45")
        self.assertEqual(words_to_digits("tab two"), "tab 2")
        self.assertEqual(clean("Thank you for watching."), ""); self.assertEqual(clean(". . . . ."), "")
        self.assertEqual(clean("  brightness   seventy "), "brightness 70")
        segs = [SimpleNamespace(avg_logprob=-0.1, no_speech_prob=0.05)]
        conf, ns = confidence_of(segs)
        self.assertTrue(0.8 < conf < 0.9); self.assertEqual(confidence_of([]), (0.0, 1.0))

    def test_stt_lazy_load_unload_and_low_ram_guard(self):
        class Model:
            def transcribe(self, audio, **kw):
                return [SimpleNamespace(text=" chrome kholo", avg_logprob=-0.05, no_speech_prob=0.01)], None
        made = []
        stt = WhisperSTT(model_factory=lambda: made.append(1) or Model(), idle_unload_sec=0.05,
                         free_ram=lambda: 2000)
        self.assertFalse(stt.loaded)                               # nothing loaded at startup
        tr = stt.transcribe([0.0])
        self.assertEqual(tr.text, "chrome kholo"); self.assertTrue(stt.loaded)
        time.sleep(0.2); self.assertFalse(stt.loaded)              # idle -> RAM given back
        low = WhisperSTT(model_factory=Model, free_ram=lambda: 120)
        with self.assertRaises(Unavailable):
            low.transcribe([0.0])
        with self.assertRaises(Unavailable):                       # no model files -> clear message, no download
            WhisperSTT(model_dir=Path(tempfile.mkdtemp())).transcribe([0.0])

    def test_wake_matching(self):
        self.assertTrue(matches_wake("avengers assemble", "avengers assemble"))
        self.assertTrue(matches_wake("hey a vengers assemble please", "avengers assemble"))
        self.assertTrue(matches_wake("jarvis wake", "Jarvis wake"))
        self.assertFalse(matches_wake("hello how are you", "avengers assemble"))
        self.assertTrue(is_stop("stop")); self.assertTrue(is_stop("cancel it")); self.assertFalse(is_stop("bus stop ahead"))

    def test_speaker_queue_and_stop(self):
        spoken, gate = [], threading.Event()

        class B:
            def speak(self, t):
                gate.wait(1); spoken.append(t)

            def stop(self):
                gate.set()
        sp = Speaker(backend_factory=B); sp.start()
        sp.say("one"); sp.say("two"); sp.say("three")
        time.sleep(0.05); sp.stop()                                # cut current + drop queued
        self.assertTrue(sp.wait_idle(2)); self.assertEqual(spoken, ["one"])
        sp.close()


class TestCliFlags(unittest.TestCase):
    def test_live_and_dry_run_conflict(self):
        import main
        self.assertEqual(main.main(["--live", "--dry-run", "agents"]), 2)


if __name__ == "__main__":
    unittest.main()
