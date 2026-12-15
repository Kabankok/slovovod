"""Short-lived Windows updater. Run only the private copy made by Slovovod."""
import ctypes
import hashlib
import os
import re
import stat
import subprocess
import sys
import time
from ctypes import wintypes as w
from pathlib import Path


RETRY_SECONDS = 6.0
PREFIX = ".slovovod-update-"
UPDATE_EVENT = r"Local\Slovovod.Public.UpdateActive"
EXE = "Slovovod.exe"
FILES = {EXE, "VERSION.txt", "LICENSE", "LICENSE-MIT.txt", "NOTICE.md", "README.md"}
FOLDERS = {"_internal", "docs", "ThirdPartyLicenses"}
KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)
KERNEL.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
KERNEL.OpenProcess.restype = w.HANDLE
KERNEL.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
KERNEL.OpenEventW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
KERNEL.OpenEventW.restype = w.HANDLE
KERNEL.OpenMutexW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
KERNEL.OpenMutexW.restype = w.HANDLE
KERNEL.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
KERNEL.CloseHandle.argtypes = [w.HANDLE]


def engine_running():
    handle = KERNEL.OpenMutexW(0x00100000, False, "Slovovod_Public_SingleInstance")
    if not handle:
        return ctypes.get_last_error() != 2  # Treat access denied as busy.
    KERNEL.CloseHandle(handle)
    return True


def plain(path, directory=False):
    """Reject symlinks, junctions and unexpected file/directory conflicts."""
    meta = path.lstat()
    if meta.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("Reparse point in update path")
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(meta.st_mode):
        raise ValueError("Unexpected update path type")


def inspect_stage(work):
    if not re.fullmatch(PREFIX.replace(".", r"\.") + "[a-f0-9]{32}", work.name):
        raise ValueError("Invalid working folder")
    plain(work.parent, True)
    plain(work, True)
    plain(work.parent / EXE)
    stage = work / "new"
    plain(stage, True)
    files = []
    folders = []
    todo = [stage]
    while todo:
        folder = todo.pop()
        for src in folder.iterdir():
            path = src.relative_to(stage)
            directory = src.is_dir()
            if folder == stage and src.name not in (FOLDERS if directory else FILES):
                raise ValueError("Unknown top-level path")
            plain(src, directory)
            if directory:
                folders.append(path)
                todo.append(src)
            else:
                files.append(path)
    if not {Path(EXE), Path("VERSION.txt"), Path("_internal/SlovovodUpdate.exe")} <= set(files):
        raise ValueError("Incomplete update")
    # Remove the old entry point first and publish the new one last.
    files.remove(Path(EXE))
    return [Path(EXE), *files], folders


def retry(operation):
    end = time.monotonic() + RETRY_SECONDS
    while True:
        try:
            return operation()
        except OSError as exc:
            if exc.winerror not in (5, 32, 33) or time.monotonic() >= end:
                raise
            time.sleep(0.15)


def move(src, dst):
    # On Windows rename never overwrites a file created by another process.
    retry(lambda: src.rename(dst))


def launch(work, flag):
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    root = work.parent
    return subprocess.Popen([str(root / EXE), flag, work.name[len(PREFIX):]],
                            cwd=root, env=env, creationflags=subprocess.CREATE_NO_WINDOW)


def probe(work):
    proc = launch(work, "--update-probe")
    try:
        return proc.wait(timeout=35) == 0
    except subprocess.TimeoutExpired:
        proc.kill()  # Only our no-UI probe, never the running application.
        proc.wait(timeout=10)
        return False


class ActiveAppError(RuntimeError):
    """An unconfirmed but running application must not be overwritten."""


def start_app(work, flag):
    proc = launch(work, flag)
    if flag != "--updated":
        return
    end = time.monotonic() + 40
    while not (work / "app.ready").is_file():
        if proc.poll() is not None:
            if engine_running():
                raise ActiveAppError()
            raise OSError("Application exited before startup completed")
        if time.monotonic() >= end:
            raise ActiveAppError()
        time.sleep(0.1)


def cleanup(work, files, folders):
    # Only the exact files enumerated in our private stage. Never recurse
    # through the installation or delete anything unknown left in the folder.
    for sub in ("new", "old"):
        root = work / sub
        plain(root, True)
        for path in folders:
            if os.path.lexists(root / path):
                plain(root / path, True)
        for path in files:
            target = root / path
            if target.is_file():
                retry(target.unlink)
        for path in reversed(folders):
            if (root / path).is_dir():
                (root / path).rmdir()
        root.rmdir()
    (work / "cleanup.ready").touch(exist_ok=False)


def apply_update(work):
    """Preserve unrelated files, even inside _internal or docs."""
    root, stage, backup = work.parent, work / "new", work / "old"
    try:
        files, folders = inspect_stage(work)
        backup.mkdir()
    except (OSError, ValueError):
        # No file has moved. Never clean a malformed or unowned stage.
        if not engine_running():
            start_app(work, "--update-rollback")
        return False
    saved, installed = [], []
    created = []
    try:
        if engine_running():
            raise ActiveAppError()
        for path in folders:
            (backup / path).mkdir()
            if os.path.lexists(root / path):
                plain(root / path, True)
            else:
                (root / path).mkdir()
                created.append(path)
        for path in files:
            if os.path.lexists(root / path):
                plain(root / path)
                move(root / path, backup / path)
                saved.append(path)
        for path in reversed(files):
            move(stage / path, root / path)
            installed.append(path)
        if not probe(work):
            raise OSError("New build did not pass startup checks")
        start_app(work, "--updated")
    except (OSError, ValueError):
        if engine_running():
            raise ActiveAppError()
        # If rollback itself fails, leave all remaining backups in place.
        for path in reversed(installed):
            move(root / path, stage / path)
        for path in reversed(saved):
            move(backup / path, root / path)
        for path in reversed(created):
            try:
                (root / path).rmdir()
            except OSError:
                pass  # A user may already have put something here.
        start_app(work, "--update-rollback")
        cleanup(work, files, folders)
        return False
    cleanup(work, files, folders)
    return True


def wait_for_window(work, pid):
    # The window waits for helper.ready. Open a handle first so PID reuse
    # cannot be mistaken for the original process going away.
    handle = KERNEL.OpenProcess(0x00101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        name = ctypes.create_unicode_buffer(32768)
        count = w.DWORD(len(name))
        if not KERNEL.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(count)):
            raise ctypes.WinError(ctypes.get_last_error())
        if Path(name.value).resolve() != (work.parent / EXE).resolve():
            raise ValueError("Unexpected caller")
        (work / "helper.ready").touch(exist_ok=False)
        if KERNEL.WaitForSingleObject(handle, 30000) != 0:
            raise ActiveAppError()
    finally:
        KERNEL.CloseHandle(handle)


def main():
    exe = Path(sys.executable)
    work = exe.parent
    if (exe.name.lower() != "apply.exe" or not re.fullmatch(r"\.slovovod-update-[a-f0-9]{32}", work.name)
            or len(sys.argv) != 2 or not sys.argv[1].isdecimal()):
        return 2
    # The window owns this event before spawning us; never create it ourselves.
    busy = KERNEL.OpenEventW(0x00100000, False, UPDATE_EVENT)
    if not busy:
        return 2
    try:
        KERNEL.SetDllDirectoryW(None)  # Do not let the child load our onefile DLLs.
        try:
            plain(work.parent, True)
            plain(work, True)
            plain(work / "new", True)
            plain(work.parent / EXE)
            plain(work.parent / "_internal", True)
            installed = work.parent / "_internal" / "SlovovodUpdate.exe"
            plain(installed)
            plain(exe)
            with installed.open("rb") as original, exe.open("rb") as running:
                if hashlib.file_digest(original, "sha256").digest() != hashlib.file_digest(running, "sha256").digest():
                    return 2
        except (OSError, ValueError):
            return 2
        wait_for_window(work, int(sys.argv[1]))
        return 0 if apply_update(work) else 1
    except ActiveAppError:
        ctypes.windll.user32.MessageBoxW(None, "Программа ещё работает. Автоматическую замену "
                                         "остановили, резервные файлы сохранены.", "Слововод", 0x30)
    except Exception:
        ctypes.windll.user32.MessageBoxW(None, "Не удалось завершить обновление. Проверьте папку "
                                         f"программы. Временные файлы оставлены в\n{work}", "Слововод", 0x30)
    finally:
        KERNEL.CloseHandle(busy)
    return 1


if __name__ == "__main__":
    sys.exit(main())
