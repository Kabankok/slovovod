"""Device selection and a local recording check for the dictation input."""

import math
import sqlite3
import time
import tkinter as tk
from collections import deque
from tkinter import filedialog, ttk

import numpy as np
import sounddevice as sd
import soundfile as sf

from appearance import AMBER, INPUT, LINE, MINT, MUTED, RED
from desktop import microphone_devices, microphone_format, read_microphone, save_microphone


class MicrophoneWindow:
    MAX_SECONDS = 75

    def __init__(self, parent, sample_rate=16000, channels=1):
        self.parent = parent
        self.preferred_rate = sample_rate
        self.channels = channels
        self.devices = [None]
        self.stream = None
        self.clip = None
        self.frames = []
        self.peak = 0.0
        self.highest = 0.0
        self.envelope = deque([0.0] * 44, maxlen=44)
        self.dropped = False
        self.started = 0.0
        self.tick = None
        self.status = tk.StringVar()
        self.device_status = tk.StringVar()
        self.timer = tk.StringVar(value="00:00")
        self.level = tk.StringVar(value="— dBFS")

        page = ttk.Frame(parent, padding=(18, 19, 18, 17))
        page.place(x=0, y=0, width=min(parent.winfo_width(), 1030))
        parent.bind("<Configure>", lambda event: page.place_configure(width=min(event.width, 1030)))
        ttk.Label(page, text="Микрофон", style="Title.TLabel").pack(anchor="w", pady=(0, 13))

        device_card = ttk.Frame(page, style="Rounded.TFrame", padding=(20, 15))
        device_card.pack(fill="x", pady=(0, 14))
        ttk.Label(device_card, text="Устройство для диктовки", style="Card.TLabel",
                  font=("Segoe UI", 11, "bold")).pack(anchor="w")
        row = ttk.Frame(device_card, style="Card.TFrame")
        row.pack(fill="x", pady=(6, 4))
        self.selector = ttk.Combobox(row, state="readonly")
        self.selector.pack(side="left", fill="x", expand=True)
        self.apply_button = ttk.Button(row, text="Использовать", command=self.apply, style="Card.TButton")
        self.apply_button.pack(side="left", padx=(8, 0))
        ttk.Label(device_card, textvariable=self.device_status, style="Card.TLabel",
                  foreground=MUTED, wraplength=680).pack(anchor="w")
        self.selector.bind("<<ComboboxSelected>>", self.on_selection)

        studio = ttk.Frame(page, style="Rounded.TFrame", padding=(20, 17))
        studio.pack(fill="x")
        meter_head = ttk.Frame(studio, style="Card.TFrame")
        meter_head.pack(fill="x")
        ttk.Label(meter_head, text="Проверка звука", style="Card.TLabel",
                  font=("Segoe UI Variable Display", 16, "bold")).pack(side="left")
        ttk.Label(meter_head, textvariable=self.timer, style="Card.TLabel",
                  font=("Consolas", 18), foreground=MINT).pack(side="right")
        self.meter = tk.Canvas(studio, bg=INPUT, height=104, highlightthickness=0, borderwidth=0)
        self.meter.pack(fill="x", pady=(12, 8))
        self.meter.bind("<Configure>", lambda _: self.draw_meter())
        meter_foot = ttk.Frame(studio, style="Card.TFrame")
        meter_foot.pack(fill="x", pady=(0, 9))
        ttk.Label(meter_foot, text="Уровень сигнала", style="Card.TLabel", foreground=MUTED).pack(side="left")
        ttk.Label(meter_foot, textvariable=self.level, style="Card.TLabel",
                  font=("Consolas", 11), foreground=MINT).pack(side="right")
        actions = ttk.Frame(studio, style="Card.TFrame")
        actions.pack(fill="x")
        self.record = ttk.Button(actions, text="Записать тест", style="Card.Accent.TButton", command=self.toggle)
        self.record.pack(side="left")
        self.play = ttk.Button(actions, text="Прослушать", command=self.play_clip, style="Card.TButton")
        self.play.pack(side="left", padx=8)
        self.export = ttk.Button(actions, text="Сохранить WAV", command=self.export_clip, style="Card.TButton")
        self.export.pack(side="left")
        ttk.Label(studio, textvariable=self.status, style="Card.TLabel", foreground=MUTED,
                  wraplength=690).pack(anchor="w", pady=(9, 0))
        self.status.set(f"Говори обычным голосом. Тест длится до {self.MAX_SECONDS} секунд.")
        self.parent.bind("<Destroy>", self.on_destroy, add="+")
        self.populate_devices()
        self.update_controls()

    def populate_devices(self):
        try:
            keys = microphone_devices(sd)
            active = read_microphone()
        except (OSError, sqlite3.Error, sd.PortAudioError) as exc:
            self.device_status.set(f"Не удалось получить список микрофонов. {exc}")
            self.selector.configure(state="disabled")
            return
        try:
            default_name = sd.query_devices(None, "input")["name"]
        except sd.PortAudioError:
            default_name = "устройство не найдено"
        ordered = sorted(keys, key=lambda key: (key[1] != "Windows WASAPI", key[0].casefold(), key[1]))
        self.devices = [None, *ordered]
        names = [f"По умолчанию в Windows · {default_name}"]
        names.extend(f"{name} · {api}" + (f" · {n + 1}" if n else "") for name, api, n in ordered)
        if active is not None and active not in keys:
            self.devices.append(active)
            names.append(f"{active[0]} · недоступен")
        self.selector.configure(values=names)
        self.selector.current(self.devices.index(active))

    def on_selection(self, _event=None):
        index = self.selector.current()
        enabled = False
        if index >= 0:
            try:
                key = self.devices[index]
                _, rate, actual_name = microphone_format(sd, key, self.preferred_rate, self.channels)
                state = "Используется для диктовки" if key == read_microphone() else "Выбрано для теста"
                self.device_status.set(f"{state} · {actual_name} · {rate:,} Гц".replace(",", " "))
                enabled = True
            except (OSError, sqlite3.Error, sd.PortAudioError) as exc:
                self.device_status.set(str(exc))
        self.apply_button.state(["!disabled"] if enabled and not self.stream else ["disabled"])
        self.record.state(["!disabled"] if enabled or self.stream else ["disabled"])

    def apply(self):
        try:
            save_microphone(self.devices[self.selector.current()])
        except (OSError, sqlite3.Error):
            self.status.set("Не удалось сохранить выбор микрофона.")
            return
        self.on_selection()
        self.status.set("Микрофон сохранён. Выбор действует со следующей диктовки.")

    def capture(self, samples, _frames, _timing, status):
        self.frames.append(samples.copy())
        self.peak = float(np.max(np.abs(samples)))
        self.highest = max(self.peak, self.highest)
        self.dropped |= bool(status.input_overflow)

    def toggle(self):
        if self.stream:
            self.stop()
            return
        if self.selector.current() < 0:
            return
        self.frames = []
        self.peak = self.highest = 0.0
        self.envelope.extend([0.0] * self.envelope.maxlen)
        self.dropped = False
        self.clip = None
        stream = None
        try:
            sd.stop()
            key = self.devices[self.selector.current()]
            device, self.rate, _ = microphone_format(sd, key, self.preferred_rate, self.channels)
            stream = sd.InputStream(device=device, samplerate=self.rate, channels=self.channels,
                                    dtype="float32", callback=self.capture)
            stream.start()
        except (OSError, sd.PortAudioError) as exc:
            if stream is not None:
                stream.close()
            self.status.set(f"Не удалось начать тест. {exc}")
            self.update_controls()
            return
        self.stream = stream
        self.started = time.monotonic()
        self.status.set("Идёт запись. Говори на обычном расстоянии от микрофона.")
        self.update_controls()
        self.animate()

    def animate(self):
        self.tick = None
        elapsed = int(time.monotonic() - self.started)
        self.timer.set(f"{elapsed // 60:02}:{elapsed % 60:02}")
        self.envelope.append(self.peak)
        self.draw_meter()
        if elapsed >= self.MAX_SECONDS or not self.stream.active:
            self.stop()
        else:
            self.tick = self.parent.after(55, self.animate)

    def draw_meter(self):
        value = self.peak
        db = max(-60, 20 * math.log10(value)) if value > 0 else -60
        self.level.set(f"{db:+.0f} dBFS" if value > 0 else "— dBFS")
        self.meter.delete("all")
        width, height = self.meter.winfo_width(), self.meter.winfo_height()
        if width < 30 or height < 30:
            return
        center = height / 2
        for offset in (-0.30, 0, 0.30):
            y = center + height * offset
            self.meter.create_line(16, y, width - 16, y, fill=LINE, dash=(1, 4))
        step = (width - 32) / len(self.envelope)
        for i, amplitude in enumerate(self.envelope):
            level = max(0, min(1, 1 + math.log10(max(amplitude, 0.001)) / 3))
            half = max(1, level * (center - 10))
            color = RED if amplitude >= 0.98 else AMBER if amplitude >= 0.85 else MINT if level else LINE
            x = 16 + (i + 0.5) * step
            self.meter.create_line(x, center - half, x, center + half,
                                   width=min(5, max(2, step * 0.44)), capstyle="round", fill=color)

    def stop(self):
        stream, self.stream = self.stream, None
        if self.tick is not None:
            self.parent.after_cancel(self.tick)
            self.tick = None
        try:
            stream.close()
        except sd.PortAudioError:
            self.dropped = True
        self.clip = np.concatenate(self.frames) if self.frames else None
        self.frames = []
        self.peak = self.highest
        self.draw_meter()
        if self.clip is None:
            status = "Звук не записался. Проверь устройство и разрешения Windows."
        elif self.dropped:
            status = "Есть пропуски в записи. Попробуй другое устройство или закрой программы, использующие микрофон."
        elif self.highest >= 0.98:
            status = "Пики почти на максимуме. Уменьши усиление или отодвинь микрофон."
        elif self.highest < 0.025:
            status = "Запись получилась тихой. Прослушай её и проверь выбранный микрофон."
        else:
            status = "Тест записан. Прослушай его или сохрани WAV для сравнения моделей."
        self.status.set(status)
        self.update_controls()

    def update_controls(self):
        self.selector.configure(state="disabled" if self.stream or self.selector.current() < 0 else "readonly")
        self.record.configure(text="Остановить тест" if self.stream else "Записать тест")
        state = "!disabled" if self.clip is not None and not self.stream else "disabled"
        self.play.state([state])
        self.export.state([state])
        self.on_selection()

    def play_clip(self):
        try:
            sd.play(self.clip, samplerate=self.rate)
        except (OSError, sd.PortAudioError):
            self.status.set("Не удалось воспроизвести на текущих динамиках. WAV можно сохранить.")

    def export_clip(self):
        path = filedialog.asksaveasfilename(
            parent=self.parent, title="Сохранить тестовую запись", initialfile="slovovod-voice.wav",
            defaultextension=".wav", filetypes=[("Аудиозапись WAV", "*.wav")],
        )
        if path:
            try:
                sf.write(path, self.clip, self.rate, subtype="PCM_16")
            except (OSError, RuntimeError):
                self.status.set("Не удалось сохранить WAV. Выбери другую папку.")
            else:
                self.status.set("WAV сохранён. Используй этот же файл для всех моделей.")

    def on_destroy(self, event):
        if event.widget is self.parent:
            if self.tick is not None:
                self.parent.after_cancel(self.tick)
            if self.stream:
                try:
                    self.stream.close()
                except sd.PortAudioError:
                    pass
            sd.stop()
