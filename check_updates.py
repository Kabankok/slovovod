"""Offline tests for Slovovod's update panel. No real network, clipboard or installation."""

import hashlib
import io
import tempfile
import time
import tkinter as tk
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import appearance
import desktop
import updates


def fixture():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Slovovod/demo.txt", "Проверка".encode())
    return buffer.getvalue()


ZIP = fixture()


def release(tag="v0.10.0"):
    return dict(tag_name=tag, prerelease=False, draft=False, assets=[dict(
        name="Slovovod-Windows-x64.zip", size=len(ZIP), state="uploaded",
        digest="sha256:" + hashlib.sha256(ZIP).hexdigest(),
        browser_download_url="https://invalid.invalid/not-trusted",
    )])


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="slovovod-update-test-")) / "Данные"
        mock = patch.object(desktop, "HISTORY_PATH", self.folder / "history.sqlite3")
        mock.start()
        self.addCleanup(mock.stop)

    def test_release(self):
        self.assertTrue(updates.parse_release(release()).newer)
        for tag in ("v0.2.0", "v0.1.0", "0.1.0"):
            self.assertFalse(updates.parse_release(release(tag)).newer)
        for tag in ("v0.2.1-rc", "v2.3", "v../2.3.4", "v01.2.1", "3.2.1 ", ""):
            with self.assertRaises(ValueError):
                updates.parse_release(release(tag))
        for invalid in (dict(prerelease=True), dict(draft=True), dict(assets=[])):
            with self.assertRaises(ValueError):
                updates.parse_release(release() | invalid)
        for invalid in (dict(state="new"), dict(size=0), dict(size=2**40), dict(digest="sha256:abc")):
            item = release()
            item["assets"][0].update(invalid)
            with self.assertRaises(ValueError):
                updates.parse_release(item)

    def test_cache(self):
        with patch.object(updates, "fetch_release", return_value=release()) as call:
            self.assertTrue(updates.check()[0].newer)
            with patch.object(time, "time", return_value=time.time() + 86000):
                result, delay = updates.check()
            self.assertTrue(result.newer)
            self.assertAlmostEqual(delay, 400, delta=2)
            self.assertEqual(call.call_count, 1)
            updates.check(manual=True)
            self.assertEqual(call.call_count, 2)
            with patch.object(time, "time", return_value=time.time() + 86410):
                updates.check()
            self.assertEqual(call.call_count, 3)

    def test_retry_after_network_error(self):
        now = time.time()
        with patch.object(updates, "fetch_release", return_value=release()) as call:
            known = updates.check()[0]
            call.side_effect = TimeoutError()
            with patch.object(time, "time", return_value=now + 86410):
                self.assertEqual(updates.check(), (known, 3600))
            with patch.object(time, "time", return_value=now + 86510):
                self.assertEqual(updates.check(), (known, 3500))
            self.assertEqual(call.call_count, 2)
            call.side_effect = None
            with patch.object(time, "time", return_value=now + 90011):
                self.assertEqual(updates.check(), (known, 86400))
            self.assertEqual(call.call_count, 3)

    def test_download(self):
        info = updates.parse_release(release())
        with patch.object(updates, "fetch_release", return_value=release()), \
                patch.object(updates, "open_url", side_effect=lambda url: io.BytesIO(ZIP)) as request:
            one = updates.download(info)
            two = updates.download(info)
            self.assertNotEqual(one, two)
            self.assertEqual(one.read_bytes(), ZIP)
            self.assertEqual(request.call_args.args[0],
                             "https://github.com/Kabankok/slovovod/releases/download/v0.10.0/Slovovod-Windows-x64.zip")
        for bad in (ZIP[:-1], b"Z" + ZIP[1:], ZIP + b"bad"):
            with patch.object(updates, "fetch_release", return_value=release()), \
                    patch.object(updates, "open_url", return_value=io.BytesIO(bad)):
                with self.assertRaises(ValueError):
                    updates.download(info)
        with patch.object(updates, "fetch_release", return_value=release("v0.10.1")):
            with self.assertRaises(ValueError):
                updates.download(info)
        self.assertEqual(len(list(self.folder.rglob("*.zip"))), 2)

    def test_panel(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry("270x630+6000+6000")
        appearance.apply_theme(root)

        def wait_until(predicate):
            end = time.monotonic() + 8
            while time.monotonic() < end:
                root.update()
                if predicate():
                    return
                time.sleep(0.01)
            self.fail("Panel did not change state")

        with patch.object(updates, "fetch_release", return_value=release()) as fetch, \
                patch.object(updates.messagebox, "askyesno", return_value=False) as confirm, \
                patch.object(updates, "download") as download, patch.object(updates.os, "startfile") as folder, \
                patch.object(updates.messagebox, "showinfo"):
            panel = updates.UpdatePanel(root)
            wait_until(lambda: panel.action.winfo_ismapped() and not panel.busy)
            self.assertIn("0.10.0", panel.status.cget("text"))
            panel.action.invoke()
            confirm.assert_called_once()
            if not hasattr(desktop, "DATA_DIR"):
                self.assertIn("GPU", confirm.call_args.args[1])
            download.assert_not_called()
            self.assertFalse(panel.downloading)
            confirm.return_value = True
            download.return_value = self.folder / "test.zip"
            panel.action.invoke()
            self.assertTrue(panel.downloading)
            wait_until(lambda: not panel.busy)
            self.assertFalse(panel.downloading)
            download.assert_called_once()
            folder.assert_called_once()
            fetch.side_effect = TimeoutError()
            panel.verify.invoke()
            wait_until(lambda: not panel.busy)
            self.assertFalse(panel.verify.instate(["disabled"]))
            self.assertIn("Не удалось", panel.status.cget("text"))
            fetch.side_effect = None
            fetch.return_value = release("v0.2.0")
            panel.verify.invoke()
            wait_until(lambda: not panel.busy)
            self.assertFalse(panel.action.winfo_ismapped())

    def test_one_click(self):
        root = tk.Tk()
        root.geometry("270x630+6000+6000")
        appearance.apply_theme(root)
        with patch.object(updates, "portable", return_value=True), \
                patch.object(updates, "install_update", return_value="handoff") as install, \
                patch.object(updates.messagebox, "askyesno") as confirm:
            panel = updates.UpdatePanel(root)
            panel.results.put((updates.parse_release(release()), updates.DAY))
            panel.receive("auto")
            self.assertIn("Обновить", panel.action.cget("text"))
            panel.can_restart = lambda: False
            panel.action.invoke()
            install.assert_not_called()
            panel.can_restart = lambda: True
            panel.action.invoke()
            panel.action.invoke()
            root.after(5000, root.quit)
            root.mainloop()
            self.assertIsNone(tk._default_root)
            install.assert_called_once()
            confirm.assert_not_called()

    def test_busy_recorder_timeout(self):
        import update_runtime
        with patch.object(desktop, "engine_running", return_value=True), \
                patch.object(update_runtime, "event_exists", return_value=True) as request, \
                patch.object(time, "sleep"), patch.object(time, "monotonic", side_effect=[0, 0, 1, 2, 181]):
            with self.assertRaises(TimeoutError):
                update_runtime.wait_for_recorder(lambda msg: None)
            request.assert_called_once_with(update_runtime.EXIT, signal=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
