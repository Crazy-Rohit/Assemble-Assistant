"""Phase A voice test tool: recording loop, WER and scoring - all mocked (no mic, no Whisper)."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from training import voice_test as V
from voice.stt import Transcript


class FakeRec:
    def __init__(self, n_empty=0):
        self.calls, self.n_empty = 0, n_empty

    def record(self, **kw):
        self.calls += 1
        if self.calls <= self.n_empty:
            return None
        return b"\x01\x00" * 1600


class TestVoiceTest(unittest.TestCase):
    def test_wer(self):
        self.assertEqual(V.wer("volume badhao", "volume badhao"), 0)
        self.assertAlmostEqual(V.wer("chrome kholo", "chrome kolo"), 0.5)
        self.assertEqual(V.wer("a b", ""), 1.0)

    def test_record_skip_quit_and_retry(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(V, "DIR", Path(d)), \
                mock.patch.object(V, "PROMPTS", ["one", "two", "three"]):
            answers = iter(["", "", "s", "q"])        # 1st try hears nothing, retry saves 00, skip 01, quit
            V.record(recorder=FakeRec(n_empty=1), ask=lambda _: next(answers), say=lambda *_: None)
            self.assertTrue((Path(d) / "00.wav").exists())
            self.assertFalse((Path(d) / "01.wav").exists())
            # resume: 00 is kept, only the missing ones are asked
            answers = iter(["", ""])
            V.record(recorder=FakeRec(), ask=lambda _: next(answers), say=lambda *_: None)
            self.assertEqual(sorted(p.name for p in Path(d).glob("*.wav")), ["00.wav", "01.wav", "02.wav"])

    def test_score_counts_same_decision_as_heard_right(self):
        heard = {"a": "volume badhao", "b": "crow bolo", "c": "kaise ho ek joke sunao"}

        class FakeSTT:
            def _load(self): pass
            def unload(self): pass
            def transcribe(self, audio): return Transcript(heard[audio], 0.9)

        items = [(0, "volume badhao", "a"), (1, "chrome kholo", "b"), (29, "Avengers, kaise ho? ek joke sunao", "c")]
        with mock.patch.object(V, "CHAT", {29}):
            r = V.score_size("tiny", items, stt_factory=FakeSTT, load_wav=lambda p: p, say=lambda *_: None)
        self.assertEqual(r["commands"], 2)
        self.assertEqual(r["heard_right"], 50.0)          # "crow bolo" is not "chrome kholo"
        self.assertIsNone(r["rows"][2]["ok"])             # chat line: words only

    def test_number_words_count_as_digits(self):
        self.assertEqual(V._key("volume forty pe kar do"), V._key("volume 40 pe kar do"))

    def test_delete(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "vt"
            p.mkdir(); (p / "00.wav").write_bytes(b"x")
            with mock.patch.object(V, "DIR", p):
                V.delete(say=lambda *_: None)
            self.assertFalse(p.exists())


if __name__ == "__main__":
    unittest.main()
