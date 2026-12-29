"""Phase 5: fallback LLM hook, character voices + catchphrase clips, Avengers theme cooldown.
Everything is MOCKED: no model is loaded, no sound is played, no window appears."""
import io
import random
import shutil
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path

from core import config, router
from core.fallback_llm import (COMMAND_EXAMPLES, FallbackLLM, Interpretation, parse_output, reply_language,
                               system_prompt)
from core.orchestrator import Orchestrator
from core.sysctl import Unavailable
from tests.test_effects import fast_cfg
from tests.test_phase1 import CFG, make
from ui.effects import EFFECT_CONFIG, EffectPlayer, MemoryDisplay
from voice import tts_profiles as tp
from voice.tts import Speaker, speech_for
from voice.wavplay import read_wav, scale

HINDI_CHROME = "मेरे लिए क्रोम खोल दो"


# ===================================================================== fakes
class FakeLLM:
    """Stands in for FallbackLLM: records calls, returns a fixed interpretation (or raises)."""

    def __init__(self, command="", reply="", exc=None):
        self.command, self.reply, self.exc = command, reply, exc
        self.calls = []

    def interpret(self, text, lang, abort=None):
        self.calls.append((text, lang))
        if self.exc:
            raise self.exc
        return Interpretation(self.command, self.reply, lang)


def with_llm(llm, answers=(), **kw):
    orch, sio, ctx = make(answers, **kw)
    return Orchestrator(ctx, orch.agents, fallback=llm), sio, ctx


class FakeSound:
    def __init__(self, duration=0.02):
        self.stopped, self._end = False, time.monotonic() + duration
        self._ev = threading.Event()

    @property
    def done(self):
        return self.stopped or time.monotonic() >= self._end

    def stop(self):
        self.stopped = True
        self._ev.set()

    def wait(self, timeout=None):
        give_up = time.monotonic() + (timeout if timeout is not None else 1e9)
        while not self.done and time.monotonic() < give_up:     # Event.wait can wake a tick early on Windows
            self._ev.wait(min(max(0.001, self._end - time.monotonic()), max(0.001, give_up - time.monotonic())))
        return self.done and not self.stopped


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def wav_bytes(seconds=0.1, rate=8000, value=10000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(int(value).to_bytes(2, "little", signed=True) * int(rate * seconds))
    return buf.getvalue()


# ===================================================================== 1. fallback router hook
class TestFallbackHook(unittest.TestCase):
    def test_hindi_text_is_unmatched_by_rules(self):
        self.assertEqual(router.route(HINDI_CHROME).action, "core.unknown")

    def test_not_called_when_router_matches(self):
        llm = FakeLLM("mute")
        orch, _sio, _ = with_llm(llm)
        orch.handle("volume 40")
        self.assertEqual(llm.calls, [])

    def test_hindi_request_gets_hindi_language_and_guessed_action_asks_first(self):
        llm = FakeLLM("open chrome", "ठीक है, क्रोम खोल रहा हूँ।")
        orch, sio, _ = with_llm(llm, answers=["no"])
        res = orch.handle(HINDI_CHROME)
        self.assertEqual(llm.calls[0][1], "hindi")
        self.assertIn('I understood "open chrome"', sio.transcript)
        self.assertIn("क्रोम", sio.transcript)                        # the Hindi reply is shown
        self.assertEqual(res[-1].message, "Cancelled - nothing was changed.")

    def test_guessed_action_runs_after_yes_through_normal_agent(self):
        llm = FakeLLM("system status", "")
        orch, sio, _ = with_llm(llm)
        events = []
        orch.ctx.events = lambda kind, **d: events.append((kind, d))
        orch.handle("mera laptop kaisa chal raha hai bhai")
        start = [d for k, d in events if k == "start"][0]
        self.assertEqual((start["agent"], start["action"]), ("vision", "sys.status"))
        self.assertNotIn("I understood", sio.transcript)                 # read-only: no extra question

    def test_power_guess_keeps_avengers_power_rules(self):
        llm = FakeLLM("shutdown pc", "Theek hai")
        orch, sio, _ = with_llm(llm, answers=["no"])
        events = []
        orch.ctx.events = lambda kind, **d: events.append((kind, d))
        orch.handle("ab sab khatam karo bhai neend aa rahi")
        start = [d for k, d in events if k == "start"][0]
        self.assertEqual((start["agent"], start["action"]), ("avengers", "power.shutdown"))
        self.assertNotIn("I understood", sio.transcript)                 # power has its own stronger confirm
        self.assertNotIn("Shutting down now", sio.transcript)

    def test_delete_guess_goes_to_doom_and_doom_asks(self):
        p = Path(tempfile.mkdtemp()) / "x.txt"
        p.write_text("keep me")
        llm = FakeLLM(f"delete {p}")
        orch, sio, _ = with_llm(llm, answers=["no"])
        events = []
        orch.ctx.events = lambda kind, **d: events.append((kind, d))
        orch.handle("isko hatana hai yaar purana kachra")
        self.assertEqual([d["agent"] for k, d in events if k == "start"], ["doom"])
        self.assertTrue(p.exists())                                      # Doom never acts without a yes
        shutil.rmtree(p.parent)

    def test_model_can_never_press_send(self):
        llm = FakeLLM("send", "Bhej diya")
        orch, sio, ctx = with_llm(llm)
        res = orch.handle("woh message aage badha do please")
        self.assertNotIn("sent", res[-1].message.lower().replace("unsent", ""))
        self.assertEqual(res[-1].message, "Bhej diya")                     # only words, no action

    def test_chain_is_cut_to_one_action(self):
        llm = FakeLLM("system status then shutdown pc")
        orch, _sio, _ = with_llm(llm)
        events = []
        orch.ctx.events = lambda kind, **d: events.append((kind, d))
        orch.handle("kuch bhi karo yaar")
        self.assertEqual([d["action"] for k, d in events if k == "start"], ["sys.status"])

    def test_chat_reply_when_no_command(self):
        llm = FakeLLM("", "Main theek hoon, aap batao!")
        orch, sio, _ = with_llm(llm)
        res = orch.handle("aur sunao kya haal hai")
        self.assertTrue(res[-1].ok)
        self.assertEqual(res[-1].message, "Main theek hoon, aap batao!")

    def test_unavailable_model_keeps_old_unknown_reply(self):
        llm = FakeLLM(exc=Unavailable("the fallback model needs: pip install llama-cpp-python"))
        orch, sio, _ = with_llm(llm)
        res = orch.handle("aur sunao kya haal hai")
        self.assertIn("couldn't tell", res[-1].message)
        self.assertIn("llama-cpp-python", sio.transcript)

    def test_stop_during_generation_does_nothing(self):
        orch, _sio, _ = with_llm(FakeLLM(exc=InterruptedError("stopped")))
        res = orch.handle("aur sunao kya haal hai")
        self.assertIn("Stopped", res[-1].message)

    def test_voice_confidence_floor_still_applies_to_guesses(self):
        llm = FakeLLM("restart pc")
        orch, sio, ctx = with_llm(llm, answers=["yes", "yes"])
        ctx.source, ctx.confidence = "voice", 0.5
        res = orch.handle("dobara shuru karo sab kuch")
        self.assertFalse(res[-1].ok)
        self.assertIn("BLOCKED", res[-1].message)

    def test_reply_language_rules(self):
        self.assertEqual(reply_language("क्या हाल है", {"reply_language": "english"}), "hindi")
        self.assertEqual(reply_language("kya haal hai", {"reply_language": "english"}), "english")
        self.assertEqual(reply_language("kya haal hai", {"language": "hinglish"}), "hinglish")
        self.assertEqual(reply_language("hi", {"reply_language": "klingon"}), "hinglish")
        self.assertIn("Devanagari", system_prompt("hindi"))

    def test_config_accepts_reply_language(self):
        config.validate({**CFG, "reply_language": "hindi"})
        with self.assertRaises(config.ConfigError):
            config.validate({**CFG, "reply_language": "french"})

    def test_every_prompt_example_routes_to_a_real_action(self):
        for cmd in COMMAND_EXAMPLES:
            self.assertNotIn(router.route(cmd).action, ("core.unknown", "core.noop"), cmd)


class TestFallbackModel(unittest.TestCase):
    class Model:
        def __init__(self, chunks):
            self.chunks, self.closed = chunks, False

        def create_chat_completion(self, **kw):
            self.kw = kw
            return iter({"choices": [{"delta": {"content": c}}]} for c in self.chunks)

        def close(self):
            self.closed = True

    def llm(self, chunks=('{"command": "mute", "reply": "ok"}',), free=4000, **cfg):
        made = []

        def factory():
            m = self.Model(list(chunks)); made.append(m); return m
        return FallbackLLM({"llm": {"min_free_mb": 1500, **cfg}}, model_factory=factory, free_ram=lambda: free), made

    def test_lazy_load_and_streamed_parse(self):
        llm, made = self.llm(chunks=['{"command": "mu', 'te", "reply": "Theek hai"}'], idle_unload_sec=0)
        self.assertFalse(llm.loaded)                                      # nothing loaded at start
        it = llm.interpret("awaaz band", "hinglish")
        self.assertEqual((it.command, it.reply), ("mute", "Theek hai"))
        self.assertTrue(llm.loaded and len(made) == 1)
        llm.interpret("again", "hinglish")
        self.assertEqual(len(made), 1)                                    # loaded once, reused

    def test_refuses_to_load_on_low_ram(self):
        llm, made = self.llm(free=800)
        with self.assertRaises(Unavailable) as cm:
            llm.interpret("x", "hindi")
        self.assertIn("800 MB", str(cm.exception)); self.assertEqual(made, [])

    def test_unloads_after_idle(self):
        llm, made = self.llm(idle_unload_sec=0.05)
        llm.interpret("x", "english")
        deadline = time.time() + 2
        while llm.loaded and time.time() < deadline:
            time.sleep(0.02)
        self.assertFalse(llm.loaded); self.assertTrue(made[0].closed)

    def test_abort_stops_generation(self):
        llm, _ = self.llm(chunks=["a", "b", "c"], idle_unload_sec=0)
        ev = threading.Event(); ev.set()
        with self.assertRaises(InterruptedError):
            llm.interpret("x", "english", ev)

    def test_missing_package_or_model_is_unavailable_not_crash(self):
        llm = FallbackLLM({"llm": {"model": "models/__nope__.gguf"}})
        with self.assertRaises(Unavailable):
            llm.interpret("x", "hindi")

    def test_disabled(self):
        with self.assertRaises(Unavailable):
            FallbackLLM({"llm": {"enabled": False}}).interpret("x", "hindi")

    def test_parse_output_is_tolerant(self):
        self.assertEqual(parse_output('Sure! {"command": "mute", "reply": "ok"} bye', "english").command, "mute")
        bad = parse_output("just words, no json", "english")
        self.assertEqual((bad.command, bad.reply), ("", "just words, no json"))
        self.assertEqual(parse_output('{"command": 5, "reply": "x"}', "english").command, "")
        self.assertEqual(parse_output('{"command": "' + "a" * 300 + '", "reply": ""}', "english").command, "")


# ===================================================================== 2. clips + profiles
class TestClipsAndProfiles(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def put(self, agent, name):
        d = self.dir / agent; d.mkdir(exist_ok=True)
        (d / name).write_bytes(wav_bytes())
        return d / name

    def test_missing_folder_or_empty_means_no_clip(self):
        self.assertIsNone(tp.find_clip("thor", self.dir))
        (self.dir / "thor").mkdir()
        self.assertIsNone(tp.find_clip("thor", self.dir))
        self.assertIsNone(tp.find_clip(None, self.dir))

    def test_lookup_ignores_theme_and_non_wav(self):
        self.put("avengers", "theme.wav"); self.put("avengers", "notes.mp3")
        self.assertIsNone(tp.find_clip("avengers", self.dir))
        clip = self.put("avengers", "assemble.wav")
        self.assertEqual(tp.find_clip("avengers", self.dir), clip)

    def test_random_pick_is_one_of_the_clips(self):
        a, b = self.put("hulk", "smash1.wav"), self.put("hulk", "smash2.wav")
        picks = {tp.find_clip("hulk", self.dir, random.Random(i)) for i in range(20)}
        self.assertEqual(picks, {a, b})

    def test_profiles_for_all_agents_and_overrides(self):
        from core.roster import ROSTER
        self.assertEqual(set(tp.PROFILES), set(ROSTER))
        p = tp.profile_for("thor", {"thor": {"rate": 140, "pitch": -3, "bogus": 1}})
        self.assertEqual((p.rate, p.pitch), (140, -3))
        self.assertEqual(tp.profile_for("nobody").agent, "avengers")
        self.assertEqual(tp.profile_for("thor", {"thor": {"rate": None, "pitch": "x"}}).agent, "thor")

    def speaker(self, clip_len=0.02, **kw):
        spoken, played = [], []

        class B:
            def speak(self, t):
                spoken.append((t, None))

            def speak_as(self, t, agent):
                spoken.append((t, agent))

            def stop(self):
                pass

        def play(path, volume=1.0, max_seconds=4.0):
            s = FakeSound(clip_len); played.append((Path(path).name, s)); return s
        sp = Speaker(backend_factory=B, sfx_dir=self.dir, play_clip=play, **kw)
        sp.start()
        return sp, spoken, played

    def test_clip_plays_before_reply_and_replaces_spoken_catchphrase(self):
        self.put("hulk", "smash.wav")
        sp, spoken, played = self.speaker()
        sp.say(speech_for("Hulk smash!", "Sorted 3 files."), agent="hulk", catchphrase="Hulk smash!")
        self.assertTrue(sp.wait_idle(2))
        self.assertEqual([n for n, _ in played], ["smash.wav"])
        self.assertEqual(spoken, [("Sorted 3 files.", "hulk")])
        sp.close()

    def test_no_clip_speaks_full_text_with_agent_voice(self):
        sp, spoken, played = self.speaker()
        sp.say("Bring me the task! Done.", agent="thor", catchphrase="Bring me the task!")
        self.assertTrue(sp.wait_idle(2))
        self.assertEqual((played, spoken), ([], [("Bring me the task! Done.", "thor")]))
        sp.close()

    def test_stop_cuts_clip_instantly_and_drops_reply(self):
        self.put("doom", "decree.wav")
        sp, spoken, played = self.speaker(clip_len=5.0)
        sp.say("Doom awaits your decree. Deleted.", agent="doom", catchphrase="Doom awaits your decree.")
        deadline = time.time() + 2
        while not played and time.time() < deadline:
            time.sleep(0.01)
        t = time.monotonic()
        sp.stop()
        self.assertTrue(sp.wait_idle(1))
        self.assertLess(time.monotonic() - t, 0.5)
        self.assertTrue(played[0][1].stopped)
        self.assertEqual(spoken, [])
        sp.close()

    def test_broken_clip_player_falls_back_to_speech(self):
        self.put("thor", "bolt.wav")

        def broken(*a, **k):
            raise OSError("no audio device")
        sp = Speaker(backend_factory=lambda: type("B", (), {"speak": lambda s, t: None, "stop": lambda s: None,
                                                            "speak_as": lambda s, t, a: spoken.append(t)})(),
                     sfx_dir=self.dir, play_clip=broken)
        spoken = []
        sp.start()
        sp.say("Bring me the task! Done.", agent="thor", catchphrase="Bring me the task!")
        self.assertTrue(sp.wait_idle(2))
        self.assertEqual(spoken, ["Bring me the task! Done."]); self.assertTrue(sp.errors)
        sp.close()

    def test_profiled_backend_without_piper_or_pyttsx3_never_crashes(self):
        saved = {k: sys.modules.get(k) for k in ("piper", "pyttsx3")}
        sys.modules["piper"] = None; sys.modules["pyttsx3"] = None          # both "not installed"
        try:
            b = tp.ProfiledBackend(piper_dir=self.dir)
            b.speak_as("नमस्ते, मैं तैयार हूँ।", "jarvis")
            b.speak_as("Hello", "hulk")
            self.assertEqual(b.engine_used, "silent")
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

    def test_hindi_sentence_split(self):
        self.assertEqual(speech_for(None, "ठीक है। क्रोम खुल गया।"), "ठीक है।")


# ===================================================================== 3. theme cooldown
class TestTheme(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.file = self.dir / "theme.wav"
        self.file.write_bytes(wav_bytes())
        self.clock, self.sounds = FakeClock(), []

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def cue(self, **kw):
        def play(path, volume, max_sec):
            s = FakeSound(0.01); s.volume = volume; self.sounds.append(s); return s
        return tp.ThemeCue(self.file, play=play, clock=self.clock, **{"cooldown_sec": 30, **kw})

    def test_config_has_theme_settings(self):
        self.assertEqual(EFFECT_CONFIG["theme_cooldown_sec"], 30)
        self.assertTrue(0.0 <= EFFECT_CONFIG["theme_volume"] <= 1.0)
        self.assertEqual(tp.theme_file(name=EFFECT_CONFIG["theme"]).name, "theme.wav")

    def test_cooldown_blocks_repeats(self):
        c = self.cue(volume=0.6)
        self.assertTrue(c.trigger()); self.assertEqual(self.sounds[0].volume, 0.6)
        time.sleep(0.03)                                       # first one finished playing
        self.clock.t += 10
        self.assertFalse(c.trigger())                          # 10 s later: still cooling down
        self.clock.t += 21
        self.assertTrue(c.trigger())                           # 31 s later: allowed again
        self.assertEqual(c.started, 2)

    def test_never_overlaps_itself(self):
        c = self.cue(cooldown_sec=0)
        self.assertTrue(c.trigger())
        self.sounds[0]._end = time.monotonic() + 5             # still playing
        self.assertFalse(c.trigger())

    def test_stop_cuts_immediately(self):
        c = self.cue()
        c.trigger(); self.sounds[0]._end = time.monotonic() + 5
        c.stop()
        self.assertTrue(self.sounds[0].stopped); self.assertFalse(c.playing)

    def test_missing_file_or_zero_volume_is_silent(self):
        self.assertFalse(tp.ThemeCue(self.dir / "nope.wav", play=lambda *a: FakeSound()).trigger())
        self.assertFalse(self.cue(volume=0.0).trigger())
        self.assertEqual(self.sounds, [])

    def test_play_error_is_swallowed(self):
        def boom(*a):
            raise OSError("no device")
        c = tp.ThemeCue(self.file, play=boom)
        self.assertFalse(c.trigger()); self.assertTrue(c.errors)


class FakeTheme:
    def __init__(self):
        self.triggers = self.stops = 0

    def trigger(self):
        self.triggers += 1
        return True

    def stop(self):
        self.stops += 1


class TestThemeInEffects(unittest.TestCase):
    def player(self):
        th = FakeTheme()
        return EffectPlayer(display_factory=MemoryDisplay, config=fast_cfg(), theme=th), th

    def test_avengers_effect_starts_theme(self):
        p, th = self.player()
        p.play("avengers"); self.assertTrue(p.wait_idle(5))
        self.assertEqual(th.triggers, 1)
        p.close()

    def test_error_variant_and_other_agents_are_silent(self):
        p, th = self.player()
        p.play("avengers", error=True); p.wait_idle(5)
        p.play("hulk"); p.wait_idle(5)
        self.assertEqual(th.triggers, 0)
        p.close()

    def test_stop_cuts_theme(self):
        p, th = self.player()
        p.play("avengers"); p.cancel()
        self.assertGreaterEqual(th.stops, 1)
        p.close()


class TestWavPlay(unittest.TestCase):
    def test_volume_scaling_in_memory(self):
        ch, sr, sw, pcm = read_wav(wav_bytes(value=10000), volume=0.5)
        self.assertEqual((ch, sr, sw), (1, 8000, 2))
        self.assertEqual(int.from_bytes(pcm[:2], "little", signed=True), 5000)
        self.assertEqual(scale(b"\x10\x27", 2, 1.0), b"\x10\x27")

    def test_max_seconds_trims(self):
        *_, pcm = read_wav(wav_bytes(seconds=2.0), max_seconds=0.5)
        self.assertEqual(len(pcm), 8000 * 2 // 2)


if __name__ == "__main__":
    unittest.main()
