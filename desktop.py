"""Windows entry points shared by the tray and the dictation window."""

import ctypes
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from contextlib import contextmanager, nullcontext
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from uuid import uuid4


DATA_DIR = Path(os.environ.get("SLOVOVOD_DATA_DIR", Path(os.environ["LOCALAPPDATA"]) / "Slovovod"))
HISTORY_PATH = DATA_DIR / "history.sqlite3"
CONFIG_PATH = DATA_DIR / "settings.json"
RECOVERY_DIR = HISTORY_PATH.parent / "recoverable"
ICON_PATH = Path(__file__).with_name("slovovod.ico")
APP_ID = "VibeSellerClub.Slovovod"
APP_NAME = "Слововод"
ENGINE_MUTEX = "Slovovod_Public_SingleInstance"


def set_window_identity():
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)


def tray_images():
    from PIL import Image, ImageDraw

    with Image.open(ICON_PATH) as icon:
        idle = icon.ico.getimage((64, 64)).convert("RGBA")
    images = {"idle": idle}
    for state, color in (("recording", "#fb5a66"), ("transcribing", "#ffc465")):
        image = idle.copy()
        draw = ImageDraw.Draw(image)
        draw.ellipse((41, 41, 63, 63), fill="#101b2b")
        draw.ellipse((44, 44, 60, 60), fill=color)
        images[state] = image
    return images


@contextmanager
def history_db(path=None):
    path = path or HISTORY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    try:
        with db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS dictations (
                    id INTEGER PRIMARY KEY,
                    created TEXT NOT NULL,
                    text TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS originals (
                    dictation_id INTEGER PRIMARY KEY,
                    text TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS replacement_rules (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    rules TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS recovered_recordings (
                    recording_id TEXT PRIMARY KEY
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS audio_preference (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    microphone TEXT NOT NULL
                )
            """)
            yield db
    finally:
        db.close()


def parse_replacements(rules):
    pairs = []
    seen = set()
    for number, line in enumerate(rules.splitlines(), start=1):
        if not line.strip():
            continue
        parts = [part.strip() for part in re.split(r"→|=>", line, maxsplit=1)]
        if len(parts) != 2 or not all(parts):
            raise ValueError(f"Строка {number}. Укажи фразу и замену через → или =>.")
        old, new = parts
        if old.casefold() in seen:
            raise ValueError(f"Строка {number}. Для этой фразы уже есть правило.")
        seen.add(old.casefold())
        pairs.append((old, new))
    return sorted(pairs, key=lambda pair: len(pair[0]), reverse=True)


def apply_replacements(text, rules):
    pairs = parse_replacements(rules)
    if not pairs:
        return text
    alternatives = "|".join(f"({re.escape(old)})" for old, _ in pairs)
    return re.sub(
        rf"(?<!\w)(?:{alternatives})(?!\w)",
        lambda match: pairs[match.lastindex - 1][1],
        text,
        flags=re.IGNORECASE,
    )


def get_rules(db):
    row = db.execute("SELECT rules FROM replacement_rules WHERE id = 1").fetchone()
    return row[0] if row else ""


def read_rules():
    with history_db() as db:
        return get_rules(db)


def save_rules(rules):
    parse_replacements(rules)
    with history_db() as db:
        db.execute("INSERT OR REPLACE INTO replacement_rules (id, rules) VALUES (1, ?)", (rules,))


def read_microphone():
    with history_db() as db:
        row = db.execute("SELECT microphone FROM audio_preference WHERE id = 1").fetchone()
    return tuple(json.loads(row[0])) if row else None


def save_microphone(device_key):
    with history_db() as db:
        if device_key is None:
            db.execute("DELETE FROM audio_preference WHERE id = 1")
        else:
            db.execute(
                "INSERT OR REPLACE INTO audio_preference VALUES (1, ?)",
                (json.dumps(device_key, ensure_ascii=False),),
            )


def microphone_devices(audio):
    apis = audio.query_hostapis()
    entries = {}
    occurrences = {}
    for index, info in enumerate(audio.query_devices()):
        if info["max_input_channels"] < 1:
            continue
        signature = (info["name"], apis[info["hostapi"]]["name"])
        duplicate = occurrences.get(signature, 0)
        occurrences[signature] = duplicate + 1
        entries[(*signature, duplicate)] = index
    return entries


def microphone_format(audio, device_key, requested_rate, channels):
    index = None
    if device_key is not None:
        index = microphone_devices(audio).get(device_key)
        if index is None:
            raise OSError("Выбранный микрофон недоступен. Подключи его или выбери другой.")
    info = audio.query_devices(index, "input")
    try:
        audio.check_input_settings(device=index, samplerate=requested_rate,
                                   channels=channels, dtype="float32")
        rate = requested_rate
    except audio.PortAudioError:
        rate = int(info["default_samplerate"])
        audio.check_input_settings(device=index, samplerate=rate, channels=channels, dtype="float32")
    return index, rate, info["name"]


def save_dictation(text, original=None, recording_id=None):
    with history_db() as db:
        if recording_id:
            db.execute("INSERT INTO recovered_recordings VALUES (?)", (recording_id,))
        final_text = apply_replacements(text, get_rules(db))
        inserted = db.execute(
            "INSERT INTO dictations (created, text) VALUES (?, ?)",
            (datetime.now().astimezone().isoformat(timespec="seconds"), final_text),
        )
        original = text if original is None else original
        if original != final_text:
            db.execute("INSERT INTO originals VALUES (?, ?)", (inserted.lastrowid, original))
    # Notify only after commit. A hidden reader can refresh without taking focus.
    signal_window("--refresh")
    return final_text


@contextmanager
def recovery_lock(recording_id):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateMutexW(None, False, f"Local\\Slovovod.Recording.{recording_id}")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    acquired = False
    try:
        result = kernel.WaitForSingleObject(handle, 0)
        if result == 0x102:
            raise BlockingIOError("Recording is being transcribed")
        if result not in (0, 0x80):
            raise ctypes.WinError(ctypes.get_last_error())
        acquired = True
        yield
    finally:
        if acquired:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


def remove_working_audio(path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        # A player may be holding the file open. The completed ID prevents replay.
        pass


@contextmanager
def protect_recording(source):
    recording_id = uuid4().hex
    with recovery_lock(recording_id):
        RECOVERY_DIR.mkdir(parents=True, exist_ok=True)
        complete = RECOVERY_DIR / f"{recording_id}.wav"
        partial = complete.with_suffix(".partial")
        with Path(source).open("rb") as audio, partial.open("xb") as destination:
            shutil.copyfileobj(audio, destination)
            destination.flush()
            os.fsync(destination.fileno())
        partial.replace(complete)
        remove_working_audio(Path(source))
        yield complete


def pending_recordings():
    with history_db() as db:
        complete = {row[0] for row in db.execute("SELECT recording_id FROM recovered_recordings")}
    paths = []
    for path in RECOVERY_DIR.glob("*.wav"):
        if path.stem in complete:
            continue
        try:
            with recovery_lock(path.stem):
                paths.append((path, path.stat().st_mtime))
        except (FileNotFoundError, BlockingIOError):
            continue
    return sorted(paths, key=lambda item: item[1], reverse=True)


def retry_recording(recording_id, transcribe):
    if not re.fullmatch(r"[a-f0-9]{32}", recording_id):
        raise ValueError("Invalid recording identifier")
    path = RECOVERY_DIR / f"{recording_id}.wav"
    with recovery_lock(recording_id):
        with history_db() as db:
            previous = db.execute(
                "SELECT 1 FROM recovered_recordings WHERE recording_id = ?", (recording_id,)
            ).fetchone()
        if previous or not path.is_file():
            return 3
        text, original = transcribe(path)
        if not text:
            return 4
        save_dictation(text, original=original, recording_id=recording_id)
        remove_working_audio(path)
        return 0


def recover_on_cpu(recording_id, cfg, normalize_case):
    def decode(path):
        from faster_whisper import WhisperModel

        model = WhisperModel(
            cfg.get("model") or "small", device="cpu", compute_type="int8",
            local_files_only=True,
        )
        segments, _ = model.transcribe(
            str(path), language=cfg.get("language"), beam_size=1, best_of=1,
            condition_on_previous_text=False, vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            hotwords=os.environ.get("WHISPER_HOTWORDS") or None,
        )
        original = "".join(segment.text for segment in segments).strip()
        return normalize_case(original, cfg.get("vocabulary") or []), original

    try:
        return retry_recording(recording_id, decode)
    except BlockingIOError:
        return 2


def read_history(query="", *, db=None):
    needle = query.strip().casefold()
    with (history_db() if db is None else nullcontext(db)) as db:
        sql = ("SELECT d.id, d.created, d.text, o.text FROM dictations d "
               "LEFT JOIN originals o ON o.dictation_id = d.id ")
        if needle:
            db.create_function("fold", 1, str.casefold, deterministic=True)
            sql += "WHERE instr(fold(d.text), ?) > 0 OR instr(fold(coalesce(o.text, '')), ?) > 0 "
        return db.execute(sql + "ORDER BY d.id DESC LIMIT 200",
                          (needle, needle) if needle else ()).fetchall()


class GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        *[(name, wintypes.HWND) for name in ("active", "focus", "capture", "menu", "move", "caret")],
        ("caret_rect", wintypes.RECT),
    ]


def focused_window():
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    info = GuiThreadInfo(size=ctypes.sizeof(GuiThreadInfo))
    window = user32.GetForegroundWindow()
    if window and user32.GetGUIThreadInfo(0, ctypes.byref(info)) and info.focus:
        return window, info.focus
    return None


def engine_running():
    """Test existence without retaining a reference across engine restarts."""
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenMutexW(0x00100000, False, ENGINE_MUTEX)  # SYNCHRONIZE
    if not handle:
        return False
    kernel.CloseHandle(handle)
    return True


def signal_window(section):
    """Signal the existing UI only. Never create an event or open a window."""
    if section not in ("--history", "--settings", "--microphone", "--refresh", "--shutdown"):
        return False
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenEventW.restype = wintypes.HANDLE
    kernel.SetEvent.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    name = f"Local\\{APP_ID}.UI.{section[2:]}"
    handle = kernel.OpenEventW(0x0002, False, name)  # EVENT_MODIFY_STATE
    if not handle:
        return False
    try:
        return bool(kernel.SetEvent(handle))
    finally:
        kernel.CloseHandle(handle)


def app_command(*arguments):
    if getattr(sys, "frozen", False):
        return [sys.executable, *arguments]
    executable = str(Path(sys.executable).with_name("pythonw.exe"))
    return [executable, "-X", "utf8", str(Path(__file__).with_name("launcher.py")), *arguments]


def engine_command(*arguments):
    return app_command("--slovovod-engine", *arguments)


def start_engine():
    return subprocess.Popen(engine_command(), creationflags=subprocess.CREATE_NO_WINDOW)


def ensure_engine():
    # The engine owns this mutex. Avoid loading the speech runtime again
    # every time the tray opens the UI. Explicit restarts still use start_engine.
    if not engine_running():
        start_engine()


def open_window(section):
    if not signal_window(section):
        subprocess.Popen(app_command(section), creationflags=subprocess.CREATE_NO_WINDOW)


def tray_entries(icon_type, on_exit, copy_text, clipboard_text):
    def copy_last(icon, _item):
        try:
            with history_db() as db:
                row = db.execute("SELECT text FROM dictations ORDER BY id DESC LIMIT 1").fetchone()
        except (OSError, sqlite3.Error):
            icon.notify("Не удалось открыть историю.")
            return
        if not row:
            icon.notify("История пока пуста.")
            return
        copy_text(row[0])
        if clipboard_text() == row[0]:
            icon.notify("Последняя диктовка скопирована.")
        else:
            icon.notify("Не удалось скопировать. Текст сохранён в истории.")

    return [
        icon_type(f"Открыть {APP_NAME}", lambda: open_window("--history"), default=True),
        icon_type("Скопировать последнюю", copy_last),
        icon_type("Настройки", lambda: open_window("--settings")),
        icon_type("Выход", on_exit),
    ]
