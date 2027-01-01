"""Avengers - Phase 1 CLI.  python main.py --help"""
from __future__ import annotations

import argparse
import json
import sys
import threading

from core import config, netguard, onboarding, router, startup, sysinfo
from core.draft import DraftGate, SimulatedBackend
from core.io import IO, ScriptedIO
from core.logger import get_log
from core.types import Context


def _fail(msg: str, code: int = 2):
    print(msg, file=sys.stderr)
    return code


def get_config(io, args) -> dict | None:
    """Load config; run the 6-question wizard on first run (or when corrupt / --reset)."""
    if args.cmd == "onboard" and args.reset and config.exists():
        config.quarantine()
    if config.exists():
        try:
            return config.load()
        except config.ConfigError as e:
            bad = config.quarantine()
            io.say(f"Config was invalid ({e}); moved to {bad.name}. Re-running setup.")
    try:
        cfg = config.with_defaults(onboarding.run_wizard(io))
    except onboarding.WizardAborted:
        io.say("\nSetup aborted - nothing was saved. It will ask again next time.")
        return None
    config.save(cfg)
    io.say("\nSaved to memory/config.json. Setup complete.")
    return cfg


def build_ctx(io, cfg, args, agents) -> Context:
    opts = {"abort_after": args.abort_after}
    if args.simulate_open is not None:
        sim = args.simulate_open
        opts["windows"] = (lambda: None) if sim == ["unknown"] else \
            (lambda: [tuple(s.split("=", 1)) if "=" in s else (s, s) for s in sim if s != "none"])
    if args.live:  # real typing into real windows; still sends ONLY via DraftGate.confirm()
        from core.ui_auto import UIDraftBackend
        backend = UIDraftBackend(agents["thor"].ctrl)
    else:
        backend = SimulatedBackend(io.say)
    return Context(io=io, cfg=cfg, live=args.live, gate=DraftGate(backend),
                   power_opts=opts, abort_event=threading.Event())


def make_fallback(cfg, args):
    """Local fallback model for unmatched commands. Creating it costs nothing: it loads on first use only."""
    if getattr(args, "no_llm", False):
        return None
    from core.fallback_llm import FallbackLLM
    llm = FallbackLLM(cfg)
    return llm if llm.enabled else None


def make_classifier(cfg, args):
    """Tiny intent classifier between the rules and the LLM (~5 MB, loads on first use). None if off / no model."""
    if getattr(args, "no_clf", False):
        return None
    from core.intent_clf import load
    return load(cfg)


def make_orchestrator(ctx, agents, cfg, args):
    from core.orchestrator import Orchestrator
    fallback = make_fallback(cfg, args)
    orch = Orchestrator(ctx, agents, fallback)
    orch.classifier = make_classifier(cfg, args)
    orch.learn = bool(cfg.get("learn", True))          # local-only learning notes (core/learn.py)
    return orch, fallback


def voice_check(cfg, listen_sec: float = 0) -> int:
    """Is voice ready on this PC? Microphone list, speech model load + speed; --listen N also records N seconds
    from the default mic and prints what was heard (nothing is saved)."""
    import time
    vc = config.voice_cfg(cfg)
    print(f"speech model   : faster-whisper-{vc['stt_model']} (language {vc.get('stt_language', 'en')})")
    try:
        import sounddevice as sd
        mics = [d["name"] for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
        default = sd.query_devices(kind="input")["name"]
        print(f"microphones    : {len(mics)} found, default: {default}")
    except Exception as e:
        print(f"microphones    : NOT READY - {type(e).__name__}: {e}")
        return 1
    from voice.stt import WhisperSTT
    stt = WhisperSTT(size=vc["stt_model"], idle_unload_sec=0, language=vc.get("stt_language", "en"))
    try:
        t = time.perf_counter(); stt._load()
        print(f"model load     : OK in {time.perf_counter() - t:.1f}s")
        import numpy as np
        t = time.perf_counter(); stt.transcribe(np.zeros(16000, dtype="float32"))
        print(f"decode 1 s     : {time.perf_counter() - t:.2f}s")
    except Exception as e:
        print(f"model load     : NOT READY - {e}")
        return 1
    if listen_sec:
        from voice.audio import MicRecorder
        from voice.audio import pcm16_to_float
        print(f"Speak now (up to {listen_sec:.0f} s)...")
        pcm = MicRecorder().record(start_timeout_ms=5000, max_ms=int(listen_sec * 1000))
        if not pcm:
            print("heard          : nothing (check the mic in Windows Settings > System > Sound > Input)")
            return 1
        tr = stt.transcribe(pcm16_to_float(pcm))
        print(f"heard          : {tr.text!r}  (confidence {tr.confidence:.0%})")
        print(f"understood as  : {router.route(tr.text).action}")
    stt.unload()
    return 0


def llm_check(cfg) -> int:
    from core.fallback_llm import FallbackLLM, reply_language
    llm = FallbackLLM(cfg)
    try:
        import llama_cpp  # noqa: F401
        pkg = "installed"
    except ImportError:
        pkg = "MISSING (pip install llama-cpp-python)"
    free = sysinfo.free_ram_mb()
    print(f"enabled        : {llm.enabled}")
    print(f"model file     : {llm.model_path} ({'found' if llm.model_path.is_file() else 'MISSING'})")
    print(f"llama-cpp      : {pkg}")
    print(f"prompt style   : {llm.c.get('prompt', 'full')} ('line' = Avengers v2, 'short' = v1, 'full' = stock)")
    print(f"RAM free/need  : {free} MB / {llm.need_mb()} MB")
    print(f"reply language : {reply_language('', cfg)} (Hindi script input always gets a Hindi reply)")
    print(f"idle unload    : {llm.c['idle_unload_sec']} s")
    return 0


def models_cmd(cfg, args) -> int:
    from core import models as M
    from core.fallback_llm import llm_cfg
    if args.action in ("install", "use", "join") and not args.target:
        return _fail(f"say which: python main.py models {args.action} "
                     f"{'<model name>' if args.action == 'use' else '<path to .gguf>'}")
    if args.action == "join":
        try:
            path, h, ok = M.join(args.target)
        except (OSError, ValueError) as e:
            return _fail(str(e))
        print(f"Joined {len(M.parts_of(path))} parts -> {path} ({human_size(path.stat().st_size)})")
        print(f"  sha256 {h}  " + ("matches manifest.json" if ok else "(no manifest.json beside it to compare)"))
        print("  The .partNN files are no longer needed; delete them by hand when you like.")
        args.action, args.target = "install", str(path)
    if args.action == "install":
        try:
            prompt = args.prompt or M.trained_prompt(args.target) or "short"
            name, copied = M.install(args.target, prompt=prompt)
        except (OSError, ValueError) as e:
            return _fail(str(e))
        print(f"{'Copied into the store' if copied else 'Registered (already in the store, no second copy)'}: "
              f"models/{name}")
        args.action, args.target = "use", name
    if args.action == "use":
        try:
            new = M.use(cfg, args.target)
        except FileNotFoundError as e:
            return _fail(str(e))
        config.save(new)
        cfg.clear(); cfg.update(new)
        print(f"Fallback model now: {new['llm']['model']} (prompt style: {new['llm']['prompt']}). "
              f"Check it with: python main.py llm-check")
        return 0
    if args.action == "verify":
        print("Hashing model files (a few seconds per GB)...")
        rep = M.verify()
        for key, label in (("ok", "OK"), ("changed", "CHANGED since registered"), ("missing", "MISSING from disk"),
                           ("unlisted", "newly registered")):
            for n in rep[key]:
                print(f"  {label:<26} {n}")
        for a, b in rep["duplicates"]:
            print(f"  DUPLICATE                  {a} is the same file as {b} - you can delete one by hand")
        for path, size in rep["caches"]:
            print(f"  download cache {human_size(size):>8}  {path} (not needed by Avengers; safe to delete by hand)")
        return 1 if rep["changed"] or rep["missing"] else 0
    data = M.load_manifest()["models"]
    current = llm_cfg(cfg)["model"].replace("\\", "/").split("/")[-1]
    total = 0
    for m in M.scan():
        e = data.get(m["name"], {})
        total += m["bytes"]
        tag = " <- in use" if m["name"] == current else ""
        print(f"  {m['kind']:<4} {M.human(m['bytes']):>8}  {m['name']}"
              f"{'  [prompt ' + e['prompt'] + ']' if e.get('prompt') else ''}{tag}"
              f"{'' if e else '  (unregistered: run models verify)'}")
    print(f"  total {M.human(total)} in {M.MODELS}")
    return 0


def human_size(n: int) -> str:
    from core.models import human
    return human(n)


def sfx_check(play: str | None = None) -> int:
    import time as _t
    from core.roster import ROSTER
    from voice.tts_profiles import PIPER_DIR, list_clips, profile_for, theme_file
    from voice.wavplay import duration_of
    th = theme_file()
    print(f"theme          : {th} ({f'{duration_of(th):.1f}s' if th.is_file() else 'missing - theme is silent'})")
    voices = sorted(p.name for p in PIPER_DIR.glob('*.onnx')) if PIPER_DIR.is_dir() else []
    print(f"piper voices   : {', '.join(voices) or 'none (pyttsx3 fallback)'}")
    for key in ROSTER:
        p, clips = profile_for(key), list_clips(key)
        print(f"  {key:<11} clips={len(clips):<2} rate={p.rate} pitch={p.pitch:+.1f} sapi='{p.sapi_voice}' "
              f"piper_speaker={p.piper_speaker}")
    if play:
        from voice.wavplay import play as _play
        target = th if play == "theme" else (list_clips(play) or [None])[0]
        if not target or not target.is_file():
            print(f"nothing to play for '{play}'"); return 1
        s = _play(target, volume=0.7, max_seconds=4.0)
        s.wait(6.0); _t.sleep(0.1)
        print(f"played {target.name}")
    return 0


def repl(orch, io):
    io.say("Avengers online (dry-run)." if not orch.ctx.live else "Avengers online (LIVE - real actions enabled).")
    io.say("Type a command in English/Hinglish. 'help' lists agents, 'exit' quits.")
    while True:
        try:
            line = input("avengers> ")
        except (EOFError, KeyboardInterrupt):
            print(); return 0
        if line.strip().lower() in ("exit", "quit", "bye"):
            return 0
        orch.handle(line)


def remember_mic(mode: str) -> None:
    """The mic choice you click stays after a restart (a mic you turned off must not come back on by itself)."""
    try:
        cfg = config.load()
        if (cfg.get("voice") or {}).get("mode", "ptt") != mode:
            config.save({**cfg, "voice": {**(cfg.get("voice") or {}), "mode": mode}})
    except Exception as e:
        print(f"[voice] could not remember the mic choice: {e}")


def run_interactive(cfg, args) -> int:
    """--hud and/or --voice: HUD on the main thread (or console REPL), commands on one worker thread."""
    from agents import build_agents
    from agents.vision import HealthMonitor
    from core.session import Session
    from voice.tts import Speaker

    vcfg = config.voice_cfg(cfg)
    cfg = {**cfg, "voice": vcfg}
    agents = build_agents()
    ctx = build_ctx(IO(), cfg, args, agents)
    speaker = Speaker(enabled=vcfg["tts"], profiles=vcfg.get("profiles"), sfx=vcfg.get("sfx", True))
    speaker.start()
    from core.appmute import AppMute
    from core.sysctl import Audio
    app_mute = AppMute()                  # 'mute' silences the other apps, never the agents
    app_mute.recover()
    agents["iron_man"].audio = Audio(app_mute)
    effects = None
    if not args.no_fx:
        from ui.effects import EffectPlayer
        effects = EffectPlayer()          # lazy: no thread / window until the first effect
    orch, fallback = make_orchestrator(ctx, agents, cfg, args)
    session = Session(orch, ctx, cfg, speaker=speaker, console=True, effects=effects)
    print(f"Avengers online ({'LIVE' if args.live else 'dry-run'}) | TTS: {speaker.name_} | "
          f"HUD: {'on' if args.hud else 'off'} | voice: {'on' if args.voice else 'off'} | "
          f"effects: {'on' if effects else 'off'} | classifier: {'on' if orch.classifier else 'off'} | "
          f"fallback LLM: {'on-demand' if fallback else 'off'}")

    if args.voice:
        from voice.engine import VoiceEngine
        engine = VoiceEngine(vcfg, session.on_voice_command, lambda: session.busy or not session.q.empty(), session.kill,
                             speaker=speaker, on_state=session.on_voice_state,
                             understood=session.understood, app_names=session.app_names)
        session.voice = engine
        for note in engine.start():
            print(f"[voice] {note}")
        print(f"[voice] mode={engine.mode}  push-to-talk: {vcfg['hotkey']} (press again while busy = STOP)")

    monitor = HealthMonitor(on_sample=session.on_health, on_alert=session.on_alert, interval=5)
    monitor.start()
    try:
        if args.hud:
            from ui.hud import HudApp
            app = HudApp(on_stop=session.kill,
                         on_mic=(lambda: remember_mic(session.voice.cycle_mode())) if session.voice else None,
                         on_meeting=(lambda: session.voice.toggle_meeting()) if session.voice else None,
                         on_card=session.on_card,
                         hotkey=vcfg["hotkey"],
                         on_command=lambda t: session.submit(t, "ui"),
                         on_send=lambda: session.submit("send", "ui"),
                         on_discard=lambda: session.submit("discard", "ui"))
            session.hud = app
            if effects:                    # each effect ends by flying its logo into the HUD (wherever it is)
                effects.dock_target, effects.on_docked = app.logo_anchor, app.docked
            app.mic_mode(session.voice.mode if session.voice else "off")
            app.health(monitor.step(0)["level"], monitor.last)
            app.root.after(9000, lambda: agents["strange"].start(session.on_reminder))      # after the greeting
            app.root.after(500, session.greet)         # once the window is really on screen
            app.run()
            return 0
        session.greet()
        agents["strange"].start(session.on_reminder)
        print("Type commands (or use the hotkey). 'exit' quits.")
        while True:
            try:
                line = input("avengers> ")
            except (EOFError, KeyboardInterrupt):
                return 0
            if line.strip().lower() in ("exit", "quit", "bye"):
                return 0
            if line.strip().lower() in ("stop", "kill"):
                session.kill(); continue
            session.run_now(line, "typed")
    finally:
        monitor.stop()
        agents["strange"].stop()
        app_mute.close()                  # never leave the other apps muted
        if fallback:
            fallback.close()
        if effects:
            effects.close()
        if session.voice:
            session.voice.stop()
        speaker.close()
        session.close()


def hud_demo(seconds: float = 9.0, shot: str | None = None) -> int:
    """Visual smoke test: cycles HUD states, optionally screenshots it, then closes by itself."""
    from ui.hud import HudApp
    app = HudApp(on_stop=lambda: None, on_mic=lambda: None)
    script = [(0.3, lambda: app.health("green", {"cpu": 12, "ram": 61, "battery": 80, "charging": True})),
              (0.5, lambda: app.mic_mode("ptt")),
              (1.2, lambda: app.activity("listening")),
              (2.4, lambda: (app.activity(None), app.show_agent("iron_man", "I'm Iron Man.", "Volume: set 40")))]
    script += [(3.6, lambda: app.show_result("iron_man", True, "Volume now 40%.")),
               (4.6, lambda: app.show_agent("spider_man", "Your friendly neighborhood Spider-Man!", "new tab in Chrome")),
               (5.6, lambda: app.show_result("avengers", False, "Hulk reported a problem: folder not found.")),
               (6.4, lambda: app.health("yellow", {"cpu": 40, "ram": 88, "battery": 14, "charging": False})),
               (6.6, lambda: app.draft(True))]
    for t, fn in script:
        app.root.after(int(t * 1000), fn)
    if shot:
        def grab():
            from PIL import ImageGrab
            cx, cy, _px = app.logo_anchor()                # the logo and the bubbles round it
            m = app.k(190)
            ImageGrab.grab((int(max(0, cx - m)), int(max(0, cy - m)), int(cx + m), int(cy + m)),
                           include_layered_windows=True).save(shot)
        app.root.after(int((seconds - 1.2) * 1000), grab)
    app.root.after(int(seconds * 1000), app.root.destroy)
    app.run()
    print(f"HUD demo OK. Process RAM: {sysinfo.own_memory_mb()} MB")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="avengers", description="Avengers - offline multi-agent assistant")
    p.add_argument("--live", action="store_true", help="enable REAL actions (default: dry-run)")
    p.add_argument("--dry-run", action="store_true", help="force dry-run (default; cannot be combined with --live)")
    p.add_argument("--hud", action="store_true", help="floating HUD (tkinter) with Stop / Confirm / mic toggle")
    p.add_argument("--voice", action="store_true", help="offline voice: push-to-talk hotkey (+ optional wake word)")
    p.add_argument("--no-fx", action="store_true", help="disable the full-screen agent effects")
    p.add_argument("--no-llm", action="store_true", help="disable the local fallback model for unmatched commands")
    p.add_argument("--no-clf", action="store_true", help="disable the tiny intent classifier (rules + LLM only)")
    p.add_argument("--abort-after", type=float, default=None, metavar="SEC",
                   help="test hook: simulate saying 'Stop' SEC seconds into a countdown")
    p.add_argument("--simulate-open", action="append", metavar="EXE=TITLE",
                   help="test hook: pretend these windows are open ('none' or 'unknown' also accepted)")
    p.add_argument("--startup", action="store_true", help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("repl", help="interactive prompt (default)")
    r = sub.add_parser("say", help="run one command"); r.add_argument("text")
    r = sub.add_parser("route", help="show routing decision only (executes nothing)"); r.add_argument("text")
    r = sub.add_parser("onboard", help="run the 6-question wizard"); r.add_argument("--reset", action="store_true")
    r.add_argument("--answers", help="JSON list of answers (non-interactive test)")
    sub.add_parser("agents", help="list roster")
    sub.add_parser("scan", help="hardware scan")
    sub.add_parser("browsers", help="list detected browsers & profiles (read-only)")
    sub.add_parser("status", help="RAM footprint & mode")
    sub.add_parser("netcheck", help="prove outbound network is blocked")
    s = sub.add_parser("startup", help="post-login startup registration")
    s.add_argument("action", choices=["show", "validate", "install", "remove", "status"])
    s.add_argument("--method", choices=["task", "folder"], default="task")
    sub.add_parser("selftest", help="run all unit tests")
    r = sub.add_parser("hud-demo", help="show the HUD cycling through its states, then exit")
    r.add_argument("--seconds", type=float, default=9.0)
    r.add_argument("--shot", help="save a PNG of the HUD near the end")
    r = sub.add_parser("effect-demo", help="play an agent's full-screen effect (or 'all' back-to-back)")
    r.add_argument("agent", nargs="?", default="all", help="avengers, iron_man, thor, spider_man, vision, "
                   "strange, hulk, jarvis, captain, doom, assemble (the group cinematic + theme) - or all")
    r.add_argument("--shot", metavar="DIR", help="also save headless stills (fx_<agent>.png) to DIR")
    sub.add_parser("llm-check", help="is the local fallback model ready? (package, model file, free RAM)")
    r = sub.add_parser("voice-check", help="is voice ready? microphones, speech model load and speed")
    r.add_argument("--listen", type=float, default=0, metavar="SEC", help="also record SEC seconds and show what was heard")
    r = sub.add_parser("sfx-check", help="list catchphrase clips, theme and voice profiles")
    r.add_argument("--play", metavar="AGENT|theme", help="play the theme or that agent's first clip once")
    r = sub.add_parser("models", help="local model store: list | verify | install FILE | join FILE | use NAME")
    r.add_argument("action", nargs="?", default="list", choices=("list", "verify", "install", "join", "use"))
    r.add_argument("target", nargs="?", help="install: path to a .gguf file; join: the .gguf to rebuild from its "
                                              ".partNN files (then installs it); use: a model name from the list")
    r.add_argument("--prompt", choices=("line", "short", "full"), default=None,
                   help="install: the model's prompt style - 'line' (Avengers v2), 'short' (v1) or 'full' (a stock "
                        "model). Default: what the notebook's manifest.json beside the file says, else 'short'")
    args = p.parse_args(argv)
    args.cmd = args.cmd or "repl"
    if args.live and args.dry_run:
        return _fail("--live and --dry-run cannot be used together")
    for stream in (sys.stdout, sys.stderr):  # catchphrases contain an em dash; old consoles are cp1252
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    if args.startup:  # launched by Task Scheduler / Startup folder
        if not startup.session_is_interactive() or not startup.shell_ready():
            return 1  # not inside a logged-in desktop session -> do nothing

    # ---- commands that need no config / no wizard
    if args.cmd == "selftest":
        from core.paths import FROZEN
        if FROZEN:
            print("selftest runs from the source folder (python main.py selftest); the packaged build has no tests.")
            return 0
        import unittest
        return 0 if unittest.main(module=None, argv=["x", "discover", "-s", "tests", "-t", "."], exit=False).result.wasSuccessful() else 1
    if args.cmd == "agents":
        from core.roster import ROSTER
        for s in ROSTER.values():
            print(f"{s.name:<16} aliases={', '.join(s.aliases):<42} \"{s.catchphrase}\"")
        return 0
    if args.cmd == "scan":
        print(json.dumps(sysinfo.scan(), indent=2)); return 0
    if args.cmd == "hud-demo":
        return hud_demo(args.seconds, args.shot)
    if args.cmd == "effect-demo":
        from ui.effects import demo
        rc = demo(args.agent, args.shot)
        print(f"Process RAM after demo: {sysinfo.own_memory_mb()} MB")
        return rc
    if args.cmd == "sfx-check":
        return sfx_check(args.play)
    if args.cmd == "browsers":
        from core import browsers
        found = browsers.detect()
        default = browsers.default_browser_key(found)
        for b in found:
            profs = ", ".join(p["name"] for p in b.profiles) or "(no switchable profiles)"
            print(f"{b.name:<18}{' [system default]' if b.key == default else '':<18} {b.kind:<9} {profs}")
        return 0
    if args.cmd == "route":
        d = router.route(args.text)
        print(json.dumps({"agent": d.agent, "action": d.action, "args": d.args, "note": d.note,
                          "explicit_agent": d.explicit_agent, "reason": d.reason}, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "startup":
        if args.action == "show":
            print(startup.build_task_xml(10)); print("--- Startup-folder alternative ---"); print(startup.build_startup_cmd(10))
        elif args.action == "validate":
            bad = startup.validate_task_xml(startup.build_task_xml(10))
            print("OK: logon-only, interactive, least-privilege, 10s delay" if not bad else "VIOLATIONS: " + "; ".join(bad))
            return 1 if bad else 0
        elif args.action == "install":
            print(startup.install(args.method, 10))
        elif args.action == "remove":
            print(startup.remove())
        else:
            print(startup.status())
        return 0

    io = IO()
    if args.cmd == "onboard" and args.answers:
        with open(args.answers, encoding="utf-8") as f:
            io = ScriptedIO(json.load(f), echo=True)
        io._out = print  # still show everything on screen
    cfg = get_config(io, args)
    if cfg is None:
        return 1
    netguard.install(cfg["mode"])  # zero-cloud-leak guard is active before any agent code runs
    log = get_log()
    log.info("start cmd=%s mode=%s level=%s live=%s", args.cmd, cfg["mode"], cfg["permission_level"], args.live)

    if args.cmd == "onboard":
        return 0
    if args.cmd == "voice-check":
        return voice_check(cfg, args.listen)
    if args.cmd == "llm-check":
        return llm_check(cfg)
    if args.cmd == "models":
        return models_cmd(cfg, args)
    if args.cmd == "status":
        print(f"mode={cfg['mode']} permission={cfg['permission_level']} live={args.live} "
              f"ram_mb={sysinfo.own_memory_mb()}"); return 0
    if args.cmd == "netcheck":
        import socket
        for host, port in (("8.8.8.8", 53), ("example.com", 80)):
            try:
                socket.create_connection((host, port), timeout=2)
                print(f"LEAK: connected to {host}"); return 1
            except netguard.NetworkBlocked as e:
                print(f"BLOCKED ok: {e}")
        return 0

    if args.cmd == "repl" and (args.hud or args.voice):
        return run_interactive(cfg, args)

    from agents import build_agents
    agents = build_agents()
    orch, fallback = make_orchestrator(build_ctx(io, cfg, args, agents), agents, cfg, args)
    try:
        if args.cmd == "say":
            results = orch.handle(args.text)
            return 0 if all(r.ok for r in results) else 1
        return repl(orch, io)
    finally:
        if fallback:
            fallback.close()


if __name__ == "__main__":
    sys.exit(main())
