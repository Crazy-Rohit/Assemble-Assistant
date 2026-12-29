"""Beta packaging: defaults for a fresh install, frozen-exe startup command, privacy check of the build."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import config, startup
from release import build as B


class TestDefaults(unittest.TestCase):
    def test_wizard_answers_win_and_missing_file_is_harmless(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "defaults.json"
            self.assertEqual(config.with_defaults({"mode": "x"}, p), {"mode": "x"})
            p.write_text(json.dumps({"llm": {"model": "models/a.gguf", "prompt": "short"},
                                     "voice": {"stt_model": "tiny"}, "mode": "default-mode"}))
            out = config.with_defaults({"mode": "x", "llm": {"prompt": "full"}}, p)
            self.assertEqual(out["mode"], "x")
            self.assertEqual(out["llm"], {"model": "models/a.gguf", "prompt": "full"})
            self.assertEqual(out["voice"], {"stt_model": "tiny"})
            p.write_text("{broken")
            self.assertEqual(config.with_defaults({"mode": "x"}, p), {"mode": "x"})


class TestFrozenStartup(unittest.TestCase):
    def test_source_tree_uses_main_py(self):
        self.assertIn("main.py", startup.build_startup_cmd(10))

    def test_packaged_exe_runs_itself(self):
        with mock.patch.object(startup, "FROZEN", True), \
                mock.patch.object(startup.sys, "executable", r"C:\Apps\Avengers\Avengers.exe"):
            cmd = startup.build_startup_cmd(10)
            xml = startup.build_task_xml(10, user="PC\\me")
        self.assertIn(r'"C:\Apps\Avengers\Avengers.exe" --startup --hud --voice', cmd)
        self.assertNotIn("main.py", cmd + xml)


class TestPrivacyCheck(unittest.TestCase):
    def test_personal_files_stop_the_build(self):
        with tempfile.TemporaryDirectory() as d:
            app = Path(d) / "Avengers"
            (app / "memory").mkdir(parents=True)
            (app / "models").mkdir()
            (app / "models" / "manifest.json").write_text("{}")
            with mock.patch.object(B, "APP", app):
                B.privacy_check()                                   # clean: passes
                (app / "memory" / "config.json").write_text("{}")
                with self.assertRaises(SystemExit):
                    B.privacy_check()
                (app / "memory" / "config.json").unlink()
                (app / "logs").mkdir()
                with self.assertRaises(SystemExit):
                    B.privacy_check()


if __name__ == "__main__":
    unittest.main()
