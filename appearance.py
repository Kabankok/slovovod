"""Appearance and navigation for the native application."""

import ctypes
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from desktop import APP_NAME, ICON_PATH


BG = "#111a22"
RAIL = "#0d151c"
SURFACE = "#18242e"
INPUT = "#101920"
LINE = "#2b3b44"
TEXT = "#eef5f2"
MUTED = "#a4b8bc"
MINT = "#82ebbb"
AMBER = "#ffca7b"
RED = "#ff8895"
BODY = ("Segoe UI", 11)
TITLE = ("Segoe UI Variable Display", 27, "bold")

TEXT_AREA = {
    "bg": INPUT, "fg": TEXT, "insertbackground": MINT, "selectbackground": MINT,
    "selectforeground": INPUT, "highlightthickness": 1, "highlightbackground": INPUT,
    "highlightcolor": MINT, "relief": "flat", "borderwidth": 0,
}


def rounded_element(root, style, name, fill, *, outline=None, states=(), radius=12, backing=BG):
    def make(color, boundary):
        scale = 3
        # ttk tiles the centre instead of stretching it. Tiny tiles mean tens
        # of thousands of Windows drawing calls for a single history panel.
        edge = radius * 2 + (130 if name == "Card.panel" else 17)
        canvas = Image.new("RGBA", (edge * scale, edge * scale), backing)
        ImageDraw.Draw(canvas).rounded_rectangle(
            (0, 0, canvas.width - 1, canvas.height - 1), radius=radius * scale,
            fill=color, outline=boundary, width=scale,
        )
        return ImageTk.PhotoImage(canvas.resize((edge, edge), Image.Resampling.LANCZOS), master=root)

    idle = make(fill, outline)
    alternatives = [(state, make(color, boundary)) for state, color, boundary in states]
    root.theme_images.extend([idle, *(image for _, image in alternatives)])
    style.element_create(name, "image", idle, *alternatives, border=radius + 1, padding=0, sticky="nsew")


def button_layout(style, name, background):
    style.layout(name, [(background, {"sticky": "nsew", "children": [
        ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]}),
    ]})])


def apply_theme(root):
    root.configure(background=BG)
    root.theme_images = []
    root.option_add("*TCombobox*Listbox.background", SURFACE)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", MINT)
    root.option_add("*TCombobox*Listbox.selectForeground", INPUT)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=TEXT, font=BODY)
    quiet = (
        ("disabled", BG, LINE), ("focus", SURFACE, MINT),
        ("pressed", INPUT, LINE), ("active", "#263846", LINE),
    )
    accent = (
        ("disabled", SURFACE, LINE), ("focus", "#a9f6d2", "#e0f9ee"),
        ("pressed", "#69cb9e", None), ("active", "#9cf5cb", None),
    )
    rounded_element(root, style, "Quiet.button", SURFACE, outline=LINE, states=quiet)
    rounded_element(root, style, "QuietCard.button", SURFACE, outline=LINE, states=quiet, backing=SURFACE)
    rounded_element(root, style, "Mint.button", MINT, states=accent)
    rounded_element(root, style, "MintCard.button", MINT, states=accent, backing=SURFACE)
    rounded_element(root, style, "Rail.button", RAIL, radius=10, backing=RAIL, states=(
        ("focus", SURFACE, MINT), ("active", SURFACE, None),
    ))
    rounded_element(root, style, "SelectedRail.button", "#1a322b", radius=10, backing=RAIL, states=(
        ("focus", "#1a322b", MINT), ("active", "#213d35", None),
    ))
    rounded_element(root, style, "Card.panel", SURFACE, outline=LINE, radius=18)
    button_layout(style, "TButton", "Quiet.button")
    button_layout(style, "Accent.TButton", "Mint.button")
    button_layout(style, "Card.TButton", "QuietCard.button")
    button_layout(style, "Card.Accent.TButton", "MintCard.button")
    button_layout(style, "Rail.TButton", "Rail.button")
    button_layout(style, "SelectedRail.TButton", "SelectedRail.button")
    style.configure("TButton", foreground=TEXT, padding=(14, 9))
    style.map("TButton", foreground=[("disabled", MUTED)])
    style.configure("Accent.TButton", foreground=INPUT, font=("Segoe UI", 10, "bold"))
    style.map("Accent.TButton", foreground=[("disabled", MUTED), ("!disabled", INPUT)])
    for name, color in (("Rail.TButton", MUTED), ("SelectedRail.TButton", MINT)):
        style.configure(name, foreground=color, anchor="w", padding=(12, 9), width=17)
    style.layout("Rounded.TFrame", [("Card.panel", {"sticky": "nsew"})])
    for kind in ("TEntry", "TCombobox"):
        style.configure(kind, fieldbackground=INPUT, background=SURFACE, foreground=TEXT,
                        bordercolor=LINE, lightcolor=LINE, darkcolor=LINE, arrowcolor=MINT,
                        insertcolor=MINT, padding=6)
        style.map(kind, fieldbackground=[("readonly", INPUT)], foreground=[("readonly", TEXT)],
                  bordercolor=[("focus", MINT)])
    for kind in ("TCheckbutton", "TRadiobutton"):
        style.configure(kind, indicatorbackground=INPUT, indicatorcolor=MINT, focuscolor=MINT)
        style.map(kind, background=[("active", BG)], indicatorcolor=[("selected", MINT)])
    style.configure("Card.TFrame", background=SURFACE)
    style.configure("Card.TLabel", background=SURFACE)
    style.configure("Card.TCheckbutton", background=SURFACE)
    style.map("Card.TCheckbutton", background=[("active", SURFACE)])
    style.configure("Rail.TFrame", background=RAIL)
    style.configure("Rail.TLabel", background=RAIL)
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Title.TLabel", font=TITLE)
    style.configure("TPanedwindow", background=BG)


def tint_title_bar(root):
    root.update_idletasks()
    user32 = ctypes.windll.user32
    user32.GetParent.argtypes = [ctypes.c_void_p]
    user32.GetParent.restype = ctypes.c_void_p
    hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
    dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
    dwm.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
    dark = ctypes.c_int(1)
    dwm(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))


class Workspace:
    def __init__(self, root):
        self.buttons = {}
        self.pages = {}
        self.builders = {}
        self.current = None
        self.rail = ttk.Frame(root, padding=(14, 23, 14, 14), style="Rail.TFrame")
        self.rail.pack(side="left", fill="y")
        separator = tk.Frame(root, bg=LINE, width=1)
        separator.pack(side="left", fill="y")
        self.body = ttk.Frame(root, padding=(15, 12, 19, 12))
        self.body.pack(side="left", fill="both", expand=True)
        self.body.rowconfigure(0, weight=1)
        self.body.columnconfigure(0, weight=1)

        header = ttk.Frame(self.rail, style="Rail.TFrame", padding=(4, 0, 2, 0))
        header.pack(fill="x", pady=(1, 25))
        with Image.open(ICON_PATH) as icon:
            image = ImageTk.PhotoImage(icon.ico.getimage((40, 40)), master=root)
        logo = ttk.Label(header, image=image, style="Rail.TLabel")
        logo.image = image
        logo.pack(side="left", padx=(0, 9))
        ttk.Label(header, text=APP_NAME, style="Rail.TLabel",
                  font=("Segoe UI Variable Display", 17, "bold")).pack(side="left")

    def add(self, key, title, symbol, build=None):
        page = ttk.Frame(self.body)
        self.pages[key] = page
        if build is not None:
            self.builders[key] = build
        nav = ttk.Button(self.rail, text=f"{symbol}   {title}", style="Rail.TButton",
                         command=lambda: self.show(key))
        nav.pack(fill="x", pady=2)
        self.buttons[key] = nav
        return page

    def show(self, key):
        if self.current == key:
            return
        if key in self.builders:
            self.builders[key](self.pages[key])
            del self.builders[key]
        if self.current is not None:
            self.pages[self.current].grid_remove()
            self.buttons[self.current].configure(style="Rail.TButton")
        self.current = key
        self.pages[key].grid(row=0, column=0, sticky="nsew")
        self.buttons[key].configure(style="SelectedRail.TButton")
