"""Coordinate the portable UI, recorder and independent Windows updater."""
import ctypes
import os
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes as w
from pathlib import Path

import desktop

ACTIVE = r"Local\Slovovod.Public.UpdateActive"
EXIT = r"Local\Slovovod.Public.UpdateExit"
PREFIX = ".slovovod-update-"
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.OpenEventW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
kernel.OpenEventW.restype = w.HANDLE
kernel.CreateEventW.argtypes = [ctypes.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR]
kernel.CreateEventW.restype = w.HANDLE
kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = [w.HANDLE]
kernel.SetDllDirectoryW.argtypes = [w.LPCWSTR]
kernel.GetDllDirectoryW.argtypes = [w.DWORD, w.LPWSTR]
_gate = None


def event_exists(name, *, signal=False):
    handle = kernel.OpenEventW(2 if signal else 0x100000, False, name)
    if not handle:
        return False
    try:
        return not signal or bool(kernel.SetEvent(handle))
    finally:
        kernel.CloseHandle(handle)


def acquire():
    global _gate
    handle = kernel.CreateEventW(None, True, True, ACTIVE)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        kernel.CloseHandle(handle)
        raise RuntimeError("Update already in progress")
    _gate = handle


def release():
    global _gate
    if _gate:
        kernel.CloseHandle(_gate)
        _gate = None


def wait_for_recorder(report):
    deadline = time.monotonic() + 15
    limit = time.monotonic() + 180
    while desktop.engine_running():
        if time.monotonic() >= limit:
            raise TimeoutError("Recorder is still busy")
        if event_exists(EXIT, signal=True):
            deadline = time.monotonic() + 15
        elif time.monotonic() > deadline:
            raise RuntimeError("Recorder cannot accept update requests")
        report("Жду окончания диктовки…")
        time.sleep(0.4)


def start_helper(work):
    old_dir = ctypes.create_unicode_buffer(32768)
    kernel.GetDllDirectoryW(len(old_dir), old_dir)
    kernel.SetDllDirectoryW(None)
    try:
        proc = subprocess.Popen([str(work / "apply.exe"), str(os.getpid())], cwd=work,
                                env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
                                creationflags=subprocess.CREATE_NO_WINDOW)
    finally:
        kernel.SetDllDirectoryW(old_dir.value or None)
    deadline = time.monotonic() + 60
    while proc.poll() is None:
        if (work / "helper.ready").is_file():
            return
        if time.monotonic() > deadline:
            raise TimeoutError("Update helper not ready")
        time.sleep(0.1)
    raise RuntimeError("Update helper exited")


def work_from_args():
    if not getattr(sys, "frozen", False) or len(sys.argv) != 3:
        return None
    if sys.argv[1] not in ("--updated", "--update-probe", "--update-rollback"):
        return None
    nonce = sys.argv[2]
    if not re.fullmatch("[0-9a-f]{32}", nonce):
        return None
    base = Path(sys.executable).resolve().parent
    work = base / (PREFIX + nonce)
    if work.resolve() != work or not (work / "helper.ready").is_file():
        return None
    return work


def probe():
    """Run in the replaced directory before the recorder or hotkeys start."""
    import tkinter as tk
    import sounddevice, soundfile, av, ctranslate2, onnxruntime, pystray, pynput
    from examples import common, voice_dictation
    from settings import apply_theme
    from native_history import NativeList, NativeText
    from updates import VERSION
    folder = Path(sys.executable).parent
    if (folder / "VERSION.txt").read_text(encoding="utf-8").strip() != VERSION:
        raise ValueError("Unexpected version")
    root = tk.Tk()
    root.withdraw()
    apply_theme(root)
    NativeList(root, lambda: None).set_rows(["OK"], 0)
    NativeText(root).set_text("OK")
    root.destroy()


def cleanup(work):
    for _ in range(600):
        if (work / "cleanup.ready").is_file():
            try:
                for name in ("apply.exe", "helper.ready", "app.ready", "cleanup.ready"):
                    (work / name).unlink(missing_ok=True)
                work.rmdir()
                return
            except OSError:
                pass
        time.sleep(0.2)


def confirm_start(root, panel):
    work = work_from_args()
    if work is None:
        return
    rollback = sys.argv[1] == "--update-rollback"
    deadline = time.monotonic() + 32

    def ready():
        if not desktop.engine_running() or not event_exists(EXIT):
            if time.monotonic() < deadline:
                root.after(200, ready)
            else:
                panel.status.configure(text="Проверьте запуск диктовки.")
            return
        (work / "app.ready").touch()
        threading.Thread(target=cleanup, args=(work,), daemon=True).start()
        panel.status.configure(text="Возвращена прежняя версия" if rollback else "Слововод обновлён")

    root.after(150, ready)
