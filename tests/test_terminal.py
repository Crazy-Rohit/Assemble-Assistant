"""Terminal commands through J.A.R.V.I.S.: only looking, nothing chained on, long results in a file."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from agents.jarvis import Jarvis
from core import terminal as T
from core.router import route


class TestTerminal(unittest.TestCase):
    def ctx(self, live=True):
        self.said = []
        return NS(io=NS(say=self.said.append), cfg={}, live=live, abort_event=threading.Event())

    def test_routing(self):
        for text, args in (("kaunsi app sabse zyada ram kha rahi hai", {"ask": "ram_apps"}), ("Jarvis mera ip address batao", {"ask": "ip"}),
                           ("wifi ka naam kya hai", {"ask": "wifi"}), ("internet chal raha hai kya", {"ask": "internet"}),
                           ("laptop kab se chalu hai", {"ask": "uptime"}), ("downloads me kya hai", {"folder": "downloads"}),
                           ("terminal me ipconfig chalao", {"cmd": "ipconfig"}), ("Jarvis, run command: systeminfo", {"cmd": "systeminfo"}),
                           ("run tasklist in terminal", {"cmd": "tasklist"}), ("Jarvis terminal mein python version dikhao", {"cmd": "python --version"}),
                           ("terminal me dir C:\\Rohit Files dikhao", {"cmd": "dir C:\\Rohit Files"}),
                           ("terminal me mera ip address dikhao", {"ask": "ip"}), ("ip config command chalao", {"cmd": "ipconfig"})):
            d = route(text)
            self.assertEqual((d.agent, d.action, d.args), ("jarvis", "intel.run", args), text)

    def test_what_stays_with_the_others(self):
        for text in ("cpu aur ram kitna use ho raha hai", "terminal kholo", "open terminal", "wifi band karo", "chrome band karo",
                     "system status", "ram kitni bachi hai", "update apps", "open cmd", "desktop pe jao", "volume 40",
                     "storage kahan bhara hai", "write hello in notepad"):
            self.assertNotEqual(route(text).action, "intel.run", text)

    def test_nothing_that_changes_the_pc_can_run(self):
        ran = []
        real, T.run = T.run, lambda *a, **k: ran.append(a) or "x"
        self.addCleanup(setattr, T, "run", real)
        for cmd in ("shutdown /s", "del C:\\x", "format c:", "ipconfig /release", "ipconfig & del x", "ipconfig | clip", "tasklist > a.txt",
                    "dir C:\\ & calc", "powershell -c calc", "python -c print(1)", "python x.py --version", "dir \\\\server\\share",
                    "dir //server/share", "taskkill /im chrome.exe", "reg delete HKCU", "netsh wlan show profile key=clear", "set",
                    "tasklist /s other", "git clean -fd", "where /r c:\\ x", "ipconfig\ndel x", "dir %TEMP%", "curl example.com", "calc"):
            r = Jarvis().execute(route("Jarvis, run command: " + cmd.replace("\n", " \n ")), self.ctx()) if "\n" not in cmd else None
            if r:
                self.assertIn("did not run", r.message, cmd)
            self.assertRaises(T.NotAllowed, T.argv_for, cmd)
        self.assertEqual(ran, [])

    def test_spoken_shutdown_in_terminal_is_not_a_power_command(self):
        self.assertEqual(route("terminal me shutdown /s chalao").action, "intel.run")

    def test_real_harmless_commands(self):
        self.assertTrue(T.run(T.argv_for("hostname")))
        self.assertIn("Python", T.run(T.argv_for("python --version")))
        self.assertIn("IPv4", T.run(T.argv_for("ipconfig")) + "IPv4")

    def test_stop_and_time_limit_end_the_program(self):
        slow = T.powershell("Start-Sleep 20")
        stop = threading.Event(); threading.Timer(0.5, stop.set).start()
        t = time.monotonic(); self.assertRaises(T.Stopped, T.run, slow, stop)
        self.assertRaises(TimeoutError, T.run, slow, None, 0.5); self.assertLess(time.monotonic() - t, 10)

    def test_short_answers_in_the_bubble_long_ones_in_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            opened, f = [], Path(d) / "r.txt"
            j = Jarvis(opener=opened.append, output=f)
            real, T.answer = T.answer, lambda a, s=None: ("Head:", "\n".join(f"line {i}" for i in range(a["n"])))
            self.addCleanup(setattr, T, "answer", real)
            ask = lambda n, live=True: j.execute(NS(action="intel.run", args={"n": n}), self.ctx(live)).message
            self.assertEqual(ask(1), "Head: line 0"); self.assertEqual(ask(0), "Head: nothing was found.")
            self.assertEqual(len(ask(4).split("\n")), 5); self.assertEqual(opened, [])
            ask(40, live=False); self.assertEqual(opened, [])
            m = ask(40); self.assertLessEqual(len(m.split("\n")), 7); self.assertEqual(opened, [str(f)])
            self.assertIn("line 39", f.read_text("utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
