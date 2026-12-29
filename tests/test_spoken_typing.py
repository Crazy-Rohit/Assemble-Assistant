"""Thor: typing commands spoken without quotes or ':' (python -m unittest tests.test_spoken_typing)."""
import unittest

from core import heard, router
from core.orchestrator import _CLAUSE_SPLIT


class SpokenTyping(unittest.TestCase):
    def check(self, said, text, target):
        d = router.route(said, "avengers")
        self.assertEqual((d.action, d.args.get("text"), d.args.get("target")), ("ui.type_draft", text, target), said)

    def test_words_and_app_are_found(self):
        for said in ("write meeting at 5 pm in notepad", "Type meeting at 5 pm into Notepad.",
                     "type in notepad, meeting at 5 pm.", "write in notepad meeting at 5 pm",
                     "in notepad write meeting at 5 pm", "open notepad and write meeting at 5 pm",
                     "Avengers, write meeting at 5 pm in notepad", "Thor, write meeting at 5 pm in notepad please",
                     "write a note saying meeting at 5 pm in notepad",
                     "notepad me meeting at 5 pm likho", "notepad mein likho meeting at 5 pm",
                     "notepad me meeting at 5 pm likh do", "notepad me meeting at 5 pm type karo",
                     "likho meeting at 5 pm notepad me"):
            self.check(said, "meeting at 5 pm", "notepad")
        self.check("write pay rent on the 5th in notepad yaar?", "pay rent on the 5th", "notepad")
        self.check("notepad me doodh lana hai likh do na", "doodh lana hai", "notepad")
        self.check("type Hello Team in vs code chat", "Hello Team", "vs code")
        self.check("write meeting in room 5 in word", "meeting in room 5", "word")

    def test_write_heard_as_right(self):
        self.check(heard.fix("Right-meeting at 5pm in notepad"), "meeting at 5pm", "notepad")
        self.check(heard.fix("Avengers, right project is done in Word."), "project is done", "word")
        for said in ("right click in word", "Right.", "snap chrome to the right", "right, open notepad"):
            self.assertEqual(heard.fix(said), said)

    def test_no_app_means_thor_asks_which_window(self):
        self.check("write meeting at 5 pm", "meeting at 5 pm", None)
        self.check("write call mom on friday", "call mom on friday", None)

    def test_time_and_links_keep_their_colon(self):
        self.check("write meeting at 5:30 pm in notepad", "meeting at 5:30 pm", "notepad")
        self.check("type https://github.com in notepad", "https://github.com", "notepad")

    def test_unclear_text_is_still_asked(self):
        for said in ("write an email to my boss", "type something in word", "write in notepad", "type in notepad",
                     "write a note in notepad", "type it in word", "type hello in the search box in notepad",
                     "type hello in foobar"):
            self.assertIsNone(router.route(said).args.get("text"), said)

    def test_quotes_and_colon_work_as_before(self):
        self.check('write "Meeting at 5 pm" in notepad', "Meeting at 5 pm", "notepad")
        self.check("type in notepad: Meeting at 5 pm", "Meeting at 5 pm", "notepad")
        self.check("Thor type: hi in word", "hi in word", None)


class DangerWordsInDictation(unittest.TestCase):
    """Text to be typed is never obeyed; a real power / delete command still is one."""

    def test_only_typed(self):
        for said, text, app in (
                ("write shutdown the pc in notepad", "shutdown the pc", "notepad"),
                ("write delete old files in notepad", "delete old files", "notepad"),
                ("write restart the server and delete the logs in notepad", "restart the server and delete the logs", "notepad"),
                ("notepad me shutdown the pc likho", "shutdown the pc", "notepad"),
                ("Hulk, write delete old files in word", "delete old files", "word"),
                ('write "shutdown the pc" in notepad', "shutdown the pc", "notepad"),
                ("type in notepad: delete old files", "delete old files", "notepad"),
                ("write don't forget the milk in notepad", "don't forget the milk", "notepad"),
                ("write open chrome in notepad", "open chrome", "notepad"),
                ("write shutdown the pc", "shutdown the pc", None)):
            d = router.route(said, "avengers")
            self.assertEqual((d.agent, d.action, d.args.get("text"), d.args.get("target")),
                             ("thor", "ui.type_draft", text, app), said)

    def test_real_commands_still_work(self):
        for said, action in (("shutdown the pc", "power.shutdown"), ("Avengers, restart the pc", "power.restart"),
                             ("delete C:\\Temp\\old.txt", "delete.files"), ('delete "C:\\Temp\\write.txt"', "delete.files"),
                             ("write hello in notepad and shutdown the pc", "power.shutdown"),
                             ("delete old files aur notepad me likho", "delete.files"),
                             ("notepad me meeting mat likho", "core.noop"), ("don't write hello in notepad", "core.noop")):
            self.assertEqual(router.route(said, "avengers").action, action, said)

    def test_then(self):
        def parts(said):
            return router.split_clauses(said, _CLAUSE_SPLIT, "avengers")
        for said in ("write shutdown then restart in notepad", 'write "save then shutdown" in notepad'):
            self.assertEqual(parts(said), [said])
        self.assertEqual(parts("write hello in notepad then shutdown the pc"), ["write hello in notepad", "shutdown the pc"])
        self.assertEqual(parts("open notepad then write hello in notepad"), ["open notepad", "write hello in notepad"])
        self.assertEqual(parts("write hello then restart the pc"), ["write hello", "restart the pc"])


if __name__ == "__main__":
    unittest.main()
