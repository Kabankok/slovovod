"""Isolated Windows tests of the updater's file transaction and fallback."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import update_helper as helper


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="slovovod-helper-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name) / "Папка приложения"
        self.work = self.base / (".slovovod-update-" + uuid4().hex)
        self.new = self.work / "new"
        for root, value in ((self.base, "old"), (self.new, "new")):
            (root / "_internal").mkdir(parents=True)
            for name in ("Slovovod.exe", "VERSION.txt", "_internal/SlovovodUpdate.exe", "_internal/a.dll"):
                (root / name).write_text(value)
        (self.new / "_internal/new.dll").write_text("extra")
        (self.base / "_internal/keep.txt").write_text("user")
        (self.base / "readme.local").write_text("user")
        self.starts = []

    def verify(self, version):
        for name in ("Slovovod.exe", "VERSION.txt", "_internal/SlovovodUpdate.exe", "_internal/a.dll"):
            self.assertEqual((self.base / name).read_text(), version)
        self.assertEqual((self.base / "_internal/new.dll").exists(), version == "new")
        for name in ("_internal/keep.txt", "readme.local"):
            self.assertEqual((self.base / name).read_text(), "user")
        self.assertFalse((self.work / "old").exists())
        self.assertFalse(self.new.exists())
        self.assertTrue((self.work / "cleanup.ready").exists())

    def run_install(self, success=True):
        with patch.object(helper, "engine_running", return_value=False), \
                patch.object(helper, "start_app", side_effect=lambda *a: self.starts.append(a)), \
                patch.object(helper, "probe", return_value=success):
            return helper.apply_update(self.work)

    def test_success(self):
        self.assertTrue(self.run_install())
        self.verify("new")
        self.assertEqual(self.starts, [(self.work, "--updated")])

    def test_failed_probe(self):
        self.assertFalse(self.run_install(False))
        self.verify("old")
        self.assertEqual(self.starts, [(self.work, "--update-rollback")])

    def test_new_app_exited(self):
        def boot(work, flag):
            self.starts.append((work, flag))
            if flag == "--updated":
                raise OSError("GUI failed")
        with patch.object(helper, "start_app", side_effect=boot), \
                patch.object(helper, "probe", return_value=True), \
                patch.object(helper, "engine_running", return_value=False):
            self.assertFalse(helper.apply_update(self.work))
        self.verify("old")
        self.assertEqual(self.starts[-1][1], "--update-rollback")

    def test_locked_file(self):
        # Windows CRT disallows renaming while this handle is open.
        with (self.base / "_internal/a.dll").open("rb"), patch.object(helper, "RETRY_SECONDS", 0.1):
            self.assertFalse(self.run_install())
        self.verify("old")
        self.assertEqual(self.starts, [(self.work, "--update-rollback")])

    def test_invalid_layout(self):
        (self.new / "readme.local").write_text("overwrite")
        with self.assertRaises(ValueError):
            helper.inspect_stage(self.work)
        self.assertEqual((self.base / "readme.local").read_text(), "user")

    def test_conflict_after_window_exit(self):
        (self.base / "docs").write_text("user")
        (self.new / "docs").mkdir()
        (self.new / "docs/help.txt").write_text("help")
        self.assertFalse(self.run_install())
        self.assertEqual(self.starts, [(self.work, "--update-rollback")])
        self.assertEqual((self.base / "docs").read_text(), "user")
        self.assertEqual((self.base / "Slovovod.exe").read_text(), "old")

    def test_missing_ui_event(self):
        with patch.object(helper, "UPDATE_EVENT", "Local\\Slovovod.Mock." + uuid4().hex), \
                patch.object(helper.sys, "executable", str(self.work / "apply.exe")), \
                patch.object(helper.sys, "argv", ["apply.exe", "1234"]), \
                patch.object(helper, "wait_for_window") as wait:
            self.assertEqual(helper.main(), 2)
            wait.assert_not_called()
        self.assertFalse((self.work / "helper.ready").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
