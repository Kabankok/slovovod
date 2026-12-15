"""Start the Windows desktop UI or its background dictionary engine."""
import os
import platform
import sys
import traceback
from pathlib import Path

import desktop

os.environ.setdefault("HF_HOME", str(desktop.DATA_DIR / "models"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def main():
    import update_runtime as updater
    if "--update-probe" in sys.argv:
        if not updater.work_from_args():
            return 2
        try:
            updater.probe()
        except Exception:
            return 1
        return 0
    if "--smoke-report" in sys.argv:
        report = Path(sys.argv[sys.argv.index("--smoke-report") + 1])
        try:
            import av, ctranslate2, onnxruntime, pynput, pystray, sounddevice, soundfile, tkinter
            from PIL import Image
            from examples import common
            with Image.open(desktop.ICON_PATH) as icon:
                assert (16, 16) in icon.ico.sizes()
            root = tkinter.Tk()
            root.withdraw()
            root.destroy()
            details = f"OK: {platform.machine()}, Tk {tkinter.TkVersion}, audio and speech dependencies"
            if "--test-audio" in sys.argv:
                audio = sys.argv[sys.argv.index("--test-audio") + 1]
                result = common.transcribe(audio, language="ru", model_name="small", backend="faster")
                if not result.text.strip():
                    raise RuntimeError("The test audio produced no text")
                details += "\n" + result.text
            report.write_text(details + "\n", encoding="utf-8")
            return 0
        except Exception:
            report.write_text(traceback.format_exc(), encoding="utf-8")
            return 1
    if "--slovovod-engine" in sys.argv:
        sys.argv.remove("--slovovod-engine")
        from examples.voice_dictation import main as engine
        return engine()

    if updater.event_exists(updater.ACTIVE) and not updater.work_from_args():
        return 0
    if "--prewarm" not in sys.argv:
        desktop.ensure_engine()
        section = "--settings" if "--settings" in sys.argv else "--microphone" if "--microphone" in sys.argv else "--history"
        if desktop.signal_window(section):
            return 0
    from settings import main as open_settings
    return open_settings()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        desktop.DATA_DIR.mkdir(parents=True, exist_ok=True)
        (desktop.DATA_DIR / "startup-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        from tkinter import messagebox
        messagebox.showerror("Слововод", "Не удалось запустить Слововод. Подробности в startup-error.txt в папке данных.")
        sys.exit(1)
