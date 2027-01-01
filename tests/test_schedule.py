"""Doctor Strange: words -> time, the Excel file, due / missed / later, routing, cards. Uses temporary files only."""
import os
import tempfile
import threading
import time as clk
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from openpyxl import load_workbook

from agents.strange import Strange
from core import router, schedule as sc
from core.orchestrator import _CLAUSE_SPLIT
from core.types import Decision
from tests.test_card import OnHud as _OnHud, made
from tests.test_phase3 import FakeHud, FakeSpeaker

NOW = datetime(2027, 1, 1, 14, 40)                  # a Friday


class Words(unittest.TestCase):
    def test_when(self):
        D = lambda d, h, m=0: (date(2027, 1, d), time(h, m), "")
        for said, want in {
            "remind me to call mom at 6 pm": ("call mom", *D(1, 18)), "kal 5 baje meeting yaad dilana": ("meeting", *D(2, 17)),
            "roz 9 baje dawai yaad dilana": ("dawai", None, time(9), "Every day"), "remind me at 5:30 to leave": ("leave", *D(1, 17, 30)),
            "parso subah 8 baje bank jana yaad dilana": ("bank jana", *D(3, 8)), "sadhe 7 baje gym yaad dilana": ("gym", *D(1, 19, 30)),
            "remind me on monday at 10 am to send the report": ("send the report", *D(4, 10)),
            "remind me every friday at 4 pm to submit timesheet": ("submit timesheet", None, time(16), "Every Friday"),
            "set a reminder for 15 january at 11 am to pay rent": ("pay rent", *D(15, 11)),
            "friday 3 pm team call yaad dilana": ("team call", *D(1, 15)), "friday 1 pm team call yaad dilana": ("team call", *D(8, 13)),
            "next friday 3 pm team call yaad dilana": ("team call", *D(8, 15)), "remind me to sleep at 11 tonight": ("sleep", *D(1, 23)),
            "remind me to eat at 9 am": ("eat", *D(2, 9)),
        }.items():
            w, rest = sc.parse_when(said, NOW)
            self.assertEqual((sc.subject(rest).lower(), w.day, w.at, w.repeat), want, said)
        self.assertTrue(sc.parse_when("aaj 6 am", NOW)[0].past)
        self.assertEqual(sc.parse_when("in half an hour", NOW)[0].exact, NOW + timedelta(minutes=30))

    def test_routing(self):
        r = lambda s: router.route(s, "avengers")
        for s, op in {"remind me to shutdown the pc at 9": "add", "remind me to delete old files at 5 pm": "add", "aaj ka schedule dikhao": "show",
                      "6 baje wala cancel karo": "cancel", "Doctor Strange, open my schedule file": "open", "show my reminders": "show"}.items():
            d = r(s)
            self.assertEqual((d.agent, d.action, d.args.get("op")), ("strange", "memory.routine", op), s)
        for s in ("shutdown the pc", "delete notes.txt", "search ipl schedule on google", "open calendar", "close chrome"):
            self.assertNotEqual(r(s).action, "memory.routine", s)
        cut = lambda s: router.split_clauses(s, _CLAUSE_SPLIT)
        self.assertEqual(len(cut("remind me to save my work then shutdown at 9")), 1)
        self.assertEqual(len(cut("open notepad then remind me to call mom at 6 pm")), 2)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path, self.state = Path(self.tmp.name) / "My Schedule.xlsx", Path(self.tmp.name) / "schedule.json"
        self.book, self.now, self.cards, self.answers, self.asked, self.opened = sc.Book(self.path, self.state), NOW, [], [], [], []
        self.s = Strange(self.book, self.opened.append, lambda: self.now)
        old = sc.CURRENT
        sc.CURRENT = self.book
        self.addCleanup(lambda: setattr(sc, "CURRENT", old))
        self.ctx = NS(live=True, events=lambda k, card: self.cards.append(card) or True, io=NS(ask=self.ask))

    def ask(self, q):
        self.asked.append(q)
        return self.answers.pop(0) if self.answers else None

    def say(self, raw, op=None):
        args = {"op": op, "raw": raw} if op else router.route(raw, "avengers").args
        self.assertTrue(args.get("op"), raw)
        return self.s.execute(Decision("strange", "memory.routine", "", args), self.ctx).message

    def sheet(self):
        ws = load_workbook(self.path)["Schedule"]
        return [[c.value for c in r] for r in ws.iter_rows(min_row=5) if r[0].value]

    def edit(self, fn):
        wb = load_workbook(self.path); fn(wb["Schedule"]); wb.save(self.path)
        os.utime(self.path, (self.now.timestamp(), self.now.timestamp()))


class Excel(Base):
    def test_add_done_cancel(self):
        self.assertEqual(self.say("remind me to call mom at 6 pm"), "I will remind you today at 6:00 PM: Call mom.")
        self.say("roz 9 baje dawai yaad dilana"); self.say("remind me to buy =milk at 7 pm")
        rows = self.sheet()
        self.assertEqual((rows[0][0], rows[0][1].date(), rows[0][2], rows[0][4]), ("Call mom", date(2027, 1, 1), time(18), "Open"))
        self.assertEqual((rows[1][1].date(), rows[1][3]), (date(2027, 1, 2), "Every day"))           # 9 is over: starts tomorrow
        self.assertIn("already in your schedule", self.say("remind me to call mom at 6 pm"))
        self.say("6 baje wala cancel karo"); self.say("dawai ho gayi")
        rows = self.sheet()
        self.assertEqual((rows[0][4], rows[1][4], rows[1][5].date()), ("Cancelled", "Open", date(2027, 1, 1)))
        self.assertEqual(len(rows), 3)
        self.assertIn("nothing like that", self.say("cancel the dentist reminder"))
        self.assertEqual([vars(i) for i in sc.Book(self.path, self.state).items], [vars(i) for i in self.book.items])

    def test_your_own_edits(self):
        self.say("remind me to call mom at 6 pm")

        def fn(ws):
            ws["A6"], ws["B6"], ws["C6"] = "Dentist", "2 january", "5 pm"
            ws["A7"], ws["C7"], ws["D7"] = "Water", time(16), "every day"
            ws["A8"], ws["B8"] = "No time", date(2027, 1, 3)
            ws["G5"] = "ask about Sunday"
        self.edit(fn)
        msg = self.say("show my reminders")
        self.assertEqual(self.cards[-1]["headline"], "3 reminders"); self.assertIn("row 8", msg)
        self.assertTrue(self.cards[-1]["foot"])
        self.say("call mom ho gaya")
        self.assertEqual(self.sheet()[0][4:7:2], ["Done", "ask about Sunday"])                          # your note stays
        self.assertEqual(self.sheet()[3][0], "No time")

    def test_file_open_in_excel(self):
        self.say("remind me to call mom at 6 pm")
        with mock.patch("core.schedule.os.replace", side_effect=lambda a, b: (_ for _ in ()).throw(PermissionError())
                        if str(b).endswith("xlsx") else Path(b).write_bytes(Path(a).read_bytes())):
            self.assertIn("Excel file is open", self.say("remind me to pay rent at 7 pm"))
        self.assertEqual((len(self.sheet()), len(self.book.items)), (1, 2))
        again = sc.Book(self.path, self.state)                                                          # even after a restart
        again.refresh()
        self.assertEqual(([r[0] for r in self.sheet()], again.pending), (["Call mom", "Pay rent"], []))
        self.assertEqual([p.name for p in Path(self.tmp.name).glob("~*")], [])

    def test_deleted_or_damaged_file(self):
        self.say("remind me to call mom at 6 pm"); self.path.unlink()
        self.say("remind me to pay rent at 7 pm")
        self.assertEqual(len(self.sheet()), 2)
        self.path.write_bytes(b"not excel")
        self.assertIn("could not be read", self.say("remind me to eat at 8 pm"))
        self.assertEqual((self.path.read_bytes(), len(self.book.items)), (b"not excel", 3))

    def test_dry_run_writes_nothing(self):
        self.ctx.live = False
        self.assertIn("[DRY-RUN]", self.say("remind me to call mom at 6 pm"))
        self.say("x", "open"); self.say("aaj ka schedule dikhao")
        self.assertEqual((os.listdir(self.tmp.name), self.opened), ([], []))

    def test_open(self):
        self.say("x", "open")
        self.assertEqual((self.opened, self.path.exists()), ([str(self.path)], True))

    def test_asks_what_is_missing(self):
        self.answers = ["9"]
        self.assertIn("tomorrow at 9:00 AM", self.say("kal meeting yaad dilana"))
        self.answers = ["call dad", "6 pm"]
        self.assertIn("today at 6:00 PM: Call dad", self.say("set a reminder"))
        self.answers = ["no idea"]
        self.assertIn("nothing was added", self.say("remind me to swim"))
        self.assertIn("already over", self.say("aaj 6 am jogging yaad dilana"))
        self.assertEqual(len(self.book.items), 2)

    def test_which_one(self):
        self.say("remind me of team meeting at 5 pm"); self.say("remind me of client meeting at 6 pm")
        self.answers = ["2"]
        self.say("cancel the meeting reminder")
        self.assertTrue(self.cards[-2]["ask"])
        self.assertEqual([i.status for i in self.book.items], ["Open", "Cancelled"])


class Due(Base):
    def test_due_once_later_missed(self):
        self.say("remind me to call mom at 6 pm")
        self.assertEqual(self.book.due(datetime(2027, 1, 1, 17, 59, 59)), ([], []))
        at = datetime(2027, 1, 1, 18)
        self.assertEqual([i.what for _t, i in self.book.due(at)[0]], ["Call mom"]); self.assertEqual(self.book.due(at), ([], []))
        self.now = at
        self.s.action("later", [self.book.items[0].key])
        self.assertEqual(self.book.due(at + timedelta(minutes=9)), ([], []))
        again = sc.Book(self.path, self.state)                                     # closed and opened the next day
        self.assertEqual([i.what for _t, i in again.due(at + timedelta(days=1))[1]], ["Call mom"])
        self.assertEqual(again.due(at + timedelta(days=1)), ([], []))

    def test_repeat_and_done_before(self):
        self.say("roz 9 pm dawai yaad dilana")
        self.assertEqual(len(self.book.due(datetime(2027, 1, 1, 21))[0]), 1)
        self.now = datetime(2027, 1, 2, 20)
        self.say("dawai ho gayi")
        self.assertEqual(self.book.due(datetime(2027, 1, 2, 21)), ([], []))
        self.assertEqual(len(self.book.due(datetime(2027, 1, 3, 21))[0]), 1)

    def test_written_in_excel_after_its_time_is_not_missed(self):
        self.say("x", "open")
        self.edit(lambda ws: [ws.cell(5, c, v) for c, v in ((1, "Water"), (3, time(9)), (4, "Every day"))])
        self.book.refresh()
        self.assertEqual(self.book.due(self.now), ([], []))
        self.assertEqual(len(self.book.due(datetime(2027, 1, 2, 9))[0]), 1)

    def test_clock_sleeps_until_needed(self):
        self.say("remind me to call mom at 6 pm")
        self.assertEqual(self.book.wait(datetime(2027, 1, 1, 17, 59, 50)), 10); self.assertEqual(self.book.wait(NOW), 60)
        got = threading.Event()
        soon = datetime.now() + timedelta(seconds=-1)
        self.book.add(sc.Item("Tea", soon.date().isoformat(), soon.strftime("%H:%M")))
        c = sc.Clock(self.book, lambda now, missed: got.set()); c.start()
        self.assertTrue(got.wait(5)); c.stop(); c.thread.join(5); self.assertFalse(c.thread.is_alive())

    def test_answers_to_a_reminder(self):
        self.say("remind me to call mom at 6 pm")
        for s in ("ho gaya", "10 minute baad"):
            self.assertIsNone(sc.parse(s))                                         # without a reminder it means nothing
        self.now = datetime(2027, 1, 1, 18)
        card = self.s.remind(*self.book.due(self.now))
        self.assertEqual((card["headline"], card["say"]), ("Call mom", "Reminder: Call mom."))
        self.book.recent = datetime.now()
        self.assertEqual(self.say("10 minute baad"), "I will remind you again in 10 minutes.")
        self.assertEqual(self.cards[-1]["settles"], card["data"])
        self.assertIn("Done: Call mom", self.say("ho gaya"))
        self.assertEqual(self.sheet()[0][4], "Done"); self.assertEqual(self.book.snooze, {})

    def test_day_card(self):
        for s in ("remind me to call mom at 6 pm", "remind me of team meeting at 3 pm", "roz 9 baje dawai yaad dilana"):
            self.say(s)
        self.book.add(sc.Item("Gym", "2027-01-01", "09:00")); self.say("gym ho gaya"); self.say("aaj ka schedule dikhao")
        c = self.cards[-1]
        self.assertEqual((c["title"], c["headline"], c["meter_text"]), ("Today, Friday 1 January", "Next: Team meeting in 20 min", "1 of 3 done"))
        self.assertEqual([r["state"] for r in c["rows"]], ["done", "next", "open"])


class Cards(unittest.TestCase):
    AGENDA = {"agent": "strange", "title": "Today", "kind": "agenda", "headline": "Next", "buttons": [("excel", "Open Excel", "report", "cmd")],
              "rows": [{"time": "9:00 AM", "name": "x", "value": "", "state": s} for s in ("done", "missed", "cancelled", "next", "open")]}

    def test_picture(self):
        a = made(self.AGENDA)
        self.assertEqual(set(a.spots), {"close", "pin", "excel", "copy"})
        self.assertIn("9:00 AM\tx", a.text())


REM = lambda name: {"agent": "strange", "remind": True, "stay": 600, "title": "Reminder", "headline": name, "data": [name],
                    "buttons": [("done", "Done", "done"), ("later", "10 min later", "later")]}


class OnHud(_OnHud):
    test_life = test_buttons = test_click_answers_which_file = None                # those run in test_card

    def head(self):
        return self.app._panel and self.app._panel["art"].card["headline"]

    def test_reminder_buttons(self):
        got = []
        self.app.cb["card"] = lambda *a: got.append(a)
        self.app.card(REM("a")); self.run_for(.3); self.press("later"); self.run_for(.3)
        self.assertEqual((got, self.app._panel), ([("later", ["a"])], None))
        self.app.card(Cards.AGENDA); self.run_for(.2); self.press("excel")
        self.assertEqual(self.did, ["cmd"])

    def test_reminder_is_never_lost(self):
        app = self.app
        app.card({"title": "Storage", "headline": "busy", "busy": True}); app.card(REM("a")); self.run_for(.2)
        self.assertEqual(self.head(), "busy")
        app.card(None); self.run_for(1.1); self.assertEqual(self.head(), "a")
        app.card({"title": "Files", "headline": "other"}); self.run_for(.2); self.assertEqual(self.head(), "other")
        self.press("close"); self.run_for(1.1); self.assertEqual(self.head(), "a")
        app.card({"title": "Today", "headline": "done", "settles": ["a"]}); self.run_for(.2)
        self.press("close"); self.run_for(1.1); self.assertIsNone(self.head())


class InSession(unittest.TestCase):
    def test_reminder_is_shown_and_spoken(self):
        from tests.test_phase3 import session
        hud = FakeHud()
        m = session(hud=hud)
        s = m[0] if isinstance(m, tuple) else m
        s.speaker = s.speaker or FakeSpeaker()
        s.orch = NS(agents={"strange": NS(remind=lambda a, b: {"title": "Reminder", "say": "Reminder: Call mom."}, action=lambda *a: f"did {a}")})
        s.on_reminder([1], [])
        self.assertEqual(hud.did("card")[-1][1]["title"], "Reminder"); self.assertIn("Call mom", " ".join(s.speaker.said))
        s.on_card("done", ["k"])
        self.assertIn("did", str(hud.did("hint")[-1]))

    def test_half_heard_app_name_starts_nothing(self):
        from agents.iron_man import IronMan
        from tests.test_phase3 import session
        hud = FakeHud()
        m = session(hud=hud)
        s = m[0] if isinstance(m, tuple) else m
        did = []
        s.submit = lambda *a: did.append(a[0])
        s.orch = NS(agents={"iron_man": IronMan(win=NS(list_windows=lambda: []))}, classifier=None)
        idx = {"apps": [{"name": "Word", "key": "word", "target": "x", "source": "startmenu"}]}
        with mock.patch("core.apps_index.load", return_value=idx):
            self.assertFalse(s.on_voice_command("open whale", .45, "follow")); self.assertTrue(hud.did("hint"))
            self.assertFalse(s.on_voice_command("Hello, open large platform lead.", .39, "follow"))
            self.assertEqual(did, [])
            for text, conf, via in (("open word", .4, "follow"), ("open whale", .8, "follow"), ("open whale", .4, "wake"), ("open wide", .4, "follow")):
                s.on_voice_command(text, conf, via)
        self.assertEqual(did, ["open word", "open whale", "open whale", "open wide"])


if __name__ == "__main__":
    unittest.main()
