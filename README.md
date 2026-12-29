# AvengersAgents

A local, offline-first Windows voice and text assistant with 10 agents. English and Hinglish.

> Unofficial fan project. Not affiliated with, or endorsed by, Marvel or Disney.
> No Marvel images, icons or music are included. Without icons the app shows simple placeholder shapes.

## Quick start
Needs Windows and Python 3.11+.

```
pip install -r requirements.txt
python main.py onboard
python main.py repl
```

Actions are dry-run unless you pass `--live`.

## Models and fine-tuning
Model files are not stored in this repository. To train your own, see [training/README.md](training/README.md).

## Branches
`main` is stable. `dev` takes new work. Fork the repo and open pull requests against `dev`.

## License
MIT, see [LICENSE](LICENSE). Third-party models and libraries keep their own licenses.

---

# Avengers - Phase 1 (core, router, safety, onboarding)

Pure Python 3.11+ standard library. No installs, no cloud. Idle footprint about 25 MB.
**Everything is dry-run unless you pass `--live`.**

```
AvengersAgents/
├─ main.py                 CLI entry (repl / say / route / onboard / startup / ...)
├─ core/
│  ├─ roster.py            the 10 agents: aliases, catchphrases, action namespaces (single source of truth)
│  ├─ router.py            auto-intent routing, English + Hinglish, name optional
│  ├─ safety.py            Captain's hard rules: ownership, gated actions, protected paths, risk levels
│  ├─ orchestrator.py      route -> guard -> [Catchphrase] -> [Plan] -> [Result]; all errors -> Avengers
│  ├─ power.py             open-work check, confirmation, 5 s abortable countdown
│  ├─ draft.py             Draft-First / Send-Later gate
│  ├─ startup.py           Task Scheduler "At log on" (+10 s) / Startup-folder registration + validator
│  ├─ onboarding.py        6-question wizard      config.py  validated atomic JSON config
│  ├─ netguard.py          blocks all non-loopback sockets (offline/hybrid)
│  ├─ sysinfo.py           stdlib-only hardware scan  io.py text.py logger.py paths.py types.py
├─ agents/                 avengers, iron_man, thor, spider_man, vision, strange, hulk, jarvis, captain, doom
├─ memory/config.json      created by the wizard      logs/avengers.log   rotating, <1 MB
├─ ui/ voice/ models/      empty placeholders for later phases
└─ tests/test_phase1.py
```

## Run the tests
```
python -m unittest discover -s tests -t . -v          # safe: nothing is really deleted/shut down
set AVENGERS_LIVE_TESTS=1 && python -m unittest tests.test_phase1.TestDoom   # opt-in: deletes TEMP files only
```

## Test every rule by hand (bash or PowerShell; `python main.py --help` for all flags)

| Rule | Command | Expected |
|---|---|---|
| Roster & catchphrases | `python main.py agents` | 10 agents with aliases |
| Auto-route, no name | `python main.py route "downloads clean karo"` | agent `hulk` |
| Auto-route power | `python main.py route "PC shutdown kar do"` | `avengers` / `power.shutdown` |
| Alias routing | `python main.py route "Spidey open youtube"` | `spider_man` |
| Format | `python main.py say "volume badhao"` | `I'm Iron Man. -> plan` then `-> result` |
| Power is Avengers-only | `python main.py route "Iron Man, shutdown the PC"` | agent `avengers`, note "Avengers-only" |
| Negation is safe | `python main.py route "shutdown mat karo"` | `core.noop` |
| Shutdown needs confirm | `echo no \| python main.py say "shutdown"` | "cancelled - nothing was changed" |
| Unsaved-work check | `echo confirm \| python main.py --simulate-open "WINWORD.EXE=Report - Word" say "restart"` | warns, "confirm" is refused, needs `confirm anyway` |
| Fail-closed if unknown | `echo confirm \| python main.py --simulate-open unknown say "sleep"` | refused (needs `confirm anyway`) |
| 5 s countdown | `echo confirm \| python main.py --simulate-open none say "shutdown"` | 5...1 then `[DRY-RUN] would execute` |
| Abort ("Stop") | add `--abort-after 2` to the line above | `ABORTED during countdown` |
| Abort interactively | `python main.py --simulate-open none say "shutdown"`, answer `confirm`, then type `stop` (no Enter needed) or press Esc / Ctrl+C | aborts instantly |
| Draft-first | `python main.py repl`, then: `type "hello" in vs code chat` -> `Bhej do` | typed, NOT sent; sent only after `Bhej do` |
| Draft not auto-sent | in the repl: `type "x" in word` -> `don't send` / `send me the file` / `yes` | never sends |
| Deletion confirm | `echo no \| python main.py say "delete \"C:\Temp\a.txt\""` | cancelled; file untouched |
| Protected paths | `python main.py say "delete C:\Windows\System32"` | `REFUSED`, no prompt |
| Delete is Doom-only | `python main.py route "Hulk delete C:\a.txt"` | agent `doom` |
| Network blocked | `python main.py netcheck` | `BLOCKED ok` x2 |
| Startup rules | `python main.py startup show` / `startup validate` | LogonTrigger, PT10S, InteractiveToken, LeastPrivilege |
| Install / remove startup | `python main.py startup install` / `startup remove` / `startup status` | per-user task, no admin |
| Onboarding | `python main.py onboard --reset` (interactive) | 6 questions -> `memory/config.json` |
| Onboarding (scripted) | `python main.py onboard --reset --answers answers.json` | 7 answers: wake, lang, hw ok, apps, profiles, mode, level |
| RAM footprint | `python main.py status` | `ram_mb` about 25 |

Real actions need `--live`, e.g. `python main.py --live say "restart"`. Even then every gate above still applies.

## Phase 2: universal apps, any browser, any UI
Optional extras: `pip install -r requirements.txt`. Each one loads only when its feature is used, and a missing one gives a clear message instead of a crash.

New modules: `core/apps_index.py` (Start Menu + App Paths + built-ins + running windows, saved to `memory/apps_index.json`),
`core/winapi.py` (ctypes window control), `core/browsers.py` (multi-browser detection and profiles), `core/ui_auto.py`
(shortcut, then UI Automation, then coordinates), `core/sysctl.py` (volume, brightness, screenshots), `core/fileops.py` (Hulk engine), `core/intent_args.py`.

| Agent | Try (add `--live` for real actions) |
|---|---|
| Iron Man | `open <any app>`, `notepad kholo`, `minimize word`, `snap vs code left`, `close notepad`, `volume 40`, `volume badhao`, `mute`, `brightness 70`, `screenshot lo`, `rescan apps` |
| Spidey | `python main.py browsers`, `open chrome profile work`, `firefox profile "dev" kholo`, `open github.com in edge`, `search "python asyncio" on youtube`, `new tab`, `tab 3`, `go back`, `refresh` |
| Thor | `type "hello" in notepad` then `bhej do`, `type "cats" in the "Search" box in notepad`, `click "Insert" in word`, `click at 500,300 in paint`, `make it bold and italic in word`, `select line in notepad`, `inspect notepad` |
| Hulk | `organize downloads`, `sort desktop by date`, `rename files in "C:\Pics" add prefix "trip_"`, `... replace "IMG" with "Goa"`, `rename "*.jpg" files in "C:\Pics" number as "goa"`, `undo last organize` |

Tests: `python -m unittest tests.test_phase2 -v` runs 57 tests, all against fake backends. Nothing real is launched, clicked or typed.

Phase 2 shields:
- **Login pages** are hands-off: no typing or clicking. Spidey adds a Captain America warning.
- **Password, PIN, OTP and card fields** are never touched. If a field can't be verified as safe, nothing is typed.
- **Send and submit controls** ("Send", "Sign in", "Pay", Enter) are never clicked. Only the DraftGate sends, and only into the same window the draft was typed in.
- **Apps** launch only from the index, with no shell. Closing is a polite WM_CLOSE, and system and Avengers processes are protected.
- **URLs** must be http(s). Offline mode asks before every web open.
- **Hulk** has a mandatory preview and confirmation and uses rename only: it never overwrites or deletes. Every run writes an undo journal.

## Phase 3: offline voice, Vision monitor, floating HUD

```
python main.py --hud               # floating logo; click it for its options (mic, type, info, stop, exit)
python main.py --hud --voice       # + push-to-talk on Ctrl+Shift+A (press again while busy = STOP)
python main.py --voice             # console + voice, no HUD
python main.py hud-demo            # 9 s visual tour of the HUD states, then exits
python -m unittest tests.test_phase3 -v   # 37 tests, everything mocked (no mic, no speech, no window)
```
Plain CLI (`repl`, `say`, `route`) is unchanged and dry-run by default. `--dry-run` forces it, and `--live` can't be combined with it.

### One-time setup (you run these; Avengers itself never downloads anything)
```
pip install sounddevice faster-whisper pyttsx3
huggingface-cli download Systran/faster-whisper-tiny --local-dir models/faster-whisper-tiny
:: optional wake word (Indian-English small model, ~36 MB):
::   pip install vosk   and unzip vosk-model-small-en-in-0.4.zip from alphacephei.com/vosk/models into models\
:: optional natural voice:  pip install piper-tts  and put e.g. en_US-lessac-medium.onnx + .json in models\piper\
```
Optional `voice` block in `memory/config.json` (all keys optional):
```json
"voice": {"mode": "ptt", "hotkey": "ctrl+shift+a", "stt_model": "tiny", "danger_min_confidence": 0.75,
          "tts": true, "idle_unload_sec": 120}
```
`mode` is `ptt` (mic off until the hotkey), `wake` (always listening, needs vosk) or `muted`; clicking the mic bubble changes it and is remembered. `stt_model` can be `base`, which is slower but more accurate (download `faster-whisper-base` to match).

### RAM and CPU budget (measured on this i3 / 8 GB)
| State | Process RAM | CPU |
|---|---|---|
| HUD + Vision monitor + PTT hotkey, idle | ~45 MB | 0.0% (3 s sample) |
| + Whisper tiny loaded (only after you speak; unloaded after 2 min idle) | ~+150 MB | ~1–2 s burst per command, 2 threads, below-normal priority |
| + wake-word mode (Vosk) | ~+50 MB | low; recognizer runs only when the room is louder than the noise floor |
Whisper refuses to load when less than 300 MB of RAM is free, rather than pushing Windows into swapping.

### Always listening (`voice/wake.py`, `voice/engine.py`)
- Say "Avengers Assemble", "Avengers" or "Jarvis" first, then the command, in one breath or after a pause: "Jarvis, volume 40". A name only counts at the start of what you say.
- After a reply you have 30 seconds for the next command without a name (`"follow_sec"` in the `voice` block, 0 = off). In that window only clear commands count, never a shutdown, restart or sleep; other talk is ignored and does not close it.
- **Calls:** while another app uses the mic (`voice/mic_use.py` reads Windows' own mic-in-use record), it stops listening, and all replies are written instead of spoken, in every mic mode. The mic bubble then says "Listen in meeting": it allows listening for that call only. The hotkey always works. `"quiet_in_meetings": false` in the `voice` block turns this off.
- `"wake_names": ["avengers", "jarvis"]` in the `voice` block sets the short names.

### Mic safety
- Shutdown, restart, sleep or delete **by voice** is refused below the confidence floor (default 75%, never below 60%).
- Above the floor it still needs a second, explicit confirmation: a **HUD click**, a typed answer, or a clear spoken `confirm shutdown` / `confirm delete`. Special gate phrases, such as `confirm anyway` and `delete permanently`, must be spoken exactly. A spoken "haan" or "yes" is never enough for these.
- "Send" or "bhej do" by voice needs the same confidence. A waiting draft also shows "Send it" and "Don't send" bubbles round the logo.
- Avengers never listens while it is speaking, so it can't hear itself. Whisper's typical noise phrases ("thank you for watching") are discarded. Recognized text is not logged.
- **Stop and mute phrases** act at once, even while a command is running (`control_of` in `core/text.py`):

  | Say or type | Effect |
  |---|---|
  | `stop`, `ruko`, `ruk jao`, `avengers stop` | Kill switch; commands still waiting are dropped too |
  | `mute karo` / `unmute karo` | Mutes every other app; the agents stay audible (`core/appmute.py`, HUD / voice mode with `--live`) |
  | `avengers mute`, `avengers chup ho jao` / `avengers bolo`, `avengers unmute` | Only the agents go silent / speak again; work continues |
- **Kill switch** (the HUD's "Stop now" bubble, the hotkey while busy, `stop` in the console, or "stop"/"cancel" in wake mode) aborts the power countdown, closes the modal as Cancel, stops the recording and speech, halts a Hulk batch (finished moves stay undoable), and drops the pending draft.

## Phase 4: full-screen agent effects
Whenever an agent starts work, its short animation plays over your screen. Clicks and typing pass straight through to the app underneath, and the effect never takes focus. The agent's work runs at the same time; the animation never delays it.

```
python -m ui.prep_assets --sheet            # one-time: images/ -> ui/assets/icons/*.png (+ _preview.png)
python main.py effect-demo all              # the 10 effects back-to-back (Doom held 2.5 s)
python main.py effect-demo thor             # one agent (aliases work: spidey, caps, victor, stark...)
python main.py effect-demo all --shot fx    # also saves headless stills fx/fx_<agent>.png
python main.py --hud --voice --no-fx        # assistant without effects
python -m unittest tests.test_effects -v    # display mocked (no window is created)
```
**Fine-tuning:** every duration, size, position, colour and anchor is in `EFFECT_CONFIG` at the top of `ui/effects.py`. That includes Iron Man's palm `hand_anchor` and Spider-Man's web `hand_anchor`. Anchors are fractions of the sprite image.

**Thor's hammer** is an original 3D picture made by `python -m ui.hammer_art` (needed only to change it; it uses numpy, the app doesn't). The rune's glow is a second picture. `hammer` (size) and `spin` (degrees it turns while falling) are in `EFFECT_CONFIG`. The corner logo is still `thor.png`.

**Pop and fly home:** near the end of every effect, the agent's logo pops and flies on a soft arc into the HUD logo spot. That's the top-right corner by default, or wherever you dragged the logo. It lands with a ring flash, and the HUD logo appears underneath at that moment. Timing is set per agent with `dock_at` and globally under `"dock"` in `EFFECT_CONFIG`.

**Drag and drop:** drag the logo anywhere on the screen. It can't go off-screen, and the spot is saved in `memory/hud_pos.json`, so it comes back there after a restart. A plain click (no drag) opens or closes the option bubbles. To reset the spot, delete that file.

**HUD:** there is no box or panel, only the logo (pulse ring, health dot, and a small red stop button while an agent works). 6 s after a result it turns back into the Avengers logo.

- **Click the logo:** its options pop out as bubbles round it: the mic (shows "Press to talk", "Always listening" or "Mic off"; click to switch), "Type here", "Laptop status" (last answer, processor, memory, battery), "Stop now" and "Close app". Pointing at one shows a line that explains it. They go back in after 8 s, on a second click, or when you drag. A right click shows the same options as a plain menu.
- **Speech bubble beside the logo:** "Listening...", what was heard, "Didn't catch that.", the typing field, and questions that need a typed answer (Enter = OK, Esc = cancel).
- **Draft waiting:** "Send it", "Don't send", "Laptop status" and "Stop now" come out by themselves and stay until you choose.
- Pictures and layout are in `ui/bubbles.py`. Once the bubbles are out, nothing is redrawn.

**News waits:** a failure (amber Avengers) or a Vision alert plays after the running effect instead of cutting it. A new command still cuts it at once.

**Misheard words:** `core/heard.py` maps what the small speech model often writes ("note pad", "new te kholo", "anadu karo") to the command you said. It works on voice only, never turns anything into a shutdown or a delete, and leaves dictated text alone.

**YES / NO:** with the HUD, only a delete asks. The question floats under Dr. Doom with two turning molecules, YES (crimson) and NO (emerald) (`ui/molecule.py`). Click one, press `N` / `Esc` for NO, or answer by voice: Doom speaks the question with the file names, then (with `--voice`) the mic opens by itself, also for typed commands, until the question closes. Say "confirm delete" or "no" / "nahi" (a permanent delete also asks for "delete permanently"); a muted mic stays closed. The atoms of NO go dark as time runs out; no answer within 45 s = NO. Everything else runs without asking; shutdown and restart keep their 5 s countdown (Stop aborts) and are declined while unsaved work is open. `"ask_only_for_delete": false` in `memory/config.json` brings the other questions back. Without the HUD nothing changes.

**When each effect plays:**
- The same agent again within 60 s plays 1.6x faster (`repeat_speed`). While a full-screen video, game or slideshow is in front, only the small HUD logo shows.
- The agent's effect plays when it starts a command.
- Any failure plays Avengers in amber.
- A Vision RAM/battery alert plays the red sonar pulse.
- Dr. Doom floats in the screen centre above a magic box that lists his work live. It turns crimson while he waits for Confirm/Cancel.
- Dr. Doom's emerald/crimson border stays up only while the delete Confirm/Cancel question is open, and clears the moment you answer. Nothing else can cover it, and it auto-clears after 180 s.
- **Stop**, the Kill switch or the hotkey hide any effect within one frame.

**How it stays light:**
- Each effect is a few layered windows plus 10–45 tiny particle windows that are drawn once and then only move and fade. Pillow draws straight into their bitmap memory, so there's no per-frame conversion.
- Slides, fades, shakes and the Doom pulse only move or fade windows, so they cost almost nothing.
- Drawing cost measured on this i3 without a display: 6-46% of one core while an effect plays (measured before the Iron Man blast was added); showing it on the real screen adds to that. 0% between effects.
- Windows and bitmaps are destroyed after every effect.

**Assets:**
- `spiderman_3.jpg` didn't exist, so `spiderman.jpg` is used. It has the red background and the web to the top-right.
- `friday.avif` is decoded by Windows' built-in codec (WIC), so no extra package is needed.
- Vision uses `vision_2.jpg`; `light_anchor` in `EFFECT_CONFIG` marks the light on the forehead.
- The Iron Man blast cutout is a soft-edged vignette, because the fire background can't be cut out cleanly.
- Iron Man fires a ball of energy from his palm that blows up in the middle of the screen (`target`, and `blast` = size, in `EFFECT_CONFIG`).
- Logos cut out of dark pictures get a dark body behind them (`SOLID` in `ui/effects.py`), so they have no holes on a white window. The PNG files are unchanged.

## Phase 5: Hindi fallback model, character voices, Avengers theme

Everything here is optional and stays offline. If a file or package is missing, the feature turns itself off quietly.

```bash
python main.py llm-check              # fallback model ready? (package, model file, free RAM vs needed)
python main.py sfx-check              # clips per agent, theme, Piper voices, voice profiles
python main.py sfx-check --play theme # play the theme once (or: --play hulk)
python main.py --hud --voice --no-llm # run without the fallback model
```

### 1. Fallback model for commands the rules don't understand (`core/fallback_llm.py`)
- **When it runs:** only when the router returns "unknown". Anything the rules match never touches the model.
- **Setup (you run these):**
  - `pip install llama-cpp-python`
  - put `qwen2.5-1.5b-instruct-q4_k_m.gguf` in `models/`
- **What it does:** it rewrites the request as one plain English command, such as "open chrome", and that command goes through the router again. From there it takes exactly the same path as a typed command: Captain's checks, the voice-confidence floor, Dr. Doom's delete confirmation, Draft-First, and Avengers-only power with its confirmation and countdown.
- **Extra rules for guessed commands:**
  - You are asked *"I understood '…'. Do it?"* first, unless the command only reads (status, help, inspect).
  - The model can never press Send.
  - A guess is cut to a single action; chained commands are dropped after the first one.
  - If there's no action, its reply is simply shown and spoken.
- **Language of the agents (HUD / voice, `core/langs.py`):** every start is in English. The agents switch only when you ask: "Hindi me baat karo" / "switch to Hindi", and "English me baat karo" to go back. The language of an ordinary command changes nothing. The dialogue is always English; in Hindi the rest is Hindi (voice) with Hinglish on screen. To start in Hindi, set `"talk_language": "hindi"` in `memory/config.json` (`auto` = follow each command, also by saying "auto language"). Each agent speaks Hindi at the pitch of its English voice. Without a Hindi Windows voice the agents speak English. A message without a translation stays English.
- **Reply language (chat):** set `"reply_language"` to `"hinglish"`, `"hindi"` or `"english"` in `memory/config.json`. If it's not set, the wizard's language is used. Anything typed or spoken in Devanagari always gets a short Hindi reply.
- **Hindi by voice:** the speech model writes Roman Hinglish by default. Set `"voice": {"stt_language": "hi"}` (or `"auto"`) to get Devanagari text, which then goes to the fallback model.
- **RAM and CPU:**
  - Nothing is loaded until the first unmatched command.
  - It refuses to load unless free RAM is at least the model size plus 350 MB (about 1.35 GB). Override with `"llm": {"min_free_mb": …}`.
  - It runs at below-normal priority and unloads after 120 s idle (`"llm": {"idle_unload_sec": …}`).
  - Stop or Kill ends the answer token by token.

### 2. Character voices and catchphrase clips (`voice/tts_profiles.py`)
- **Clips:** drop short `.wav` clips in `voice/sfx/<agent>/`, for example `voice/sfx/hulk/smash.wav`.
  - One is picked at random and played right before that agent's spoken reply.
  - When a clip plays, the spoken catchphrase is skipped, because the clip is the catchphrase.
  - Stop cuts the clip and the sentence at once.
- **Voice profiles:** each of the 10 agents has a Windows-voice rate and pitch, an optional Windows voice name, a Piper speaker id and a Piper speed. For Windows voices it also has `level` (loudness in dB), `body` (weight that small speakers can play) and `echo` (`voice/voicefx.py`). Voices added in Windows Settings > Time & language > Speech (Mark, Hindi) are found too.
  - **Piper (preferred):** any `models/piper/en_*.onnx`. One multi-speaker model gives ten different voices through the speaker ids. Devanagari replies use `models/piper/hi_IN-*.onnx`.
  - **Windows voice fallback (pyttsx3):** pitch is shifted by playback rate, with the speaking rate compensated. Hindi uses an installed Hindi Windows voice if there is one.
  - If no voice is available at all, replies stay text-only. Nothing crashes.
- **Override per agent:** in `memory/config.json`, for example `"voice": {"profiles": {"thor": {"rate": 150, "pitch": -5}}}`. Turn clips off with `"voice": {"sfx": false}`.
- **Playback:** `voice/wavplay.py` is a tiny player built on Windows' own sound API. Sounds mix instead of cutting each other, and stopping is instant (measured at 9 ms). No package is needed.

### 3. Avengers entrance theme
- Put a 2–4 s `voice/sfx/avengers/theme.wav` in place. It starts on the first frame of the Avengers effect, together with the centre glow.
- **Settings** (in `EFFECT_CONFIG` in `ui/effects.py`): `theme_volume` (0.0–1.0, default 0.7), `theme_cooldown_sec` (default 30) and `theme_max_sec` (default 4).
- It never overlaps itself and never repeats within the cooldown.
- Stop, Kill or the hotkey cut it at once.
- It is not played for the amber error variant.

## Phase 6: final catchphrases, theme song, "Avengers assemble"

### Catchphrases (locked; `core/roster.py`)
| Agent | Primary (printed on every reply) | Spoken alternate |
|---|---|---|
| Avengers | *theme music* (`voice/sfx/avengers/theme.wav`); spoken line "Avengers Assemble!" | |
| Iron Man | "I'm Iron Man." | |
| Thor | "Bring me the task!" | "Bring me Thanos!" |
| Spider-Man | "Your friendly neighborhood Spider-Man!" | |
| Hulk | "Hulk smash!" | |
| Vision | "I am Vision." | |
| Doctor Strange | "Time and memory aligned." | |
| J.A.R.V.I.S (old name "Friday" still works) | "Scanning now, sir." | |
| Captain America | "Shield up. You're safe." | |
| Dr. Doom | "Doom awaits your decree." | |

- **Spoken replies:** they rotate primary → alternate → primary. A clip in `voice/sfx/<agent>/*.wav` replaces the spoken line.
- **Avengers replies** never use the theme as a clip; the theme belongs to the effects only.
- **Safety blocks** now read "Captain America BLOCKED - …". Captain's dialogue would be confusing in front of a refusal.

### Theme song (from your MP3)
- Your song is in MP3 format. Playing MP3 directly takes about 1.4 s to start on this laptop, which is too slow to sync with the animation. So it is converted once, offline, with Windows' own decoder (no ffmpeg):
  ```bash
  python -m voice.prep_audio avengers_.mp3                         # first 4 s (silence skipped) + 0.6 s fade-out
  python -m voice.prep_audio avengers_.mp3 --start 3.2 --seconds 3.5   # pick a different part of the song
  ```
  The result is `voice/sfx/avengers/theme.wav`, which starts in under 10 ms. The same command converts MP3 catchphrase clips: `--out voice/sfx/hulk/smash.wav --seconds 2`.
- **Settings** (in `EFFECT_CONFIG`): `theme_volume` (0.0–1.0), `theme_cooldown_sec` (30) and `theme_max_sec` (4).
- **When it plays:**
  - With the normal Avengers effect, it respects the cooldown.
  - "Avengers assemble" ignores the cooldown and restarts the theme from the top, still with only one copy playing.
  - Stop, Kill or the hotkey cut it at once.

Every start of the app (`--hud` and/or `--voice`) opens with this same cinematic. Turn it off with `"startup_assemble": false` in `memory/config.json`.

### "Avengers assemble" (`core.assemble` + `ui/effects.py` `assemble`)
- **Trigger:** say or type exactly "Avengers assemble" (also "assemble", "hey avengers assemble", "avengers assemble karo"). It routes to Avengers as `core.assemble`.
  - It is a cinematic greeting only: no question, no gate, no action of any kind.
  - Inside a longer command it does nothing special. With the wake word set, "avengers assemble volume 40" is still a volume command.
  - In a chain, such as "avengers assemble then shutdown pc", every other clause keeps its own confirmations.
- **What you see** (3.5 s, tune everything in `EFFECT_CONFIG["agents"]["assemble"]`):
  1. **0.0 s:** the theme starts, and the 9 agent logos fly in from the corners and edges, accelerating with a slight swirl and a 2.5D zoom (`spawn`, `converge`).
  2. **1.0–2.2 s:** the Avengers emblem pops in at the centre, as the front-most window. The 9 logos shrink and fade behind it, onto a dark disc, while purple and gold glow rings expand (`merge`, `emblem_in`, `glow`, `rings`, `merge_scale`).
  3. **2.2–3.5 s:** the glowing emblem holds, then flies into your HUD logo spot, wherever you dragged it (`dock_at`). Every window is then destroyed.
- **Preview:** `python main.py effect-demo assemble`
- **Measured on this i3:**
  - frames take 11 ms on average (28 ms worst, inside the 33 ms budget);
  - about 42–50% of one core for the 3.5 s;
  - 43 MB of process RAM after the demo;
  - 0.0% CPU afterwards.
  - Checked live: the emblem window is above all 9 logo windows, and clicks under it reach the app beneath.

## Phase 7: cut / copy / paste for text and files, and new folders

### Text in any app (Thor, `ui.edit`, routine risk)
- Commands: `notepad me sab copy karo`, `cut this`, `paste in word`, `undo in word`, `redo`, `show clipboard`.
- Thor focuses the window (or asks which one), then presses the standard shortcut (Ctrl+C, X, V, Z, Y; "all" adds Ctrl+A first).
- It refuses login windows, and never pastes into or cuts from a password field.
- `show clipboard` is read-only: it shows the text (shortened) or the list of copied/cut files.

### Files and folders (Hulk, `core/filecopy.py`)
- Commands:
  - `copy report.pdf to desktop`
  - `downloads se report.pdf desktop pe copy karo`
  - `move report.pdf from downloads to documents`
  - `copy photos folder to d drive`
  - `copy "C:\full\path.pdf"` (no destination: put on the Windows clipboard, then Ctrl+V in Explorer)
  - `paste in downloads` (pastes files copied or cut in Explorer)
  - `naya folder banao Projects desktop pe`
- Bare file names are looked up in the named folder, else in Downloads, Desktop and Documents. If a name is in more than one, Hulk asks for the folder instead of guessing.
- Every copy, move and paste shows a PREVIEW, checks free space, and asks for `confirm`. In dry-run nothing is touched, not even the clipboard.
- **Never overwrites:** a taken name gets " (1)", " (2)" and so on. Data is written with exclusive create to `name.avengers-part`, then renamed when complete. A stopped copy is therefore clearly marked and never mistaken for a finished file.
- **Never deletes:** a move is a same-drive rename. A move to another drive is refused ("say copy instead"), because it would mean deleting the original, which is Dr. Doom's job.
- **Refuses:** system and program folders, the Windows drive root, moving whole user folders (Desktop, Downloads and so on), and copying a folder into itself. Limits: 500 items and 20,000 files per batch.
- Moves are journaled, so `undo last organize` puts them back. Copies are listed in `logs/hulk_copies_*.json`.
- The Stop/Kill switch is checked between files and between 1 MB chunks.
- Tests: `tests/test_phase7.py` (27 tests).

## Models: one store, and fine-tuning in Colab
- **One local store.** Every model lives once in `models/`. `models/manifest.json` records its size and SHA-256 fingerprint.
  - `python main.py models` lists the models.
  - `models verify` re-hashes them and reports changed, missing or duplicate files and large download caches. It never deletes.
  - `models install FILE` copies a GGUF into the store without overwriting and registers it. A file with the same fingerprint is never stored twice.
  - `models use NAME` switches the fallback model.
- **The fallback model in use now** is the fine-tuned `avengers-qwen0.5b-v1-q4_k_m.gguf` (379 MB, about 430 MB RAM while loaded). The stock Qwen2.5-0.5B is still in the store.
- **Fine-tuning:** see [training/README.md](training/README.md).
  - The dataset is generated locally, and every command in it is checked against the router.
  - The notebook `training/avengers_finetune.ipynb` trains on a Colab T4 and produces a 0.5B GGUF of about 400 MB that uses a short prompt.
  - `python -m training.evaluate` scores any model on this laptop.
- **Short prompt.** A fine-tuned model is installed with `llm.prompt = "short"`: about 25 prompt tokens instead of about 250, so it answers sooner on the CPU.

## Phase B: faster and more accurate understanding

Three layers, cheapest first:

| Layer | Cost | When it answers |
|---|---|---|
| Rules (`core/router.py`) | about 0 ms | Every request it is sure of |
| Tiny intent classifier (`core/intent_clf.py`) | 1–2 ms, about 0.5 MB file | The rules don't know or aren't sure, and it is fairly sure itself |
| Fine-tuned LLM (`core/fallback_llm.py`) | about 1–2 s, about 430 MB while loaded | Everything still left (chat, unusual wording) |

- The classifier's command is routed again by the rules, so every safety gate still applies. A different action than the rules' still asks "I understood …, do it?".
- `--no-clf` turns the classifier off.
- **Measured** on the 100 held-out v1 test requests:
  - End to end went from 82% (Beta) to 89%.
  - The LLM is needed for 38% of requests instead of about 63%.
  - The median request takes 1.5 ms.
- **Router fixes:**
  - "youtube pe … search karo" now searches YouTube for the words before the verb.
  - "saari windows minimize karo" and "show me the desktop" minimize all windows (Avengers' own console stays).
  - "wapas jao" and "pichla page kholo" go back.
  - "is tab ko hatao" closes the tab; before, it went to Dr. Doom.
  - "search for …", "weather in …" and "who is …" open a web search; before, they reached a stub that did nothing.
  - "jo files copy ki thi wo desktop me chipka do" pastes.
  - "usko band karo" and "close it" ask which app.
- **New safety rule:** when the rules understood an ordinary request but weren't sure, the LLM's second look can never turn it into power or delete. Once, "usko band karo" became "shutdown".
- **Dataset v2** (see [training/README.md](training/README.md)):
  - every intent has at least two phrasings per language;
  - v1's weak spots get new phrasings;
  - test phrasings are never in training.
  - Retrain the classifier locally with `python -m training.train_intent`.

## J.A.R.V.I.S.: files and storage (`agents/jarvis.py`, `core/storage.py`)
| Say | What he does |
|---|---|
| "Jarvis, storage kahan bhara hai" | What fills the drive: by type and the biggest folders |
| "sabse badi files dikhao" | Your 20 biggest files |
| "duplicate files dhoondo" | Files with the same content (names do not matter) and the space the extra copies use |
| "purani files dikhao", "2 saal purani files dikhao" | Files not changed for 6 months, or the time you say |
| "resume dhoondo", "Jarvis, where is my marksheet pdf" | Finds by name and opens it; asks which one if there are several |
| "Jarvis, open the report" | Opens `agents_output/Storage Report.xlsx` with the full lists |

- **He only looks.** Nothing is changed, moved or deleted. Programs and scripts are never started, only shown in their folder.
- Lists cover your own files of 1 MB and more, without Windows, program and code folders. OneDrive files that are only online count as 0 and are never opened (that would download them).
- Measured on this laptop: your own files 7 s, duplicates about 1 minute, "what fills the drive" about 70 s. Program folders get at most 60 s; if that is not enough, apps, Windows and system files are shown as one number (used space minus your files). A scan is reused for 15 minutes; "dobara" makes a new one.
- **Terminal (`core/terminal.py`):** he runs a command without a window and shows what it printed: up to 6 lines in the speech bubble, more in Notepad (`agents_output/Terminal Result.txt`).
  - In plain words: "kaunsi app sabse zyada RAM le rahi hai" (or CPU), "mera IP address", "wifi ka naam / signal", "internet chal raha hai", "laptop kab se chalu hai", "laptop ki details", "downloads me kya hai", startup apps, Windows updates, printers, open ports.
  - Exact: "terminal me ipconfig chalao", "run command systeminfo", "terminal me dir C:\\folder dikhao", "terminal me python version".
  - Only a fixed list of commands that look. No shell is used, so `&`, `|` and `>` cannot chain anything on; everything else is refused with a reason. To add one, edit `ASK` or `_OPTS`.
- "Jarvis, search the news" goes to Spider-Man (browser).
- Tests: `tests/test_jarvis.py`, `tests/test_terminal.py`, `tests/test_wake.py`.

## Hard guarantees (cannot be lowered by any permission level, alias, or config)
- `power.*` runs only in Avengers; `delete.*` only in Doom; `ui.send` / `web.submit` cannot be dispatched at all, only the DraftGate can send.
- Power: open-work check -> exact confirmation -> 5 s countdown -> final abort re-check. EOF, Ctrl+C, an unknown window state, or a stop word all mean NO.
- Delete: absolute paths only, protected-path refusal (checked literally and after symlink resolution), item cap of 200, listing, confirmation, Recycle Bin by default (permanent needs a second typed phrase).
- Send: only the exact phrases `send` / `bhej do` (and a few variants) release a draft, once, within 120 s, and any other command drops the pending draft.

## Known limits (honest list)
- Phase 2+ agents other than Vision, Hulk (preview), Thor (draft staging, simulated), Doom and Avengers are routing stubs.
- Unsaved-work detection is heuristic (known editors, `*`/dot titles, unknown state). Windows exposes no universal "unsaved" flag.
- netguard covers Python sockets. A child process such as curl would be outside it, and Phase 1 spawns none.
- The rule router understands Roman-script Hinglish only. Devanagari input is handled only by the optional fallback model.
- The fallback model needs about 1.35 GB of free RAM. On this laptop at about 89% RAM use it will often refuse, with a clear message, until some apps are closed.
- Your theme is converted from `avengers_.mp3` (kept in the project root as the source). No catchphrase clips or Piper voices ship with the project.

## Beta package: install on other Windows 11 PCs

Build (on this PC, from the project folder):

```
python -m release.build                  # -> build/Avengers-Beta-<version>.zip  (Whisper tiny)
python -m release.build --whisper base   # more accurate speech model, slower, +65 MB
```

The build packs the app (no Python needed on the other PC), the fine-tuned model, the Whisper model, the
sounds and `defaults.json` (which model and prompt style a fresh install starts with). It never packs
personal files: `memory/` (config, apps, HUD position), `logs/`, training data or voice recordings. The build
stops if any of them slip in.

On the other PC: unzip, double-click **Install Avengers.cmd**. It installs per user (no admin) to
`%LOCALAPPDATA%\Programs\Avengers`, adds Start Menu and Desktop shortcuts and a Settings > Apps entry, then
runs the 6-question setup. Updating = installing a newer zip; that PC's `memory\` and `logs\` are kept.

- `Avengers` shortcut = `--hud --voice --live` (real actions). "Avengers (practice ...)" = dry-run.
- `Avengers.exe voice-check [--listen 4]`: microphones, speech model load and speed, and what it hears.
- `Avengers.exe llm-check`, `netcheck`, `status`: same as `python main.py ...`.
- Not code-signed yet: Windows may show "Windows protected your PC" > More info > Run anyway.
