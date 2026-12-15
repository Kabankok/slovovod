"""Offline tests for Windows update staging. Never starts an executable."""

import hashlib
import io
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import update_install as install


FILES = {
    "Slovovod.exe": b"next application",
    "_internal/python313.dll": b"next runtime",
    "_internal/SlovovodUpdate.exe": b"next updater",
    "VERSION.txt": b"0.3.0\r\n",
    "docs/справка.txt": b"help",
}


def build(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for name, value in files.items():
            if isinstance(name, str):
                name = "Slovovod/" + name
            z.writestr(name, value)
    # Windows' zip writer normalizes backslashes. Exercise a noncanonical
    # member as it would appear on disk in both ZIP filename headers.
    blob = buffer.getvalue()
    if "docs/dir\\item" in files:
        blob = blob.replace(b"docs/dir/item", b"docs/dir\\item")
    return blob


class StageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="slovovod-stage-")) / "Программа с пробелами"
        (self.root / "_internal").mkdir(parents=True)
        (self.root / "Slovovod.exe").write_bytes(b"old application")
        (self.root / "_internal" / "SlovovodUpdate.exe").write_bytes(b"current updater")
        self.zip = self.root.parent / "release.zip"

    def package(self, files=FILES):
        blob = build(files)
        self.zip.write_bytes(blob)
        return SimpleNamespace(version="0.3.0", size=len(blob),
                               digest="sha256:" + hashlib.sha256(blob).hexdigest())

    def stage(self, info, progress=lambda pct: None):
        return install.prepare(self.zip, info, progress, install_dir=self.root)

    def untouched(self):
        self.assertEqual((self.root / "Slovovod.exe").read_bytes(), b"old application")
        self.assertEqual(list(self.root.glob(".slovovod-update-*")), [])

    def test_prepare_and_discard(self):
        progress = []
        work = self.stage(self.package(), progress.append)
        self.assertEqual(work.parent, self.root)
        self.assertRegex(work.name, r"^\.slovovod-update-[0-9a-f]{32}$")
        self.assertEqual((work / "apply.exe").read_bytes(), b"current updater")
        for key, value in FILES.items():
            self.assertEqual((work / "new" / key).read_bytes(), value)
        self.assertEqual(progress, sorted(set(progress)))
        self.assertEqual((progress[0], progress[-1]), (0, 100))
        install.discard(work)
        install.discard(work)
        self.untouched()

    def test_unrelated_files_survive(self):
        work = self.stage(self.package())
        extra = work / "new" / "docs" / "personal.txt"
        extra.write_bytes(b"mine")
        install.discard(self.root)
        install.discard(work)
        self.assertEqual(extra.read_bytes(), b"mine")
        self.assertFalse((work / "apply.exe").exists())
        self.assertTrue((self.root / "Slovovod.exe").exists())

    def test_noncanonical_names_and_links(self):
        for bad in ("../escape", "_internal/../wrong", "_internal/CON.txt", "_internal/ads:bad",
                    "docs//empty", "docs/end. ", "docs/./file", "docs/.. ", "docs/dir\\item",
                    "_internal/PYTHON313.DLL", "docs/справка.txt/child", "unknown.txt",
                    "Slovovod.exe/child", "docs", "/abs", "C:/bad"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.stage(self.package(FILES | {bad: b"bad"}))
            self.untouched()
        for name, attrs in (("elsewhere/file", 0), ("Slovovod/docs/shortcut", stat.S_IFLNK << 16),
                            ("Slovovod/docs/junction", 0x400)):
            entry = zipfile.ZipInfo(name)
            entry.external_attr = attrs
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.stage(self.package(FILES | {entry: b"link"}))
            self.untouched()

    def test_integrity_limits_and_structure(self):
        for key in ("size", "digest", "version"):
            info = self.package()
            setattr(info, key, {"size": info.size + 1, "digest": "sha256:" + "0" * 64,
                                "version": "0.4.0"}[key])
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.stage(info)
            self.untouched()
        for key in ("Slovovod.exe", "VERSION.txt", "_internal/python313.dll",
                    "_internal/SlovovodUpdate.exe"):
            with self.subTest(missing=key), self.assertRaises(ValueError):
                self.stage(self.package({k: v for k, v in FILES.items() if k != key}))
            self.untouched()
        with patch.object(install, "MAX_UNPACKED", 30), self.assertRaises(ValueError):
            self.stage(self.package())
        self.untouched()

    def test_interruption(self):
        def stop(pct):
            if pct > 0:
                raise InterruptedError()
        with self.assertRaises(InterruptedError):
            self.stage(self.package(), stop)
        self.untouched()


if __name__ == "__main__":
    unittest.main(verbosity=2)
