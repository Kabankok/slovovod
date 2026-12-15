"""Verify and stage a portable Windows release beside the running installation."""

import hashlib
import os
import re
import shutil
import stat
import sys
import zipfile
from pathlib import Path
from uuid import uuid4


MAX_UNPACKED = 2 * 1024**3
MAX_FILES = 15000
CHUNK = 512 * 1024
DIRECTORIES = {"_internal", "docs", "ThirdPartyLicenses"}
ROOT_FILES = {"Slovovod.exe", "VERSION.txt", "LICENSE", "LICENSE-MIT.txt", "NOTICE.md", "README.md"}
HELPER = "_internal/SlovovodUpdate.exe"
_owned = {}


def _remember(work, path):
    _owned[work].append((path, path.lstat().st_ino))


def discard(work):
    """Cancel a stage created by this process, without walking arbitrary directories."""
    for path, inode in reversed(_owned.pop(Path(work), ())):
        try:
            if path.resolve(strict=True) != path or path.lstat().st_ino != inode:
                continue
            if path.is_dir():
                path.rmdir()  # Leaves any untracked files intact.
            else:
                path.unlink()
        except OSError:
            pass


def _members(package):
    if not 0 < len(package.filelist) <= MAX_FILES:
        raise ValueError("Invalid archive entry count")
    files, directories, seen, members = {}, set(), {}, set()
    total = 0
    for entry in package.infolist():
        name = entry.orig_filename
        is_dir = entry.is_dir()
        mode = stat.S_IFMT(entry.external_attr >> 16)
        if (name in members or name != entry.filename or "\\" in name or entry.flag_bits & 1
                or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or mode not in (0, stat.S_IFDIR if is_dir else stat.S_IFREG)
                or entry.external_attr & 0x440 or is_dir and entry.file_size):
            raise ValueError("Unsupported archive member")
        members.add(name)
        parts = name.removesuffix("/").split("/")
        if (parts[0] != "Slovovod" or len(parts) > 40 or len(name) > 1024
                or any(not part or part in (".", "..") or len(part) > 255
                       or os.path.isreserved(part) for part in parts)):
            raise ValueError("Unsafe archive path")
        if len(parts) == 1:
            if is_dir:
                continue
            raise ValueError("Invalid archive root")
        parts = parts[1:]
        expected = DIRECTORIES if len(parts) > 1 or is_dir else ROOT_FILES
        if parts[0] not in expected:
            raise ValueError("Unexpected top-level entry")
        relative = "/".join(parts)
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            if seen.setdefault(prefix.casefold(), prefix) != prefix:
                raise ValueError("Conflicting Windows paths")
            if prefix in files or (prefix == relative and not is_dir and prefix in directories):
                raise ValueError("Duplicate or overlapping archive entries")
            if i < len(parts) or is_dir:
                directories.add(prefix)
        if not is_dir:
            total += entry.file_size
            if total > MAX_UNPACKED or entry.file_size > 768 * 1024**2:
                raise ValueError("Archive is too large")
            files[relative] = entry
    if (not all(name in files and files[name].file_size for name in ("Slovovod.exe", HELPER, "VERSION.txt"))
            or files["VERSION.txt"].file_size > 64
            or not any(re.fullmatch(r"_internal/python3[0-9]{1,2}\.dll", name) and entry.file_size
                       for name, entry in files.items())):
        raise ValueError("Incomplete Windows release")
    return directories, files, total


def _copy(work, source, destination, size, advance):
    with destination.open("xb") as target:
        _remember(work, destination)
        while chunk := source.read(CHUNK):
            size -= len(chunk)
            if size < 0:
                raise ValueError("Oversized file")
            target.write(chunk)
            advance(len(chunk))
        if size:
            raise ValueError("Truncated file")


def prepare(archive, info, progress=lambda pct: None, *, install_dir=None):
    """Return the stage after a second digest check on the same handle used to unzip."""
    if install_dir is None:
        if not getattr(sys, "frozen", False):
            raise RuntimeError("Only a packaged app can update itself")
        install_dir = Path(sys.executable).parent
    root = Path(install_dir).resolve(strict=True)
    helper = root / HELPER
    if (not (root / "Slovovod.exe").is_file() or not helper.is_file()
            or helper.resolve() != helper or not helper.stat().st_size):
        raise ValueError("Missing or invalid installed updater")
    progress(0)
    with Path(archive).open("rb") as stream:
        if (not 0 < info.size <= 1024**3 or os.fstat(stream.fileno()).st_size != info.size
                or "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != info.digest):
            raise ValueError("Release digest or size mismatch")
        stream.seek(0)
        with zipfile.ZipFile(stream) as package:
            directories, files, total = _members(package)
            if package.read(files["VERSION.txt"]).decode("utf-8-sig").strip() != info.version:
                raise ValueError("Release version mismatch")
            helper_size = helper.stat().st_size
            total += helper_size
            if shutil.disk_usage(root).free < total + 32 * 1024**2:
                raise OSError("Not enough disk space for update")
            written = last = 0

            def advance(count):
                nonlocal written, last
                written += count
                pct = 100 * written // total
                if pct != last:
                    progress(pct)
                    last = pct

            work = root / (".slovovod-update-" + uuid4().hex)
            work.mkdir()
            _owned[work] = []
            try:
                _remember(work, work)
                stage = work / "new"
                for directory in [stage, *(stage / d for d in sorted(directories))]:
                    directory.mkdir()
                    _remember(work, directory)
                for name, member in files.items():
                    with package.open(member) as source:
                        _copy(work, source, stage / name, member.file_size, advance)
                # The current installation supplies the helper, never the incoming ZIP.
                with helper.open("rb") as source:
                    _copy(work, source, work / "apply.exe", helper_size, advance)
                return work
            except BaseException:
                discard(work)
                raise
