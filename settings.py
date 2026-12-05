"""Desktop settings and local dictation history."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import messagebox, ttk

from appearance import MUTED, RED, TEXT_AREA, Workspace, apply_theme, tint_title_bar
from desktop import (
    APP_NAME, CONFIG_PATH, ICON_PATH, RECOVERY_DIR, engine_command, start_engine, pending_recordings, read_history,
    read_rules, save_rules, set_window_identity,
)
from microphone import MicrophoneWindow


MODELS = ["large-v3-turbo", "large-v3", "medium", "small", "base"]
LANGUAGES = [("Русский", "ru"), ("English", "en"), ("Определять сам", None)]
MOUSE_BUTTONS = {"x2": "Mouse 5 (боковая «вперёд»)", "x1": "Mouse 4 (боковая «назад»)"}


# ─── Конфиг ─────────────────────────────────────────────────────────────────


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # битый json лучше показать, чем молча перезаписать
        messagebox.showerror(
            "Настройки диктовки",
            f"Конфиг не читается:\n{CONFIG_PATH}\n\n{e}\n\n"
            "Исправь файл руками или удали — тогда демон возьмёт значения по умолчанию.",
        )
        raise SystemExit(1)


def save_config(cfg: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


# ─── Демон ──────────────────────────────────────────────────────────────────


def daemon_pids() -> list[int]:
    """PID процессов демона. Родитель и его потомок — это ОДИН демон.

    21.09.2026 их приняли за две копии и убили «лишний» — вместе с рабочим.
    Поэтому считаем не процессы, а факт «работает / не работает».
    """
    try:
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_Process -Filter \"Name = 'Slovovod.exe' or Name = 'pythonw.exe'\" |"
                " Where-Object { $_.CommandLine -match '--slovovod-engine$' } |"
                " ForEach-Object { $_.ProcessId }",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return [int(x) for x in out.stdout.split() if x.strip().isdigit()]
    except Exception:
        return []


def restart_daemon() -> str:
    pids = daemon_pids()
    if pids:
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_Process -Filter \"Name = 'Slovovod.exe' or Name = 'pythonw.exe'\" |"
                " Where-Object { $_.CommandLine -match '--slovovod-engine$' } |"
                " ForEach-Object { Stop-Process -Id $_.ProcessId -Force }",
            ],
            capture_output=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    try:
        start_engine()
    except OSError as exc:
        return str(exc)
    return ""


def device_note():
    return "распознавание на процессоре"


class SettingsWindow:
    def __init__(self, root: tk.Tk, cfg: dict):
        self.root = root
        self.cfg = cfg
        self.capturing = False
        self._listener = None

        pad = {"padx": 12, "pady": 5}
        frame = ttk.Frame(root, padding=(12, 12))
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Настройки диктовки", style="Title.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(0, 10)
        )
        row = 1
        ttk.Label(frame, text="Кнопка диктовки", font=("", 9, "bold")).grid(
            row=row, column=0, sticky="w", **pad
        )
        self.hotkey_var = tk.StringVar(value=cfg.get("hotkey", "<mouse:x2>"))
        self.hotkey_label = ttk.Label(frame, text=self._hotkey_human())
        self.hotkey_label.grid(row=row, column=1, sticky="w", **pad)
        self.catch_btn = ttk.Button(frame, text="Поймать", command=self.start_capture)
        self.catch_btn.grid(row=row, column=2, sticky="w", **pad)

        row += 1
        ttk.Label(frame, text="Как нажимать").grid(row=row, column=0, sticky="w", **pad)
        self.mode_var = tk.StringVar(value=cfg.get("mode", "ptt"))
        modes = ttk.Frame(frame)
        modes.grid(row=row, column=1, columnspan=2, sticky="w", **pad)
        ttk.Radiobutton(
            modes, text="Удерживать", value="ptt", variable=self.mode_var
        ).pack(side="left")
        ttk.Radiobutton(
            modes, text="Нажать для начала и конца", value="toggle",
            variable=self.mode_var,
        ).pack(side="left", padx=(12, 0))

        row += 1
        ttk.Label(frame, text="Язык").grid(row=row, column=0, sticky="w", **pad)
        self.lang_var = tk.StringVar(
            value=next(
                (n for n, c in LANGUAGES if c == cfg.get("language")), "Русский"
            )
        )
        ttk.Combobox(
            frame,
            textvariable=self.lang_var,
            values=[n for n, _ in LANGUAGES],
            state="readonly",
            width=22,
        ).grid(row=row, column=1, columnspan=2, sticky="w", **pad)

        row += 1
        ttk.Label(frame, text="Модель").grid(row=row, column=0, sticky="w", **pad)
        self.model_var = tk.StringVar(value=cfg.get("model", "small"))
        ttk.Combobox(
            frame,
            textvariable=self.model_var,
            values=MODELS,
            state="readonly",
            width=22,
        ).grid(row=row, column=1, columnspan=2, sticky="w", **pad)

        row += 1
        self.paste_var = tk.BooleanVar(value=bool(cfg.get("auto_paste", True)))
        self.sound_var = tk.BooleanVar(value=bool(cfg.get("play_sound", True)))
        checks = ttk.Frame(frame)
        checks.grid(row=row, column=0, columnspan=3, sticky="w", **pad)
        ttk.Checkbutton(
            checks, text="вставлять текст сразу", variable=self.paste_var
        ).pack(side="left")
        ttk.Checkbutton(checks, text="бип на старт и стоп", variable=self.sound_var).pack(
            side="left", padx=(12, 0)
        )

        row += 1
        ttk.Label(frame, text="Словарь — по слову в строке", font=("", 9, "bold")).grid(
            row=row, column=0, columnspan=3, sticky="w", **pad
        )
        row += 1
        ttk.Label(
            frame,
            text="Слова, которые иначе распознаются неверно: названия площадок,\n"
            "аббревиатуры, фамилии. Подсказка модели, а не жёсткая замена.",
            foreground=MUTED,
        ).grid(row=row, column=0, columnspan=3, sticky="w", padx=12)

        row += 1
        self.vocab = tk.Text(frame, width=48, height=6, font=("Consolas", 10), padx=8, pady=5,
                            **TEXT_AREA)
        self.vocab.grid(row=row, column=0, columnspan=3, sticky="we", **pad)
        self.vocab.insert("1.0", "\n".join(cfg.get("vocabulary", [])))

        row += 1
        self.status = ttk.Label(frame, text="Проверяю…", foreground=MUTED)
        self.status.grid(row=row, column=0, columnspan=3, sticky="w", **pad)

        row += 1
        buttons = ttk.Frame(frame)
        buttons.grid(row=row, column=0, columnspan=3, sticky="e", **pad)
        ttk.Button(buttons, text="Закрыть окно", command=root.winfo_toplevel().destroy).pack(side="right")
        ttk.Button(
            buttons, text="Сохранить и перезапустить", command=self.save, style="Accent.TButton"
        ).pack(side="right", padx=(0, 8))

        threading.Thread(target=self.refresh_status, daemon=True).start()

    # ── хоткей ──

    def _hotkey_human(self) -> str:
        raw = self.hotkey_var.get()
        key = raw.strip().lower()
        if key.startswith("<mouse:") and key.endswith(">"):
            name = key[len("<mouse:") : -1]
            return MOUSE_BUTTONS.get(name, f"кнопка мыши {name}")
        return raw

    def start_capture(self):
        if self.capturing:
            return
        self.capturing = True
        self.catch_btn.config(text="Жми…")
        self.hotkey_label.config(text="нажми кнопку или сочетание", foreground=RED)
        threading.Thread(target=self._capture, daemon=True).start()

    def _capture(self):
        try:
            from pynput import keyboard, mouse
        except ImportError:
            self.root.after(
                0,
                lambda: messagebox.showerror(
                    "Настройки диктовки",
                    "Не удалось загрузить настройку горячих клавиш."
                ),
            )
            self.root.after(0, self._capture_done, None)
            return

        result: dict = {}
        done = threading.Event()

        def on_click(x, y, button, pressed):
            if not pressed:
                return
            name = getattr(button, "name", str(button))
            if name in MOUSE_BUTTONS:
                result["hotkey"] = f"<mouse:{name}>"
                done.set()
                return False
            # Левая и правая кнопки — обычные клики, вешать на них диктовку
            # нельзя: работать за компьютером станет невозможно.

        def on_press(key):
            try:
                if hasattr(key, "char") and key.char:
                    result["hotkey"] = key.char
                else:
                    result["hotkey"] = f"<{key.name}>"
            except Exception:
                return
            done.set()
            return False

        ml = mouse.Listener(on_click=on_click)
        kl = keyboard.Listener(on_press=on_press)
        ml.start()
        kl.start()
        done.wait(timeout=15)
        ml.stop()
        kl.stop()
        self.root.after(0, self._capture_done, result.get("hotkey"))

    def _capture_done(self, hotkey):
        self.capturing = False
        self.catch_btn.config(text="Поймать")
        if hotkey:
            self.hotkey_var.set(hotkey)
        self.hotkey_label.config(text=self._hotkey_human(), foreground="")

    # ── статус и сохранение ──

    def refresh_status(self):
        running = bool(daemon_pids())
        where = device_note()
        text = ("работает, " if running else "не запущена, ") + where
        self.root.after(0, lambda: self.status.config(text="Диктовка: " + text))

    def save(self):
        words = [
            w.strip()
            for w in self.vocab.get("1.0", "end").splitlines()
            if w.strip()
        ]
        lang = next((c for n, c in LANGUAGES if n == self.lang_var.get()), "ru")

        cfg = dict(self.cfg)
        cfg.update(
            {
                "hotkey": self.hotkey_var.get(),
                "mode": self.mode_var.get(),
                "language": lang,
                "model": self.model_var.get(),
                "auto_paste": self.paste_var.get(),
                "play_sound": self.sound_var.get(),
                "vocabulary": words,
            }
        )
        save_config(cfg)
        self.cfg = cfg

        err = restart_daemon()
        if err:
            messagebox.showerror("Настройки диктовки", err)
            return
        messagebox.showinfo(
            "Настройки диктовки",
            "Сохранено, диктовка перезапущена.\n\n"
            "Первая фраза после перезапуска может занять несколько секунд —\n"
            "модель грузится в память. Дальше будет быстро.",
        )
        threading.Thread(target=self.refresh_status, daemon=True).start()


class HistoryWindow:
    def __init__(self, parent):
        self.parent = parent
        self.rows = []
        self.query = tk.StringVar()
        self.feedback = tk.StringVar()
        self.details = tk.StringVar(value="Расшифровка")
        self.show_original = tk.BooleanVar()
        self.current_text = ""
        frame = ttk.Frame(parent, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="История диктовок", style="Title.TLabel").pack(anchor="w")
        ttk.Label(frame, text="Поиск по тексту", style="Muted.TLabel").pack(anchor="w", pady=(16, 5))
        ttk.Entry(frame, textvariable=self.query).pack(fill="x", pady=(0, 12))

        panes = ttk.Panedwindow(frame, orient="horizontal")
        panes.pack(fill="both", expand=True)
        list_colors = {key: value for key, value in TEXT_AREA.items() if key != "insertbackground"}
        list_panel = ttk.Frame(panes, style="Rounded.TFrame", padding=12)
        panes.add(list_panel, weight=1)
        ttk.Label(list_panel, text="Записи", style="Card.TLabel").pack(anchor="w", pady=(0, 8))
        self.list = tk.Listbox(list_panel, width=32, exportselection=False, font=("Segoe UI", 10),
                               **list_colors)
        self.list.pack(fill="both", expand=True)
        detail = ttk.Frame(panes, style="Rounded.TFrame", padding=13)
        panes.add(detail, weight=2)
        ttk.Label(detail, textvariable=self.details, style="Card.TLabel").pack(anchor="w", pady=(0, 8))
        self.content = tk.Text(detail, wrap="word", width=22, height=8, padx=12, pady=10, state="disabled",
                               font=("Segoe UI", 11), **TEXT_AREA)
        actions = ttk.Frame(detail, style="Card.TFrame")
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        self.copy = ttk.Button(actions, text="Копировать", command=self.copy_text, style="Card.Accent.TButton")
        self.copy.pack(side="left")
        self.original = ttk.Checkbutton(actions, text="Исходный текст", variable=self.show_original,
                                        command=self.show_current, style="Card.TCheckbutton")
        self.original.pack(side="left", padx=12)
        self.content.pack(fill="both", expand=True)
        ttk.Label(frame, textvariable=self.feedback, style="Muted.TLabel").pack(anchor="w", pady=(10, 0))
        self.list.bind("<<ListboxSelect>>", self.show_current)
        self.query.trace_add("write", lambda *_: self.refresh())
        self.refresh_periodically()

    def refresh_periodically(self):
        self.refresh()
        self.parent.after(1800, self.refresh_periodically)

    def refresh(self):
        try:
            rows = read_history(self.query.get())
        except (OSError, sqlite3.Error):
            self.feedback.set("Не удалось открыть историю. Повторю автоматически.")
            self.copy.state(["disabled"])
            return
        if rows == self.rows:
            if not rows:
                self.show_current()
            return
        selection = self.list.curselection()
        previous = self.rows[selection[0]][0] if selection else None
        self.rows = rows
        self.list.delete(0, "end")
        index = 0
        for offset, (entry_id, created, text, _) in enumerate(rows):
            timestamp = created[:16].replace("T", " ")
            summary = " ".join(text.split())
            self.list.insert("end", f"  {timestamp}   {summary[:33]}")
            if entry_id == previous:
                index = offset
        if rows:
            self.list.selection_set(index)
            self.list.see(index)
        self.show_current()

    def show_current(self, _event=None):
        selection = self.list.curselection()
        row = self.rows[selection[0]] if selection else None
        self.details.set(row[1][:16].replace("T", " ") if row else "Расшифровка")
        original = row[3] if row else None
        self.original.state(["!disabled"] if original else ["disabled"])
        self.current_text = (original if self.show_original.get() and original else row[2]) if row else ""
        self.content.configure(state="normal")
        self.content.delete("1.0", "end")
        self.content.insert("1.0", self.current_text)
        self.content.configure(state="disabled")
        self.copy.state(["!disabled"] if self.current_text else ["disabled"])
        if self.rows:
            self.feedback.set("Последние 200 совпадений · хранится на этом компьютере")
        elif self.query.get().strip():
            self.feedback.set("По этому запросу ничего не найдено.")
        else:
            self.feedback.set("Здесь появится текст первой распознанной диктовки.")

    def copy_text(self):
        if self.current_text:
            self.parent.clipboard_clear()
            self.parent.clipboard_append(self.current_text)
            self.feedback.set("Текст скопирован.")


def build_replacements_tab(parent):
    frame = ttk.Frame(parent, padding=18)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="Точные замены", style="Title.TLabel").pack(anchor="w")
    ttk.Label(frame, text="По одному правилу на строку. Например, «озон селлер → Ozon Seller».\n"
                         "Подойдут стрелка → или знаки =>. Замены действуют на целые слова и фразы.",
              justify="left").pack(anchor="w", pady=10)
    editor = tk.Text(frame, wrap="word", font=("Segoe UI", 11), padx=10, pady=8, height=8,
                     **TEXT_AREA)
    status = tk.StringVar()

    def save():
        try:
            save_rules(editor.get("1.0", "end-1c"))
        except ValueError as exc:
            status.set(str(exc))
        except (OSError, sqlite3.Error):
            status.set("Не удалось сохранить правила.")
        else:
            status.set("Сохранено. Правила применятся со следующей диктовки.")

    actions = ttk.Frame(frame)
    actions.pack(side="bottom", fill="x", pady=(10, 0))
    save_button = ttk.Button(actions, text="Сохранить замены", command=save, style="Accent.TButton")
    save_button.pack(side="left")
    ttk.Label(actions, textvariable=status).pack(side="left", padx=12)
    editor.pack(fill="both", expand=True)
    try:
        editor.insert("1.0", read_rules())
    except (OSError, sqlite3.Error):
        status.set("Не удалось открыть правила. Закрой и открой окно заново.")
        editor.configure(state="disabled")
        save_button.state(["disabled"])


class RecoveryWindow:
    def __init__(self, parent):
        self.parent = parent
        self.paths = []
        self.running = None
        frame = ttk.Frame(parent, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Восстановление записей", style="Title.TLabel").pack(anchor="w")
        ttk.Label(frame, text="Здесь остаётся звук, из которого ещё не получился текст.\n"
                              "После повторного распознавания текст появится в истории.",
                  justify="left").pack(anchor="w", pady=10)
        actions = ttk.Frame(frame)
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        self.retry_button = ttk.Button(actions, text="Распознать снова", command=self.retry,
                                       style="Accent.TButton")
        self.retry_button.pack(side="left")
        ttk.Button(actions, text="Открыть папку", command=self.open_folder).pack(side="left", padx=8)
        self.status = tk.StringVar()
        ttk.Label(actions, textvariable=self.status, wraplength=410).pack(side="left", padx=8)
        list_colors = {key: value for key, value in TEXT_AREA.items() if key != "insertbackground"}
        self.list = tk.Listbox(frame, exportselection=False, font=("Segoe UI", 11), **list_colors)
        self.list.pack(fill="both", expand=True)
        self.list.bind("<<ListboxSelect>>", lambda _: self.update_button())
        self.refresh()

    def refresh(self):
        try:
            paths = pending_recordings()
        except (OSError, sqlite3.Error):
            self.status.set("Не удалось открыть список записей.")
        else:
            if paths != self.paths:
                self.paths = paths
                self.list.delete(0, "end")
                for path, modified in paths:
                    time = datetime.fromtimestamp(modified).strftime("%d.%m.%Y %H:%M:%S")
                    self.list.insert("end", f"  Запись от {time}  ·  {path.stem[:7]}")
                if paths:
                    self.list.selection_set(0)
            if not paths and not self.running and not self.status.get():
                self.status.set("Записей для восстановления пока нет.")
            if paths and self.status.get() == "Записей для восстановления пока нет.":
                self.status.set("")
        self.update_button()
        self.parent.after(1800, self.refresh)

    def update_button(self):
        state = "!disabled" if self.list.curselection() and not self.running else "disabled"
        self.retry_button.state([state])

    def open_folder(self):
        try:
            RECOVERY_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(RECOVERY_DIR)
        except OSError:
            self.status.set("Не удалось открыть папку записей.")

    def retry(self):
        selection = self.list.curselection()
        if selection and not self.running:
            path, _ = self.paths[selection[0]]
            try:
                self.running = subprocess.Popen(
                    engine_command("--recover", path.stem),
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError:
                self.status.set("Не удалось запустить распознавание. Запись сохранена.")
                return
            self.status.set("Распознаю на процессоре. Длинная запись может занять несколько минут.")
            self.update_button()
            self.parent.after(500, self.poll_retry)

    def poll_retry(self):
        code = self.running.poll()
        if code is None:
            self.parent.after(500, self.poll_retry)
            return
        self.running = None
        self.status.set({
            0: "Текст восстановлен и доступен в истории.",
            2: "Эта запись уже обрабатывается.",
            3: "Запись уже обработана или перенесена из папки.",
            4: "Речь не распознана. Звук сохранён.",
        }.get(code, "Не удалось распознать. Проверь, что модель уже скачана. Звук сохранён."))
        self.update_button()


def main() -> int:
    set_window_identity()
    cfg = load_config()
    root = tk.Tk()
    root.iconbitmap(default=str(ICON_PATH))
    try:
        root.call("tk", "scaling", 1.3)
    except Exception:
        pass
    root.title(APP_NAME)
    root.geometry("1060x710")
    root.minsize(890, 640)
    apply_theme(root)
    workspace = Workspace(root)
    history = workspace.add("history", "История", "▤")
    microphone = workspace.add("microphone", "Микрофон", "◉")
    settings = workspace.add("settings", "Настройки", "⚙")
    replacements = workspace.add("replacements", "Замены", "⇄")
    recovery = workspace.add("recovery", "Восстановление", "↺")
    HistoryWindow(history)
    MicrophoneWindow(microphone, cfg.get("sample_rate", 16000), cfg.get("channels", 1))
    SettingsWindow(settings, cfg)
    build_replacements_tab(replacements)
    RecoveryWindow(recovery)
    section = "microphone" if "--microphone" in sys.argv else "settings" if "--settings" in sys.argv else "history"
    workspace.show(section)
    tint_title_bar(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
