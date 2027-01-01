"""The glass answer card: its data (Jarvis), its picture (ui/card.py) and its life on the HUD. Nothing is shown on screen."""
import threading
import time
import unittest
from types import SimpleNamespace as NS

from PIL import Image

from agents.jarvis import place, terminal_card
from core.types import Decision, Result
from tests.test_phase3 import FakeHud, FakeSpeaker
from ui.card import Card, fit, font, frost
from ui.effects import MemoryDisplay, Stage

GB = 1 << 30
BARS = {"title": "Storage", "headline": "38 GB free of 237 GB", "meter": .84, "meter_text": "84% full", "report": True,
        "rows": [{"name": f"Folder {i}", "value": f"{20 - i} GB", "bar": 1 - i / 20} for i in range(12)], "foot": "Checked 15:42"}
ASK = {"title": "Find: resume", "headline": "3 files found", "ask": True,
       "rows": [{"name": f"resume {i}.pdf", "note": "Documents", "value": "9 KB", "path": f"C:\\r{i}"} for i in range(3)]}
BUSY = {"title": "Storage", "headline": "Checking your files…", "sub": "This can take a minute", "busy": True}


def made(card, cx=1835, cy=85, bg="#FFFFFF", **kw):
    stage = Stage(MemoryDisplay(1920, 1080, 1.25))
    return Card(stage, card, cx, cy, lambda box: Image.new("RGB", (box[2] - box[0], box[3] - box[1]), bg), **kw)


class Data(unittest.TestCase):
    def test_apps_by_memory(self):
        c = terminal_card({"ask": "ram_apps"}, "Apps using the most memory:", ["chrome: 2048 MB", "Code: 512 MB"], (6 * GB, 8 * GB))
        self.assertEqual((c["headline"], c["meter_text"], c["say"]), ("6.0 GB of 8.0 GB in use", "75% full", "chrome uses the most, 2.0 GB."))
        self.assertEqual([(r["value"], r["bar"]) for r in c["rows"]], [("2.0 GB", 1), ("512 MB", .25)])

    def test_other_answers(self):
        one = terminal_card({"ask": "uptime"}, "On since:", ["31-12-2026 23:03 (0 days 2 hours)"])
        self.assertIn("31-12-2026", one["headline"]); self.assertNotIn("rows", one)
        kv = terminal_card({"ask": "pc"}, "About your laptop:", ["Model: X1", "Memory: 8 GB"])
        self.assertEqual(kv["rows"][0], {"name": "Model", "value": "X1"})
        ls = terminal_card({"folder": "downloads"}, "In Downloads, newest first:", ["a b.txt (12 KB)  01-01-2027", "x (folder)  02-01-2027"])
        self.assertEqual([r["value"] for r in ls["rows"]], ["12 KB", "Folder"])
        raw = terminal_card({"cmd": "netstat -an"}, "Result of netstat -an:", ["  TCP    0.0.0.0:135"])
        self.assertEqual((raw["kind"], raw["rows"][0]["name"]), ("text", "  TCP    0.0.0.0:135"))

    def test_place(self):
        self.assertEqual(place("D:\\x\\y.txt"), "D:\\x")


class Picture(unittest.TestCase):
    def test_always_on_screen_and_near_the_logo(self):
        for cx, cy in ((1835, 85), (60, 60), (60, 1020), (1860, 1020), (960, 540)):
            a = made(BARS, cx, cy)
            self.assertTrue(a.x >= 0 and a.y >= 0 and a.x + a.w <= 1920 and a.y + a.h <= 1080, (cx, cy))

    def test_glass_is_dark_enough_for_white_text(self):
        for bg in ("#FFFFFF", "#FFFF00", "#00FFFF", "#808080", "#000000"):
            g = frost(Image.new("RGB", (400, 300), bg), 400, 300)
            lum = max(.2126 * (r / 255) ** 2.2 + .7152 * (v / 255) ** 2.2 + .0722 * (b / 255) ** 2.2
                      for _n, (r, v, b) in g.resize((40, 30)).getcolors(1200))
            self.assertGreater(1.05 / (lum + .05), 4.5, bg)

    def test_no_screen_picture_still_works(self):
        def broken(_box):
            raise OSError("no screen")
        self.assertTrue(Card(Stage(MemoryDisplay()), BARS, 900, 90, broken).spots)

    def test_buttons_rows_scroll(self):
        a = made(BARS)
        self.assertEqual(set(a.spots), {"close", "pin", "report", "copy"})
        x0, y0, x1, y1 = a.spots["copy"]
        self.assertEqual(a.hit((x0 + x1) // 2, (y0 + y1) // 2), "copy")
        self.assertTrue(a.scroll(2)); a.scroll(50)
        self.assertEqual(a.top, 4); self.assertFalse(a.scroll(1))
        self.assertIn("Folder 11\t9 GB", a.text())
        self.assertEqual(set(made(BUSY).spots), {"close", "pin", "stop"})
        self.assertEqual(set(made(ASK).spots), {"close", "pin", ("row", 0), ("row", 1), ("row", 2)})

    def test_still_card_draws_nothing(self):
        a = made(BARS)
        for t in (0, .1, .4, 2):
            a.frame(t); a.stage.flush()
        self.assertTrue(a.still(2))
        n = a.stage.d.calls["upload"]
        a.frame(3); a.stage.flush()
        self.assertEqual(a.stage.d.calls["upload"], n)
        b = made(BUSY)                                     # searching: only the light moves, nothing is redrawn
        b.frame(.5); b.stage.flush(); n = b.stage.d.calls["upload"]
        for i in range(20):
            b.frame(.6 + i * .03); b.stage.flush()
        self.assertEqual(b.stage.d.calls["upload"], n)

    def test_long_names_keep_their_ending(self):
        f = font(16)
        s = fit("a very long file name that never ends.mp4", f, 150, True)
        self.assertTrue(s.endswith(".mp4") and f.getlength(s) <= 150, s)


class OnHud(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from pathlib import Path
        from ui.hud import HudApp
        self.did = []
        try:
            self.app = HudApp(on_stop=lambda: self.did.append("stop"), on_command=self.did.append, pos_path=Path("no such file"),
                              display_factory=lambda: MemoryDisplay(1920, 1080, 1.25))
        except tk.TclError as e:
            self.skipTest(str(e))
        self.app.root.withdraw()
        self.addCleanup(self.app._quit)
        self.app._grab = lambda box: Image.new("RGB", (box[2] - box[0], box[3] - box[1]), "#336699")
        self.app._catcher = lambda *a: (NS(deiconify=lambda: 0, lift=lambda: 0, destroy=lambda: 0), tk.Canvas(self.app.root))

    def run_for(self, sec):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            self.app.root.update(); time.sleep(.005)

    def press(self, key):
        self.app._panel_click(self.app._panel, key)

    def test_life(self):
        app = self.app
        app.card(BUSY); self.run_for(.25)
        first = app._panel
        app.card({**BUSY, "sub": "500 files so far"}); self.run_for(.15)
        self.assertIs(app._panel, first); self.assertIsNone(first["timer"])
        app.card(BARS); self.run_for(1.4)
        self.assertEqual(len(app._panels), 1); self.assertTrue(app._panel["timer"]); self.assertFalse(app._panel["ticking"])
        app._panel_in(app._panel, True); self.assertIsNone(app._panel["timer"])          # the mouse is on it
        app._panel_in(app._panel, False); self.assertTrue(app._panel["timer"])
        self.press("pin"); self.assertIsNone(app._panel["timer"])
        self.press("close"); self.run_for(.4)
        self.assertEqual((app._panel, app._panels, self.did), (None, [], []))

    def test_buttons(self):
        self.app.card(BARS); self.run_for(.15); self.press("report")
        self.assertEqual(self.did, ["Jarvis, open the report"])
        self.app.card(BUSY); self.run_for(.15); self.press("stop"); self.run_for(.2)
        self.assertEqual(self.did[1:], ["stop"]); self.assertIsNone(self.app._panel)

    def test_click_answers_which_file(self):
        got = []
        self.app.card(ASK)
        t = threading.Thread(target=lambda: got.append(self.app.ask("Which number?", 5))); t.start()
        self.run_for(.3); self.press(("row", 1)); self.run_for(.2); t.join(2)
        self.assertEqual(got, ["2"])
        self.app.card(None); self.run_for(.4)
        self.assertEqual(self.app._panels, [])


class InSession(unittest.TestCase):
    def session(self, cards, message="Long answer.\nrow\nrow", fail=False):
        from tests.test_phase3 import session
        hud = FakeHud()
        made_ = session(hud=hud)
        s = made_[0] if isinstance(made_, tuple) else made_
        s.speaker = s.speaker or FakeSpeaker()

        def handle(_text):
            s.ctx.events("start", agent="jarvis", action="intel.storage")
            for c in cards:
                self.assertTrue(s.ctx.events("card", card=c))
            if fail:
                raise RuntimeError("x")
            s.ctx.events("result", agent="jarvis", ok=True, message=message)
            return [Result(True, message)]
        s.orch = NS(handle=handle)
        s.run_now("storage", "voice", .9)
        return s, hud

    def test_card_replaces_the_bubble_and_the_long_speech(self):
        s, hud = self.session([BUSY, {**BARS, "say": "38 GB is free."}])
        self.assertEqual(len(hud.did("card")), 2); self.assertFalse(hud.did("tell"))
        self.assertIn("38 GB is free.", " ".join(s.speaker.said)); self.assertNotIn("row", " ".join(s.speaker.said))

    def test_stopped_search_leaves_no_card(self):
        for fail in (False, True):
            _s, hud = self.session([BUSY], "Stopped looking.", fail)
            self.assertEqual(hud.did("card")[-1], ("card", None))
            self.assertEqual(bool(hud.did("tell")), not fail)

    def test_without_hud_words_must_do(self):
        from agents.jarvis import Jarvis
        self.assertFalse(Jarvis()._card(NS(events=None), title="x"))
        self.assertFalse(Jarvis()._card(NS(events=lambda *a, **k: None), title="x"))


if __name__ == "__main__":
    unittest.main()
