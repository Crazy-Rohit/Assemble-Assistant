"""Offline voice pipeline: push-to-talk hotkey, optional wake word, local STT (faster-whisper), local TTS.
Every heavy library is imported lazily; nothing here ever talks to the network."""
