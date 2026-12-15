"""Windows smoke test: private UI events, test mutex, synthetic history, no real tray."""

import ctypes
import sqlite3
import tempfile
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import desktop


def check():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    identity = "Slovovod.Check." + uuid4().hex
    events = {}
    with patch.object(desktop, "APP_ID", identity), patch.object(desktop.subprocess, "Popen") as start:
        desktop.open_window("--history")
        start.assert_called_once()
        start.reset_mock()
        try:
            for key in ("history", "microphone", "settings", "refresh"):
                event = kernel.CreateEventW(None, False, False, f"Local\\{identity}.UI.{key}")
                assert event
                events[key] = event
            for key in ("history", "microphone", "settings"):
                desktop.open_window("--" + key)
                assert not start.called, "A ready window must be signaled without starting a process"
                assert kernel.WaitForSingleObject(events[key], 0) == 0
            assert not desktop.signal_window("--prewarm")
            assert not desktop.signal_window("--unknown")
            desktop.open_window("--prewarm")
            start.assert_called_once()
            assert start.call_args.args[0][-1] == "--prewarm"
            print("PASS existing UI, fallback, hidden prewarm")

            path = Path(tempfile.mkdtemp(prefix="slovovod-warm-")) / "check.sqlite3"
            with patch.object(desktop, "HISTORY_PATH", path):
                key = uuid4().hex
                desktop.save_dictation("sample", recording_id=key)
                assert kernel.WaitForSingleObject(events["refresh"], 0) == 0
                assert desktop.read_history()[0][2] == "sample"
                try:
                    desktop.save_dictation("duplicate", recording_id=key)
                except sqlite3.IntegrityError:
                    pass
                else:
                    raise AssertionError("Duplicate recording ID should fail")
                assert all(kernel.WaitForSingleObject(event, 0) == 0x102 for event in events.values())
            print("PASS refresh only for successful writes, no window activation")
        finally:
            for event in events.values():
                kernel.CloseHandle(event)

    with patch.object(desktop, "ENGINE_MUTEX", identity):
        assert not desktop.engine_running()
        mutex = kernel.CreateMutexW(None, False, identity)
        assert mutex
        try:
            assert desktop.engine_running()
        finally:
            kernel.CloseHandle(mutex)
        assert not desktop.engine_running(), "Checking the engine kept the mutex alive"
    print("PASS engine lifecycle, no leaked handle")


if __name__ == "__main__":
    check()
