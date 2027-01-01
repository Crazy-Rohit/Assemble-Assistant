"""A misheard command: the second try with app names, and "Did you mean Word?". No mic, no speech model, no screen."""
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from agents.iron_man import IronMan
from core import apps_index as ai
from core.types import Decision
from tests.test_phase3 import FakeHud, session
from voice.engine import VoiceEngine
from voice.stt import HINGLISH_PROMPT, Transcript, app_prompt

IDX = {"built": 9e12, "apps": [{"name": n, "key": n.lower(), "target": n, "source": "startmenu"}
                               for n in ("Word", "Excel", "Paint", "Visual Studio Code", "Zoom Workplace", "Wireshark")]}


class SoundsLike(unittest.TestCase):
    def test_names(self):
        near = lambda q: [m["name"] for m in ai.sounds_like(IDX, q)]
        for q, want in {"wide": ["Word"], "weird": ["Word"], "xil": ["Excel"], "vs. cool": ["VS Code"], "pent": ["Paint"]}.items():
            self.assertEqual(near(q)[:1], want, q)
        for q in ("large platform lead", "ab adok", "music", "the door", "it", ""):
            self.assertEqual(near(q), [], q)
        self.assertEqual(ai.sounds_like(None, "wide"), [])


class Ask(unittest.TestCase):
    def open(self, name, answer, source="voice"):
        self.cards, started = [], []
        iron = IronMan(win=NS(list_windows=lambda: []), starter=started.append)
        iron.index = lambda rebuild=False: IDX
        ctx = NS(live=True, source=source, confidence=.45, events=lambda k, card: self.cards.append(card) or True,
                 io=NS(ask=lambda q: answer, say=lambda *_: None))
        return iron.execute(Decision("iron_man", "os.open_app", "", {"app": name}), ctx), started

    def test_yes_no_and_click(self):
        for answer, want in (("haan", ["Word"]), ("1", ["Word"]), ("word", ["Word"]), ("no", []), ("nahi", []), (None, []), ("hmm what", [])):
            r, started = self.open("wide", answer)
            self.assertEqual((r.ok, started), (True, want), answer)
        self.assertEqual(self.cards[0]["headline"], "Did you mean Word?")

    def test_no_question_when_not_needed(self):
        self.assertEqual(self.open("word", None)[1], ["Word"]); self.assertEqual(self.cards, [])
        self.assertFalse(self.open("large platform lead", "yes")[0].ok); self.assertEqual(self.cards, [])
        with self.assertRaises(LookupError):
            self.open("wide", "yes", source="typed")


class SecondTry(unittest.TestCase):
    def hear(self, first, second, via="hotkey", pcm=None, name=""):
        m = session(hud=FakeHud())
        s = m[0] if isinstance(m, tuple) else m
        s.orch = NS(agents={"iron_man": IronMan(win=NS(list_windows=lambda: []))}, classifier=None)
        self.tries, got = [], []

        def transcribe(_audio, prompt=None):
            self.tries.append(prompt)
            return Transcript(second if prompt else first, .4)
        e = VoiceEngine({}, lambda t, c, v: got.append(t), lambda: False, lambda: None, stt=NS(transcribe=transcribe),
                        recorder=NS(record=lambda **k: b"x"), decode=lambda p: p, understood=s.understood, app_names=s.app_names)
        e.follow_sec = 0
        with mock.patch("core.apps_index.load", return_value=IDX):
            e.capture(via, pcm, name)
        return got

    def test_when(self):
        self.assertEqual(self.hear("Xil ke chuelo", "Excel kholo"), ["Excel kholo"])
        self.assertIn("Word", self.tries[1])
        self.assertEqual(self.hear("volume 40", "open Word"), ["volume 40"]); self.assertEqual(len(self.tries), 1)
        self.assertEqual(self.hear("open wide", "open Word"), ["open Word"])
        self.assertEqual(self.hear("open wide", "open whale"), ["open wide"])
        self.assertEqual(self.hear("Jarvis blah blub", "Jarvis, open Word", "wake", b"x", "jarvis"), ["Jarvis open Word"])

    def test_never_dangerous(self):
        for bad in ("PC band kar do", "delete notes.txt", "shutdown", "restart the pc", "type hello", "downloads saaf karo", "send", "stop"):
            self.assertEqual(self.hear("please cut do", bad), ["please cut do"], bad)

    def test_other_peoples_talk_is_not_tried_again(self):
        self.hear("we should go for lunch", "open Word", "follow"); self.assertEqual(len(self.tries), 1)
        self.hear("open wide", "open Word", "follow"); self.assertEqual(len(self.tries), 2)

    def test_answers_to_questions_are_not_tried_again(self):
        calls = []
        e = VoiceEngine({}, None, lambda: False, None, stt=NS(transcribe=lambda a, prompt=None: calls.append(1) or Transcript("haan", .4)),
                        recorder=NS(record=lambda **k: b"x"), decode=lambda p: p, understood=lambda *a, **k: False)
        self.assertEqual((e.listen().text, len(calls)), ("haan", 1))

    def test_prompt(self):
        self.assertEqual(app_prompt([]), HINGLISH_PROMPT); self.assertTrue(app_prompt(["Word"]).startswith(HINGLISH_PROMPT))


if __name__ == "__main__":
    unittest.main()
