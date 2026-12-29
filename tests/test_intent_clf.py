"""Tiny intent classifier (core/intent_clf.py) and how the orchestrator layers it: rules -> classifier -> LLM."""
import unittest

from core import router
from core.intent_clf import IntentClassifier, clean, features, hashed
from core.orchestrator import classifier_decision
from core.types import Decision

APPS = [["vs code", "vs code"], ["notepad", "notepad"], ["chrome", "chrome"], ["क्रोम", "chrome"],
        ["नोटपैड", "notepad"], ["code", "vs code"]]
FOLDERS = [["downloads", "downloads"], ["desktop", "desktop"], ["डाउनलोड्स", "downloads"], ["डेस्कटॉप", "desktop"]]
META = {
    "dim": 64, "labels": ["open_app", "volume_set", "youtube", "move_file", "negation", "shutdown", "delete_path"],
    "lex": {"app": APPS, "dest": FOLDERS, "src": FOLDERS, "n": [["forty", "40"], ["chalis", "40"], ["चालीस", "40"]]},
    "intents": {
        "open_app": {"cmd": "open {app}", "slots": ["app"], "words": ["kholo", "chalu", "करो", "चालू"],
                     "actions": ["os.open_app", "web.open"]},
        "volume_set": {"cmd": "volume {n}", "slots": ["n"], "words": ["awaaz", "pe", "rakho"], "actions": ["os.volume"]},
        "youtube": {"cmd": "search {song} on youtube", "slots": ["song"],
                    "words": ["youtube", "pe", "lagao", "bajao", "play"], "actions": ["web.search"]},
        "move_file": {"cmd": "move {file} from {src} to {dest}", "slots": ["file", "src", "dest"],
                      "words": ["ko", "se", "me", "daal", "do"], "actions": ["file.move"]},
        "negation": {"cmd": "", "slots": [], "words": [], "actions": [],
                     "replies": {"english": "Okay, I won't.", "hinglish": "Theek hai, nahi karta."}},
        "shutdown": {"cmd": "shutdown pc", "slots": [], "words": [], "actions": ["power.shutdown"], "danger": True},
        "delete_path": {"cmd": "delete C:\\Users\\me\\Downloads\\{file}", "slots": ["file"], "words": [],
                        "actions": ["delete.files"], "danger": True},
    },
}


class FakeClf(IntentClassifier):
    """The real slot filling and decisions; the scores come from a table."""
    def __init__(self, table, cfg=None):
        super().__init__(cfg or {}, loader=lambda: (None, None, None, META))
        self.table = table

    def scores(self, text):
        intent, p = self.table.get(text, ("negation", 0.1))
        return [(intent, p)] + [(k, (1 - p) / 10) for k in META["labels"] if k != intent]


class TestText(unittest.TestCase):
    def test_clean_folds_speech_to_text_spelling(self):
        self.assertEqual(clean("ज़रा"), clean("जरा"))                  # nukta
        self.assertEqual(clean("हूँ"), clean("हूं"))                    # chandrabindu / anusvara
        self.assertEqual(clean("Chrome खोलो!!"), "chrome खोलो")         # vowel signs survive (str.isalnum drops them)

    def test_features_and_hashing(self):
        f = features("volume 40 karo")
        self.assertIn("w:0", f)                                          # any number looks alike
        self.assertIn("b:volume_0", f)
        h = hashed("volume 40 karo", 1 << 10)
        self.assertAlmostEqual(sum(v * v for v in h.values()), 1.0, places=5)
        self.assertEqual(hashed("volume 40", 1 << 10), hashed("volume 75", 1 << 10))


class TestFill(unittest.TestCase):
    def setUp(self):
        self.c = FakeClf({})

    def fill(self, intent, text):
        return self.c.fill(META["intents"][intent], text)

    def test_closed_slots(self):
        self.assertEqual(self.fill("open_app", "ज़रा क्रोम चालू करो")[0], "open chrome")
        self.assertEqual(self.fill("open_app", "vs code chalu karo")[0], "open vs code")   # longer form wins
        self.assertEqual(self.fill("volume_set", "awaaz chalis pe rakho")[0], "volume 40")
        self.assertEqual(self.fill("volume_set", "आवाज़ चालीस करो")[0], "volume 40")
        self.assertEqual(self.fill("volume_set", "awaaz 35 pe rakho")[0], "volume 35")     # any number
        cmd, why = self.fill("open_app", "spotify chalu karo")
        self.assertEqual(cmd, "")
        self.assertIn("app", why)

    def test_free_slot_is_the_leftover(self):
        self.assertEqual(self.fill("youtube", "bhai arijit ke gaane bajao yaar")[0],
                         "search arijit ke gaane on youtube")
        self.assertEqual(self.fill("youtube", "bajao please")[0], "")

    def test_two_folders_from_and_to(self):
        self.assertEqual(self.fill("move_file", "report.pdf ko downloads se desktop me daal do")[0],
                         "move report.pdf from downloads to desktop")
        self.assertEqual(self.fill("move_file", "report.pdf desktop me daal do, downloads se")[0],
                         "move report.pdf from downloads to desktop")
        self.assertEqual(self.fill("move_file", "downloads se desktop me daal do")[0], "")   # no file name

    def test_path_command_only_with_the_users_real_path(self):
        self.assertEqual(self.fill("delete_path", "old.txt mita do")[0], "")
        self.assertEqual(self.fill("delete_path", "D:\\stuff\\old.txt mita do")[0], "delete D:\\stuff\\old.txt")


class TestDecide(unittest.TestCase):
    def test_confidence_floors(self):
        c = FakeClf({"chrome chalu karo": ("open_app", 0.95), "chrome kholo shayad": ("open_app", 0.4),
                     "pc off": ("shutdown", 0.8), "pc off karo": ("shutdown", 0.97)})
        self.assertEqual(c.decide("chrome chalu karo").command, "open chrome")
        self.assertIsNone(c.decide("chrome kholo shayad"))
        self.assertIsNone(c.decide("pc off"))                        # power needs danger_min_conf
        self.assertEqual(c.decide("pc off karo").command, "shutdown pc")

    def test_reply_only_intent_never_has_a_command(self):
        g = FakeClf({"rehne do": ("negation", 0.9)}).decide("rehne do", "hinglish")
        self.assertEqual((g.kind, g.command, g.reply), ("reply", "", "Theek hai, nahi karta."))


class TestClassifierDecision(unittest.TestCase):
    def test_unknown_becomes_a_guess(self):
        c = FakeClf({"क्रोम चालू करो": ("open_app", 0.95)})
        d = router.route("क्रोम चालू करो")
        got, g = classifier_decision(c, "क्रोम चालू करो", d, "hindi")
        self.assertEqual((got.agent, got.action, got.args.get("browser")), ("spider_man", "web.open", "chrome"))
        self.assertEqual(got.guessed, "open chrome")                 # a guess: yes/no first in _dispatch
        self.assertFalse(got.unsure)

    def test_agreeing_with_an_unsure_rule_runs_it_as_is(self):
        d = Decision("iron_man", "os.volume", "score=1", {"op": "set", "level": 40}, unsure="test")
        got, _ = classifier_decision(FakeClf({"x": ("volume_set", 0.9)}), "x", d, "english")
        # the fake fills from the text 'x' -> no number -> not used
        self.assertIsNone(got)
        got, _ = classifier_decision(FakeClf({"awaaz forty pe rakho": ("volume_set", 0.9)}),
                                     "awaaz forty pe rakho", d, "english")
        self.assertEqual((got.action, got.args, got.guessed), ("os.volume", {"op": "set", "level": 40}, ""))
        self.assertIn("classifier agrees", got.reason)

    def test_reply_only_and_not_sure(self):
        d = router.route("rehne do yaar")
        got, _ = classifier_decision(FakeClf({"rehne do yaar": ("negation", 0.9)}), "rehne do yaar", d, "english")
        self.assertEqual((got.action, got.args["reply"]), ("core.chat", "Okay, I won't."))
        self.assertEqual(classifier_decision(FakeClf({}), "kuch bhi", d, "english"), (None, None))

    def test_broken_model_never_breaks_the_loop(self):
        class Broken(FakeClf):
            def scores(self, text):
                raise ValueError("bad file")
        self.assertEqual(classifier_decision(Broken({}), "x", router.route("x"), "english"), (None, None))


class TestOrchestratorLayers(unittest.TestCase):
    def orch(self, answers, table, llm_text=None):
        from tests.test_phase2 import orch_with
        o, io, ctx = orch_with(answers, False)
        o.classifier = FakeClf(table)
        self.llm_calls = []
        if llm_text is not None:
            from core.fallback_llm import FallbackLLM

            class _M:
                def create_chat_completion(_s, messages, **kw):
                    self.llm_calls.append(messages[-1]["content"])
                    return iter([{"choices": [{"delta": {"content": llm_text}}]}])
            o.fallback = FallbackLLM({"llm": {"idle_unload_sec": 0}}, model_factory=lambda: _M(),
                                     free_ram=lambda: 99999)
        return o, io

    def test_sure_classifier_skips_the_llm_and_asks_first(self):
        o, io = self.orch(["yes"], {"नोटपैड चालू करो": ("open_app", 0.95)},
                          llm_text='{"command": "close notepad", "reply": ""}')
        r = o.handle("नोटपैड चालू करो")
        self.assertEqual(self.llm_calls, [])                        # the LLM was never asked
        self.assertIn('understood "open notepad"', io.transcript)
        self.assertTrue(r[0].ok)

    def test_unsure_classifier_hands_over_to_the_llm(self):
        o, io = self.orch(["no"], {}, llm_text='{"command": "open notepad", "reply": ""}')
        o.handle("नोटपैड चालू करो")
        self.assertEqual(len(self.llm_calls), 1)

    def test_no_classifier_no_llm_still_unknown(self):
        from tests.test_phase2 import orch_with
        o, io, _ = orch_with([], False)
        r = o.handle("नोटपैड चालू करो")
        self.assertTrue(r[0].ok)


class TestRealModel(unittest.TestCase):
    """The trained file in models/ (skipped when it isn't there)."""
    @classmethod
    def setUpClass(cls):
        from core.intent_clf import load
        cls.c = load({})
        if cls.c is None:
            raise unittest.SkipTest("models/avengers-intent.npz not built (python -m training.train_intent)")

    def test_loads_small_and_answers_known_phrasings(self):
        import numpy as np
        W, scale, bias, meta = self.c._load()
        self.assertEqual(W.dtype, np.int8)
        self.assertLess(W.nbytes, 12 * 1024 * 1024)
        for text, intent in [("क्रोम चालू करो", "open_app"), ("awaaz badha do", "volume_up"),
                             ("ek joke sunao", "joke"), ("tab band kar do", "close_tab")]:
            self.assertEqual(self.c.scores(text)[0][0], intent, text)


if __name__ == "__main__":
    unittest.main()
