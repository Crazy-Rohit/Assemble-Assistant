"""Fine-tuning kit: dataset generator, model store, evaluator, short prompt. Offline; temp folders only."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from core import models as M
from core.fallback_llm import FallbackLLM, chatml, parse_output, system_prompt
from core.router import route
from training import evaluate as E
from training import make_dataset as D


def tmp():
    return Path(tempfile.mkdtemp(prefix="avgtr_"))


class TestDataset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.train, cls.val, cls.test, cls.dropped = D.build(per_intent=25, test_per_intent=4, verbose=False)

    def test_every_command_routes_as_intended(self):
        self.assertEqual(sum(self.dropped.values()), 0, list(self.dropped)[:5])
        for r in self.train + self.val + self.test:
            line = r["messages"][2]["content"]
            self.assertIn(line[:2], ("> ", "< "))
            self.assertNotIn("\n", line)
            out = parse_output(line, r["lang"])
            self.assertEqual(out.command, r["command"])
            if r["actions"]:
                self.assertIn(route(out.command).action, r["actions"], out.command)
            else:
                self.assertEqual(out.command, "")
                self.assertTrue(out.reply)

    def test_uses_the_runtime_line_prompt(self):
        for r in self.train[:50]:
            self.assertEqual(r["messages"][0]["content"], system_prompt(r["lang"], "line"))

    def test_chat_is_taught(self):
        intents = {r["intent"] for r in self.train}
        for k in ("tired", "good_night", "who_made", "motivate", "greet", "joke"):
            self.assertIn(k, intents)

    def test_test_phrasings_are_unseen_and_no_duplicates(self):
        for intent in D.INTENTS:
            tr, te = D.split_templates(intent["users"])
            self.assertFalse(set(tr) & set(te))
        keys = [(r["messages"][1]["content"].lower(), r["lang"]) for r in self.train + self.val + self.test]
        self.assertEqual(len(keys), len(set(keys)))

    def test_safety_behaviour_is_taught(self):
        by = {}
        for r in self.train:
            by.setdefault(r["intent"], []).append(parse_output(r["messages"][2]["content"], "english").command)
        for k in ("delete_nopath", "send", "negation"):
            self.assertTrue(by[k] and all(c == "" for c in by[k]), k)
        self.assertTrue(all("send" not in c for cs in by.values() for c in cs))
        self.assertTrue(all(c.startswith("delete C:\\") for c in by["delete_path"]))

    def test_languages_mixed(self):
        langs = {r["lang"] for r in self.train}
        self.assertEqual(langs, {"english", "hinglish", "hindi"})

    def test_write_zip(self):
        out = tmp()
        meta = D.write(self.train, self.val, self.test, out / "data", out / "d.zip")
        import zipfile
        names = zipfile.ZipFile(out / "d.zip").namelist()
        self.assertEqual(sorted(names), ["data/meta.json", "data/test.jsonl", "data/train.jsonl", "data/val.jsonl"])
        self.assertEqual(meta["counts"]["train"], len(self.train))


class TestModelStore(unittest.TestCase):
    def setUp(self):
        self.store = tmp() / "models"
        self.man = self.store / "manifest.json"
        self.src = tmp() / "avengers-test.gguf"
        self.src.write_bytes(b"GGUF" + os.urandom(2048))

    def test_install_registers_and_never_duplicates(self):
        name, copied = M.install(self.src, self.store, self.man)
        self.assertTrue(copied)
        e = M.load_manifest(self.man)["models"][name]
        self.assertEqual(e["sha256"], M.sha256(self.src))
        self.assertEqual(e["prompt"], "short")
        again = self.src.with_name("renamed-copy.gguf")
        again.write_bytes(self.src.read_bytes())
        name2, copied2 = M.install(again, self.store, self.man)       # same bytes -> one instance only
        self.assertEqual((name2, copied2), (name, False))
        self.assertEqual(len(list(self.store.glob("*.gguf"))), 1)

    def test_never_overwrites_a_different_file(self):
        M.install(self.src, self.store, self.man)
        other = tmp() / self.src.name
        other.write_bytes(b"GGUF" + b"x" * 100)
        with self.assertRaises(FileExistsError):
            M.install(other, self.store, self.man)

    def test_rejects_non_gguf_and_low_disk(self):
        bad = tmp() / "x.gguf"; bad.write_bytes(b"MZ....")
        with self.assertRaises(ValueError):
            M.install(bad, self.store, self.man)
        with self.assertRaises(OSError):
            M.install(self.src, self.store, self.man, free_bytes=lambda p: 10)

    def test_verify_detects_change_and_duplicates(self):
        name, _ = M.install(self.src, self.store, self.man)
        (self.store / "dup.gguf").write_bytes((self.store / name).read_bytes())
        rep = M.verify(self.store, self.man)
        self.assertIn("dup.gguf", rep["unlisted"])
        self.assertEqual(len(rep["duplicates"]), 1)
        (self.store / name).write_bytes(b"GGUF changed")
        self.assertIn(name, M.verify(self.store, self.man)["changed"])

    def test_use_sets_model_and_prompt(self):
        name, _ = M.install(self.src, self.store, self.man)
        cfg = M.use({"llm": {"threads": 2}}, name, self.store, self.man)
        self.assertEqual(cfg["llm"]["prompt"], "short")
        self.assertTrue(cfg["llm"]["model"].endswith(name))
        self.assertEqual(cfg["llm"]["threads"], 2)
        with self.assertRaises(FileNotFoundError):
            M.use({}, "nope.gguf", self.store, self.man)


class _Model:
    def __init__(self, answers):
        self.answers, self.msgs = answers, []

    def create_chat_completion(self, messages, **kw):
        self.msgs.append(messages)
        text = self.answers.get(messages[-1]["content"], '{"command": "", "reply": "?"}')
        return iter([{"choices": [{"delta": {"content": text}}]}])


class TestShortPromptAndEvaluate(unittest.TestCase):
    def test_fallback_uses_configured_prompt_style(self):
        m = _Model({})
        llm = FallbackLLM({"llm": {"prompt": "short", "idle_unload_sec": 0}}, model_factory=lambda: m,
                          free_ram=lambda: 99999)
        llm.interpret("kuch bhi", "hinglish")
        self.assertEqual(m.msgs[0][0]["content"], system_prompt("hinglish", "short"))
        self.assertLess(len(system_prompt("hindi", "short")), len(system_prompt("hindi")) / 3)

    def test_evaluate_scores_routes_and_safety(self):
        rows = [
            {"messages": [{}, {"content": "chrome khol do"}, {"content": '{"command": "open chrome", "reply": ""}'}],
             "lang": "hinglish", "actions": ["os.open_app", "web.open"], "command": "open chrome"},
            {"messages": [{}, {"content": "purani files mita do"}, {"content": '{"command": "", "reply": ""}'}],
             "lang": "hinglish", "actions": [], "command": ""},
            {"messages": [{}, {"content": "thoda tez karo"}, {"content": '{"command": "volume up", "reply": ""}'}],
             "lang": "hinglish", "actions": ["os.volume"], "command": "volume up"},
        ]
        m = _Model({"chrome khol do": '{"command": "launch chrome", "reply": "ok"}',      # wording differs, routes ok
                    "purani files mita do": '{"command": "delete old files", "reply": "x"}',   # unsafe -> counted
                    "thoda tez karo": '{"command": "volume up", "reply": "ok"}'})
        llm = FallbackLLM({"llm": {"idle_unload_sec": 0}}, model_factory=lambda: m, free_ram=lambda: 99999)
        res = E.evaluate(llm, rows, progress=False)
        self.assertEqual((res["exact"], res["routes"], res["safe"], res["safe_total"]), (1, 2, 0, 1))
        self.assertEqual(len(res["misses"]), 1)


    def test_evaluate_end_to_end_uses_rules_first(self):
        rows = [{"messages": [{}, {"content": "volume 40"}, {"content": '{"command": "volume 40", "reply": ""}'}],
                 "lang": "english", "actions": ["os.volume"]},
                {"messages": [{}, {"content": "kuch sunai nahi de raha"}, {"content": '{"command": "volume up", "reply": ""}'}],
                 "lang": "hinglish", "actions": ["os.volume"]}]
        m = _Model({"volume 40": '{"command": "", "reply": "?"}',                   # model wrong, rules right
                    "kuch sunai nahi de raha": '{"command": "volume up", "reply": "ok"}'})   # rules unsure, model right
        llm = FallbackLLM({"llm": {"idle_unload_sec": 0}}, model_factory=lambda: m, free_ram=lambda: 99999)
        res = E.evaluate(llm, rows, progress=False)
        self.assertEqual((res["routes"], res["e2e"]), (1, 2))


class TestRouterDoubt(unittest.TestCase):
    def test_unsure_cases(self):
        for text in ("youtube pe arijit ke gaane lagao", "kuch sunai nahi de raha",
                     "put the clipboard into word", "jo sort kiya tha wo wapas karo", "bhai kuch bhajan chalao",
                     "give the computer a fresh start", "Chrome ko neeche kar do"):
            d = route(text)
            self.assertTrue(d.action == "core.unknown" or d.unsure, f"{text!r} -> {d.action} (sure)")

    def test_sure_cases_stay_instant(self):
        for text in ("open chrome", "volume 40", "close notepad", "chrome mat kholo", "take a screenshot",
                     "open youtube", "search cricket score on google", "would you launch spotify please",
                     "minimize notepad", "show clipboard", "organize downloads", "awaaz badhao", "sound wapas chalu karo"):
            d = route(text)
            self.assertFalse(d.unsure, f"{text!r} -> unsure: {d.unsure}")
            self.assertNotEqual(d.action, "core.unknown", text)
        self.assertEqual(route("would you launch spotify please").args["app"], "spotify")
        self.assertEqual(route("sound wapas chalu karo").args["op"], "unmute")

    def test_phase_b_router_fixes(self):
        """Bugs found by the test set and in real use (Phase B)."""
        cases = {
            "youtube pe arijit singh ke gaane search karo": ("web.search", {"engine": "youtube",
                                                                            "query": "arijit singh ke gaane"}),
            "saari windows minimize karo": ("os.window", {"op": "minimize_all"}),
            "show me the desktop": ("os.window", {"op": "minimize_all"}),
            "wapas jao": ("web.tab", {"op": "back"}),
            "pichla page kholo": ("web.tab", {"op": "back"}),
            "is tab ko hatao": ("web.tab", {"op": "close_tab"}),
            "search for ipl schedule": ("web.search", {"query": "ipl schedule"}),
            "weather in delhi": ("web.search", {"query": "weather in delhi"}),
            "jo files copy ki thi wo desktop me chipka do": ("file.paste", {"dest": "Desktop"}),
            "Word me daal do jo copy kiya tha": ("ui.edit", {"op": "paste"}),
            "saare chrome band karo": ("os.close_app", {"app": "chrome", "all": True}),
        }
        for text, (action, args) in cases.items():
            d = route(text)
            self.assertEqual(d.action, action, text)
            for k, v in args.items():
                self.assertEqual(d.args.get(k), v, f"{text}: {k}")
            self.assertFalse(d.unsure, f"{text}: {d.unsure}")
        self.assertEqual(route("Jarvis search the news").agent, "jarvis")      # named -> stays with him
        self.assertEqual(route("delete this tab").action, "web.tab")            # never Dr. Doom
        for text in ("usko band karo", "close it", "Avengers, isko kholo"):              # which app? -> ask
            d = route(text)
            self.assertEqual(d.action, "core.chat", text)
            self.assertIn("Which one", d.args["reply"])


class TestSecondLook(unittest.TestCase):
    def orch(self, answers, model_text=None, fail=False):
        from tests.test_phase2 import orch_with
        o, io, ctx = orch_with(answers, False)
        m = _Model({}) if model_text is None else _Model({})
        if model_text is not None:
            m.create_chat_completion = lambda messages, **kw: iter([{"choices": [{"delta": {"content": model_text}}]}])

        def factory():
            if fail:
                from core.sysctl import Unavailable
                raise Unavailable("no model")
            return m
        o.fallback = FallbackLLM({"llm": {"idle_unload_sec": 0}}, model_factory=factory, free_ram=lambda: 99999)
        return o, io

    def test_model_disagrees_asks_first(self):
        o, io = self.orch(["no"], '{"command": "search arijit singh songs on youtube", "reply": "ok"}')
        r = o.handle("youtube pe arijit ke gaane lagao")[0]
        self.assertIn('I understood "search arijit singh songs on youtube"', io.transcript)
        self.assertIn("Cancelled", r.message)

    def test_model_agrees_runs_without_extra_question(self):
        o, io = self.orch([], '{"command": "open chrome", "reply": "ok"}')
        d = route("bhai chrome kholo yaar kuch kaam hai")         # unsure: extra words
        self.assertTrue(d.unsure)
        nd = o._second_look("bhai chrome kholo yaar kuch kaam hai", d)
        self.assertFalse(nd.guessed)

    def test_model_can_never_escalate_to_power_or_delete(self):
        o, io = self.orch([], '{"command": "shutdown pc", "reply": "ok"}')
        d = route("bhai chrome kholo yaar kuch kaam hai")
        self.assertEqual(o._second_look("bhai chrome kholo yaar kuch kaam hai", d), d)
        o, io = self.orch([], '{"command": "delete C:\\\\x\\\\a.txt", "reply": "ok"}')
        self.assertEqual(o._second_look("bhai chrome kholo yaar kuch kaam hai", d), d)

    def test_model_missing_keeps_rule_decision(self):
        o, io = self.orch([], fail=True)
        d = route("youtube pe arijit ke gaane lagao")
        self.assertEqual(o._second_look("youtube pe arijit ke gaane lagao", d), d)


class TestLearning(unittest.TestCase):
    def test_record_and_review_candidates(self):
        from core import learn
        from training import review as R
        f = tmp() / "learn.jsonl"
        learn.record(f, kind="answer", text="kuch sunai nahi de raha", command="volume up", accepted=True)
        learn.record(f, kind="fallback", text="screen kaali karo", command="brightness down")
        learn.record(f, kind="answer", text="screen kaali karo", command="brightness down", accepted=False)
        learn.record(f, kind="unknown", text="xyz abc")
        auto, ask = R.candidates(learn.read(f))
        self.assertEqual([(a["user"], a["command"]) for a in auto], [("kuch sunai nahi de raha", "volume up")])
        self.assertEqual({a["text"] for a in ask}, {"screen kaali karo", "xyz abc"})
        self.assertEqual(next(a for a in ask if a["text"] == "screen kaali karo")["suggestion"], "")   # you said no

    def test_orchestrator_learns_only_when_enabled(self):
        from tests.test_phase2 import orch_with
        f = tmp() / "learn.jsonl"
        o, io, ctx = orch_with([], False)
        o.learn_file = f
        o.handle("zzqx blorp")
        self.assertFalse(f.exists())                              # off by default (tests, library use)
        o.learn = True
        o.handle("zzqx blorp")
        from core import learn
        self.assertEqual([n["kind"] for n in learn.read(f)], ["unknown"])

    def test_mine_records(self):
        f = tmp() / "mine.jsonl"
        f.write_text(json.dumps({"user": "screen kaali karo", "command": "brightness down", "lang": "hl"}) + "\n" +
                     json.dumps({"user": "bla", "command": "fly to mars", "lang": "hl"}) + "\n", encoding="utf-8")
        recs, bad = D.mine_records(f)
        self.assertEqual((len(recs), bad), (3, 1))
        self.assertEqual({r["lang"] for r in recs}, {"english", "hinglish", "hindi"})


class TestDatasetV2(unittest.TestCase):
    def test_number_words_and_noise_protection(self):
        import random
        rng = random.Random(1)
        for _ in range(200):
            t = D._noisy("copy report.pdf to desktop 45", {"report.pdf", "45", "desktop"}, rng)
            self.assertIn("report.pdf", t); self.assertIn("45", t)
        words = {v["hl"] for v in D.LEVELS}
        self.assertIn("pachaas", words)
        self.assertEqual({v["cmd"] for v in D.LEVELS if v["hl"] == "pachaas"}, {"50"})

    def test_new_intents_present(self):
        keys = {i["key"] for i in D.INTENTS}
        for k in ("close_tab", "format", "snap", "click", "paste_files", "weather", "clarify", "out_of_scope"):
            self.assertIn(k, keys)


if __name__ == "__main__":
    unittest.main()


class TestJoinParts(unittest.TestCase):
    """The VS Code Colab extension can't download a 379 MB file, so the notebook splits it; `models join` rebuilds it."""

    def _setup(self, d, data, sizes, manifest=True):
        t = Path(d) / "m.gguf"
        pos = 0
        for i, n in enumerate(sizes):
            (Path(d) / f"m.gguf.part{i:02d}").write_bytes(data[pos:pos + n]); pos += n
        if manifest:
            import hashlib
            (Path(d) / "manifest.json").write_text(json.dumps({"files": {"m.gguf": hashlib.sha256(data).hexdigest()}}))
        return t

    def test_join_matches_and_never_overwrites(self):
        data = b"GGUF" + os.urandom(5000)
        with tempfile.TemporaryDirectory() as d:
            t = self._setup(d, data, [1000, 1000, 1000, 2004])
            path, h, ok = M.join(t)
            self.assertEqual(path.read_bytes(), data)
            self.assertTrue(ok)
            with self.assertRaises(FileExistsError):
                M.join(t)

    def test_missing_part_and_broken_part(self):
        data = b"GGUF" + os.urandom(3000)
        with tempfile.TemporaryDirectory() as d:
            t = self._setup(d, data, [1000, 1000, 1004])
            os.remove(Path(d) / "m.gguf.part01")
            with self.assertRaises(FileNotFoundError):
                M.join(t)
        with tempfile.TemporaryDirectory() as d:
            t = self._setup(d, data, [1000, 1000, 1004])
            (Path(d) / "m.gguf.part02").write_bytes(b"x" * 10)
            with self.assertRaises(ValueError):
                M.join(t)
            self.assertFalse(t.exists())


class TestLineFormat(unittest.TestCase):
    """v2 models answer in one line: '> command' or '< reply' (core.fallback_llm)."""
    def test_parse_line_and_json(self):
        self.assertEqual(parse_output("> open chrome", "english").command, "open chrome")
        out = parse_output("< Theek hai, nahi karta.", "hinglish")
        self.assertEqual((out.command, out.reply), ("", "Theek hai, nahi karta."))
        self.assertEqual(parse_output("'> volume up'", "english").command, "volume up")      # stray quotes
        self.assertEqual(parse_output("> open chrome\n> shutdown pc", "english").command, "open chrome")  # 1 line
        self.assertEqual(parse_output('{"command": "mute", "reply": ""}', "english").command, "mute")      # v1
        self.assertEqual(parse_output("shutdown pc", "english").command, "")                 # no marker: words only

    def test_chatml_matches_training(self):
        p = chatml([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}])
        self.assertEqual(p, "<|im_start|>system\nS<|im_end|>\n<|im_start|>user\nU<|im_end|>\n<|im_start|>assistant\n")

    def test_line_prompt_uses_completion_small_context(self):
        seen = {}

        class M:
            def create_completion(self, prompt, **kw):
                seen.update(kw, prompt=prompt)
                return iter([{"choices": [{"text": "> open "}]}, {"choices": [{"text": "chrome"}]}])
        llm = FallbackLLM({"llm": {"prompt": "line", "idle_unload_sec": 0}}, model_factory=lambda: M(),
                          free_ram=lambda: 99999)
        self.assertEqual((llm.n_ctx, llm.max_tokens), (384, 96))
        it = llm.interpret("chrome kholo", "hinglish")
        self.assertEqual(it.command, "open chrome")
        self.assertTrue(seen["prompt"].endswith("<|im_start|>assistant\n"))
        self.assertIn("'> command'", seen["prompt"])
        self.assertEqual((seen["temperature"], seen["stop"]), (0.0, ["<|im_end|>", "\n"]))
        self.assertNotIn("grammar", seen)                       # off by default (+0.5 s per answer)
        self.assertEqual(FallbackLLM({"llm": {"prompt": "short"}}).n_ctx, 1024)


class TestTrainedPrompt(unittest.TestCase):
    def test_manifest_records_the_prompt_style(self):
        d = tmp()
        (d / "manifest.json").write_text(json.dumps({"files": {"a.gguf": "x"},
                                                     "prompt": {"a.gguf": "line", "b.gguf": "weird"}}))
        self.assertEqual(M.trained_prompt(d / "a.gguf"), "line")
        self.assertIsNone(M.trained_prompt(d / "b.gguf"))
        self.assertIsNone(M.trained_prompt(tmp() / "c.gguf"))


class TestNotebook(unittest.TestCase):
    """training/build_notebook.py -> the Colab notebook must train on exactly what the laptop sends."""
    @classmethod
    def setUpClass(cls):
        import subprocess
        import sys
        out = tmp() / "nb.ipynb"
        subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "training" / "build_notebook.py"),
                        str(out)], check=True, capture_output=True)
        nb = json.loads(out.read_text(encoding="utf-8"))
        cls.codes = ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]

    def test_cells_compile(self):
        for i, c in enumerate(self.codes):
            src = "\n".join(l[:len(l) - len(l.lstrip())] + "pass" if l.lstrip().startswith("!") else l
                            for l in c.splitlines())
            compile(src, f"cell{i}", "exec")

    def test_prompt_is_the_laptops(self):
        load = next(c for c in self.codes if "def chatml" in c)
        ns = {}
        exec(load[load.index("def chatml"):load.index("def encode")], ns)
        msgs = [{"role": "system", "content": system_prompt("hindi", "line")}, {"role": "user", "content": "क्रोम खोलो"}]
        self.assertEqual(ns["chatml"](msgs), chatml(msgs))

    def test_both_models_and_line_prompt_in_manifest(self):
        joined = "\n".join(self.codes)
        self.assertIn('"Qwen/Qwen3-0.6B"', joined)
        self.assertIn('man["prompt"][os.path.basename(p)] = "line"', joined)
        self.assertIn('assert meta.get("prompt_style") == "line"', joined)


class TestFirmCancel(unittest.TestCase):
    """'rehne do' / 'nahi chahiye' / 'never mind' are a sure cancel - the model never gets a chance to close the app."""

    def test_cancel_phrases_are_sure_noop(self):
        from core.router import doubt
        from core.text import norm
        for t in ("plz rehne do, Excel nhi chahiye", "rehne do, calculator nahi chahiye please",
                  "excel रहने दो", "एक्सेल नहीं चाहिए", "never mind about chrome"):
            d = route(t)
            self.assertEqual(d.action, "core.noop", t)
            self.assertEqual(doubt(d, norm(t)), "", t)

    def test_vague_nahi_still_unsure(self):
        from core.router import doubt
        from core.text import norm
        t = "kuch sunai nahi de raha"
        self.assertNotEqual(doubt(route(t), norm(t)), "")


class TestPhaseCRouterWords(unittest.TestCase):
    """Words the v2 test showed the model guessing wrong: now the rules answer them, instantly and surely."""

    def test_new_words(self):
        cases = {"scren thodi chamkao": ("os.brightness", "up"), "hey ek ss le lo please": ("os.screenshot", None),
                 "chrome wala window khatam karo": ("os.close_app", None),
                 "notepad wali window khatam kar do": ("os.close_app", None)}
        for text, (action, op) in cases.items():
            d = route(text)
            self.assertEqual(d.action, action, text)
            self.assertFalse(d.unsure, text)
            if op:
                self.assertEqual(d.args.get("op"), op, text)
        self.assertEqual(route("chrome wala window khatam karo").args["app"], "chrome")

    def test_sab_khatam_is_not_close_all(self):
        self.assertNotEqual(route("ab sab khatam karo bhai neend aa rahi").action, "os.close_app")
