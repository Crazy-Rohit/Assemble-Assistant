"""Phase 2: universal apps, multi-browser, generic UI automation, Hulk file ops. All backends are FAKES -
nothing real is launched, clicked, typed, or changed outside temporary folders."""
import json
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from pathlib import Path

from agents import build_agents
from agents.hulk import Hulk
from agents.iron_man import IronMan
from agents.spider_man import SpiderMan
from agents.thor import Thor
from core import apps_index, browsers as B, draft, fileops, router, safety, winapi
from core.io import ScriptedIO
from core.orchestrator import Orchestrator
from core.sysctl import Unavailable
from core.types import Context
from core.ui_auto import UIController, UIDraftBackend
from tests.fakes import (CHROME, EXPLORER, LOGIN, NOTEPAD, TERMINAL, VSCODE, WORD, FakeKeys, FakeLevel, FakeShots, FakeUI,
                         FakeWin, el)

CFG = {"version": 1, "wake_word": "avengers assemble", "language": "hinglish", "talk_language": "english", "hardware": {},
       "hardware_confirmed": True, "top_apps": [], "browser_profiles": [], "mode": "hybrid",
       "permission_level": "trusted", "startup_delay_sec": 10}


def tmpdir():
    return Path(tempfile.mkdtemp(prefix="avg2_"))


def orch_with(answers=(), live=False, mode="hybrid", gate_backend=None, **agents):
    io = ScriptedIO(answers)
    ctx = Context(io=io, cfg={**CFG, "mode": mode}, live=live,
                  gate=draft.DraftGate(gate_backend or draft.SimulatedBackend(io.say)),
                  power_opts={"sleep": lambda s: None, "console": lambda: False, "windows": lambda: []},
                  abort_event=threading.Event())
    return Orchestrator(ctx, build_agents(**agents)), io, ctx


# ====================================================================== app index
class TestAppIndex(unittest.TestCase):
    def setUp(self):
        self.sm = tmpdir()
        (self.sm / "Office").mkdir()
        for n in ("Visual Studio Code.lnk", "Office/Word.lnk", "Uninstall Foo.lnk", "Photo Editor.lnk",
                  "Photo Viewer.lnk", "Spotify.lnk", "Site.url"):
            (self.sm / n).write_text("")
        self.reg = lambda: [("WINWORD.EXE", r"C:\Office\WINWORD.EXE"), ("notes.txt", r"C:\x\notes.txt"),
                            ("zoom.exe", r"C:\Zoom\zoom.exe")]
        self.idx = apps_index.build([VSCODE, EXPLORER], [self.sm], self.reg)

    def test_sources_and_filters(self):
        names = {a["name"]: a["source"] for a in self.idx["apps"]}
        self.assertEqual(names["Visual Studio Code"], "startmenu")
        self.assertEqual(names["Word"], "startmenu")
        self.assertEqual(names["zoom"], "apppaths")
        self.assertEqual(names["notepad"], "builtin")
        self.assertEqual(names["code"], "running")
        self.assertNotIn("Uninstall Foo", names)          # junk shortcuts skipped
        self.assertNotIn("Site", names)                   # .url web links are not apps
        self.assertNotIn("notes", names)                  # App Paths entries must be .exe
        self.assertNotIn("explorer", names)               # shell isn't an "app" entry

    def test_resolve_any_app_by_spoken_name(self):
        for q, want in [("vs code", "Visual Studio Code"), ("word", "Word"), ("spotify", "Spotify"),
                        ("zoom", "zoom"), ("notepad", "notepad"), ("calc", "calculator"),
                        ("spotfy", "Spotify")]:  # typo -> fuzzy
            self.assertEqual(apps_index.resolve(self.idx, q)[0]["name"], want, q)
        self.assertEqual(apps_index.resolve(self.idx, "nonexistent thing"), [])

    def test_ambiguity_detected(self):
        self.assertTrue(apps_index.is_ambiguous(apps_index.resolve(self.idx, "photo")))
        self.assertFalse(apps_index.is_ambiguous(apps_index.resolve(self.idx, "spotify")))

    def test_save_load_and_staleness(self):
        p = tmpdir() / "apps_index.json"
        apps_index.save(self.idx, p)
        self.assertEqual(apps_index.load(p)["apps"], self.idx["apps"])
        self.assertFalse(apps_index.is_stale(apps_index.load(p)))
        self.assertTrue(apps_index.is_stale({**self.idx, "built": time.time() - 2 * 86400}))
        p.write_text("{broken"); self.assertIsNone(apps_index.load(p))

    def test_launch_never_uses_raw_user_text(self):
        started = []
        apps_index.launch(apps_index.resolve(self.idx, "spotify")[0], started.append)
        self.assertTrue(started[0].endswith("Spotify.lnk"))

    def test_match_windows(self):
        wins = [NOTEPAD, WORD, VSCODE, CHROME]
        self.assertEqual(apps_index.match_windows("vs code", wins), [VSCODE])
        self.assertEqual(apps_index.match_windows("word", wins), [WORD])
        self.assertEqual(apps_index.match_windows("excel", wins), [])


# ====================================================================== Iron Man
class TestIronMan(unittest.TestCase):
    def make(self, answers=(), live=True, windows=None):
        sm = tmpdir(); (sm / "Spotify.lnk").write_text("")
        (sm / "Photo Editor.lnk").write_text(""); (sm / "Photo Viewer.lnk").write_text("")
        self.win, self.audio, self.disp, self.shots = FakeWin(windows), FakeLevel(50), FakeLevel(30), FakeShots()
        self.started = []
        iron = IronMan(win=self.win, audio=self.audio, display=self.disp, shots=self.shots,
                       index_path=tmpdir() / "idx.json", starter=self.started.append,
                       reg_reader=lambda: [], start_dirs=[sm])
        return orch_with(answers, live, iron_man=iron)

    def test_open_any_installed_app(self):
        o, io, _ = self.make()
        o.handle("open spotify")
        self.assertTrue(self.started and self.started[0].endswith("Spotify.lnk"))

    def test_minimize_all_windows_keeps_avengers_console(self):
        o, io, _ = self.make()
        r = o.handle("saari windows minimize karo")[0]
        self.assertTrue(r.ok, r.message)
        hw = [c[1] for c in self.win.calls if c[0] == "show"]
        self.assertIn(NOTEPAD.hwnd, hw)
        self.assertNotIn(TERMINAL.hwnd, hw)                      # Avengers' own console window stays
        o, io, _ = self.make(live=False)
        o.handle("show me the desktop")
        self.assertEqual([c for c in self.win.calls if c[0] == "show"], [])      # dry-run touches nothing

    def test_open_running_app_focuses_instead(self):
        o, io, _ = self.make()
        o.handle("notepad kholo")
        self.assertEqual(self.started, []); self.assertIn(("focus", NOTEPAD.hwnd), self.win.calls)

    def test_ambiguous_app_asks(self):
        o, io, _ = self.make(["2"])
        o.handle("open photo")
        self.assertTrue(self.started[0].endswith("Photo Viewer.lnk"))
        o, io, _ = self.make([""])
        o.handle("open photo"); self.assertEqual(self.started, [])

    def test_unknown_app_routes_failure_to_avengers(self):
        o, io, _ = self.make()
        r = o.handle("open blorpzilla")[0]
        self.assertFalse(r.ok); self.assertIn("Avengers Assemble!", io.transcript)

    def test_misheard_app_name_asks_to_say_it_again(self):
        o, io, _ = self.make()
        o.ctx.source, o.ctx.confidence = "voice", 0.27
        r = o.handle("open ab adok for me")[0]
        self.assertFalse(r.ok); self.assertIn("I heard 'ab adok'", r.message); self.assertNotIn("LookupError", r.message)

    def test_brightness_uses_windows_itself(self):
        from core.sysctl import Display
        ran = []
        prop = {k: SimpleNamespace(Value=50) for k in ("CurrentBrightness", "Timeout", "Brightness")}
        args = SimpleNamespace(Properties_=prop.__getitem__)
        method = SimpleNamespace(InParameters=SimpleNamespace(SpawnInstance_=lambda: args))
        screen = SimpleNamespace(Properties_=prop.__getitem__, Methods_=lambda n: method,
                                 ExecMethod_=lambda n, a: ran.append((n, a.Properties_("Brightness").Value)))
        d = Display(); d._wmi = lambda cls: screen
        self.assertEqual((d.get(), d.set(70), ran), (50, 70, [("WmiSetBrightness", 70)]))
        self.assertRaises(ValueError, d.set, 101)

    def test_window_ops(self):
        o, io, _ = self.make()
        o.handle("minimize notepad"); o.handle("maximize word"); o.handle("snap vs code right")
        self.assertIn(("show", NOTEPAD.hwnd, winapi.SW_MINIMIZE), self.win.calls)
        self.assertIn(("show", WORD.hwnd, winapi.SW_MAXIMIZE), self.win.calls)
        self.assertIn(("snap", VSCODE.hwnd, "right"), self.win.calls)

    def test_close_is_polite_and_protected(self):
        o, io, _ = self.make()
        o.handle("close notepad"); self.assertIn(("close", NOTEPAD.hwnd), self.win.calls)
        o, io, _ = self.make(windows=[EXPLORER])
        r = o.handle("close explorer")[0]
        self.assertFalse(r.ok); self.assertIn("protected", r.message)
        self.assertNotIn(("close", EXPLORER.hwnd), self.win.calls)

    def test_volume_brightness_real_calls(self):
        o, io, _ = self.make()
        o.handle("volume 40"); self.assertEqual(self.audio.level, 40)
        o.handle("volume badhao"); self.assertEqual(self.audio.level, 50)
        o.handle("mute"); self.assertTrue(self.audio.muted)
        o.handle("brightness 70"); self.assertEqual(self.disp.level, 70)
        r = o.handle("brightness 150")[0]
        self.assertFalse(r.ok); self.assertEqual(self.disp.level, 70)

    def test_screenshot(self):
        o, io, _ = self.make(); o.handle("take a screenshot"); self.assertEqual(self.shots.calls, 1)

    def test_dry_run_touches_nothing(self):
        o, io, _ = self.make(live=False)
        for c in ("open spotify", "volume 10", "brightness 5", "close notepad", "minimize word", "screenshot"):
            o.handle(c)
        self.assertEqual((self.started, self.audio.calls, self.disp.calls, self.shots.calls), ([], [], [], 0))
        self.assertFalse([c for c in self.win.calls if c[0] in ("close", "show", "snap")])
        self.assertIn("[DRY-RUN]", io.transcript)

    def test_power_still_avengers_only(self):
        with self.assertRaises(safety.SafetyViolation):
            safety.authorize("iron_man", "power.shutdown", IronMan().prefixes)
        self.assertEqual(router.route("Stark, restart the laptop").agent, "avengers")


# ====================================================================== browsers
def _local_state(d: Path, profiles: dict):
    d.mkdir(parents=True, exist_ok=True)
    (d / "Local State").write_text(json.dumps({"profile": {"info_cache": profiles}}), encoding="utf-8")


class TestBrowserDetection(unittest.TestCase):
    def setUp(self):
        self.root = tmpdir()
        self.env = {"ProgramFiles": str(self.root / "PF"), "ProgramFiles(x86)": str(self.root / "PF86"),
                    "LOCALAPPDATA": str(self.root / "LA"), "APPDATA": str(self.root / "RA")}
        for rel in (r"PF\Google\Chrome\Application\chrome.exe", r"PF86\Microsoft\Edge\Application\msedge.exe",
                    r"PF\Mozilla Firefox\firefox.exe", r"LA\Programs\Opera\opera.exe", r"Tor\tor.exe"):
            p = self.root / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text("")
        _local_state(self.root / r"LA\Google\Chrome\User Data", {"Default": {"name": "Rohit"},
                                                                 "Profile 3": {"name": "Work"}})
        _local_state(self.root / r"LA\Microsoft\Edge\User Data", {"Default": {"name": "Personal"}})
        ff = self.root / r"RA\Mozilla\Firefox"; ff.mkdir(parents=True)
        (ff / "profiles.ini").write_text("[Profile0]\nName=default-release\nIsRelative=1\nPath=Profiles/abc.default\n\n"
                                         "[Profile1]\nName=dev\nIsRelative=1\nPath=Profiles/xyz.dev\n\n"
                                         "[Install308046B0AF4A39CB]\nDefault=Profiles/abc.default\n")
        smi = lambda: [("Tor Browser", str(self.root / r"Tor\tor.exe")),
                       ("Google Chrome", str(self.root / r"PF\Google\Chrome\Application\chrome.exe"))]
        self.found = B.detect(self.env, start_menu_internet=smi)
        self.by = {b.key: b for b in self.found}

    def test_detects_all_installed_browsers_once(self):
        self.assertEqual(set(self.by), {"chrome", "edge", "firefox", "opera", "tor_browser"})
        self.assertEqual(self.by["tor_browser"].kind, "other")

    def test_profiles_per_engine(self):
        self.assertEqual([p["name"] for p in self.by["chrome"].profiles], ["Rohit", "Work"])
        self.assertEqual([p["name"] for p in self.by["edge"].profiles], ["Personal"])
        ff = {p["name"]: p for p in self.by["firefox"].profiles}
        self.assertTrue(ff["default-release"]["default"]); self.assertFalse(ff["dev"]["default"])
        self.assertEqual(self.by["opera"].profiles, [])

    def test_profile_matching(self):
        self.assertEqual(B.find_profile(self.by["chrome"], "work")[0]["dir"], "Profile 3")
        self.assertEqual(B.find_profile(self.by["chrome"], "profile 3")[0]["name"], "Work")
        self.assertEqual(B.find_profile(self.by["chrome"], "nobody"), [])

    def test_system_default(self):
        self.assertEqual(B.default_browser_key(self.found, "MSEdgeHTM"), "edge")
        self.assertEqual(B.default_browser_key(self.found, "FirefoxURL-308046B0AF4A39CB"), "firefox")
        self.assertIsNone(B.default_browser_key(self.found, "SomethingElse"))

    def test_launch_args_per_engine(self):
        c, f, o = self.by["chrome"], self.by["firefox"], self.by["opera"]
        self.assertEqual(B.launch_args(c, c.profiles[1], "https://x.com")[1:],
                         ["--profile-directory=Profile 3", "https://x.com"])
        self.assertEqual(B.launch_args(f, f.profiles[1], "https://x.com")[1:], ["-P", "dev", "-new-tab", "https://x.com"])
        with self.assertRaises(ValueError):
            B.launch_args(o, {"name": "p", "dir": "p"})
        with self.assertRaises(ValueError):
            B.launch_args(c, None, "javascript:alert(1)")

    def test_url_safety(self):
        self.assertEqual(B.normalize_url("youtube.com"), "https://youtube.com")
        self.assertEqual(B.normalize_url("https://a.b/c?d=1"), "https://a.b/c?d=1")
        for bad in ("javascript:alert(1)", "file:///C:/x", "chrome://settings", "--disable-web-security",
                    "data:text/html,x", "report.docx", "https://a.com/x y"):
            self.assertIsNone(B.normalize_url(bad), bad)
        self.assertIn("search_query=python+asyncio", B.search_url("youtube", "python asyncio"))

    def test_universal_tab_keys(self):
        self.assertEqual(B.KEYS["new_tab"], ("ctrl", "t"))
        self.assertEqual(B.tab_keys(3), ("ctrl", "3"))
        with self.assertRaises(ValueError):
            B.tab_keys(12)


class TestSpiderMan(unittest.TestCase):
    def make(self, answers=(), live=True, mode="hybrid", windows=None, fg=None, progid="ChromeHTML"):
        chrome = B.Browser("chrome", "Google Chrome", CHROME.path, "chromium", "", ("ChromeHTML",),
                           [{"dir": "Default", "name": "Rohit"}, {"dir": "Profile 3", "name": "Work"},
                            {"dir": "Profile 4", "name": "Work Old"}])
        edge = B.Browser("edge", "Microsoft Edge", r"C:\Edge\msedge.exe", "chromium", "", ("MSEdgeHTM",),
                         [{"dir": "Default", "name": "Personal"}])
        ff = B.Browser("firefox", "Mozilla Firefox", r"C:\FF\firefox.exe", "firefox", "", ("FirefoxURL",),
                       [{"dir": "a", "name": "dev"}])
        self.win, self.keys, self.launched = FakeWin(windows if windows is not None else [NOTEPAD, CHROME], fg), \
            FakeKeys(), []
        spidey = SpiderMan(win=self.win, keys=self.keys, detector=lambda: [chrome, edge, ff],
                           default_progid=progid, launcher=self.launched.append, sleep=lambda s: None)
        return orch_with(answers, live, mode, spider_man=spidey)

    def test_tab_actions_use_universal_shortcuts(self):
        o, io, _ = self.make()
        for cmd, keys in [("new tab", ("ctrl", "t")), ("close tab", ("ctrl", "w")), ("next tab", ("ctrl", "tab")),
                          ("tab 3", ("ctrl", "3")), ("go back", ("alt", "left")), ("refresh", ("f5",))]:
            o.handle(cmd); self.assertEqual(self.keys.calls[-1], keys, cmd)
        self.assertIn(("focus", CHROME.hwnd), self.win.calls)

    def test_tab_action_without_browser_window_fails_via_avengers(self):
        o, io, _ = self.make(windows=[NOTEPAD], progid="MSEdgeHTM")
        r = o.handle("new tab")[0]
        self.assertFalse(r.ok); self.assertEqual(self.keys.calls, []); self.assertIn("Avengers Assemble!", io.transcript)

    def test_browser_choice_order(self):
        o, io, _ = self.make(windows=[NOTEPAD], progid="MSEdgeHTM")     # none running -> system default
        o.handle("open youtube.com"); self.assertTrue(self.launched[-1][0].endswith("msedge.exe"))
        o, io, _ = self.make()                                          # chrome running -> chrome
        o.handle("open youtube.com"); self.assertTrue(self.launched[-1][0].endswith("chrome.exe"))
        o, io, _ = self.make()                                          # explicitly requested wins
        o.handle("open youtube.com in firefox")
        self.assertEqual(self.launched[-1][1:], ["-new-tab", "https://youtube.com"])

    def test_profiles(self):
        o, io, _ = self.make()
        o.handle("open chrome profile rohit")
        self.assertIn("--profile-directory=Default", self.launched[-1])
        o, io, _ = self.make(["2"])                                     # "work" matches 2 profiles -> ask
        o.handle("open chrome profile work")
        self.assertIn("--profile-directory=Profile 3", self.launched[-1])
        o, io, _ = self.make()
        r = o.handle("open edge profile ghost")[0]
        self.assertFalse(r.ok); self.assertIn("Personal", r.message)   # lists what exists

    def test_running_browser_without_url_is_focused_not_relaunched(self):
        o, io, _ = self.make()
        o.handle("open chrome")
        self.assertEqual(self.launched, []); self.assertIn(("focus", CHROME.hwnd), self.win.calls)

    def test_search(self):
        o, io, _ = self.make()
        o.handle('search "python asyncio" on youtube')
        self.assertIn("youtube.com/results?search_query=python+asyncio", self.launched[-1][-1])

    def test_offline_mode_asks_before_internet(self):
        o, io, _ = self.make(["no"], mode="offline")
        o.handle("open github.com"); self.assertEqual(self.launched, [])
        o, io, _ = self.make(["confirm"], mode="offline")
        o.handle("open github.com"); self.assertEqual(self.launched[-1][-1], "https://github.com")

    def test_login_page_triggers_captain_warning(self):
        o, io, _ = self.make(windows=[LOGIN], fg=LOGIN)
        r = o.handle("refresh")[0]
        self.assertIn("Captain America", r.message); self.assertIn("never type passwords", r.message)

    def test_dry_run_presses_and_launches_nothing(self):
        o, io, _ = self.make(live=False)
        for c in ("new tab", "open github.com", "open chrome profile rohit", "go back"):
            o.handle(c)
        self.assertEqual((self.keys.calls, self.launched), ([], []))


# ====================================================================== generic UI (Thor)
class TestUIController(unittest.TestCase):
    def ui(self, **kw):
        els = {NOTEPAD.hwnd: [el("File", "MenuItem"), el("Insert", "TabItem", (10, 10, 50, 30)), el("Bold"),
                              el("Search", "Edit"), el("Password", "Edit", password=True), el("Send"),
                              el("PIN code", "Edit")],
               LOGIN.hwnd: [el("Email", "Edit")]}
        return FakeUI(elements=els, **kw)

    def test_fallback_order_shortcut_first(self):
        ui = self.ui(); c = UIController(ui)
        self.assertIn("keyboard shortcut ctrl+s", c.click(NOTEPAD, "Save", live=True))
        self.assertEqual(ui.did("hotkey")[-1], ("hotkey", "ctrl", "s")); self.assertEqual(ui.did("find"), [])

    def test_fallback_uia_then_coordinates(self):
        ui = self.ui(); c = UIController(ui)
        self.assertIn("UI Automation", c.click(NOTEPAD, "Insert", live=True))
        ui = self.ui(invoke_ok=False); c = UIController(ui)
        self.assertIn("coordinates (30, 20)", c.click(NOTEPAD, "Insert", live=True))
        self.assertEqual(ui.did("click"), [("click", 30, 20)])

    def test_shortcut_unavailable_falls_back_to_uia(self):
        ui = self.ui(hotkey_unavailable=True); c = UIController(ui)
        self.assertIn("UI Automation", c.format(NOTEPAD, ["bold"], live=True)[0])

    def test_explicit_coordinates_and_not_found(self):
        ui = self.ui(); c = UIController(ui)
        self.assertIn("coordinates (500, 300)", c.click(NOTEPAD, xy=(500, 300), live=True))
        with self.assertRaises(LookupError):
            c.click(NOTEPAD, "Nonexistent", live=True)

    def test_formatting_and_selection(self):
        ui = self.ui(); c = UIController(ui)
        c.format(NOTEPAD, ["bold", "italic", "underline"], live=True)
        self.assertEqual(ui.did("hotkey")[-3:], [("hotkey", "ctrl", "b"), ("hotkey", "ctrl", "i"), ("hotkey", "ctrl", "u")])
        c.select(NOTEPAD, "line", live=True)
        self.assertEqual(ui.did("hotkey")[-2:], [("hotkey", "home"), ("hotkey", "shift", "end")])
        c.select(NOTEPAD, "column", live=True); self.assertEqual(ui.did("hotkey")[-1], ("hotkey", "ctrl", "space"))
        with self.assertRaises(ValueError):
            c.format(NOTEPAD, ["strikethrough"])

    def test_submit_and_send_controls_never_clicked(self):
        ui = self.ui(); c = UIController(ui)
        for name in ("Send", "send", "Sign in", "Log in", "Submit", "Pay now", "Place order", "Enter"):
            with self.assertRaises(safety.SafetyViolation, msg=name):
                c.click(NOTEPAD, name, live=True)
        self.assertEqual(ui.did("invoke") + ui.did("click"), [])

    def test_password_fields_never_touched(self):
        ui = self.ui(); c = UIController(ui)
        for field in ("Password", "PIN code"):
            with self.assertRaises(safety.SafetyViolation):
                c.type_into(NOTEPAD, "x", field, live=True)
        with self.assertRaises(safety.SafetyViolation):
            UIController(self.ui(password_focus=True)).type_into(NOTEPAD, "x", live=True)
        with self.assertRaises(Unavailable):  # can't verify -> fail closed
            UIController(self.ui(password_focus=None)).type_into(NOTEPAD, "x", live=True)
        self.assertEqual(ui.did("paste"), [])

    def test_login_windows_are_hands_off(self):
        ui = self.ui(); c = UIController(ui)
        for fn in (lambda: c.click(LOGIN, "Email", live=True), lambda: c.type_into(LOGIN, "me@x.com", live=True),
                   lambda: c.click(LOGIN, xy=(5, 5), live=True), lambda: c.select(LOGIN, "all", live=True)):
            with self.assertRaises(safety.SafetyViolation):
                fn()
        self.assertEqual(len(c.inspect(LOGIN)), 1)  # read-only inspection is allowed

    def test_typing_never_presses_enter_and_strips_newlines(self):
        ui = self.ui(); c = UIController(ui)
        c.type_into(NOTEPAD, "hello\n", "Search", live=True)
        self.assertEqual(ui.did("paste"), [("paste", "hello")])
        self.assertFalse([h for h in ui.did("hotkey") if "enter" in h])
        with self.assertRaises(ValueError):
            c.type_into(NOTEPAD, "bad\x07bell", live=True)


class TestThorDraftFirst(unittest.TestCase):
    def make(self, answers=(), live=True, **ui_kw):
        self.ui = FakeUI(elements={NOTEPAD.hwnd: [el("Search", "Edit")]}, **ui_kw)
        thor = Thor(self.ui)
        gate_backend = UIDraftBackend(thor.ctrl) if live else None
        return orch_with(answers, live, thor=thor, gate_backend=gate_backend)

    def test_type_waits_for_exact_send(self):
        o, io, ctx = self.make()
        o.handle('type "hello world" in notepad')
        self.assertEqual(self.ui.did("paste"), [("paste", "hello world")])
        self.assertFalse([h for h in self.ui.did("hotkey") if "enter" in h])
        o.handle("send it now please")                     # not an exact phrase -> treated as a new command
        self.assertFalse([h for h in self.ui.did("hotkey") if "enter" in h])

    def test_bhej_do_sends_once_in_same_window(self):
        o, io, ctx = self.make()
        o.handle('type "hello" in notepad'); o.handle("Bhej do"); o.handle("send")
        self.assertEqual([h for h in self.ui.did("hotkey") if "enter" in h], [("hotkey", "enter")])

    def test_email_uses_ctrl_enter(self):
        self.assertEqual(router.route('type "Hi team" in outlook email').args["send_keys"], ("ctrl", "enter"))

    def test_window_changed_blocks_send(self):
        o, io, ctx = self.make(fg_after_focus=WORD)
        o.handle('type "hello" in notepad')
        r = o.handle("send")[0]
        self.assertFalse(r.ok); self.assertFalse([h for h in self.ui.did("hotkey") if "enter" in h])

    def test_no_target_asks_and_never_picks_terminal(self):
        o, io, ctx = self.make([""])
        r = o.handle('type "hi"')[0]
        self.assertFalse(r.ok); self.assertNotIn("avengers>", "".join(io.out[1:3]))
        self.assertNotIn("windowsterminal", io.transcript.split("Which window")[1].split("Number")[0])
        o, io, ctx = self.make(["1"])
        o.handle('type "hi"')
        self.assertEqual(self.ui.did("paste"), [("paste", "hi")])

    def test_named_field(self):
        o, io, ctx = self.make()
        o.handle('type "cats" in the "Search" box in notepad')
        self.assertIn(("focus_el", "Search"), self.ui.calls)

    def test_dry_run_still_runs_shields(self):
        o, io, ctx = self.make(live=False, windows=[LOGIN])
        r = o.handle('type "x" in chrome')[0]
        self.assertFalse(r.ok); self.assertIn("Captain America", r.message)
        self.assertEqual(self.ui.did("paste"), [])

    def test_generic_click_format_select_routes(self):
        o, io, ctx = self.make()
        self.ui.els[NOTEPAD.hwnd].append(el("Bold"))
        o.handle('click "Save" in notepad'); o.handle("make it bold in notepad"); o.handle("select all in notepad")
        hk = self.ui.did("hotkey")
        self.assertIn(("hotkey", "ctrl", "s"), hk); self.assertIn(("hotkey", "ctrl", "b"), hk)
        self.assertIn(("hotkey", "ctrl", "a"), hk)
        r = o.handle('click "Send" in notepad')[0]
        self.assertFalse(r.ok); self.assertIn("Captain America", r.message)


# ====================================================================== Hulk
class TestHulk(unittest.TestCase):
    def setUp(self):
        self.d = tmpdir()
        for n in ("a.jpg", "b.PDF", "c.xyz", "song.mp3", "report.docx", "x.crdownload"):
            (self.d / n).write_text(n)
        (self.d / "Images").mkdir(); (self.d / "Images" / "a.jpg").write_text("already here")
        old = time.time() - 3600
        for f in self.d.iterdir():
            if f.is_file():
                os.utime(f, (old, old))
        (self.d / "fresh.png").write_text("downloading")  # modified just now
        self.journal = tmpdir()

    def files(self):
        return sorted(str(p.relative_to(self.d)) for p in self.d.rglob("*") if p.is_file())

    def run_hulk(self, cmd, answers=("confirm",), live=True):
        o, io, _ = orch_with(answers, live, hulk=Hulk(self.journal))
        return o.handle(cmd)[0], io

    def test_plan_organize(self):
        moves, skipped = fileops.plan_organize(str(self.d))
        dst = {os.path.basename(m.src): os.path.relpath(m.dst, self.d) for m in moves}
        self.assertEqual(dst["a.jpg"], os.path.join("Images", "a (1).jpg"))   # never overwrites
        self.assertEqual(dst["b.PDF"], os.path.join("Documents", "b.PDF"))
        self.assertEqual(dst["c.xyz"], os.path.join("Other", "c.xyz"))
        reasons = dict((os.path.basename(n), r) for n, r in skipped)
        self.assertIn("unfinished", reasons["x.crdownload"]); self.assertIn("last minute", reasons["fresh.png"])

    def test_organize_live_is_lossless_and_undoable(self):
        before = len(self.files())
        r, io = self.run_hulk(f'organize "{self.d}"')
        self.assertTrue(r.ok, r.message); self.assertIn("PREVIEW", io.transcript)
        self.assertEqual(len(self.files()), before)                                # nothing lost
        self.assertEqual((self.d / "Images" / "a.jpg").read_text(), "already here")  # nothing overwritten
        self.assertTrue((self.d / "Audio" / "song.mp3").exists())
        r, io = self.run_hulk("undo last organize")
        self.assertTrue((self.d / "song.mp3").exists()); self.assertEqual(len(self.files()), before)

    def test_no_confirmation_or_dry_run_touches_nothing(self):
        before = self.files()
        for answers, live in (([], True), (["no"], True), (["confirm"], False)):
            self.run_hulk(f'organize "{self.d}"', answers, live)
            self.assertEqual(self.files(), before)

    def test_bulk_rename_ops(self):
        cases = [('rename files in "{d}" add prefix "trip_"', "trip_c.xyz"),
                 ('rename files in "{d}" replace "song" with "track"', "track.mp3"),
                 ('rename files in "{d}" uppercase', "REPORT.docx"),
                 ('rename "*.mp3" files in "{d}" number as "music"', "music_001.mp3")]
        for cmd, expect in cases:
            self.setUp()
            r, io = self.run_hulk(cmd.format(d=self.d))
            self.assertTrue((self.d / expect).exists(), (cmd, r.message, self.files()))

    def test_rename_never_overwrites_or_makes_bad_names(self):
        (self.d / "a_new.jpg").write_text("keep me")
        os.utime(self.d / "a_new.jpg", (0, 0))
        moves, skipped = fileops.plan_rename(str(self.d), {"op": "suffix", "text": "_new"}, "jpg")
        self.assertEqual(moves, [m for m in moves if not m.dst.endswith("a_new.jpg")])
        self.assertTrue(any("never overwriting" in r for _, r in skipped))
        moves, skipped = fileops.plan_rename(str(self.d), {"op": "replace", "old": "song", "new": "a?b"})
        self.assertEqual(moves, []); self.assertTrue(any("forbids" in r for _, r in skipped))
        self.assertIsNotNone(fileops.valid_name("CON.txt"))

    def test_execute_rechecks_collisions(self):
        moves, _ = fileops.plan_rename(str(self.d), {"op": "prefix", "text": "z_"}, "xyz")
        (self.d / "z_c.xyz").write_text("appeared meanwhile")
        done, skipped, _ = fileops.execute(moves, self.journal)
        self.assertEqual(done, []); self.assertEqual((self.d / "z_c.xyz").read_text(), "appeared meanwhile")

    def test_system_folders_refused(self):
        r, io = self.run_hulk(f'organize "{os.environ.get("SystemRoot", "C:/Windows")}"')
        self.assertFalse(r.ok); self.assertIn("system", r.message)

    def test_zero_delete_capability(self):
        import agents.hulk as h
        banned = ("os.remove", "os.unlink", ".unlink(", "rmtree", "os.rmdir", "removedirs", "send2trash",
                  "shutil.move", "os.replace", "shutil.copy", "to_recycle_bin", "SHFileOperation")
        for mod in (h, fileops):
            src = Path(mod.__file__).read_text(encoding="utf-8")
            for b in banned:
                self.assertNotIn(b, src, f"{b} found in {mod.__name__}")
        self.assertFalse(any(p.startswith("delete.") for p in Hulk().prefixes))
        d = router.route(f'Hulk delete "{self.d / "a.jpg"}"')
        self.assertEqual(d.agent, "doom")


if __name__ == "__main__":
    unittest.main()
