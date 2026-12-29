# Sound clips (local only)

Put short PCM `.wav` files here. Missing files are fine: Avengers simply stays silent.

| Path | Used for |
|---|---|
| `<agent>/*.wav` | Catchphrase clip, about 0.5–2 s. One is picked at random and played right before that agent's spoken reply. |
| `avengers/theme.wav` | Entrance theme, 2–4 s. Played with the Avengers effect. Volume and cooldown are in `ui/effects.py` (`EFFECT_CONFIG`). |

Agent folders: `avengers`, `iron_man`, `thor`, `spider_man`, `vision`, `strange`, `hulk`, `jarvis`, `captain`, `doom`.

Got an MP3? Convert it once, offline: `python -m voice.prep_audio song.mp3` creates `avengers/theme.wav`. For a clip, use `--out voice/sfx/thor/bolt.wav --seconds 2`. Add `--start SECONDS` to pick the part you want.

Check what was found with `python main.py sfx-check`, and play one with `python main.py sfx-check --play theme`.
