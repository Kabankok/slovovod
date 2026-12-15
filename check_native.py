"""Windows smoke test. Uses synthetic text and a window off the desktop."""

import ctypes
import statistics
import time
import tkinter as tk
from ctypes import wintypes as w


def check():
    import native_history as native

    user = ctypes.WinDLL("user32")
    user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    user.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    user.IsWindow.argtypes = [w.HWND]
    user.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user.SendMessageW.restype = w.LPARAM

    root = tk.Tk()
    root.geometry("850x530+9000+9000")
    try:
        rows = [f"Строка {i} с текстом для проверки. " * 5 for i in range(200)]
        changed = []

        def display():
            index, = listing.curselection()
            changed.append(index)
            content.set_text(rows[index])

        listing = native.NativeList(root, display)
        content = native.NativeText(root)
        listing.pack(side="left", fill="both", expand=True)
        content.pack(side="left", fill="both", expand=True)
        root.update()
        handles = (listing.hwnd, content.hwnd)
        buf = ctypes.create_unicode_buffer(512)
        for hwnd, expected in zip(handles, ("LISTBOX", "RICHEDIT50W")):
            assert user.GetClassNameW(hwnd, buf, len(buf))
            assert buf.value.upper() == expected, buf.value
        listing.set_rows([], 0)
        assert not listing.curselection()
        listing.set_rows(rows, 0)
        assert listing.curselection() == (0,) and listing.at_top()
        listing.select(199)
        assert listing.curselection() == (199,) and not listing.at_top()
        listing.select(0)
        listing.top()
        assert listing.at_top() and not changed
        user.SendMessageW(listing.hwnd, 0x100, 0x28, 0)  # WM_KEYDOWN VK_DOWN
        root.update()
        assert changed == [1], changed
        point = (55 << 16) | 25
        user.SendMessageW(listing.hwnd, 0x201, 1, point)  # WM_LBUTTONDOWN
        user.SendMessageW(listing.hwnd, 0x202, 0, point)  # WM_LBUTTONUP
        root.update()
        assert changed[-1] > 1, changed
        user.GetWindowTextW(content.hwnd, buf, len(buf))
        assert buf.value == rows[changed[-1]], buf.value
        content.select_range(0, 6)
        assert content.has_selection()
        content.clear_selection()
        assert not content.has_selection()
        content.set_text("Длинная фраза " * 5000)
        content.select_range(68000, 68100)
        assert content.has_selection()
        content.clear_selection()
        root.update()
        user.SendMessageW(content.hwnd, 0x20A, (-120 << 16) & 0xFFFFFFFF, (9120 << 16) | 9500)
        # RichEdit may complete a wheel gesture over several animation frames.
        until = time.monotonic() + 1
        while time.monotonic() < until and not user.SendMessageW(content.hwnd, 0xCE, 0, 0):
            root.update()
            time.sleep(.015)
        assert user.SendMessageW(content.hwnd, 0xCE, 0, 0) > 0, "Mouse wheel did not scroll"
        content.set_text("Следующая длинная запись. " * 1200)
        root.update()
        assert user.SendMessageW(content.hwnd, 0xCE, 0, 0) == 0, "New text retained old scroll"
        content.set_text("")
        assert not content.has_selection() and not user.GetWindowTextW(content.hwnd, buf, len(buf))
        root.geometry("1020x680")
        root.update()
        samples = []
        for i in range(2, 14):
            start = time.perf_counter()
            listing.select(i)
            display()
            root.update()
            samples.append(round(1000 * (time.perf_counter() - start), 1))
            user.GetWindowTextW(content.hwnd, buf, len(buf))
            assert buf.value == rows[i]
        print("PASS list, keyboard, Unicode, selection, long text, resize, median ms",
              statistics.median(samples), samples)
    finally:
        root.destroy()
    assert not any(user.IsWindow(h) for h in handles)
    print("PASS destroyed both native controls")


if __name__ == "__main__":
    check()
