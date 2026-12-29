"""Phase 6: locked catchphrases, the 'Avengers assemble' trigger and its group cinematic, theme from MP3.
Everything is MOCKED: no window, no sound, no model."""
import math
import threading
import unittest
import wave

from core import router
from core.roster import ROSTER, spoken_catchphrase
from tests.test_effects import FakeFx, fast_cfg
from tests.test_phase1 import make
from tests.test_phase3 import FakeHud, session
from ui.effects import AssembleFx, EFFECT_CONFIG, EffectPlayer, MemoryDisplay, render_frames, resolve_agent
from voice import tts_profiles as tp
from voice.prep_audio import trim


# ===================================================================== 1. catchphrases
class TestCatchphrases(unittest.TestCase):
    LOCKED = {"avengers": "Avengers Assemble!", "iron_man": "I'm Iron Man.", "thor": "Bring me the task!",
              "spider_man": "Your friendly neighborhood Spider-Man!", "hulk": "Hulk smash!",
              "vision": "I am Vision.", "strange": "Time and memory aligned.", "jarvis": "Scanning now, sir.",
              "captain": "Shield up. You're safe.", "doom": "Doom awaits your decree."}

    def test_locked_primary_lines(self):
        self.assertEqual({k: s.catchphrase for k, s in ROSTER.items()}, self.LOCKED)

    def test_alternates(self):
        self.assertEqual(ROSTER["iron_man"].alts, ())
        self.assertEqual(ROSTER["thor"].alts, ("Bring me Thanos!",))
        self.assertEqual([spoken_catchphrase("thor", n) for n in range(3)],
                         ["Bring me the task!", "Bring me Thanos!", "Bring me the task!"])
        self.assertEqual(spoken_catchphrase("hulk", 5), "Hulk smash!")

    def test_iron_man_always_speaks_his_one_line(self):
        s, _ctx, sp = session()
        s.run_now("Iron Man volume 40", "typed")
        s.run_now("Iron Man volume 50", "typed")
        self.assertTrue(sp.said[0].startswith("I'm Iron Man."))
        self.assertTrue(sp.said[1].startswith("I'm Iron Man."))
        self.assertEqual(sp.meta[1], {"agent": "iron_man", "catchphrase": "I'm Iron Man."})

    def test_errors_speak_avengers_fallback_line(self):
        s, _ctx, sp = session(hud=FakeHud())
        s.run_now("open blorpzilla", "typed")
        self.assertTrue(sp.said[-1].startswith("Avengers Assemble!"))

    def test_safety_blocks_are_signed_by_captain(self):
        orch, io, ctx = make()
        ctx.source, ctx.confidence = "voice", 0.3
        r = orch.handle("shutdown pc")[-1]
        self.assertFalse(r.ok); self.assertIn("Captain America BLOCKED", r.message)

    def test_avengers_has_no_spoken_clip_only_theme(self):
        import shutil, tempfile
        from pathlib import Path
        d = Path(tempfile.mkdtemp()); (d / "avengers").mkdir()
        (d / "avengers" / "theme.wav").write_bytes(b"RIFF")
        self.assertIsNone(tp.find_clip("avengers", d))         # theme is never used as a reply clip
        shutil.rmtree(d)


# ===================================================================== 2. routing trigger
class TestAssembleRouting(unittest.TestCase):
    def test_variants(self):
        for t in ("Avengers assemble", "avengers, assemble!", "AVENGERS ASSEMBLE", "assemble",
                  "hey avengers assemble", "Avengers assemble karo"):
            self.assertEqual(router.route(t, "avengers assemble").action, "core.assemble", t)
            self.assertEqual(router.route(t).agent, "avengers", t)

    def test_not_triggered_inside_other_commands(self):
        self.assertEqual(router.route("avengers assemble volume 40", "avengers assemble").action, "os.volume")
        self.assertNotEqual(router.route("don't assemble").action, "core.assemble")
        self.assertNotEqual(router.route("assemble the files in downloads").action, "core.assemble")

    def test_is_harmless_and_never_asks_or_acts(self):
        orch, io, ctx = make(level="strict")
        events = []
        ctx.events = lambda kind, **d: events.append((kind, d))
        res = orch.handle("Avengers assemble")
        self.assertTrue(res[-1].ok)
        self.assertEqual(res[-1].message, "Avengers assembled. All agents standing by.")
        self.assertNotIn("(yes/no)", io.transcript)                     # no question, no gate touched
        self.assertEqual([d["action"] for k, d in events if k == "start"], ["core.assemble"])

    def test_chained_danger_still_goes_through_its_gates(self):
        orch, io, ctx = make(answers=["no"])
        res = orch.handle("avengers assemble then shutdown pc")
        self.assertEqual(len(res), 2)
        self.assertNotIn("Shutting down now", io.transcript)

    def test_session_plays_assemble_and_hud_waits_for_avengers_logo(self):
        hud = FakeHud()
        s, ctx, _sp = session(hud=hud)
        f = FakeFx(); f.dock_target = "default"; s.effects = f
        s.run_now("Avengers assemble", "voice", 0.9)
        self.assertEqual(f.calls[0][:2], ("play", "assemble"))
        dock = hud.did("expect_dock")[0]
        self.assertEqual(dock[1:], ("avengers", 6000))
        s.run_now("help", "typed")
        self.assertEqual(f.calls[-1][:2], ("play", "avengers"))           # other Avengers actions: normal effect


# ===================================================================== 3. multi-sprite merge animation
class TestAssembleEffect(unittest.TestCase):
    def frames(self, times, dock=None):
        d = MemoryDisplay()
        out = []
        for t, eff in render_frames("assemble", d, times, dock_target=dock):
            out.append((t, eff, [(m["pane"].x + m["pane"].w / 2, m["pane"].y + m["pane"].h / 2,
                                  m["pane"].opacity) for m in eff.members], eff.p.opacity))
        return d, out

    def test_registered_and_configured(self):
        self.assertEqual(resolve_agent("avengers assemble"), "assemble")
        c = EFFECT_CONFIG["agents"]["assemble"]
        self.assertEqual(c["converge"], (0.0, 1.2)); self.assertLessEqual(c["duration"], 3.5)
        self.assertEqual(set(c["spawn"]), set(AssembleFx.MEMBERS)); self.assertEqual(len(AssembleFx.MEMBERS), 9)
        self.assertNotIn("avengers", AssembleFx.MEMBERS)

    def test_nine_logos_converge_merge_and_emblem_is_front_most(self):
        d, out = self.frames([0.0, 0.05, 0.6, 1.15, 1.6, 2.15, 2.5])
        eff = out[0][1]
        self.assertEqual(len(eff.members), 9)
        cx, cy = eff.cx, eff.cy

        def dist(i, j):
            x, y, _ = out[i][2][j]; return math.hypot(x - cx, y - cy)
        for j in range(9):
            self.assertGreater(dist(1, j), dist(2, j))                # accelerating inwards...
            self.assertGreater(dist(2, j), dist(3, j))
            self.assertGreater(dist(1, j), eff.S)                     # ...from far out at the edges
        starts = {(round(x / 200), round(y / 200)) for x, y, _ in out[1][2]}
        self.assertGreaterEqual(len(starts), 8)                       # different corners / edges
        self.assertTrue(all(o == 0 for *_, o in out[5][2]))           # all merged away by ~2.1 s
        self.assertEqual(out[0][3], 0.0)                              # emblem not shown at 0 s
        self.assertGreater(out[4][3], 0.9); self.assertGreater(out[6][3], 0.9)
        self.assertEqual(d.live, 0)                                   # every pane freed afterwards

    def test_emblem_created_last_so_it_is_on_top(self):
        d = MemoryDisplay()
        for t, eff in render_frames("assemble", d, [0.0]):
            self.assertIs(eff.st.panes[-1], eff.p)
            member_panes = [m["pane"] for m in eff.members]
            self.assertTrue(all(eff.st.panes.index(p) < eff.st.panes.index(eff.p) for p in member_panes))

    def test_flies_home_to_saved_hud_spot(self):
        target = (300, 900, 80)                                       # wherever the user dragged the HUD
        d, out = self.frames([i / 30 for i in range(0, 110)], dock=target)
        eff = out[-1][1]
        self.assertTrue(eff.docker.arrived)
        p = eff.docker.p
        self.assertAlmostEqual(p.x + p.w / 2, 300, delta=3); self.assertAlmostEqual(p.y + p.h / 2, 900, delta=3)

    def test_player_runs_theme_with_cooldown_bypass_and_docks_as_avengers(self):
        class Theme:
            def __init__(self):
                self.calls, self.stops = [], 0

            def trigger(self, force=False):
                self.calls.append(force); return True

            def stop(self):
                self.stops += 1
        th, landed, done = Theme(), [], threading.Event()
        p = EffectPlayer(display_factory=MemoryDisplay, config=fast_cfg(), theme=th, dock_target="default",
                         on_docked=lambda n: (landed.append(n), done.set()))
        p.play("assemble")
        self.assertTrue(p.wait_idle(10))
        self.assertEqual(th.calls, [True]); self.assertEqual(landed, ["avengers"])
        self.assertEqual(p.errors, [])
        p.play("assemble"); p.cancel()
        self.assertGreaterEqual(th.stops, 1)                          # Stop cuts the theme
        p.close()


class TestThemeForce(unittest.TestCase):
    def test_force_ignores_cooldown_and_restarts_without_overlap(self):
        import tempfile
        from pathlib import Path
        from tests.test_phase5 import FakeClock, FakeSound, wav_bytes
        f = Path(tempfile.mkdtemp()) / "theme.wav"; f.write_bytes(wav_bytes())
        sounds, clock = [], FakeClock()

        def play(path, volume, max_sec):
            s = FakeSound(5.0); sounds.append(s); return s
        c = tp.ThemeCue(f, play=play, clock=clock, cooldown_sec=30)
        self.assertTrue(c.trigger())
        self.assertFalse(c.trigger())                                 # normal: blocked (playing + cooldown)
        self.assertTrue(c.trigger(force=True))                        # "Avengers assemble": always
        self.assertTrue(sounds[0].stopped); self.assertFalse(sounds[1].stopped)
        c.stop(); self.assertTrue(sounds[1].stopped)


class TestThemeAudioPrep(unittest.TestCase):
    def test_trim_skips_silence_and_fades(self):
        import array
        rate = 1000
        silence = [0] * 500
        tone = [int(8000 * math.sin(i / 3)) or 1 for i in range(5000)]
        pcm = array.array("h", silence + tone).tobytes()
        out, start = trim(pcm, 1, rate, None, 2.0, fade=0.5)
        a = array.array("h", out)
        self.assertAlmostEqual(start, 0.48, delta=0.03)
        self.assertEqual(len(a), 2000)
        self.assertLess(max(abs(v) for v in a[-20:]), 400)            # faded out at the end

    @unittest.skipUnless(tp.theme_file().is_file(), "no theme.wav yet")
    def test_installed_theme_is_short_pcm(self):
        with wave.open(str(tp.theme_file()), "rb") as w:
            secs = w.getnframes() / w.getframerate()
            self.assertEqual(w.getsampwidth(), 2)
        self.assertTrue(2.0 <= secs <= 4.05, secs)


if __name__ == "__main__":
    unittest.main()
