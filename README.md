# Assemble-Assistant

A safety-first, offline Windows voice assistant for Hinglish and English, with a fine-tuning pipeline you can run yourself.

> Unofficial fan project. Not affiliated with, or endorsed by, Marvel or Disney.
> The app comes without Marvel images, icons or music and shows simple placeholder shapes. The character art in the demo video belongs to its owners and is not covered by the MIT license.

[![Demo: agents answering spoken commands](docs/demo.webp)](docs/demo.mp4)

This preview is silent. Click it to [watch the 45-second demo with voices](docs/demo.mp4). It is an animation with sample data, not a screen recording.

## What it does

Type or say a command. It is routed to one of 10 agents, checked against the safety rules, then run.

| Say | What happens |
|---|---|
| `chrome kholo` | Opens Chrome |
| `volume badhao`, `brightness 70`, `screenshot lo` | System controls |
| `github.com kholo` | Opens the site in your browser |
| `type "hello" in notepad`, then `bhej do` | Types a draft, sends only when you say so |
| `organize downloads`, `undo last organize` | Sorts files, and puts them back |
| `Jarvis, storage kahan bhara hai` | Shows what fills the drive (read only) |
| `PC shutdown kar do` | Asks for confirmation, then counts down |
| `shutdown mat karo` | Does nothing |

## Safety

- **Dry-run by default.** Nothing real happens unless you pass `--live`.
- **Delete** asks for confirmation, refuses protected system paths and uses the Recycle Bin by default.
- **Shutdown, restart and sleep** check for open work, ask for confirmation and count down 5 seconds. `stop` aborts.
- **Messages** are never sent without your `send` or `bhej do`.
- **Login pages** are left alone: no typing or clicking.

## Install

Needs Windows and Python 3.11 or newer.

```
git clone https://github.com/Crazy-Rohit/Assemble-Assistant.git
cd Assemble-Assistant
pip install -r requirements.txt
python main.py onboard
python main.py repl
```

Try a command without running anything:

```
python main.py route "volume badhao"
```

When you are ready for real actions:

```
python main.py --live repl
```

## Voice and floating HUD

Download the speech model once:

```
huggingface-cli download Systran/faster-whisper-tiny --local-dir models/faster-whisper-tiny
python main.py voice-check
python main.py --hud --voice
```

Push to talk is `Ctrl+Shift+A`. Add `--live` for real actions.

For the optional "Jarvis, ..." wake word, unzip `vosk-model-small-en-in-0.4` from [alphacephei.com/vosk/models](https://alphacephei.com/vosk/models) into `models/`.

## Models and fine-tuning

I fine-tuned the fallback model (Qwen2.5-0.5B) for these commands myself. Model files are **not** in this repository. Commands the built-in rules know work without any model. For freer phrasing:

1. **Intent classifier** (tiny, trains on your PC in about a minute):
   ```
   python -m training.train_intent
   ```
2. **Fallback language model** (optional): `pip install llama-cpp-python`, then train your own on Google Colab with [training/README.md](training/README.md), or add a stock Qwen2.5-0.5B-Instruct GGUF:
   ```
   python main.py models install path/to/model.gguf --prompt full
   python main.py models use model.gguf
   python main.py llm-check
   ```

## Tests

```
python -m unittest discover -s tests -t .
```

## Known limits

- Windows only.
- Understanding is not perfect: check the plan before you confirm anything.
- The rules read Roman-script Hinglish. Hindi in Devanagari needs the fallback model.
- Unsaved-work detection is a best guess, because Windows has no universal "unsaved" flag.

## Contributing

`main` is stable and `dev` takes new work. Fork the repository, create a branch from `dev` and open a pull request against `dev`.

Detailed design notes are in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## License

MIT, see [LICENSE](LICENSE). Third-party models and libraries keep their own licenses.
