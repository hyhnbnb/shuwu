"""界面主题：配色、字体、ttk 样式。

设计语言：「纸墨 · 书屋」——宣纸米白画布 + 暖纸白浮卡 + 暖墨侧栏 + 朱砂印章强调色 + 楷体书题字。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# ---- 配色 ----
C = {
    # 画布与表面（宣纸暖白系）
    "bg": "#F2EDE3",
    "panel": "#FCFBF7",
    "panel_alt": "#F6F2E9",
    "hover": "#F0EBE0",
    "border": "#E2DBCC",
    "border_strong": "#C9BFA9",
    # 侧栏（暖墨深色）
    "sidebar": "#1D1915",
    "sidebar_top": "#171310",
    "sidebar_bottom": "#2E261E",
    "sidebar_hover": "#342B22",
    "sidebar_active": "#C43B28",
    "sidebar_fg": "#B7AC99",
    "sidebar_fg_active": "#FFFFFF",
    "sidebar_muted": "#8B7F6D",
    # 文字（墨色）
    "text": "#221E19",
    "text_soft": "#4B443A",
    "muted": "#82796B",
    # 强调色（朱砂红 → 朱膘）
    "accent": "#C43B28",
    "accent_2": "#E0633A",
    "accent_hover": "#AC3120",
    "accent_pressed": "#94281A",
    "accent_soft": "#FAEAE3",
    "accent_soft_2": "#F4D3C5",
    "accent_fg": "#FFFDF9",
    # 语义色
    "success": "#2E7D5B",
    "success_soft": "#E4F2EA",
    "warn": "#B57317",
    "warn_soft": "#FAEFDA",
    "danger": "#C43B28",
    "danger_soft": "#FBE8E2",
    "danger_hover": "#F5D2C7",
    "purple": "#3C5A78",
    "purple_soft": "#E6EDF4",
    # 代码编辑器（暖墨深色）
    "code_bg": "#1E1A16",
    "code_panel": "#2D2720",
    "code_fg": "#E6DDD0",
    "code_sel": "#4B4034",
    "code_muted": "#9A8D7B",
    # 进度条轨道
    "track": "#E7E0D1",
}

FONT_FAMILY = "Microsoft YaHei UI"
SERIF_FAMILY = "楷体"
MONO_FAMILY = "Consolas"
FONTS: dict[str, tkfont.Font] = {}
STYLE: ttk.Style | None = None


def _pick_family(root, candidates, default):
    try:
        fams = set(tkfont.families(root))
    except Exception:
        return default
    for f in candidates:
        if f in fams:
            return f
    return default


def init_theme(root: tk.Tk) -> None:
    global FONT_FAMILY, SERIF_FAMILY, MONO_FAMILY, STYLE
    FONT_FAMILY = _pick_family(root, ["Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC",
                                      "Noto Sans CJK SC", "Source Han Sans SC", "Segoe UI"],
                               "TkDefaultFont")
    SERIF_FAMILY = _pick_family(root, ["楷体", "KaiTi", "STKaiti", "仿宋", "FangSong", "宋体"],
                                FONT_FAMILY)
    MONO_FAMILY = _pick_family(root, ["Cascadia Mono", "Consolas", "JetBrains Mono", "Courier New",
                                      "DejaVu Sans Mono"], "TkFixedFont")

    def mk(key, size, weight="normal", family=None):
        FONTS[key] = tkfont.Font(root=root, family=family or FONT_FAMILY, size=size, weight=weight)

    mk("brand", 25, "normal", family=SERIF_FAMILY)
    mk("display", 24, "normal", family=SERIF_FAMILY)
    mk("h1", 15, "bold")
    mk("h2", 13, "bold")
    mk("h3", 11, "bold")
    mk("body", 10)
    mk("body_bold", 10, "bold")
    mk("small", 9)
    mk("small_bold", 9, "bold")
    mk("tiny", 8)
    mk("tiny_bold", 8, "bold")
    mk("nav", 11)
    mk("nav_bold", 11, "bold")
    mk("entry_lg", 14)
    mk("mono", 9, family=MONO_FAMILY)
    mk("mono_small", 8, family=MONO_FAMILY)
    mk("mono_bold", 9, "bold", family=MONO_FAMILY)

    try:
        root.option_add("*TCombobox*Listbox.background", C["panel"])
        root.option_add("*TCombobox*Listbox.foreground", C["text"])
        root.option_add("*TCombobox*Listbox.selectBackground", C["accent_soft"])
        root.option_add("*TCombobox*Listbox.selectForeground", C["accent"])
        root.option_add("*TCombobox*Listbox.font", FONTS["small"])
        root.option_add("*Menu.background", C["panel"])
        root.option_add("*Menu.foreground", C["text"])
        root.option_add("*Menu.activeBackground", C["accent_soft"])
        root.option_add("*Menu.activeForeground", C["accent"])
        root.option_add("*Menu.font", FONTS["small"])
        root.option_add("*Menu.activeBorderWidth", 0)
        root.option_add("*Menu.borderWidth", 1)
        root.option_add("*Menu.relief", "flat")
    except Exception:
        pass

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    STYLE = style
    style.configure(".", background=C["bg"], foreground=C["text"], font=FONTS["body"],
                    borderwidth=0, focuscolor=C["panel"], troughcolor=C["bg"])
    style.configure("TFrame", background=C["bg"])
    style.configure("Panel.TFrame", background=C["panel"])
    style.configure("TLabel", background=C["bg"], foreground=C["text"], font=FONTS["body"])
    style.configure("Panel.TLabel", background=C["panel"], foreground=C["text"], font=FONTS["body"])

    # ---- Checkbutton ----
    style.configure("TCheckbutton", background=C["bg"], foreground=C["text"], font=FONTS["body"],
                    focuscolor=C["bg"], indicatorcolor=C["panel"], indicatorbackground=C["panel"])
    style.configure("Panel.TCheckbutton", background=C["panel"], foreground=C["text_soft"], font=FONTS["body"],
                    focuscolor=C["panel"])
    style.map("Panel.TCheckbutton", background=[("active", C["panel"])],
              indicatorcolor=[("selected", C["accent"])], foreground=[("active", C["text"])])
    style.map("TCheckbutton", background=[("active", C["bg"])],
              indicatorcolor=[("selected", C["accent"])])

    # ---- 输入 ----
    style.configure("TEntry", fieldbackground=C["panel"], foreground=C["text"], bordercolor=C["border"],
                    lightcolor=C["panel"], darkcolor=C["panel"], padding=(9, 6), insertcolor=C["text"])
    style.map("TEntry", bordercolor=[("focus", C["accent"])], lightcolor=[("focus", C["panel"])])

    # ---- Treeview ----
    style.configure("Treeview", background=C["panel"], fieldbackground=C["panel"], foreground=C["text"],
                    font=FONTS["body"], rowheight=44, borderwidth=0, relief="flat", focuscolor=C["panel"])
    style.configure("Treeview.Heading", background=C["panel_alt"], foreground=C["muted"],
                    font=FONTS["small_bold"], relief="flat", padding=(8, 9), borderwidth=0)
    style.map("Treeview.Heading", background=[("active", C["hover"])])
    style.map("Treeview", background=[("selected", C["accent_soft"])], foreground=[("selected", C["accent"])])
    try:
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    except Exception:
        pass
    style.configure("Compact.Treeview", rowheight=32)
    style.configure("Compact.Treeview.Heading", padding=(6, 6), background=C["panel_alt"])

    # ---- 滚动条（细条、无箭头）----
    _slim_v = [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
        ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})]
    _slim_h = [("Horizontal.Scrollbar.trough", {"sticky": "ew", "children": [
        ("Horizontal.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})]
    for name in ("Vertical.TScrollbar", "Panel.Vertical.TScrollbar", "Code.Vertical.TScrollbar"):
        try:
            style.layout(name, _slim_v)
        except Exception:
            pass
    for name in ("Horizontal.TScrollbar", "Code.Horizontal.TScrollbar"):
        try:
            style.layout(name, _slim_h)
        except Exception:
            pass
    for name, trough in (("Vertical.TScrollbar", C["bg"]), ("Panel.Vertical.TScrollbar", C["panel"]),
                         ("Horizontal.TScrollbar", C["panel"])):
        style.configure(name, background="#D3C9B6", troughcolor=trough, bordercolor=trough,
                        lightcolor="#D3C9B6", darkcolor="#D3C9B6", arrowcolor=trough, relief="flat",
                        width=9, borderwidth=0)
        style.map(name, background=[("active", "#B8AC96"), ("pressed", "#A3977E")])
    for name in ("Code.Vertical.TScrollbar", "Code.Horizontal.TScrollbar"):
        style.configure(name, background="#443B30", troughcolor=C["code_bg"], bordercolor=C["code_bg"],
                        lightcolor="#443B30", darkcolor="#443B30", arrowcolor=C["code_bg"], relief="flat",
                        width=9, borderwidth=0)
        style.map(name, background=[("active", "#5B4F40"), ("pressed", "#6B5D4C")])

    # ---- Combobox ----
    style.configure("TCombobox", fieldbackground=C["panel"], background=C["panel"], foreground=C["text_soft"],
                    arrowcolor=C["muted"], bordercolor=C["border"], lightcolor=C["panel"],
                    darkcolor=C["panel"], padding=(9, 5), font=FONTS["small"], arrowsize=13,
                    relief="flat")
    style.map("TCombobox", fieldbackground=[("readonly", C["panel"])],
              foreground=[("readonly", C["text"])],
              selectbackground=[("readonly", C["panel"])],
              selectforeground=[("readonly", C["text"])],
              background=[("active", C["hover"]), ("readonly", C["panel"])],
              bordercolor=[("focus", C["accent"]), ("active", C["border_strong"])],
              arrowcolor=[("active", C["accent"])])


def f(key: str):
    """取字体对象（需先 init_theme）。"""
    return FONTS.get(key) or FONTS.get("body") or ("TkDefaultFont", 10)