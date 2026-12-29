"""J.A.R.V.I.S.: storage and file questions. Works on small temporary folders only; opens nothing."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from agents.jarvis import Jarvis, pick
from core import storage as st
from core.router import route
from core.types import Decision

MB = st.MB


def put(root, name, size=0, fill=b"x", days=0):
    p = Path(root) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(fill * size)
    if days:
        t = time.time() - days * 86400
        os.utime(p, (t, t))
    return str(p)


class IO:
    def __init__(self, answer=""):
        self.said, self.asked, self.answer = [], [], answer

    def say(self, t=""):
        self.said.append(t)

    def ask(self, p):
        self.asked.append(p)
        return self.answer

    def confirm(self, p, accept=None):
        self.asked.append(p)
        return self.answer == "yes"


class TestJarvis(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.root = os.path.realpath(self._t.name)
        self.opened, self.shown = [], []
        self.j = Jarvis(opener=self.opened.append, reveal=self.shown.append, drive=self.root, roots=[self.root],
                        report=Path(self.root) / "out" / "Storage Report.xlsx")

    def ctx(self, live=True, answer=""):
        return NS(io=IO(answer), cfg={"permission_level": "balanced"}, live=live, abort_event=threading.Event())

    def run_(self, action, ctx=None, **args):
        return self.j.execute(Decision("jarvis", action, "", args), ctx or self.ctx())

    # ---- routing
    def test_what_goes_to_jarvis(self):
        for text, action in (("Jarvis storage kahan bhara hai", "intel.storage"), ("storage kahan bhara hai", "intel.storage"),
                             ("sabse badi files dikhao", "intel.big"), ("duplicate files dhoondo", "intel.dupes"),
                             ("purani files dikhao", "intel.old"), ("Jarvis resume dhoondo", "intel.find"),
                             ("find my resume", "intel.find"), ("Jarvis open the report", "intel.report")):
            d = route(text)
            self.assertEqual((d.agent, d.action, d.unsure), ("jarvis", action, ""), text)
        self.assertEqual(route("2 saal purani files dikhao").args["days"], 730)
        self.assertEqual(route("Jarvis where is my marksheet pdf").args, {"words": "marksheet", "kind": "pdf"})

    def test_what_stays_with_the_others(self):
        for text, action in (("storage kitna bacha hai", "sys.status"), ("purani files delete karo", "delete.files"),
                             ("downloads saaf karo", "file.organize"), ("find ipl score", "web.search"),
                             ("search photos of taj mahal", "web.search"), ("search resume format on google", "web.search"),
                             ("make a big folder", "file.mkdir"), ("badi files mat dikhao", "core.noop"),
                             ("open C:\\Temp\\old files", "os.open_app")):
            self.assertEqual(route(text).action, action, text)

    # ---- the scan
    def test_scan_adds_up_and_skips_code_folders(self):
        put(self.root, "videos/trip.mp4", 3 * MB); put(self.root, "videos/deep/a/b/c/d/e.mp4", 2 * MB)
        put(self.root, "app/node_modules/big.bin", 4 * MB)
        s = st.scan(self.root)
        self.assertEqual(s.kinds["Videos"], 5 * MB)
        self.assertEqual(s.folders[os.path.join(self.root, "videos")], 5 * MB)
        self.assertEqual([os.path.basename(p) for _n, _t, p in st.biggest(s)], ["trip.mp4", "e.mp4"])
        self.assertEqual(st.big_folders(s)[0][0], 5 * MB)

    def test_program_folders_have_a_time_limit(self):
        put(self.root, "own.mp4", MB); put(self.root, "Program Files/app/a.dll", 2 * MB)
        own = st.scan(self.root, everything=False)
        self.assertEqual(own.kinds, {"Videos": MB}); self.assertEqual(len(own.later), 1)
        full, cut = st.finish(own), st.finish(own, limit=-1)
        self.assertEqual(full.kinds, {"Videos": MB, "Apps": 2 * MB}); self.assertFalse(full.partial)
        self.assertEqual(cut.kinds, {"Videos": MB}); self.assertTrue(cut.partial and cut.complete)
        self.assertEqual(own.kinds, {"Videos": MB})

    def test_links_are_not_counted_twice(self):
        import subprocess
        put(self.root, "real/a.mp4", MB)
        subprocess.run(["cmd", "/c", "mklink", "/J", self.root + "\\link", self.root + "\\real"], capture_output=True, check=True)
        s = st.scan(self.root)
        os.rmdir(self.root + "\\link")
        self.assertEqual(s.kinds, {"Videos": MB})

    def test_duplicates_compare_content_not_names(self):
        a, b = put(self.root, "a.pdf", MB, b"1"), put(self.root, "x/other name.pdf", MB, b"1")
        put(self.root, "same size.pdf", MB, b"2")
        late = put(self.root, "late.pdf", MB, b"1")
        with open(late, "r+b") as f:                          # differs only in the last byte
            f.seek(-1, 2); f.write(b"9")
        os.link(a, self.root + "\\hard.pdf")                   # a second name of one file wastes nothing
        g = st.duplicates(st.scan(self.root))
        self.assertEqual(len(g), 1)
        self.assertEqual(len(g[0][1]), 2)
        self.assertIn(b, g[0][1])
        self.assertEqual(st.wasted(g), MB)

    def test_cloud_only_files_are_never_opened(self):
        p = put(self.root, "a.pdf", 10)
        real, opened = os.stat, []
        fake = NS(st_file_attributes=0x400000)
        st.os.stat, st.open = (lambda q: fake), (lambda *a: opened.append(a))
        try:
            self.assertIsNone(st._hash(p, None))
        finally:
            st.os.stat = real
            del st.open
        self.assertEqual(opened, [])

    def test_stop_ends_a_scan(self):
        put(self.root, "a.pdf", 10)
        c = self.ctx(); c.abort_event.set()
        self.assertIn("Stopped", self.run_("intel.storage", c).message)

    # ---- answers and report
    def test_answers_and_report(self):
        from openpyxl import load_workbook
        put(self.root, "new.mp4", 3 * MB); put(self.root, "=1+1.pdf", 2 * MB, days=400)
        for action, words in (("intel.storage", "Videos 3 MB"), ("intel.big", "new.mp4, 3 MB"), ("intel.old", "1 files"),
                              ("intel.dupes", "No duplicates")):
            self.assertIn(words, self.run_(action).message)
        ws = load_workbook(self.j.report)["Biggest files"]
        cells = [c for row in ws.iter_rows(min_row=2) for c in row]
        self.assertTrue(any(str(c.value).endswith("=1+1.pdf") for c in cells))
        self.assertFalse([c for c in cells if c.data_type == "f"])
        self.run_("intel.report"); self.assertEqual(self.opened, [str(self.j.report)])

    def test_dry_run_writes_and_opens_nothing(self):
        put(self.root, "resume.pdf", MB)
        self.assertTrue(self.run_("intel.big", self.ctx(live=False)).simulated)
        self.assertTrue(self.run_("intel.find", self.ctx(live=False), words="resume").simulated)
        self.assertFalse(self.j.report.exists()); self.assertEqual(self.opened, [])

    def test_open_report_in_excel_keeps_the_answer(self):
        put(self.root, "a.mp4", MB)
        self.j._write = lambda s: (_ for _ in ()).throw(PermissionError())
        m = self.run_("intel.big").message
        self.assertIn("a.mp4", m); self.assertIn("Close it", m)

    # ---- find
    def test_find_opens_one_asks_for_many_never_runs_programs(self):
        one = put(self.root, "docs/My_Resume-2026.pdf", 5)
        self.run_("intel.find", words="resume"); self.assertEqual(self.opened, [one])
        put(self.root, "old resume.docx", 5, days=30)
        c = self.ctx(answer="the second"); self.run_("intel.find", c, words="resume")
        self.assertIn("1. ", c.io.asked[0]); self.assertEqual(len(self.opened), 2)
        self.assertIn("opened none", self.run_("intel.find", self.ctx(answer=""), words="resume").message)
        exe = put(self.root, "setup tool.exe", 5)
        self.run_("intel.find", words="setup tool")
        self.assertEqual(self.shown, [exe]); self.assertEqual(len(self.opened), 2)

    def test_pick(self):
        names = ["resume old.pdf", "resume new.pdf"]
        self.assertEqual([pick(a, names) for a in ("2", "Two.", "doosra wala", "pehla", "new", "resume", "", "7")],
                         [1, 1, 1, 0, 1, None, None, None])

    def test_web_search_is_handed_to_spider_man(self):
        got = []
        self.j.web = NS(prefixes=("web.",), execute=lambda d, c: got.append(d) or "ok")
        self.assertEqual(self.j.execute(route("Jarvis, search the news"), self.ctx(answer="yes")), "ok")
        self.assertEqual((got[0].agent, got[0].args["query"]), ("spider_man", "the news"))
        self.assertIn("Cancelled", self.j.execute(route("Jarvis, search the news"), self.ctx(answer="no")).message)

    def test_jarvis_cannot_delete(self):
        from core import safety
        with self.assertRaises(safety.SafetyViolation):
            safety.authorize("jarvis", "delete.files", self.j.prefixes)


if __name__ == "__main__":
    unittest.main()
