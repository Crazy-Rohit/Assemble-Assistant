"""Full-screen agent effects: dispatcher, timeline, cleanup, click-through flags, session hooks.
The display is MOCKED (ui.effects.MemoryDisplay) - no window is ever created, nothing is drawn on screen."""
import copy
import math
import threading
import time
import unittest

from core import config
from tests.test_phase1 import make
from tests.test_phase3 import FakeHud, FakeSpeaker, FakeVoice
from core.session import Session
from ui import effects as fx
from ui.effects import (AGENTS, EFFECT_CONFIG, EffectPlayer, MemoryDisplay, Stage, make_effect, render_frames,
                        resolve_agent)


def fast_cfg(scale=12.0, **over):
    cfg = copy.deepcopy(EFFECT_CONFIG)
    cfg["time_scale"] = scale
    cfg["theme_volume"] = 0.0             # tests never make a sound
    cfg.update(over)
    return cfg


def player(scale=12.0, displays=None, **over):
    displays = [] if displays is None else displays

    def factory():
        d = MemoryDisplay()
        displays.append(d)
        return d
    return EffectPlayer(display_factory=factory, config=fast_cfg(scale, **over)), displays


def timeline(agent, step=1 / 30):
    dur = EFFECT_CONFIG["agents"][agent].get("duration", 1.5)
    return [i * step for i in range(int(dur / step) + 1)]


class FakeFx:
    def __init__(self):
        self.calls = []

    def play(self, agent, **kw):
        self.calls.append(("play", agent, kw)); return True

    def hold(self, agent="doom", **kw):
        self.calls.append(("hold", agent)); return True

    def release(self):
        self.calls.append(("release",))

    def cancel(self):
        self.calls.append(("cancel",))

    def note(self, text, final=False):
        self.lines = getattr(self, 'lines', []) + [text]

    def set_sound(self, on):
        self.sound = on


# ================================================================ config + dispatcher
class TestConfig(unittest.TestCase):
    def test_all_ten_agents_have_an_effect(self):
        # 10 agent effects + the 'assemble' group cinematic (Phase 6)
        self.assertEqual(set(AGENTS) | {"assemble"}, set(fx.EFFECTS)); self.assertEqual(len(AGENTS), 10)
        self.assertEqual(set(AGENTS) | {"assemble"}, set(EFFECT_CONFIG["agents"]))

    def test_durations_and_fps_budget(self):
        self.assertEqual(EFFECT_CONFIG["fps"], 30)
        for a in AGENTS:
            if a != "doom":
                self.assertTrue(1.0 <= EFFECT_CONFIG["agents"][a]["duration"] <= 2.0, a)
        self.assertFalse(fx.EFFECTS["avengers"].persistent); self.assertTrue(fx.EFFECTS["doom"].persistent)

    def test_anchors_are_configurable(self):
        for a in ("iron_man", "spider_man"):
            x, y = EFFECT_CONFIG["agents"][a]["hand_anchor"]
            self.assertTrue(0 <= x <= 1 and 0 <= y <= 1)

    def test_aliases_resolve(self):
        cases = {"Iron Man": "iron_man", "stark": "iron_man", "spidey": "spider_man", "Spider-Man": "spider_man",
                 "peter": "spider_man", "caps": "captain", "Captain America": "captain", "victor": "doom",
                 "Dr. Doom": "doom", "doctor strange": "strange", "FRIDAY": "jarvis", "J.A.R.V.I.S": "jarvis", "Avengers": "avengers"}
        for name, want in cases.items():
            self.assertEqual(resolve_agent(name), want, name)
        self.assertIsNone(resolve_agent("loki")); self.assertIsNone(resolve_agent(None))

    def test_click_through_window_style(self):
        import inspect
        src = inspect.getsource(fx.Win32Display.create)
        ex = 0x00080000 | 0x00000020 | 0x00000008 | 0x00000080 | 0x08000000
        self.assertIn("0x00080000 | 0x00000020", src)            # LAYERED | TRANSPARENT (click-through)
        self.assertIn("0x08000000", src)                          # NOACTIVATE: never steals focus/typing
        self.assertEqual(ex & 0x20, 0x20)


# ================================================================ every effect renders + cleans up
class TestEffectsRender(unittest.TestCase):
    def test_every_agent_full_timeline_then_freed(self):
        for agent in AGENTS:
            d = MemoryDisplay()
            n = 0
            for _t, _e in render_frames(agent, d, timeline(agent, 1 / 15)):
                n += 1
            self.assertGreater(n, 10, agent)
            self.assertGreater(d.calls["upload"], 0, agent)
            self.assertEqual(d.live, 0, f"{agent} leaked panes")
            self.assertEqual(d.calls["create"], d.calls["destroy"], agent)

    def test_dpi_scaling_uses_physical_pixels(self):
        for scale, want in ((1.0, 220), (1.25, 275), (1.5, 330)):
            st = Stage(MemoryDisplay(scale=scale))
            e = make_effect("avengers", st)
            e.setup()
            self.assertEqual(e.S, want); st.dispose()

    def test_iron_man_fires_a_ball_that_blows_up_in_the_middle(self):
        d, orb, fire = MemoryDisplay(), [], {}
        for t, e in render_frames("iron_man", d, [0.3, 0.62, 0.7, 0.78, 0.9, 1.7]):
            fire[t] = e.fire.opacity
            if e.orb.opacity:
                orb.append(e.orb.x)
            self.assertFalse([p for p in e.st.panes if p.w >= d.W], "no full-screen layer")
        self.assertLess(e.hx, d.W * 0.2); self.assertLess(e.hy, d.H * 0.3)          # fired from the top-left
        self.assertEqual(len(orb), 3); self.assertEqual(orb, sorted(orb))            # flies towards the middle
        self.assertEqual((e.tx, e.ty), (d.W / 2, d.H / 2))
        self.assertEqual((fire[0.7], fire[1.7]), (0, 0)); self.assertGreater(fire[0.9], 0.8)

    @unittest.skipUnless(fx.ICON_DIR.exists(), "run `python -m ui.prep_assets` first")
    def test_logos_have_no_holes_on_a_white_window(self):
        from PIL import Image
        for name, spot in (("iron_man_blast", (190, 60)), ("doom", (120, 130)), ("thor", (160, 110))):
            with Image.open(fx.ICON_DIR / f"{name}.png") as im:
                raw = im.convert("RGBA")
            box = (spot[0] - 12, spot[1] - 12, spot[0] + 12, spot[1] + 12)
            full = fx.load_sprite_image(name)
            self.assertLess(raw.crop(box).getchannel("A").getextrema()[0], 120, name)
            self.assertGreater(full.crop(box).getchannel("A").getextrema()[0], 200, name)
            self.assertEqual(max(full.getpixel(p)[3] for p in ((0, 0), (319, 0), (0, 319), (319, 319))), 0, name)
        im = Image.new("RGBA", (64, 64)); self.assertIs(fx.solid(im, "spider_man_swing"), im)

    def test_spider_goes_left_bottom_to_right_top_on_a_line_from_the_hand(self):
        d = MemoryDisplay()
        for t, e in render_frames("spider_man", d, [0.0, 0.4]):
            hx, hy = e._pose(t)[3:5]
            box = e.webp.img.crop((int(hx) - 25, int(hy) - 25, int(hx) + 25, int(hy) + 25))
        x0, y0 = e.sprite_at(0.0)[:2]; x1, y1 = e.sprite_at(e.dock_at)[:2]
        self.assertLess(x0, d.W * 0.1); self.assertGreater(y0, d.H * 0.8)
        self.assertGreater(x1, d.W * 0.85); self.assertLess(y1, d.H * 0.3)
        self.assertGreater(box.getchannel("A").getextrema()[1], 0)

    def test_hulk_falls_from_the_top_and_shakes_only_on_impact(self):
        d = MemoryDisplay()
        pos = {}
        for t, e in render_frames("hulk", d, [0.0, 0.2, 0.40, 0.5, 0.8, 1.0]):
            pos[t] = (e.p.x, e.p.y)
        self.assertLess(pos[0.0][1], 0); self.assertGreater(pos[0.8][1], d.H * 0.4)
        self.assertEqual(pos[0.8], pos[1.0])
        self.assertLessEqual(abs(pos[0.5][0] - pos[0.8][0]), 7 * 1.25 + 1)

    def test_avengers_error_is_amber(self):
        st = Stage(MemoryDisplay())
        e = make_effect("avengers", st, error=True); e.setup()
        self.assertEqual((e.c1, e.c2), ("#F59E0B", "#F59E0B")); st.dispose()
        e = make_effect("avengers", st); e.setup()
        self.assertEqual((e.c1, e.c2), ("#8B5CF6", "#F59E0B")); st.dispose()

    def test_vision_alert_turns_red_and_lasts_longer(self):
        st = Stage(MemoryDisplay())
        e = make_effect("vision", st, alert=True, level="red"); e.setup()
        self.assertEqual(e.ring_c[0], "#EF4444"); self.assertGreater(e.duration, 1.5); st.dispose()

    def test_doom_pulse_needs_no_pixel_uploads(self):
        d = MemoryDisplay()
        uploads = []
        for t, e in render_frames("doom", d, [i / 15 for i in range(40)], _held=True):
            uploads.append(d.calls["upload"])
        self.assertEqual(uploads[-1], uploads[0])                 # after frame 1: position/opacity only
        self.assertFalse(e.done(0.1))

    def test_missing_art_uses_drawn_fallback(self):
        cfg = copy.deepcopy(EFFECT_CONFIG)
        for a in AGENTS:
            cfg["agents"][a]["sprite"] = "does_not_exist"
            cfg["agents"][a].pop("fallback_sprite", None)
        for a in AGENTS:
            d = MemoryDisplay()
            for _ in render_frames(a, d, [0.1, 0.5, 0.9], config=cfg):
                pass
            self.assertEqual(d.live, 0, a)


# ================================================================ the non-blocking player
class TestPlayer(unittest.TestCase):
    def test_play_is_non_blocking_and_frees_everything(self):
        p, ds = player()
        t = time.perf_counter()
        self.assertTrue(p.play("thor"))
        self.assertLess(time.perf_counter() - t, 0.05)            # caller never waits for the animation
        self.assertTrue(p.wait_idle(3))
        self.assertEqual(p.history[-1][:2], ("play", "thor"))
        self.assertEqual(ds[0].live, 0); self.assertEqual(p.errors, [])
        p.close()

    def test_newest_effect_wins(self):
        p, ds = player(scale=1.0)
        p.play("avengers"); time.sleep(0.05); p.play("hulk")
        time.sleep(0.1)
        self.assertEqual(p.current, "hulk")
        p.cancel(); self.assertTrue(p.wait_idle(2)); p.close()

    def test_news_waits_for_the_running_effect(self):
        p, ds = player(scale=5.0)
        p.play("iron_man"); time.sleep(0.05)
        p.play("vision", alert=True, level="red"); p.play("avengers", error=True)      # the newest news is shown
        time.sleep(0.05); self.assertEqual(p.current, "iron_man")                      # the blast is not cut
        self.assertTrue(p.wait_idle(6))
        self.assertEqual([h[1] for h in p.history], ["iron_man", "avengers"]); self.assertEqual(p.errors, [])
        p.play("thor"); time.sleep(0.05); p.play("avengers", error=True); p.cancel()   # STOP drops waiting news too
        self.assertTrue(p.wait_idle(2)); self.assertEqual(p.history[-1][1], "thor"); p.close()

    def test_kill_cancels_instantly(self):
        p, ds = player(scale=1.0)
        p.play("strange"); time.sleep(0.1)
        self.assertTrue(p.busy)
        t = time.perf_counter(); p.cancel()
        self.assertTrue(p.wait_idle(1))
        self.assertLess(time.perf_counter() - t, 0.3)
        self.assertEqual(ds[0].live, 0); p.close()

    def test_doom_hold_until_release_and_not_covered(self):
        p, ds = player(scale=10.0)
        p.hold("doom"); time.sleep(0.4)                           # = 4 s of effect time
        self.assertTrue(p.busy); self.assertEqual(p.current, "doom")
        self.assertFalse(p.play("thor"))                          # nothing covers the delete warning
        p.release()
        self.assertTrue(p.wait_idle(1)); self.assertEqual(ds[0].live, 0)
        self.assertTrue(p.play("thor")); p.wait_idle(2); p.close()

    def test_doom_hold_has_a_safety_timeout(self):
        p, ds = player(scale=50.0, max_hold_sec=1.0)
        p.hold("doom")
        self.assertTrue(p.wait_idle(2)); p.close()

    def test_disabled_or_unknown_does_nothing(self):
        p = EffectPlayer(display_factory=MemoryDisplay, config=fast_cfg(), enabled=False)
        self.assertFalse(p.play("thor")); self.assertIsNone(p._thread)
        p2, _ = player()
        self.assertFalse(p2.play("loki")); self.assertIsNone(p2._thread)

    def test_no_desktop_disables_effects_quietly(self):
        def broken():
            raise OSError("no interactive desktop")
        p = EffectPlayer(display_factory=broken, config=fast_cfg())
        p.play("thor"); self.assertTrue(p.wait_idle(2))
        self.assertFalse(p.enabled); self.assertIn("no interactive desktop", p.errors[0])
        self.assertFalse(p.play("hulk")); p.close()

    def test_idle_thread_sleeps(self):
        p, ds = player()
        p.play("jarvis"); p.wait_idle(3)
        th = p._thread
        time.sleep(0.05)
        self.assertTrue(th.is_alive()); self.assertFalse(p.busy)   # parked on a Condition, not spinning
        p.close(); self.assertFalse(th.is_alive())


# ================================================================ pop + fly into the HUD logo spot
class TestDocking(unittest.TestCase):
    def test_avengers_emblem_lands_exactly_on_the_target(self):
        for agent in [a for a in AGENTS if a not in EFFECT_CONFIG["dock"]["exits"]] + ["assemble"]:
            d = MemoryDisplay()
            tgt = (d.W - 300, 500, 80)                            # e.g. the HUD dragged mid-screen
            da = EFFECT_CONFIG["agents"][agent]["dock_at"]
            flight = EFFECT_CONFIG["dock"]["flight"]
            seen = None
            for t, e in render_frames(agent, d, [0.0, da - 0.1, da, da + flight / 2, da + flight + 0.01],
                                      dock_target=tgt):
                seen = e.docker
                if t > da + flight:
                    p = e.docker.p
                    self.assertTrue(e.docker.arrived, agent)
                    self.assertAlmostEqual(p.x + p.w / 2, tgt[0], delta=2, msg=agent)
                    self.assertAlmostEqual(p.y + p.h / 2, tgt[1], delta=2, msg=agent)
            self.assertIsNotNone(seen, agent)
            self.assertEqual(d.live, 0, agent)

    def test_other_agents_exit_their_own_way(self):
        exits = EFFECT_CONFIG["dock"]["exits"]
        ways = [str(v) for v in exits.values() if v != "vanish"]
        self.assertEqual(len(set(ways)), len(ways))                          # no two share a direction
        self.assertNotIn("avengers", exits)
        flight = EFFECT_CONFIG["dock"]["exit_flight"]
        for agent, to in exits.items():
            d = MemoryDisplay()
            da = EFFECT_CONFIG["agents"][agent]["dock_at"]
            for t, e in render_frames(agent, d, [0.0, da, da + flight / 2, da + flight + 0.01],
                                      dock_target=(d.W - 68, 68, 64)):
                if t > da + flight:
                    k = e.docker
                    p = k.p
                    self.assertTrue(k.arrived, agent)
                    self.assertIsNone(k.ring, agent)                       # no landing ring
                    self.assertEqual(p.opacity, 0, agent)                    # fully gone
                    cx, cy = p.x + p.w / 2, p.y + p.h / 2
                    if to == "vanish":
                        self.assertAlmostEqual(cx, k.x0, delta=2, msg=agent)
                    else:
                        fx, fy = to
                        off = cx < 0 or cx > d.W or cy < 0 or cy > d.H
                        self.assertTrue(off, f"{agent} still on screen at {cx:.0f},{cy:.0f}")
                        if fx < 0: self.assertLess(cx, 0, agent)
                        if fx > 1: self.assertGreater(cx, d.W, agent)
                        if fy < 0: self.assertLess(cy, 0, agent)
                        if fy > 1: self.assertGreater(cy, d.H, agent)
                        self.assertFalse(cx > d.W * 0.9 and cy < d.H * 0.15 and fx <= 1, agent)
            self.assertEqual(d.live, 0, agent)

    def test_flight_starts_where_the_sprite_is(self):
        d = MemoryDisplay()
        for t, e in render_frames("captain", d, [0.5, 1.3, 1.32], dock_target=(1800, 80, 80)):
            if t == 1.32:
                x0, y0, px0, a0 = e.sprite_at(1.32)
                self.assertEqual((e.docker.x0, e.docker.y0), (x0, y0))
                self.assertLess(e.sa(1.5), 0.01)                  # the effect's own sprite handed over

    def test_iron_man_blast_morphs_into_arc_reactor_logo(self):
        d = MemoryDisplay()
        for t, e in render_frames("iron_man", d, [1.2, 1.35], dock_target=(1800, 80, 80)):
            pass
        self.assertIsNotNone(e.docker.from_art)                   # blast art -> HUD logo art crossfade

    def test_player_calls_on_docked_once_and_follows_live_target(self):
        landed, asked = [], []

        def target():
            asked.append(1)
            return (1700, 120, 80)
        p, ds = player(scale=6.0)
        p.dock_target, p.on_docked = target, landed.append
        p.play("avengers"); self.assertTrue(p.wait_idle(3))
        self.assertEqual(landed, ["avengers"]); self.assertEqual(len(asked), 1)
        p.play("thor"); self.assertTrue(p.wait_idle(3))           # exits its own way: no HUD spot needed,
        self.assertEqual(landed, ["avengers", "thor"]); self.assertEqual(len(asked), 1)   # still reports done
        self.assertEqual(ds[0].live, 0); self.assertEqual(p.errors, []); p.close()

    def test_no_hud_no_docking(self):
        landed = []
        p, ds = player(scale=6.0)
        p.on_docked = landed.append
        p.play("hulk"); p.wait_idle(3)
        self.assertEqual(landed, []); p.close()

    def test_default_target_is_top_right(self):
        p, ds = player(scale=6.0)
        p.dock_target = "default"
        st = Stage(MemoryDisplay())
        cx, cy, px = p._target(st, EFFECT_CONFIG["dock"])
        self.assertGreater(cx, st.W * 0.9); self.assertLess(cy, st.H * 0.15); p.close()

    def test_kill_mid_flight_never_lands(self):
        landed = []
        p, ds = player(scale=1.0)
        p.dock_target, p.on_docked = (lambda: (1800, 80, 80)), landed.append
        p.play("hulk"); time.sleep(1.45)                          # dock_at 1.2 -> in flight now
        p.cancel(); self.assertTrue(p.wait_idle(1))
        self.assertEqual(landed, []); self.assertEqual(ds[0].live, 0); p.close()

    def test_doom_hold_does_not_dock(self):
        landed = []
        p, ds = player(scale=10.0)
        p.dock_target, p.on_docked = (lambda: (1800, 80, 80)), landed.append
        p.hold("doom"); time.sleep(0.3); p.release(); p.wait_idle(1)
        self.assertEqual(landed, []); p.close()


class TestHudPosition(unittest.TestCase):
    def test_drag_is_kept_on_screen(self):
        from ui.hud_model import clamp_anchor
        self.assertEqual(clamp_anchor(5000, -50, 110, 110, 1920, 1080), (1920, 0))     # off top-right
        self.assertEqual(clamp_anchor(10, 2000, 110, 110, 1920, 1080), (110, 970))     # off bottom-left
        self.assertEqual(clamp_anchor(900, 400, 110, 110, 1920, 1080), (900, 400))     # anywhere inside

    def test_position_is_remembered(self):
        import tempfile
        from pathlib import Path
        from ui.hud_model import load_pos, save_pos
        f = Path(tempfile.mkdtemp()) / "hud_pos.json"
        self.assertIsNone(load_pos(f, 1920, 1080))
        self.assertTrue(save_pos(f, 700, 300))
        self.assertEqual(load_pos(f, 1920, 1080), (700, 300))
        self.assertEqual(load_pos(f, 640, 200), (640, 200))       # smaller screen later: pulled back on
        f.write_text("garbage"); self.assertIsNone(load_pos(f, 1920, 1080))


class TestBubbles(unittest.TestCase):
    ITEMS = [(k, k, k.upper() + "\nx", "#38BDF8") for k in ("mic", "type", "info", "stop", "exit")]

    def test_options_stay_on_screen_and_apart_wherever_the_logo_is(self):
        from ui.bubbles import fan
        W, H, s = 1920, 1080, 1.25
        for cx in (55, 300, 960, 1700, W - 55):
            for cy in (55, 300, 540, 900, H - 55):
                for n in (4, 5):
                    at = fan(cx, cy, n, W, H, 124 * s, 74 * s)
                    for i, (x, y) in enumerate(at):
                        self.assertTrue(37 * s <= x <= W - 37 * s and 37 * s <= y <= H - 37 * s)
                        self.assertGreater(math.dist((x, y), (cx, cy)), 69 * s + 1)        # never on the logo
                        for q in at[i + 1:]:
                            self.assertGreaterEqual(math.dist((x, y), q), 74 * s, (cx, cy, n))

    def test_bubbles_pop_out_rest_and_free_everything(self):
        from ui.bubbles import Options, Speech
        d = fx.MemoryDisplay(1920, 1080, 1.25); st = fx.Stage(d)
        o = Options(st, 1835, 85, self.ITEMS, {"stop": "Stop whatever is running"})
        self.assertFalse(o.frame(0.05)); self.assertFalse(o.frame(1.0)); self.assertTrue(o.still(1.0))
        o.hover("stop", True); st.flush(); o.leave(2.0); self.assertTrue(o.frame(3.0))
        for cx in (80, 1840):                                       # opens away from the edge
            sp = Speech(st, cx, 85, 40, "A long answer that needs more than one row, " * 4, "#8B5CF6", True, "Enter = OK")
            x, y, w, h = sp.box
            self.assertTrue(0 <= x and x + w <= 1920 and y >= 0)
            self.assertTrue(sp.field[0] >= x and sp.field[0] + sp.field[2] <= x + w)
        st.dispose(); self.assertEqual(d.live, 0)


# ================================================================ session wiring
def fx_session(hud=None, voice=None):
    orch, _io, ctx = make((), live=True)
    cfg = {**ctx.cfg, "voice": config.voice_cfg(ctx.cfg)}
    ctx.cfg = cfg
    f = FakeFx()
    s = Session(orch, ctx, cfg, hud=hud, speaker=FakeSpeaker(), voice=voice, console=False, effects=f)
    return s, f


class TestSessionHooks(unittest.TestCase):
    def test_agent_start_plays_its_effect(self):
        s, f = fx_session(hud=FakeHud())
        s.run_now("Iron Man volume 40", "typed")
        self.assertEqual(f.calls[0][:2], ("play", "iron_man"))
        s.run_now("system status", "typed")
        self.assertIn(("play", "vision", {}), f.calls)

    def test_failure_plays_avengers_amber(self):
        s, f = fx_session(hud=FakeHud())
        s.run_now("open blorpzilla", "typed")
        self.assertIn(("play", "avengers", {"error": True}), f.calls)

    def test_kill_and_hotkey_cancel_effects(self):
        s, f = fx_session(hud=FakeHud(), voice=FakeVoice())
        s.kill(); self.assertEqual(f.calls[0], ("cancel",))
        f.calls.clear()
        s.on_voice_state("listening", True); self.assertEqual(f.calls, [("cancel",)])

    def test_doom_border_wraps_the_confirmation_exactly(self):
        order = []
        hud = FakeHud(confirms=[True])
        s, f = fx_session(hud=hud)
        hud_confirm = hud.confirm
        hud.confirm = lambda *a, **k: (order.append(list(f.calls)), hud_confirm(*a, **k))[1]
        s.agent = "doom"
        self.assertTrue(s.ctx.io.confirm("Move 1 item to the Recycle Bin?"))
        self.assertEqual(order[0], [("hold", "doom")])            # border up BEFORE the modal opens
        self.assertEqual(f.calls[-1], ("release",))               # and cleared right after the answer

    def test_doom_border_released_even_if_confirm_crashes(self):
        hud = FakeHud()
        hud.confirm = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("modal died"))
        s, f = fx_session(hud=hud)
        s.agent = "doom"
        with self.assertRaises(RuntimeError):
            s.ctx.io.confirm("Delete?")
        self.assertEqual(f.calls, [("hold", "doom"), ("release",)])

    def test_other_agents_confirm_without_doom_border(self):
        s, f = fx_session(hud=FakeHud(confirms=[True]))
        s.agent = "hulk"
        s.ctx.io.confirm("Apply 3 moves?")
        self.assertEqual(f.calls, [])

    def test_vision_alert_plays_red_effect(self):
        s, f = fx_session(hud=FakeHud())
        s.on_alert("Vision here: memory has stayed above 85%.", {"level": "red"})
        self.assertIn(("play", "vision", {"alert": True, "level": "red"}), f.calls)

    def test_hud_waits_for_the_flying_logo_only_when_docking(self):
        hud = FakeHud()
        s, f = fx_session(hud=hud)
        s.run_now("volume 40", "typed")
        self.assertEqual(hud.did("expect_dock"), [])               # no dock target -> logo shows at once
        hud2 = FakeHud()
        s2, f2 = fx_session(hud=hud2)
        f2.dock_target = lambda: (1, 1, 1)
        s2.run_now("volume 40", "typed")
        names = [c[0] for c in hud2.calls]
        self.assertEqual(hud2.did("expect_dock")[0][1], "iron_man")
        self.assertLess(names.index("expect_dock"), names.index("show_agent"))

    def test_session_without_effects_unchanged(self):
        orch, _io, ctx = make((), live=True)
        s = Session(orch, ctx, {**ctx.cfg, "voice": config.voice_cfg(ctx.cfg)}, hud=FakeHud(),
                    speaker=FakeSpeaker(), console=False)
        self.assertTrue(s.run_now("volume 40", "typed")[0].ok)


# ================================================================ prepared assets
@unittest.skipUnless(fx.ICON_DIR.exists(), "run `python -m ui.prep_assets` first")
class TestAssets(unittest.TestCase):
    def test_sprites_and_badges_are_clean_rgba(self):
        from PIL import Image
        for name in ("avengers", "iron_man", "iron_man_blast", "thor", "spider_man_swing", "vision", "strange",
                     "hulk", "jarvis", "captain", "doom"):
            with Image.open(fx.ICON_DIR / f"{name}.png") as im:
                self.assertEqual(im.mode, "RGBA", name); self.assertEqual(im.size, (320, 320), name)
                corners = [im.getpixel(p)[3] for p in ((0, 0), (319, 0), (0, 319), (319, 319))]
                self.assertEqual(max(corners), 0, f"{name} has a box background")
        for name in ("thor_hammer", "thor_hammer_glow"):                         # python -m ui.hammer_art
            with Image.open(fx.ICON_DIR / f"{name}.png") as im:
                self.assertEqual((im.mode, im.size), ("RGBA", (640, 640)))
                self.assertLess(max(im.getpixel(p)[3] for p in ((0, 0), (639, 0), (0, 639), (639, 639))), 3)
        for agent in AGENTS:
            for px in (48, 60):
                self.assertTrue((fx.ICON_DIR / f"{agent if agent != 'spider_man' else 'spider_man_swing'}_{px}.png")
                                .exists(), (agent, px))


if __name__ == "__main__":
    unittest.main()
