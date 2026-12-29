"""Dialogue in English, conversation in Hindi or English (core/langs.py + session)."""
import time
import unittest
from types import SimpleNamespace as NS

from core import langs
from core.roster import ROSTER
from tests.test_controls import CardHud
from tests.test_effects import fx_session
from tests.test_phase3 import FakeHud, FakeVoice
from voice.engine import VoiceEngine
from voice.stt import Transcript
from voice.tts import Speaker
from voice.tts_profiles import hindi_shift, natural_hz


def hindi_session(**kw):
    s, f = fx_session(**kw)
    s.talk, s.lang = "auto", "hindi"
    return s


class TestLanguageChoice(unittest.TestCase):
    def test_commands(self):
        for t, want in (("Hindi me baat karo", "hindi"), ("ab english me bolo", "english"), ("Speak in English please", "english"),
                        ("auto language", "auto"), ("हिंदी में बात करो", "hindi"), ("english movie search karo", None),
                        ("switch to Hindi", "hindi"), ("Hindi me switch karo", "hindi"), ("hindi mein switch ho jao", "hindi"),
                        ("Hindi bolo", "hindi"), ("switch to english", "english"), ("switch to chrome", None),
                        ("Hindi Mi Bate karo", "hindi"), ("Hindimi switch caro", "hindi"), ("English me bait karo", "english"),
                        ("Hindi main bad karo.", "hindi"),
                        ("open hindi songs on youtube", None), ("search hindi me gaane", None)):
            self.assertEqual(langs.command(t), want, t)

    def test_detect(self):
        for t, want in (("awaaz 40 kar do", "hindi"), ("please set the volume to 40", "english"), ("volume 40", None),
                        ("क्रोम खोलो", "hindi"), ("what is my battery", "english")):
            self.assertEqual(langs.detect(t), want, t)

    def test_auto_follows_and_neutral_keeps_the_last(self):
        s = hindi_session(hud=FakeHud()); seen = []
        for t in ("volume 40", "please set the volume to 30", "volume 20", "volume 40 kar do"):
            s.run_now(t); seen.append(s.lang)
        self.assertEqual(seen, ["hindi", "english", "english", "hindi"])

    def test_starts_in_english_and_only_a_request_switches(self):
        s, _ = fx_session(hud=FakeHud())
        self.assertEqual((s.talk, s.lang), ("english", "english"))
        s.run_now("awaaz 40 kar do"); self.assertEqual(s.lang, "english")
        s.submit("Hindi me switch karo"); s.run_now("please set the volume to 40"); self.assertEqual(s.lang, "hindi")

    def test_spoken_switch_is_fixed(self):
        s = hindi_session(hud=FakeHud())
        s.submit("English me baat karo"); s.run_now("awaaz 40 kar do")
        self.assertEqual(s.lang, "english")
        s.submit("Hindi me baat karo"); s.run_now("please set the volume to 40")
        self.assertEqual(s.lang, "hindi")


class TestReplies(unittest.TestCase):
    def test_english_dialogue_then_hindi(self):
        s = hindi_session(hud=FakeHud())
        s.run_now("Iron Man awaaz 40 kar do", "typed")
        self.assertEqual(s.speaker.said, ["I'm Iron Man.", "आवाज़ 40 प्रतिशत कर दी।"])
        self.assertEqual(s.speaker.meta[1]["english"], "Volume now 40%.")
        self.assertEqual(s.hud.did("show_result")[-1][3], "Volume 40% kar di")

    def test_english_health_answer_is_a_short_sentence(self):
        line = "CPU Intel(R) i3 @ 3.00GHz (4 cores) | RAM 87% used of 7.8 GB | Disk 130.7 GB free of 475.7 GB | Battery 79%"
        self.assertEqual(langs.brief(line), "Battery is at 79 percent, memory is 87 percent full, and 131 gigabytes are "
                                            "free on the disk.")
        self.assertEqual(langs.brief("Volume now 40%."), "Volume now 40%.")

    def test_every_dialogue_is_english_and_unique(self):
        lines = [r.catchphrase for r in ROSTER.values()]
        self.assertEqual(len(set(lines)), 10); self.assertFalse(any(map(langs.is_hindi, lines)))

    def test_failure_and_unknown_messages_never_claim_success(self):
        hi, show = langs.localize("Hulk reported a problem: LookupError: folder not found. No further action was taken.")
        self.assertIn("नहीं हुआ", hi); self.assertIn("folder not found", show)
        self.assertIn("कुछ नहीं बदला", langs.localize("[DRY-RUN] would set volume to 40%.")[0])
        self.assertIsNone(langs.localize("something nobody translated"))

    def test_delete_question_in_hindi_still_needs_the_phrase(self):
        for said, ok in (("confirm delete", True), ("haan", False)):
            s = hindi_session(hud=CardHud(), voice=FakeVoice([Transcript(said, 0.9, 0.0)]))
            s.agent = "doom"; s.ctx.io.say("    - C:\\Temp\\old.txt  (12 KB)")
            self.assertEqual(s.ctx.io.confirm("  Type 'confirm' to move to the Recycle Bin these 1 item(s) "
                                              "(anything else cancels): "), ok)
            self.assertEqual(s.speaker.said[:2], ["क्या मैं यह फ़ाइल रीसायकल बिन में डाल दूँ?",
                                                    "old.txt. Say confirm delete, or say no."])
            self.assertEqual(s.hud.did("confirm")[0][1:], ("Ye item Recycle Bin me daal doon?", "danger"))

    def test_no_hindi_voice_speaks_english(self):
        out = []
        for can, want in ((False, "Done."), (True, "हो गया।")):
            sp = Speaker(backend_factory=lambda: NS(speak=out.append, stop=lambda: None, can_speak_hindi=lambda: can))
            sp.start(); sp.say("हो गया।", english="Done."); sp.wait_idle(3); sp.close()
            self.assertEqual(out[-1], want)


class TestHindiPitch(unittest.TestCase):
    def test_hindi_is_as_deep_as_english(self):
        for en, hi in (("Microsoft David", "Microsoft Hemant"), ("Microsoft Mark", "Microsoft Hemant"),
                       ("Microsoft David", "Microsoft Kalpana")):
            own, rest = hindi_shift(en, hi)
            self.assertLessEqual(abs(own), 5)
            self.assertAlmostEqual(natural_hz(hi) * 2 ** ((own + rest) / 12), natural_hz(en), places=3)
        self.assertEqual(hindi_shift("Microsoft David", "Someone new"), (0.0, 0.0))


class TestWakeWordGuard(unittest.TestCase):
    def test_own_dialogue_does_not_wake_the_app(self):
        sp = Speaker(backend_factory=lambda: NS(speak=lambda t: None, stop=lambda: None)); sp.start()
        e = VoiceEngine({}, None, lambda: False, None, speaker=sp, stt=NS(), recorder=NS()); woke = []
        e._spawn = woke.append
        e._on_wake(); self.assertEqual(woke, ["wake"])
        sp.say("Avengers Assemble!"); sp.wait_idle(3); e._on_wake(); self.assertEqual(woke, ["wake"])
        sp._last_said = time.monotonic() - 5; e._on_wake(); self.assertEqual(len(woke), 2); sp.close()


if __name__ == "__main__":
    unittest.main()
