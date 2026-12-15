"""Cooperative shutdown of the portable dictation engine during an update."""
import ctypes
from ctypes import wintypes
import logging
import os
from pathlib import Path
import sys
import threading
import time


EXIT_EVENT = r"Local\Slovovod.Public.UpdateExit"
ACTIVE_EVENT = r"Local\Slovovod.Public.UpdateActive"
COOLDOWN = 1.25


def _kernel():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    api.CreateEventW.restype = wintypes.HANDLE
    api.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    api.OpenEventW.restype = wintypes.HANDLE
    api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    api.WaitForSingleObject.restype = wintypes.DWORD
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.CloseHandle.restype = wintypes.BOOL
    return api


class UpdateGuard:
    def __init__(self, state, lock):
        self.state = state
        self.lock = lock
        self.idle_after = 0.0
        self.restores = []

    def track(self, worker):
        if worker is not None:
            with self.lock:
                self.restores = [t for t in self.restores if t.is_alive()]
                self.restores.append(worker)

    def finish(self, *, recording=False):
        with self.lock:
            self.idle_after = time.monotonic() + COOLDOWN
            if recording:
                self.state.is_recording = False
            else:
                self.state.is_transcribing = False

    def reserve(self, warmup_done=None):
        # Share the hotkey's lock. Never sleep while holding it. A missed
        # request is harmless because the UI retries until the engine exits.
        if not self.lock.acquire(blocking=False):
            return False
        try:
            if self.state.is_recording or self.state.is_transcribing:
                return False
            if warmup_done is not None and not warmup_done.is_set():
                return False
            if time.monotonic() < self.idle_after or any(t.is_alive() for t in self.restores):
                return False
            self.state.is_transcribing = True  # same interlock as the tray exit
            return True
        finally:
            self.lock.release()

    def listen(self, tray, warmup_done):
        if (os.name != "nt" or not getattr(sys, "frozen", False)
                or Path(sys.executable).name.casefold() != "slovovod.exe"):
            return
        threading.Thread(target=self._watch, args=(tray, warmup_done),
                         name="update-exit", daemon=True).start()

    def _watch(self, tray, warmup_done):
        api = _kernel()
        request = api.CreateEventW(None, False, False, EXIT_EVENT)
        if not request:
            logging.error("Cannot create update exit event: %s", ctypes.get_last_error())
            return
        try:
            if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                logging.error("Update exit event already exists")
                return
            while True:
                if api.WaitForSingleObject(request, 0xFFFFFFFF) != 0:
                    logging.error("Update exit wait failed: %s", ctypes.get_last_error())
                    return
                active = api.OpenEventW(0x00100000, False, ACTIVE_EVENT)  # SYNCHRONIZE
                if not active:
                    continue
                try:
                    if not self.reserve(warmup_done):
                        continue
                finally:
                    api.CloseHandle(active)
                # The UI must remain alive to hand off to the update helper.
                try:
                    if tray.icon is not None:
                        tray.icon.stop()
                        if tray._thread is not None:
                            tray._thread.join(timeout=3)
                finally:
                    os._exit(0)
        finally:
            api.CloseHandle(request)


def patch_engine(source: str) -> str:
    """Apply only to the exported engine. Fail the build on upstream drift."""
    def replace(old, new, count=1):
        nonlocal source
        if source.count(old) != count:
            raise ValueError(f"Unexpected engine source near {old[:64]!r}")
        source = source.replace(old, new)

    replace("    state_lock = threading.Lock()\n",
            "    state_lock = threading.Lock()\n"
            "    from engine_update import UpdateGuard\n"
            "    update_guard = UpdateGuard(state, state_lock)\n")
    replace("        try:\n            cur = load_config(cfg_path)",
            "        if not update_guard.reserve():\n            return\n"
            "        try:\n            cur = load_config(cfg_path)")
    replace('            logging.error(f"failed to write new model to config: {e}")',
            '            update_guard.finish()\n'
            '            logging.error(f"failed to write new model to config: {e}")')
    replace("        restart_self()\n",
            "        try:\n            restart_self()\n"
            "        except Exception:\n            update_guard.finish()\n            raise\n")

    replace("def restore_clipboard_deferred(saved: Optional[str], delay_sec: float = 1.0) -> None:",
            "def restore_clipboard_deferred(saved: Optional[str], delay_sec: float = 1.0) -> Optional[threading.Thread]:")
    replace("    threading.Thread(target=_do, daemon=True).start()",
            "    worker = threading.Thread(target=_do, daemon=True)\n"
            "    worker.start()\n    return worker")
    replace("restore_clipboard_deferred(saved_clipboard, delay_sec=1.0)",
            "update_guard.track(restore_clipboard_deferred(saved_clipboard, delay_sec=1.0))")

    cleanup = ('            tray.set_state("idle")\n'
               '            if cursor_ind:\n                cursor_ind.hide()\n')
    replace("            state.is_recording = False\n" + cleanup,
            cleanup + "            update_guard.finish(recording=True)\n")
    replace("            state.is_transcribing = False\n" + cleanup,
            cleanup + "            update_guard.finish()\n", 2)
    replace('                state.is_transcribing = False\n'
            '                tray.set_state("idle")\n'
            '                if cursor_ind:\n                    cursor_ind.hide()\n'
            '                stack.close()\n',
            '                try:\n                    tray.set_state("idle")\n'
            '                    if cursor_ind:\n                        cursor_ind.hide()\n'
            '                finally:\n                    stack.close()\n'
            '                    update_guard.finish()\n')
    replace("                listener.join()\n",
            "                update_guard.listen(tray, warmup_done)\n"
            "                listener.join()\n", 3)
    compile(source, "examples/voice_dictation.py", "exec")
    return source
