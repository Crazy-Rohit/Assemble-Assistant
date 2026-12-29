import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from agents import build_agents
from core import config, draft, netguard, onboarding, power, router, safety, startup
from core.io import ScriptedIO
from core.orchestrator import Orchestrator
from core.types import Context

CFG = {"version": 1, "wake_word": "avengers assemble", "language": "hinglish", "talk_language": "english", "hardware": {},
       "hardware_confirmed": True, "top_apps": [], "browser_profiles": [], "mode": "offline",
       "permission_level": "balanced", "startup_delay_sec": 10}


# Real deletions (temp files only) run only when you opt in: set AVENGERS_LIVE_TESTS=1
LIVE = unittest.skipUnless(os.environ.get("AVENGERS_LIVE_TESTS") == "1",
                           "set AVENGERS_LIVE_TESTS=1 to run real-delete tests")


def make(answers=(), live=False, level="balanced", **power_opts):
    """Orchestrator wired to FAKE OS/UI/browser backends: nothing real is ever clicked, typed or launched."""
    from agents.iron_man import IronMan
    from agents.spider_man import SpiderMan
    from agents.thor import Thor
    from tests.fakes import FakeKeys, FakeLevel, FakeShots, FakeUI, FakeWin
    io = ScriptedIO(answers)
    opts = {"sleep": lambda s: None, "console": lambda: False, "windows": lambda: [], **power_opts}
    ctx = Context(io=io, cfg={**CFG, "permission_level": level}, live=live,
                  gate=draft.DraftGate(draft.SimulatedBackend(io.say)), power_opts=opts, abort_event=threading.Event())
    agents = build_agents(
        thor=Thor(FakeUI()),
        iron_man=IronMan(win=FakeWin(), audio=FakeLevel(), display=FakeLevel(), shots=FakeShots(),
                         index_path=Path(tempfile.mkdtemp()) / "idx.json", starter=lambda t: None,
                         reg_reader=lambda: [], start_dirs=[]),
        spider_man=SpiderMan(win=FakeWin(), keys=FakeKeys(), detector=lambda: [], default_progid="",
                             launcher=lambda a: None, sleep=lambda s: None))
    return Orchestrator(ctx, agents), io, ctx


class TestRouter(unittest.TestCase):
    def check(self, text, agent, action):
        d = router.route(text)
        self.assertEqual((d.agent, d.action), (agent, action), text)

    def test_auto_intent_no_name(self):
        for t, a, act in [
            ("downloads clean karo", "hulk", "file.organize"),
            ("PC shutdown kar do", "avengers", "power.shutdown"),
            ("pc band kar do", "avengers", "power.shutdown"),
            ("restart the laptop", "avengers", "power.restart"),
            ("sleep", "avengers", "power.sleep"),
            ("volume badhao", "iron_man", "os.volume"),
            ("take a screenshot", "iron_man", "os.screenshot"),
            ("open notepad", "iron_man", "os.open_app"),
            ("open chrome", "spider_man", "web.open"),
            ("cpu aur ram kitna use ho raha hai", "vision", "sys.status"),
            ("battery status", "vision", "sys.status"),
            ('type "hello" in vs code chat', "thor", "ui.type_draft"),
            ("search for python tutorials", "spider_man", "web.search"),   # J.A.R.V.I.S. search not built yet
            ("remind me every morning", "strange", "memory.routine"),
            ("check my privacy settings", "captain", "safety.check"),
            ('delete "C:\\Temp\\a.txt"', "doom", "delete.files"),
        ]:
            self.check(t, a, act)

    def test_aliases(self):
        for t, a in [("Iron Man, volume up", "iron_man"), ("Stark volume up", "iron_man"),
                     ("Spidey open youtube", "spider_man"), ("Peter, open a tab", "spider_man"),
                     ("Hey Doctor Strange remind me", "strange"), ("Strange remember this", "strange"),
                     ("Caps check my privacy", "captain"), ("Captain America, firewall", "captain"),
                     ("Victor delete 'C:\\x'", "doom"), ("Dr. Doom delete C:\\x\\y.txt", "doom"),
                     ("Hulk clean downloads", "hulk"), ("Friday search the news", "jarvis"), ("Jarvis search the news", "jarvis"),
                     ("J.A.R.V.I.S. search the news", "jarvis"),
                     ("Vision cpu usage", "vision"), ("Thor type: hi in word", "thor")]:
            self.assertEqual(router.route(t).agent, a, t)

    def test_names_only_count_at_start(self):
        self.assertEqual(router.route("open the peter folder").agent, "iron_man")

    def test_power_is_avengers_only_even_if_named(self):
        d = router.route("Iron Man, shutdown the PC")
        self.assertEqual((d.agent, d.action), ("avengers", "power.shutdown"))
        self.assertIn("Avengers-only", d.note)

    def test_delete_is_doom_only_even_if_named(self):
        d = router.route("Hulk delete C:\\x\\a.txt")
        self.assertEqual((d.agent, d.action), ("doom", "delete.files"))

    def test_danger_beats_other_intents(self):
        self.assertEqual(router.route("delete the screenshot C:\\a.png").action, "delete.files")

    def test_combined_danger_refused(self):
        self.assertEqual(router.route("delete C:\\a.txt and shutdown").action, "core.refuse")

    def test_negation_never_acts(self):
        for t in ["don't shutdown", "shutdown mat karo", "cancel shutdown", "stop", "do not delete C:\\a.txt"]:
            self.assertEqual(router.route(t).action, "core.noop", t)

    def test_unknown(self):
        self.assertEqual(router.route("blorp zzz").action, "core.unknown")

    def test_wake_word(self):
        self.assertEqual(router.route("Avengers, assemble.").action, "core.assemble")   # Phase 6: cinematic
        d = router.route("avengers assemble volume badhao", "avengers assemble")
        self.assertEqual(d.action, "os.volume")

    def test_paths_keep_case(self):
        d = router.route('delete "C:\\Users\\Me\\Old Stuff\\File.TXT" permanently')
        self.assertEqual(d.args["paths"], ["C:\\Users\\Me\\Old Stuff\\File.TXT"])
        self.assertTrue(d.args["permanent"])


class TestSafetyGuards(unittest.TestCase):
    def test_ownership(self):
        with self.assertRaises(safety.SafetyViolation):
            safety.authorize("iron_man", "power.shutdown", ("os.",))
        with self.assertRaises(safety.SafetyViolation):
            safety.authorize("hulk", "delete.files", ("file.",))
        with self.assertRaises(safety.SafetyViolation):
            safety.authorize("hulk", "os.volume", ("file.",))
        safety.authorize("avengers", "power.sleep", ("core.", "power."))
        safety.authorize("doom", "delete.files", ("delete.",))

    def test_send_is_gated(self):
        with self.assertRaises(safety.SafetyViolation):
            safety.authorize("thor", "ui.send", ("ui.",))

    def test_orchestrator_routes_violation_through_avengers(self):
        orch, io, _ = make()
        from core.types import Decision
        r = orch._dispatch(Decision("iron_man", "power.shutdown"))
        self.assertFalse(r.ok)
        self.assertIn("Avengers Assemble!", io.transcript)
        self.assertIn("Iron Man reported a problem", r.message)

    def test_protected_paths(self):
        home = os.path.expanduser("~")
        win = os.environ.get("SystemRoot", "C:\\Windows")
        for p in ["C:\\", win, win + "\\System32\\cmd.exe", "C:\\Program Files", home,
                  os.path.join(home, "Downloads"), os.path.join(home, "Desktop"), "C:\\Users", str(safety.ROOT),
                  str(safety.ROOT / "core"), "C:\\Windows\\..\\Windows", "\\\\server\\share"]:
            self.assertIsNotNone(safety.protected_reason(p), p)
        self.assertIsNone(safety.protected_reason(os.path.join(home, "Downloads", "old.zip")))

    def test_risk_levels(self):
        self.assertFalse(safety.needs_generic_confirm("file.organize", "balanced"))  # Hulk's own mandatory gate
        self.assertEqual(safety.risk_of("file.rename"), safety.HIGH)
        self.assertTrue(safety.needs_generic_confirm("os.close_app", "balanced"))
        self.assertFalse(safety.needs_generic_confirm("os.volume", "balanced"))
        self.assertTrue(safety.needs_generic_confirm("os.volume", "strict"))
        self.assertFalse(safety.needs_generic_confirm("os.volume", "trusted"))
        for lvl in config.LEVELS:  # HIGH never skipped nor double-prompted: own gate handles it
            self.assertEqual(safety.risk_of("power.shutdown"), safety.HIGH)


class TestPower(unittest.TestCase):
    def test_no_confirmation_means_nothing_happens(self):
        for ans in ([], ["no"], [""], ["shutdown"], ["sure why not"]):
            orch, io, _ = make(ans, live=True, executor=lambda k: self.fail("executed!"))
            orch.handle("shutdown")
            self.assertIn("cancelled", io.transcript.lower())

    def test_confirmed_countdown_runs_dry(self):
        orch, io, _ = make(["confirm"])
        r = orch.handle("PC shutdown kar do")[0]
        self.assertIn("[DRY-RUN]", r.message)
        self.assertIn("5...", io.transcript); self.assertIn("1...", io.transcript)

    def test_live_executes_exactly_once_after_countdown(self):
        calls = []
        orch, io, _ = make(["haan"], live=True, executor=calls.append)
        orch.handle("restart"); self.assertEqual(calls, ["restart"])

    def test_abort_during_countdown(self):
        for t in (0, 2.5):
            calls = []
            orch, io, _ = make(["confirm"], live=True, executor=calls.append, abort_after=t)
            r = orch.handle("shutdown")[0]
            self.assertIn("ABORTED", r.message); self.assertEqual(calls, [])

    def test_abort_event_from_voice_layer(self):
        calls = []
        orch, io, ctx = make(["confirm"], live=True, executor=calls.append)
        ctx.abort_event.set()
        self.assertIn("ABORTED", orch.handle("sleep")[0].message); self.assertEqual(calls, [])

    def test_keyboard_interrupt_aborts(self):
        def boom(s): raise KeyboardInterrupt
        calls = []
        orch, io, _ = make(["confirm"], live=True, executor=calls.append, sleep=boom)
        self.assertIn("ABORTED", orch.handle("shutdown")[0].message); self.assertEqual(calls, [])

    def test_unsaved_work_requires_stricter_phrase(self):
        wins = lambda: [("winword.exe", "Report - Word")]
        calls = []
        orch, io, _ = make(["confirm"], live=True, executor=calls.append, windows=wins)
        orch.handle("shutdown")
        self.assertIn("possibly unsaved", io.transcript); self.assertEqual(calls, [])
        orch, io, _ = make(["confirm anyway"], live=True, executor=calls.append, windows=wins)
        orch.handle("shutdown"); self.assertEqual(calls, ["shutdown"])

    def test_dirty_title_detected(self):
        risky, _, unk = power.assess([("someapp.exe", "notes.txt *")])
        self.assertEqual(len(risky), 1)

    def test_unknown_window_state_fails_closed(self):
        calls = []
        orch, io, _ = make(["confirm"], live=True, executor=calls.append, windows=lambda: None)
        orch.handle("shutdown"); self.assertEqual(calls, [])

    def test_power_only_via_avengers_in_orchestrator(self):
        orch, io, _ = make(["confirm"], abort_after=0)
        orch.handle("Iron Man shutdown pc")
        self.assertIn("Avengers-only", io.transcript)
        self.assertIn("Avengers Assemble!", io.transcript)


class TestDraftFirst(unittest.TestCase):
    def test_type_then_wait_then_send(self):
        orch, io, ctx = make()
        orch.handle('type "Hello Claude" in vs code chat')
        self.assertIn("NOT sent", io.transcript); self.assertNotIn("pressed Enter", io.transcript)
        self.assertTrue(ctx.gate.has_pending)
        orch.handle("Bhej do")
        self.assertEqual(io.transcript.count("pressed Enter"), 1)
        orch.handle("send")  # nothing pending now
        self.assertEqual(io.transcript.count("pressed Enter"), 1)

    def test_not_exact_phrases_do_not_send(self):
        orch, io, ctx = make()
        orch.handle('type "x" in word')
        for t in ["don't send", "send me the report", "do not send it", "sending", "yes"]:
            orch.handle(t)
            self.assertNotIn("pressed Enter", io.transcript, t)

    def test_other_command_drops_pending_draft(self):
        orch, io, ctx = make()
        orch.handle('type "x" in vs code chat'); orch.handle("volume badhao")
        self.assertFalse(ctx.gate.has_pending)
        orch.handle("send"); self.assertNotIn("pressed Enter", io.transcript)

    def test_discard_and_redraft_requires_new_send(self):
        orch, io, ctx = make()
        orch.handle('type "a" in word'); orch.handle("discard"); orch.handle("send")
        self.assertNotIn("pressed Enter", io.transcript)

    def test_ttl_expiry(self):
        t = [0.0]
        g = draft.DraftGate(draft.SimulatedBackend(lambda s: None), ttl=10, clock=lambda: t[0])
        g.stage("w", "hi"); t[0] = 11
        self.assertFalse(g.has_pending); self.assertIn("Nothing is drafted", g.confirm("send").message)

    def test_empty_draft_rejected(self):
        g = draft.DraftGate(draft.SimulatedBackend(lambda s: None))
        self.assertFalse(g.stage("w", "  ").ok)


class TestDoom(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="avg_")
        self.f = os.path.join(self.d, "junk.txt"); Path(self.f).write_text("x")

    def test_no_confirm_no_delete_ever(self):
        for ans in ([], [""], ["no"], ["delete"], ["maybe"]):
            orch, io, _ = make(ans, live=True)
            orch.handle(f'delete "{self.f}"')
            self.assertTrue(os.path.exists(self.f))

    def test_dry_run_confirmed_keeps_file(self):
        orch, io, _ = make(["confirm"])
        r = orch.handle(f'delete "{self.f}"')[0]
        self.assertIn("[DRY-RUN]", r.message); self.assertTrue(os.path.exists(self.f))
        self.assertIn("Doom awaits your decree.", io.transcript)

    @LIVE
    def test_live_goes_to_recycle_bin_not_permanent(self):
        orch, io, _ = make(["confirm"], live=True)
        r = orch.handle(f'delete "{self.f}"')[0]
        self.assertTrue(r.ok, r.message); self.assertFalse(os.path.exists(self.f))
        self.assertIn("Recycle Bin", r.message)

    def test_permanent_needs_second_phrase(self):
        orch, io, _ = make(["confirm", "yes"], live=True)
        orch.handle(f'delete "{self.f}" permanently'); self.assertTrue(os.path.exists(self.f))

    @LIVE
    def test_permanent_with_phrase_really_deletes(self):
        orch, io, _ = make(["confirm", "delete permanently"], live=True)
        orch.handle(f'delete "{self.f}" permanently'); self.assertFalse(os.path.exists(self.f))

    def test_protected_refused_before_any_prompt(self):
        orch, io, _ = make(["confirm"], live=True)
        r = orch.handle("delete C:\\Windows\\System32")[0]
        self.assertFalse(r.ok); self.assertIn("REFUSED", io.transcript)
        self.assertNotIn("Type 'confirm'", io.transcript)

    def test_relative_path_refused(self):
        orch, io, _ = make(["confirm"], live=True)
        self.assertFalse(orch.handle('delete "..\\..\\x.txt"')[0].ok)

    def test_hulk_cannot_delete(self):
        self.assertFalse(any(a.startswith("delete.") for a in build_agents()["hulk"].prefixes))

    def tearDown(self):
        import shutil; shutil.rmtree(self.d, ignore_errors=True)


class TestStartup(unittest.TestCase):
    def test_generated_xml_is_logon_only(self):
        for d in (5, 7, 10):
            self.assertEqual(startup.validate_task_xml(startup.build_task_xml(d, "PC\\me")), [])

    def test_delay_bounds(self):
        for d in (0, 4, 11):
            with self.assertRaises(ValueError): startup.build_task_xml(d)
            with self.assertRaises(ValueError): startup.build_startup_cmd(d)

    def test_validator_catches_violations(self):
        good = startup.build_task_xml(10, "PC\\me")
        for bad in [good.replace("LogonTrigger", "BootTrigger"),
                    good.replace("PT10S", "PT0S"), good.replace("InteractiveToken", "Password"),
                    good.replace("PC\\me", "SYSTEM"), good.replace("LeastPrivilege", "HighestAvailable")]:
            self.assertTrue(startup.validate_task_xml(bad))

    def test_startup_cmd_waits_then_launches(self):
        c = startup.build_startup_cmd(10)
        self.assertLess(c.index("timeout /t 10"), c.index("--startup"))


class TestOnboardingAndConfig(unittest.TestCase):
    SCAN = staticmethod(lambda: {"cpu": "i3", "ram_total_gb": 8})
    PROF = staticmethod(lambda: [{"dir": "Default", "name": "Rohit"}, {"dir": "Profile 1", "name": "Work"}])

    def wiz(self, answers):
        return onboarding.run_wizard(ScriptedIO(answers), self.SCAN, self.PROF)

    def test_six_questions_saved_and_reloaded(self):
        cfg = self.wiz(["jarvis wake", "hindi", "yes", "Chrome, Word, VS Code", "1,2", "hybrid", "strict"])
        self.assertEqual((cfg["wake_word"], cfg["language"], cfg["mode"], cfg["permission_level"]),
                         ("jarvis wake", "hindi", "hybrid", "strict"))
        self.assertEqual(cfg["top_apps"], ["Chrome", "Word", "VS Code"]); self.assertEqual(len(cfg["browser_profiles"]), 2)
        p = Path(tempfile.mkdtemp()) / "m" / "config.json"
        config.save(cfg, p); self.assertEqual(config.load(p), cfg)

    def test_defaults_are_safest(self):
        cfg = self.wiz([""] * 7)
        self.assertEqual((cfg["mode"], cfg["permission_level"], cfg["startup_delay_sec"]), ("offline", "balanced", 10))

    def test_invalid_answers_reasked(self):
        io = ScriptedIO(["", "klingon", "english", "yes", "C:\\evil & calc", "chrome", "all", "cloud", "offline", "root", "strict"])
        cfg = onboarding.run_wizard(io, self.SCAN, self.PROF)
        self.assertEqual((cfg["language"], cfg["top_apps"], cfg["mode"], cfg["permission_level"]),
                         ("english", ["chrome"], "offline", "strict"))

    def test_abort_saves_nothing(self):
        with self.assertRaises(onboarding.WizardAborted):
            self.wiz(["avengers assemble", "english"])

    def test_corrupt_config_rejected(self):
        p = Path(tempfile.mkdtemp()) / "c.json"; p.write_text("{not json")
        with self.assertRaises(config.ConfigError): config.load(p)
        bad = {**CFG, "startup_delay_sec": 0}
        with self.assertRaises(config.ConfigError): config.save(bad, p)


class TestNetguard(unittest.TestCase):
    def test_offline_blocks_everything_remote(self):
        import socket
        netguard.install("offline")
        for target in [("8.8.8.8", 53), ("example.com", 80)]:
            with self.assertRaises(netguard.NetworkBlocked): socket.create_connection(target, timeout=1)
        with self.assertRaises(netguard.NetworkBlocked):
            with netguard.allow_online("test"): pass
        s = socket.socket(); s.settimeout(1)
        self.assertNotEqual(s.connect_ex(("127.0.0.1", 9)), None)  # loopback allowed (refused, not blocked)
        s.close()

    def test_hybrid_needs_explicit_scope(self):
        import socket
        netguard.install("hybrid")
        try:
            with self.assertRaises(netguard.NetworkBlocked): socket.getaddrinfo("example.com", 80)
            with netguard.allow_online("x"): netguard._check("1.1.1.1")
            with self.assertRaises(netguard.NetworkBlocked): netguard._check("1.1.1.1")
        finally:
            netguard.install("offline")


class TestErrorsAndFormat(unittest.TestCase):
    def test_catchphrase_plan_result_format(self):
        orch, io, _ = make()
        orch.handle("Iron Man volume badhao")
        self.assertIn("I'm Iron Man. ->", io.transcript); self.assertIn("\n-> ", "\n".join(io.out))

    def test_agent_crash_routes_via_avengers(self):
        orch, io, _ = make()
        def boom(d, c): raise RuntimeError("kaboom")
        orch.agents["iron_man"].execute = boom
        r = orch.handle("volume up")[0]
        self.assertFalse(r.ok); self.assertIn("kaboom", r.message); self.assertIn("Avengers Assemble!", io.transcript)

    def test_agent_failure_result_routes_via_avengers(self):
        orch, io, _ = make(["yes"])
        r = orch.handle("clean the folder 'C:\\nope'")[0]
        self.assertFalse(r.ok)
        self.assertIn("Avengers Assemble!", io.transcript)

    def test_strict_level_asks_before_routine_actions(self):
        orch, io, _ = make(["no"], level="strict")
        self.assertIn("Cancelled", orch.handle("volume up")[0].message)


if __name__ == "__main__":
    unittest.main()
