"""Phase 7: cut / copy / paste for TEXT (Thor, any app) and FILES (Hulk), plus 'new folder'.
All UI and clipboard backends are fakes; file work happens only inside temporary folders."""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from agents.hulk import Hulk
from agents.thor import Thor
from core import filecopy, router, safety
from core.types import Decision
from tests.fakes import LOGIN, NOTEPAD, WORD, FakeUI
from tests.test_phase2 import orch_with


def tmpdir():
    return Path(tempfile.mkdtemp(prefix="avg7_"))


class FakeClipboard:
    def __init__(self, files=(), cut=False, text=None):
        self.files, self.cut, self.text, self.sets = list(files), cut, text, []

    def get_clipboard_files(self):
        return list(self.files), self.cut

    def set_clipboard_files(self, paths, cut=False):
        self.sets.append((list(paths), cut)); self.files, self.cut = list(paths), cut

    def get_clipboard_text(self):
        return self.text


# ====================================================================== routing
class TestEditRouting(unittest.TestCase):
    def r(self, text):
        return router.route(text)

    def test_text_edits_go_to_thor(self):
        for text, op, target in [("notepad me sab copy karo", "copy_all", "notepad"), ("cut this", "cut", None),
                                 ("paste", "paste", None), ("undo in word", "undo", "word"),
                                 ("redo", "redo", None), ("show clipboard", "show_clipboard", None)]:
            d = self.r(text)
            self.assertEqual((d.agent, d.action, d.args["op"], d.args["target"]),
                             ("thor", "ui.edit", op, target), text)

    def test_file_edits_go_to_hulk(self):
        d = self.r("copy report.pdf to desktop")
        self.assertEqual((d.agent, d.action, d.args["names"], d.args["dest"]),
                         ("hulk", "file.copy", ["report.pdf"], "Desktop"))
        d = self.r("downloads se report.pdf desktop pe copy karo")
        self.assertEqual((d.args["from"], d.args["dest"]), ("Downloads", "Desktop"))
        d = self.r("move report.pdf from downloads to documents")
        self.assertEqual((d.action, d.args["from"], d.args["dest"]), ("file.move", "Downloads", "Documents"))
        d = self.r("copy photos folder to d drive")
        self.assertEqual((d.action, d.args["folders"], d.args["dest"]), ("file.copy", ["Pictures"], "D:\\"))
        d = self.r("paste in downloads")
        self.assertEqual((d.agent, d.action, d.args["dest"]), ("hulk", "file.paste", "Downloads"))

    def test_mkdir_and_no_regressions(self):
        d = self.r("naya folder banao Projects desktop pe")
        self.assertEqual((d.action, d.args), ("file.mkdir", {"name": "Projects", "parent": "Desktop"}))
        d = self.r("new folder on desktop called Work")
        self.assertEqual(d.args["name"], "Work")
        self.assertEqual(self.r("undo last organize").action, "file.undo")
        self.assertEqual(self.r("organize downloads").action, "file.organize")
        self.assertEqual(self.r("chrome band karo").action, "os.close_app")
        self.assertEqual(self.r("move").action, "core.unknown")        # 'move' alone isn't guessed

    def test_risk_levels(self):
        self.assertEqual(safety.risk_of("ui.edit"), safety.ROUTINE)
        for a in ("file.copy", "file.move", "file.paste", "file.mkdir"):
            self.assertEqual(safety.risk_of(a), safety.HIGH)


# ====================================================================== copy engine
class TestFileCopy(unittest.TestCase):
    def setUp(self):
        self.src, self.dst = tmpdir(), tmpdir()
        (self.src / "a.txt").write_text("A")
        (self.src / "pics").mkdir(); (self.src / "pics" / "p.jpg").write_text("P")
        (self.src / "pics" / "sub").mkdir(); (self.src / "pics" / "sub" / "q.jpg").write_text("Q")

    def test_copy_never_overwrites(self):
        (self.dst / "a.txt").write_text("KEEP")
        items, skipped, total = filecopy.plan([str(self.src / "a.txt")], str(self.dst))
        self.assertEqual(os.path.basename(items[0].dst), "a (1).txt")
        done, failed, log = filecopy.execute(items, "copy", tmpdir())
        self.assertEqual((self.dst / "a.txt").read_text(), "KEEP")
        self.assertEqual((self.dst / "a (1).txt").read_text(), "A")
        self.assertEqual((self.src / "a.txt").read_text(), "A")            # original untouched
        self.assertTrue(log.name.startswith("hulk_copies_"))

    def test_copy_folder_tree(self):
        items, _, _ = filecopy.plan([str(self.src / "pics")], str(self.dst))
        self.assertEqual((items[0].is_dir, items[0].files), (True, 2))
        filecopy.execute(items, "copy", tmpdir())
        self.assertEqual((self.dst / "pics" / "sub" / "q.jpg").read_text(), "Q")

    def test_unique_names_within_one_batch(self):
        other = tmpdir(); (other / "a.txt").write_text("B")
        items, _, _ = filecopy.plan([str(self.src / "a.txt"), str(other / "a.txt")], str(self.dst))
        self.assertEqual(sorted(os.path.basename(t.dst) for t in items), ["a (1).txt", "a.txt"])

    def test_refusals(self):
        _, skipped, _ = filecopy.plan([str(self.src / "pics")], str(self.src / "pics" / "sub"))
        self.assertIn("inside itself", skipped[0][1])
        _, skipped, _ = filecopy.plan([str(self.src / "nope.txt")], str(self.dst))
        self.assertEqual(skipped[0][1], "not found")
        _, skipped, _ = filecopy.plan([str(self.src / "a.txt")], str(self.src), "move")
        self.assertEqual(skipped[0][1], "already in that folder")
        _, skipped, _ = filecopy.plan([os.environ.get("SystemRoot", r"C:\Windows")], str(self.dst))
        self.assertTrue(skipped)                                            # system folder never copied
        with self.assertRaises(safety.SafetyViolation):
            filecopy.plan([str(self.src / "a.txt")], os.environ.get("SystemRoot", r"C:\Windows"))
        with self.assertRaises(safety.SafetyViolation):
            filecopy.plan([str(self.src / "a.txt")], os.environ.get("SystemDrive", "C:") + "\\")

    def test_cross_drive_move_refused(self):
        orig = filecopy._drive
        filecopy._drive = lambda p: "d:" if os.path.normcase(str(self.dst)) in os.path.normcase(p) else "c:"
        try:
            items, skipped, _ = filecopy.plan([str(self.src / "a.txt")], str(self.dst), "move")
        finally:
            filecopy._drive = orig
        self.assertEqual(items, [])
        self.assertIn("say copy instead", skipped[0][1])

    def test_move_is_journaled_and_undoable(self):
        jdir = tmpdir()
        items, _, _ = filecopy.plan([str(self.src / "a.txt")], str(self.dst), "move")
        done, failed, journal = filecopy.execute(items, "move", jdir)
        self.assertTrue((self.dst / "a.txt").exists() and not (self.src / "a.txt").exists())
        self.assertTrue(journal.name.startswith("hulk_journal_"))
        self.assertEqual(json.loads(journal.read_text()), [[str(self.src / "a.txt"), str(self.dst / "a.txt")]])
        o, io, _ = orch_with(["confirm"], True, hulk=Hulk(jdir))
        o.handle("undo last organize")
        self.assertTrue((self.src / "a.txt").exists() and not (self.dst / "a.txt").exists())

    def test_stop_leaves_marked_part_file(self):
        big = self.src / "big.bin"; big.write_bytes(b"x" * (filecopy.CHUNK * 3))
        items, _, _ = filecopy.plan([str(big)], str(self.dst))
        calls = {"n": 0}

        def stop():
            calls["n"] += 1
            return calls["n"] > 2                       # let the batch start, then stop mid-file
        done, failed, _ = filecopy.execute(items, "copy", tmpdir(), stop)
        self.assertEqual(done, [])
        self.assertIn("Kill switch", failed[0][1])
        self.assertFalse((self.dst / "big.bin").exists())
        self.assertTrue((self.dst / ("big.bin" + filecopy.PART)).exists())
        items2, _, _ = filecopy.plan([str(big)], str(self.dst))            # a retry never touches the .part
        self.assertEqual(os.path.basename(items2[0].dst), "big (1).bin")

    def test_engine_has_no_delete_primitives(self):
        src = Path(filecopy.__file__).read_text(encoding="utf-8")
        for b in ("os.remove", "os.unlink", ".unlink(", "rmtree", "os.rmdir", "removedirs", "send2trash",
                  "shutil.move", "os.replace", "shutil.copy", "to_recycle_bin", "SHFileOperation"):
            self.assertNotIn(b, src, b)


# ====================================================================== Hulk
class TestHulkFiles(unittest.TestCase):
    def setUp(self):
        self.src, self.dst, self.j = tmpdir(), tmpdir(), tmpdir()
        (self.src / "report.pdf").write_text("R")
        self.clip = FakeClipboard()

    def run_cmd(self, cmd, answers=("confirm",), live=True):
        o, io, _ = orch_with(answers, live, hulk=Hulk(self.j, clipboard=self.clip))
        return o.handle(cmd)[0], io

    def test_copy_with_preview_and_confirm(self):
        r, io = self.run_cmd(f'copy "{self.src / "report.pdf"}" to "{self.dst}"')
        self.assertIn("PREVIEW", io.transcript)
        self.assertTrue(r.ok, r.message)
        self.assertEqual((self.dst / "report.pdf").read_text(), "R")
        self.assertTrue((self.src / "report.pdf").exists())

    def test_cancel_and_dry_run_touch_nothing(self):
        r, _ = self.run_cmd(f'copy "{self.src / "report.pdf"}" to "{self.dst}"', answers=("no",))
        self.assertIn("Cancelled", r.message)
        r, _ = self.run_cmd(f'move "{self.src / "report.pdf"}" to "{self.dst}"', live=False)
        self.assertIn("DRY-RUN", r.message)
        self.assertEqual(list(self.dst.iterdir()), [])
        self.assertTrue((self.src / "report.pdf").exists())

    def test_name_lookup_in_from_folder(self):
        d = Decision("hulk", "file.move", "", {"names": ["report.pdf"], "from": str(self.src), "dest": str(self.dst),
                                               "sources": [], "folders": [], "verb": "move"})
        o, io, ctx = orch_with(["confirm"], True, hulk=Hulk(self.j, clipboard=self.clip))
        r = o.agents["hulk"].execute(d, ctx)
        self.assertTrue(r.ok, r.message)
        self.assertTrue((self.dst / "report.pdf").exists() and not (self.src / "report.pdf").exists())
        self.assertIn("undo", r.message.lower())

    def test_missing_name_explained(self):
        d = Decision("hulk", "file.copy", "", {"names": ["ghost.pdf"], "from": str(self.src), "dest": str(self.dst),
                                               "sources": [], "folders": [], "verb": "copy"})
        o, io, ctx = orch_with([], True, hulk=Hulk(self.j, clipboard=self.clip))
        r = o.agents["hulk"].execute(d, ctx)
        self.assertFalse(r.ok)
        self.assertIn("ghost.pdf", r.message)

    def test_copy_without_dest_uses_clipboard(self):
        r, _ = self.run_cmd(f'copy "{self.src / "report.pdf"}"')
        self.assertTrue(r.ok, r.message)
        self.assertEqual(self.clip.sets, [([str(self.src / "report.pdf")], False)])
        r, _ = self.run_cmd(f'cut "{self.src / "report.pdf"}"', live=False)
        self.assertIn("DRY-RUN", r.message)
        self.assertEqual(len(self.clip.sets), 1)                     # dry-run never changes the clipboard

    def test_paste_from_clipboard(self):
        self.clip.files = [str(self.src / "report.pdf")]
        r, _ = self.run_cmd(f'paste in "{self.dst}"')
        self.assertTrue(r.ok, r.message)
        self.assertTrue((self.dst / "report.pdf").exists() and (self.src / "report.pdf").exists())
        r, _ = self.run_cmd(f'paste in "{self.dst}"')                # second paste -> a new name, no overwrite
        self.assertTrue((self.dst / "report (1).pdf").exists())

    def test_paste_of_cut_moves(self):
        self.clip.files, self.clip.cut = [str(self.src / "report.pdf")], True
        r, _ = self.run_cmd(f'paste in "{self.dst}"')
        self.assertTrue(r.ok, r.message)
        self.assertFalse((self.src / "report.pdf").exists())

    def test_paste_empty_clipboard(self):
        r, _ = self.run_cmd(f'paste in "{self.dst}"')
        self.assertFalse(r.ok)
        self.assertIn("no files", r.message)

    def test_mkdir(self):
        d = Decision("hulk", "file.mkdir", "", {"name": "Projects", "parent": str(self.dst)})
        o, io, ctx = orch_with([], True, hulk=Hulk(self.j, clipboard=self.clip))
        h = o.agents["hulk"]
        self.assertTrue(h.execute(d, ctx).ok)
        self.assertTrue((self.dst / "Projects").is_dir())
        self.assertFalse(h.execute(d, ctx).ok)                       # exists -> nothing changed
        for bad in ("a/b", "CON", "x?", ""):
            with self.assertRaises(ValueError):
                h.execute(Decision("hulk", "file.mkdir", "", {"name": bad, "parent": str(self.dst)}), ctx)
        with self.assertRaises(safety.SafetyViolation):
            h.execute(Decision("hulk", "file.mkdir", "",
                               {"name": "x", "parent": os.environ.get("SystemRoot", r"C:\Windows")}), ctx)


# ====================================================================== Thor
class TestThorEdit(unittest.TestCase):
    def run_thor(self, d, ui, live=True, answers=()):
        o, io, ctx = orch_with(answers, live, thor=Thor(ui))
        return o.agents["thor"].execute(d, ctx), ui

    def test_copy_all_and_paste_keys(self):
        r, ui = self.run_thor(Decision("thor", "ui.edit", "", {"op": "copy_all", "target": "notepad"}), FakeUI())
        self.assertTrue(r.ok, r.message)
        self.assertEqual(ui.did("hotkey"), [("hotkey", "ctrl", "a"), ("hotkey", "ctrl", "c")])
        r, ui = self.run_thor(Decision("thor", "ui.edit", "", {"op": "paste", "target": "word"}), FakeUI())
        self.assertEqual(ui.did("hotkey"), [("hotkey", "ctrl", "v")])
        self.assertIn(("focus", WORD.hwnd), ui.calls)

    def test_dry_run_presses_nothing(self):
        r, ui = self.run_thor(Decision("thor", "ui.edit", "", {"op": "cut", "target": "notepad"}), FakeUI(),
                              live=False)
        self.assertIn("DRY-RUN", r.message)
        self.assertEqual(ui.did("hotkey"), [])

    def test_never_paste_into_password_field(self):
        with self.assertRaises(safety.SafetyViolation):
            self.run_thor(Decision("thor", "ui.edit", "", {"op": "paste", "target": "notepad"}),
                          FakeUI(password_focus=True))

    def test_login_window_refused(self):
        with self.assertRaises(safety.SafetyViolation):
            self.run_thor(Decision("thor", "ui.edit", "", {"op": "paste", "target": "sign in"}),
                          FakeUI(windows=[NOTEPAD, LOGIN]))

    def test_show_clipboard_is_read_only(self):
        ui = FakeUI()
        ui.clipboard_text = lambda: "hello world"
        ui.clipboard_files = lambda: ([], False)
        r, _ = self.run_thor(Decision("thor", "ui.edit", "", {"op": "show_clipboard", "target": None}), ui)
        self.assertIn("hello world", r.message)
        self.assertEqual(ui.calls, [])
        ui.clipboard_files = lambda: ([r"C:\x\a.pdf", r"C:\x\b.txt"], True)
        r, _ = self.run_thor(Decision("thor", "ui.edit", "", {"op": "show_clipboard", "target": None}), ui)
        self.assertIn("2 file(s) (cut)", r.message)

    def test_end_to_end_text_command(self):
        o, io, _ = orch_with([], True, thor=Thor(FakeUI()))
        r = o.handle("notepad me sab copy karo")[0]
        self.assertTrue(r.ok, r.message)


if __name__ == "__main__":
    unittest.main()
