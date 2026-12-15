"""Windows list and read-only text controls hosted by Tk frames."""

import ctypes as c
import sys
import tkinter as tk
from ctypes import wintypes as w

from appearance import INPUT, MINT, TEXT


_user = c.WinDLL("user32", use_last_error=True)
_gdi = c.WinDLL("gdi32", use_last_error=True)
_common = c.WinDLL("comctl32", use_last_error=True)
_rich = c.WinDLL("msftedit.dll")
_proc = c.WINFUNCTYPE(w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.WPARAM, w.WPARAM)


def _function(dll, name, result, *args):
    func = getattr(dll, name)
    func.restype, func.argtypes = result, args
    return func


_create = _function(_user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR,
                    w.DWORD, c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p)
_send = _function(_user, "SendMessageW", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_move = _function(_user, "MoveWindow", w.BOOL, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.BOOL)
_invalidate = _function(_user, "InvalidateRect", w.BOOL, w.HWND, c.c_void_p, w.BOOL)
_system = _function(_user, "SystemParametersInfoW", w.BOOL, w.UINT, w.UINT, c.c_void_p, w.UINT)
_subclass = _function(_common, "SetWindowSubclass", w.BOOL, w.HWND, _proc, w.WPARAM, w.WPARAM)
_remove = _function(_common, "RemoveWindowSubclass", w.BOOL, w.HWND, _proc, w.WPARAM)
_default = _function(_common, "DefSubclassProc", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_brush = _function(_gdi, "CreateSolidBrush", w.HBRUSH, w.COLORREF)
_font = _function(_gdi, "CreateFontW", w.HFONT, *([c.c_int] * 5), *([w.DWORD] * 8), w.LPCWSTR)
_delete = _function(_gdi, "DeleteObject", w.BOOL, w.HANDLE)
_foreground = _function(_gdi, "SetTextColor", w.COLORREF, w.HDC, w.COLORREF)
_background = _function(_gdi, "SetBkColor", w.COLORREF, w.HDC, w.COLORREF)
_fill = _function(_user, "FillRect", c.c_int, w.HDC, c.POINTER(w.RECT), w.HBRUSH)
_draw = _function(_user, "DrawTextW", c.c_int, w.HDC, w.LPCWSTR, c.c_int, c.POINTER(w.RECT), w.UINT)


class _DrawItem(c.Structure):
    _fields_ = [
        ("kind", w.UINT), ("control", w.UINT), ("index", w.UINT),
        ("action", w.UINT), ("state", w.UINT), ("hwnd", w.HWND),
        ("dc", w.HDC), ("rect", w.RECT), ("data", w.WPARAM),
    ]


def _color(value):
    return int.from_bytes(bytes.fromhex(value[1:]), "little")


_BG = _color(INPUT)
_FG = _color(TEXT)
_ACCENT = _color(MINT)
_hosts = {}


@_proc
def _parent_proc(hwnd, msg, wp, lp, subclass, _ref):
    # Keep one stable callback alive for the lifetime of the Windows UI.
    host = _hosts.get(hwnd)
    if host is not None:
        try:
            if msg == 0x0082:  # WM_NCDESTROY, after Windows destroys the child
                _remove(hwnd, _parent_proc, subclass)
                _hosts.pop(hwnd)
                host.release()
            elif msg == 0x002B and lp:  # WM_DRAWITEM
                item = _DrawItem.from_address(lp)
                if item.hwnd == host.hwnd and item.kind == 2:  # ODT_LISTBOX
                    host.draw_row(item)
                    return 1
            elif lp == host.hwnd:
                if msg == 0x0134:  # WM_CTLCOLORLISTBOX
                    _foreground(wp, _FG)
                    _background(wp, _BG)
                    return host.brush
                if msg == 0x0111 and wp >> 16 == 1:  # WM_COMMAND / LBN_SELCHANGE
                    host.on_select()
                    return 0
        except Exception:
            host.winfo_toplevel().report_callback_exception(*sys.exc_info())
    return _default(hwnd, msg, wp, lp)


class _Host(tk.Frame):
    brush = font = accent = None

    def __init__(self, parent, kind, style, width):
        super().__init__(parent, width=width, height=180, bg=INPUT, bd=0, highlightthickness=0)
        handle = self.winfo_id()
        # WS_CHILD | WS_VISIBLE | WS_TABSTOP
        self.hwnd = _create(0, kind, "", 0x50010000 | style, 0, 0, 1, 1, handle, 1, None, None)
        if not self.hwnd or not _subclass(handle, _parent_proc, 1, 0):
            exc = c.WinError(c.get_last_error())
            self.destroy()
            raise exc
        _hosts[handle] = self
        self.bind("<Configure>", self._resize)

    def _resize(self, event):
        _move(self.hwnd, 0, 0, event.width, event.height, True)

    def release(self):
        for obj in (self.font, self.brush, self.accent):
            if obj:
                _delete(obj)


class NativeList(_Host):
    def __init__(self, parent, on_select):
        self.on_select = on_select
        self.labels = []
        # WS_VSCROLL | LBS_NOINTEGRALHEIGHT | LBS_HASSTRINGS | LBS_OWNERDRAWFIXED | LBS_NOTIFY
        super().__init__(parent, "LISTBOX", 0x00200151, 232)
        self.brush = _brush(_BG)
        self.accent = _brush(_ACCENT)
        self.font = _font(-14, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        _send(self.hwnd, 0x0030, self.font, 0)  # WM_SETFONT
        _send(self.hwnd, 0x01A0, 0, 24)  # LB_SETITEMHEIGHT

    def draw_row(self, item):
        selected = bool(item.state & 1)  # ODS_SELECTED
        area = w.RECT(item.rect.left, item.rect.top, item.rect.right, item.rect.bottom)
        _fill(item.dc, c.byref(area), self.accent if selected else self.brush)
        if item.index >= len(self.labels):
            return
        area.left += 8
        area.right -= 9
        fg = _foreground(item.dc, _BG if selected else _FG)
        bg = _background(item.dc, _ACCENT if selected else _BG)
        # DT_END_ELLIPSIS | DT_NOPREFIX | DT_SINGLELINE | DT_VCENTER
        _draw(item.dc, self.labels[item.index], -1, c.byref(area), 0x8824)
        _foreground(item.dc, fg)
        _background(item.dc, bg)

    def curselection(self):
        index = _send(self.hwnd, 0x0188, 0, 0)  # LB_GETCURSEL
        return (index,) if index >= 0 else ()

    def select(self, index):
        _send(self.hwnd, 0x0186, index, 0)  # LB_SETCURSEL does not notify the parent

    def at_top(self):
        return _send(self.hwnd, 0x018E, 0, 0) <= 0  # LB_GETTOPINDEX

    def top(self):
        _send(self.hwnd, 0x0197, 0, 0)  # LB_SETTOPINDEX

    def set_rows(self, labels, index):
        _send(self.hwnd, 0x000B, 0, 0)  # WM_SETREDRAW
        try:
            _send(self.hwnd, 0x0184, 0, 0)  # LB_RESETCONTENT
            self.labels = [label.lstrip() for label in labels]
            for label in self.labels:
                buf = c.create_unicode_buffer(label)
                if _send(self.hwnd, 0x0180, 0, c.addressof(buf)) < 0:  # LB_ADDSTRING
                    raise MemoryError("Could not add dictation to the list")
            if labels:
                self.select(index)
        finally:
            _send(self.hwnd, 0x000B, 1, 0)
            _invalidate(self.hwnd, None, True)


class _CharFormat(c.Structure):
    _fields_ = [
        ("size", w.UINT), ("mask", w.DWORD), ("effects", w.DWORD),
        ("height", w.LONG), ("offset", w.LONG), ("color", w.COLORREF),
        ("charset", w.BYTE), ("pitch", w.BYTE), ("face", w.WCHAR * 32),
    ]


@_proc
def _edit_proc(hwnd, msg, wp, lp, subclass, host_id):
    if msg == 0x0082:  # WM_NCDESTROY
        _remove(hwnd, _edit_proc, subclass)
    elif msg == 0x020A and not wp & 0x8 and host_id in _hosts:  # WM_MOUSEWHEEL, except Ctrl+zoom
        # RichEdit smooth scrolling can otherwise continue into the next dictation.
        host = _hosts[host_id]
        host.wheel_delta += c.c_short(wp >> 16).value
        steps = int(host.wheel_delta / 120)
        host.wheel_delta -= steps * 120
        if steps:
            lines = w.UINT(3)
            _system(0x0068, 0, c.byref(lines), 0)  # SPI_GETWHEELSCROLLLINES
            if lines.value == 0xFFFFFFFF:
                for _ in range(abs(steps)):
                    _send(hwnd, 0x0115, 2 if steps > 0 else 3, 0)  # SB_PAGEUP / SB_PAGEDOWN
            elif lines.value:
                _send(hwnd, 0x00B6, 0, -steps * lines.value)  # EM_LINESCROLL
        return 0
    return _default(hwnd, msg, wp, lp)


class NativeText(_Host):
    def __init__(self, parent):
        # WS_VSCROLL enables wheel handling. ES_READONLY | ES_AUTOVSCROLL | ES_MULTILINE
        super().__init__(parent, "RICHEDIT50W", 0x00200844, 210)
        self.wheel_delta = 0
        _subclass(self.hwnd, _edit_proc, 2, self.winfo_id())
        _send(self.hwnd, 0x0459, 1, 0)  # EM_SETTEXTMODE / TM_PLAINTEXT
        _send(self.hwnd, 0x0435, 0, 0x7FFFFFFE)  # EM_EXLIMITTEXT
        _send(self.hwnd, 0x0443, 0, _BG)  # EM_SETBKGNDCOLOR
        fmt = _CharFormat(size=c.sizeof(_CharFormat), mask=0xE0000000,
                          height=220, color=_FG, face="Segoe UI")
        _send(self.hwnd, 0x0444, 0, c.addressof(fmt))  # EM_SETCHARFORMAT

    def _resize(self, event):
        super()._resize(event)
        area = w.RECT(12, 10, max(event.width - 12, 13), max(event.height - 10, 11))
        _send(self.hwnd, 0x00B3, 0, c.addressof(area))  # EM_SETRECT

    def set_text(self, text):
        self.wheel_delta = 0
        buf = c.create_unicode_buffer(text)
        if not _send(self.hwnd, 0x000C, 0, c.addressof(buf)):  # WM_SETTEXT
            raise OSError("Unable to display dictation")
        if _send(self.hwnd, 0x00CE, 0, 0):  # EM_GETFIRSTVISIBLELINE
            _send(self.hwnd, 0x0115, 6, 0)  # WM_VSCROLL / SB_TOP

    def has_selection(self):
        start, end = w.DWORD(), w.DWORD()
        _send(self.hwnd, 0x00B0, c.addressof(start), c.addressof(end))  # EM_GETSEL
        return start.value != end.value

    def select_range(self, start, end):
        _send(self.hwnd, 0x00B1, start, end)  # EM_SETSEL

    def clear_selection(self):
        self.select_range(0, 0)
