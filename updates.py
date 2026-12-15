"""One-click updates for the Windows portable distribution."""

import json
import os
import queue
import re
import sys
import threading
import time
from tkinter import messagebox, ttk
from typing import NamedTuple

import desktop
from appearance import AMBER, MINT, MUTED

VERSION = "0.2.0"
REPO = "Kabankok/slovovod"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ARCHIVE = "Slovovod-Windows-x64.zip"
DAY = 86400
RETRY = 3600


class Release(NamedTuple):
    tag: str
    size: int
    digest: str

    @property
    def version(self):
        return self.tag.removeprefix("v")

    @property
    def newer(self):
        return tuple(map(int, self.version.split("."))) > tuple(map(int, VERSION.split(".")))


def parse_release(data):
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise ValueError("Not a stable release")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch(r"v?(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", tag):
        raise ValueError("Invalid version")
    assets = data.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Missing assets")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == ARCHIVE]
    if len(matches) != 1 or matches[0].get("state") != "uploaded":
        raise ValueError("Missing Windows release")
    size, digest = matches[0].get("size"), matches[0].get("digest")
    if type(size) is not int or not 0 < size <= 1024**3:
        raise ValueError("Invalid size")
    if not isinstance(digest, str) or not re.fullmatch("sha256:[0-9a-f]{64}", digest):
        raise ValueError("Invalid SHA-256")
    return Release(tag, size, digest)


def open_url(url):
    # Import network modules off the startup path. The download URL is built
    # from the pinned repository and validated tag, never taken from the cache.
    from urllib.parse import urlsplit
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    class GitHubRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            target = urlsplit(newurl)
            if target.scheme != "https" or target.netloc not in {
                "release-assets.githubusercontent.com", "objects.githubusercontent.com",
                "github-releases.githubusercontent.com",
            } or url == API:
                raise ValueError("Unexpected redirect")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    request = Request(url, headers={"User-Agent": f"Slovovod/{VERSION}"})
    return build_opener(GitHubRedirect).open(request, timeout=15)


def fetch_release():
    with open_url(API) as response:
        return json.loads(response.read(1024 * 1024))


def check(manual=False):
    """Return a validated release and the time remaining to the next auto check."""
    cache = desktop.HISTORY_PATH.parent / "release-check.json"
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        age = time.time() - data["checked"]
        valid = data["release"]
        previous = parse_release(valid) if valid else None
        interval = RETRY if data.get("failed") or not previous else DAY
        if not manual and 0 <= age < interval:
            return previous, interval - age
    except (OSError, KeyError, TypeError, ValueError):
        valid = previous = None
    try:
        info = parse_release(fetch_release())
    except Exception:
        # A temporary outage must not erase a known update. A manual check
        # still reports its failure rather than claiming cached data is fresh.
        info = None if manual else previous
        interval = RETRY
    else:
        interval = DAY
        # Keep only verified metadata needed for displaying a notification.
        valid = dict(tag_name=info.tag, draft=False, prerelease=False, assets=[
            dict(name=ARCHIVE, state="uploaded", size=info.size, digest=info.digest)
        ])
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".tmp")
        state = dict(checked=time.time(), failed=interval == RETRY, release=valid)
        tmp.write_text(json.dumps(state), encoding="utf-8")
        tmp.replace(cache)
    except OSError:
        pass  # A read-only profile should not prevent a manual check.
    return info, interval


def download(info, progress=lambda pct: None):
    import hashlib
    import tempfile
    from pathlib import Path

    # A cached digest is never sufficient authorization to accept a binary.
    if parse_release(fetch_release()) != info or not info.newer:
        raise ValueError("Release changed")
    url = f"https://github.com/{REPO}/releases/download/{info.tag}/{ARCHIVE}"
    base = desktop.HISTORY_PATH.parent / "updates"
    base.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(prefix=info.version + "-", dir=base))
    target = folder / ARCHIVE
    digest = hashlib.sha256()
    # An interrupted or corrupt download is never published as a ZIP.
    with tempfile.TemporaryFile(dir=folder) as temp, open_url(url) as stream:
        last = -1
        while chunk := stream.read(512 * 1024):
            if temp.tell() + len(chunk) > info.size:
                raise ValueError("Oversized download")
            digest.update(chunk)
            temp.write(chunk)
            percent = temp.tell() * 100 // info.size
            if percent != last:
                progress(percent)
                last = percent
        if temp.tell() != info.size or "sha256:" + digest.hexdigest() != info.digest:
            raise ValueError("Download integrity check failed")
        temp.seek(0)
        partial = target.with_suffix(".part")
        with partial.open("xb") as out:
            while chunk := temp.read(512 * 1024):
                out.write(chunk)
        if os.name == "nt":
            # Preserve Windows' Internet zone for the user's subsequent extraction.
            with open(str(partial) + ":Zone.Identifier", "w", encoding="ascii") as zone:
                zone.write("[ZoneTransfer]\nZoneId=3\n")
        partial.rename(target)
    return target


def portable():
    return bool(getattr(sys, "frozen", False) and hasattr(desktop, "DATA_DIR"))


def install_update(info, report):
    import update_install
    import update_runtime as runtime
    if not portable():
        raise RuntimeError("Only a packaged app can replace itself")
    runtime.acquire()
    work = None
    try:
        report("Скачиваю обновление…")
        archive = download(info, lambda p: report(f"Скачиваю · {p}%"))
        try:
            report("Проверяю архив…")
            work = update_install.prepare(archive, info, lambda p: report(f"Распаковываю · {p}%"))
        finally:
            try:
                archive.unlink()
                archive.parent.rmdir()
            except OSError:
                pass
        runtime.wait_for_recorder(report)
        report("Перезапускаю Слововод…")
        runtime.start_helper(work)
        # Keep the gate held until the helper has opened our PID and the UI exits.
        return "handoff"
    except Exception:
        runtime.release()
        if work is not None:
            update_install.discard(work)
        desktop.ensure_engine()
        raise


class UpdatePanel:
    def __init__(self, rail):
        self.frame = ttk.Frame(rail, style="Rail.TFrame")
        self.frame.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Label(self.frame, style="Rail.TLabel", text="© Владимир Кабанов",
                  foreground=MUTED, font=("Segoe UI", 9)).pack(anchor="w", padx=8)
        ttk.Label(self.frame, style="Rail.TLabel", text=f"Слововод   {VERSION}",
                  foreground=MUTED, font=("Segoe UI", 10)).pack(anchor="w", padx=8)
        self.status = ttk.Label(self.frame, style="Rail.TLabel", font=("Segoe UI", 9),
                                wraplength=168, foreground=MUTED, justify="left")
        self.status.pack(anchor="w", padx=8, pady=(2, 4))
        self.action = ttk.Button(self.frame, style="Accent.TButton", command=self.offer)
        self.verify = ttk.Button(self.frame, style="Rail.TButton", text="Проверить версию",
                                 command=lambda: self.start("manual"))
        self.verify.pack(fill="x")
        self.busy = False
        self.downloading = False
        self.installing = False
        self.can_restart = lambda: True
        self.restore_controls = lambda: None
        self.release = self.ready = None
        self.results = queue.SimpleQueue()
        self.timer = self.frame.after(1500, self.start, "auto")

    def start(self, mode):
        if self.busy:
            if mode == "auto":
                self.timer = self.frame.after(60000, self.start, "auto")
            return
        if mode == "manual":
            self.frame.after_cancel(self.timer)
        self.busy = True
        self.downloading = mode in ("download", "install")
        self.installing = mode == "install"
        self.verify.state(["disabled"])
        self.action.state(["disabled"])
        if mode != "auto":
            text = "Скачиваю архив…" if self.downloading else "Проверяю GitHub…"
            self.status.configure(text=text, foreground=MUTED)
        release = self.release
        results = self.results

        def work():
            try:
                if mode == "install":
                    value = install_update(release, lambda text: results.put((text, "progress"))), None
                elif mode == "download":
                    value = download(release), None
                else:
                    value = check(manual=mode == "manual")
            except TimeoutError:
                value = "timeout" if mode == "install" else None, RETRY
            except Exception:
                value = None, RETRY
            results.put(value)

        threading.Thread(target=work, daemon=True).start()
        self.frame.after(100, self.receive, mode)

    def receive(self, mode):
        message = None
        try:
            while True:
                result, delay = self.results.get_nowait()
                if delay != "progress":
                    break
                message = result
        except queue.Empty:
            if message and self.status.cget("text") != message:
                self.status.configure(text=message, foreground=MINT)
            self.frame.after(120, self.receive, mode)
            return
        if mode == "install" and result == "handoff":
            self.frame.winfo_toplevel().destroy()
            return
        self.busy = False
        self.downloading = False
        if self.installing:
            self.installing = False
            self.restore_controls()
        if mode not in ("download", "install"):
            self.timer = self.frame.after(max(1000, int(delay * 1000)), self.start, "auto")
        self.verify.state(["!disabled"])
        self.action.state(["!disabled"])
        if mode == "install":
            self.status.configure(text=("Время ожидания истекло. Повторите после завершения диктовки."
                                        if result == "timeout" else
                                        "Обновление не установлено. Проверьте сеть и доступ к папке программы."),
                                  foreground=AMBER)
        elif result is None:
            text = ("Не удалось скачать и проверить архив. Проверьте версию снова."
                    if mode == "download" else "Не удалось проверить версию. Повторите позже.")
            self.status.configure(text=text, foreground=AMBER)
        elif mode == "download":
            self.ready = result
            self.action.configure(text="Открыть папку")
            self.status.configure(text="Архив проверен", foreground=MINT)
            if self.frame.winfo_viewable():
                self.show_folder()
        else:
            if self.release != result:
                self.ready = None
            self.release = result
            if result.newer:
                label = "↓  Обновить" if portable() else "Открыть папку" if self.ready else "↓  Скачать ZIP"
                self.status.configure(text="Архив проверен" if self.ready else f"Доступна версия {result.version}", foreground=MINT)
                self.action.configure(text=label)
                self.action.pack(fill="x", before=self.verify, pady=(0, 4))
            else:
                self.action.pack_forget()
                self.status.configure(text="Обновлений нет" if mode == "manual" else "", foreground=MUTED)

    def offer(self):
        if self.busy or not self.release or not self.release.newer:
            return
        if portable():
            if self.can_restart():
                self.start("install")
            else:
                self.status.configure(text="Завершите тест звука, настройку кнопки или восстановление.", foreground=AMBER)
            return
        local_notice = ("" if hasattr(desktop, "DATA_DIR") else
                        "Это отдельный переносимый выпуск. Он не обновляет локальную GPU-сборку. "
                        "История и настройки у него отдельные.\n\n")
        if self.ready:
            self.show_folder()
        elif self.release and self.release.newer and messagebox.askyesno(
            "Обновление Слововода",
            f"Скачать версию {self.release.version} с GitHub ({self.release.size / 1024**2:.1f} МБ)?\n\n"
            f"{local_notice}Программа проверит архив и откроет папку. Установить обновление можно позже. "
            "Текущая диктовка продолжится.", parent=self.frame,
        ):
            self.start("download")

    def show_folder(self):
        try:
            os.startfile(str(self.ready.parent))
        except OSError:
            pass
        messagebox.showinfo(
            "Архив Слововода проверен",
            "1. Распакуйте весь ZIP в новую папку.\n"
            "2. Завершите диктовку и выберите «Выход» в меню значка у часов.\n"
            "3. Закройте это окно и запустите Slovovod.exe из новой папки.\n\n"
            "История и настройки переносимой версии сохранятся. Если пользуетесь ярлыком, "
            f"создайте его для нового файла.\n\nАрхив находится здесь\n{self.ready}",
            parent=self.frame,
        )
