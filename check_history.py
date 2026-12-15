"""Exercise the actual Tk window with disposable data and a private event name."""

import subprocess
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from uuid import uuid4

import desktop
import settings


def check():
    folder = Path(tempfile.mkdtemp(prefix="slovovod-ui-"))
    desktop.HISTORY_PATH = folder / "history.sqlite3"
    desktop.RECOVERY_DIR = folder / "recoverable"
    settings.APP_ID = "Slovovod.Test." + uuid4().hex
    desktop.APP_ID = settings.APP_ID
    settings.load_config = lambda: {}
    settings.engine_running = lambda: True
    settings.UpdatePanel = lambda parent: None
    settings.SettingsWindow.refresh_status = lambda self: None
    with desktop.history_db() as db:
        db.executemany("INSERT INTO dictations(created,text) VALUES (?,?)",
                       [("2026-01-01T10:10", f"Тестовая строка {i}") for i in range(1250)])
    desktop.save_dictation("Готовый текст", original="Исходная фраза")
    root_class = tk.Tk
    history_class = settings.HistoryWindow
    workspace_class = settings.Workspace
    observed = {}

    def remember(key, make):
        def capture(*args):
            observed[key] = make(*args)
            return observed[key]
        return capture

    def make_root():
        root = root_class()
        root.geometry("+6000+6000")
        root.mainloop = lambda: run(root)
        return root

    def run(root):
        def wait_until(predicate, timeout=10):
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                root.update()
                if predicate():
                    return
                time.sleep(0.01)
            raise AssertionError(f"Timeout at line {sys._getframe(1).f_lineno}")

        h, w = observed["history"], observed["workspace"]
        wait_until(lambda: h.current_text == "Готовый текст")
        assert len(h.rows) == 200 and "sounddevice" not in sys.modules
        copied = []
        h.parent.clipboard_clear = copied.clear
        h.parent.clipboard_append = copied.append
        h.copy.invoke()
        assert copied == ["Готовый текст"]
        h.original.invoke()
        assert h.current_text == "Исходная фраза"
        h.original.invoke()
        initial = h.rows[0][0]
        h.content.select_range(0, 3)
        desktop.save_dictation("Новая запись")
        wait_until(lambda: h.rows[0][0] != initial)
        assert h.current_text == "Готовый текст" and h.content.has_selection()
        h.content.clear_selection()
        h.query.set("нет совпадений")
        wait_until(lambda: not h.rows)
        assert h.copy.instate(["disabled"])
        for word in ("ИСХ", "ИСХО", "ИСХОДНАЯ"):
            h.query.set(word)
        wait_until(lambda: len(h.rows) == 1)
        assert h.current_text == "Готовый текст"
        print("PASS history limit, clipboard stub, original, selection, empty search, Cyrillic")
        h.content.select_range(0, 3)
        root.tk.call(root.protocol("WM_DELETE_WINDOW"))
        assert root.state() == "withdrawn"
        desktop.save_dictation("После закрытия")
        subprocess.run([sys.executable, "-c", "import settings,sys; settings.APP_ID=sys.argv[1]; "
                        "assert settings.WindowRequests().connect('history')", settings.APP_ID],
                       cwd=Path(settings.__file__).parent, check=True, timeout=10)
        wait_until(lambda: root.winfo_ismapped() and h.current_text == "После закрытия")
        desktop.save_dictation("Самая свежая")
        wait_until(lambda: h.current_text == "Самая свежая")
        for key in ("settings", "replacements", "recovery", "microphone"):
            w.buttons[key].invoke()
            root.update()
            assert w.current == key and w.pages[key].winfo_ismapped()
        assert h.timer is None
        wait_until(lambda: any(child.winfo_class() == "TFrame" for child in w.pages["microphone"].winfo_children()))
        assert w.pages["microphone"].winfo_children()[0].winfo_width() > 400
        w.buttons["history"].invoke()
        wait_until(lambda: h.parent.winfo_ismapped() and not h.busy)
        assert h.current_text == "Самая свежая" and not w.builders
        print("PASS second process, newest entry, hidden timers, all five pages, microphone width")
        root.destroy()

    settings.Workspace = remember("workspace", workspace_class)
    settings.HistoryWindow = remember("history", history_class)
    tk.Tk = make_root
    settings.main()


if __name__ == "__main__":
    check()
