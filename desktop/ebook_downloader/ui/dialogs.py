"""通用对话框：确认、提示、输入、长文本说明。样式与应用保持一致。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import theme
from .theme import C
from .widgets import ScrollableFrame, make_button


def center_window(win: tk.Toplevel | tk.Tk, parent, w: int, h: int) -> None:
    try:
        win.update_idletasks()
        if parent is not None and parent.winfo_viewable():
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            x = px + (pw - w) // 2
            y = py + (ph - h) // 2
        else:
            x = (win.winfo_screenwidth() - w) // 2
            y = (win.winfo_screenheight() - h) // 2
    except Exception:
        x, y = 120, 80
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    x = max(0, min(x, sw - w - 10))
    y = max(0, min(y, sh - h - 50))
    win.geometry(f"{int(w)}x{int(h)}+{int(x)}+{int(y)}")


class _AskDialog(tk.Toplevel):
    def __init__(self, parent, title: str, message: str, *, ok_text="确定", cancel_text="取消",
                 danger=False, checkbox_text: str | None = None, width=470):
        super().__init__(parent)
        self.withdraw()
        self.title(title)
        self.configure(bg=C["panel"])
        self.resizable(False, False)
        self.result = False
        self._cb_var = tk.BooleanVar(value=True)
        pad = tk.Frame(self, bg=C["panel"])
        pad.pack(fill="both", expand=True, padx=28, pady=22)
        tk.Label(pad, text=title, bg=C["panel"], fg=C["text"], font=theme.f("h2"), anchor="w",
                 justify="left", wraplength=width - 64).pack(fill="x")
        tk.Label(pad, text=message, bg=C["panel"], fg=C["text_soft"], font=theme.f("body"),
                 anchor="w", justify="left", wraplength=width - 64).pack(fill="x", pady=(10, 0))
        if checkbox_text:
            cb = tk.Checkbutton(pad, text=checkbox_text, variable=self._cb_var, bg=C["panel"],
                                activebackground=C["panel"], fg=C["text"], selectcolor=C["panel"],
                                font=theme.f("body"), highlightthickness=0, bd=0, cursor="hand2",
                                anchor="w")
            cb.pack(fill="x", pady=(14, 0))
        row = tk.Frame(pad, bg=C["panel"])
        row.pack(fill="x", pady=(22, 0))
        make_button(row, ok_text, self._ok, kind=("danger" if danger else "accent")).pack(side="right")
        if cancel_text:
            make_button(row, cancel_text, self._cancel).pack(side="right", padx=(0, 8))
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.update_idletasks()
        center_window(self, parent, width, self.winfo_reqheight())

    def _ok(self):
        self.result = True
        self.destroy()

    def _cancel(self):
        self.result = False
        self.destroy()

    def run(self) -> tuple[bool, bool]:
        self.deiconify()
        try:
            self.transient(self.master.winfo_toplevel())
            self.grab_set()
        except Exception:
            pass
        self.focus_set()
        self.wait_window()
        return self.result, bool(self._cb_var.get())


def confirm(parent, title: str, message: str, *, ok_text="确定", cancel_text="取消",
            danger=False) -> bool:
    d = _AskDialog(parent, title, message, ok_text=ok_text, cancel_text=cancel_text, danger=danger)
    ok, _ = d.run()
    return ok


def confirm_with_check(parent, title: str, message: str, *, checkbox_text: str,
                       ok_text="确定", cancel_text="取消", danger=False) -> tuple[bool, bool]:
    d = _AskDialog(parent, title, message, ok_text=ok_text, cancel_text=cancel_text, danger=danger,
                   checkbox_text=checkbox_text)
    return d.run()


def info(parent, title: str, message: str, *, ok_text="知道了"):
    _AskDialog(parent, title, message, ok_text=ok_text, cancel_text="").run()


def error(parent, title: str, message: str, *, ok_text="知道了"):
    _AskDialog(parent, title, message, ok_text=ok_text, cancel_text="").run()


class _PromptDialog(tk.Toplevel):
    def __init__(self, parent, title: str, label: str, initial: str = "", placeholder: str = "",
                 ok_text="确定", width=500):
        super().__init__(parent)
        self.withdraw()
        self.title(title)
        self.configure(bg=C["panel"])
        self.resizable(False, False)
        self.result: str | None = None
        pad = tk.Frame(self, bg=C["panel"])
        pad.pack(fill="both", expand=True, padx=28, pady=22)
        tk.Label(pad, text=title, bg=C["panel"], fg=C["text"], font=theme.f("h2"), anchor="w",
                 justify="left", wraplength=width - 64).pack(fill="x")
        tk.Label(pad, text=label, bg=C["panel"], fg=C["text_soft"], font=theme.f("small"),
                 anchor="w", justify="left", wraplength=width - 64).pack(fill="x", pady=(10, 6))
        self.entry = tk.Entry(pad, bg=C["panel_alt"], fg=C["text"], font=theme.f("body"),
                              relief="flat", highlightthickness=1, highlightbackground=C["border_strong"],
                              highlightcolor=C["accent"], insertbackground=C["text"])
        self.entry.pack(fill="x", ipady=7, ipadx=6)
        if initial:
            self.entry.insert(0, initial)
        row = tk.Frame(pad, bg=C["panel"])
        row.pack(fill="x", pady=(20, 0))
        make_button(row, ok_text, self._ok, kind="accent").pack(side="right")
        make_button(row, "取消", self._cancel).pack(side="right", padx=(0, 8))
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.update_idletasks()
        center_window(self, parent, width, self.winfo_reqheight())
        self.after(60, self._focus)

    def _focus(self):
        try:
            self.entry.focus_set()
            self.entry.icursor("end")
        except Exception:
            pass

    def _ok(self):
        self.result = self.entry.get().strip()
        self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()

    def run(self):
        self.deiconify()
        try:
            self.transient(self.master.winfo_toplevel())
            self.grab_set()
        except Exception:
            pass
        self.wait_window()
        return self.result


def prompt(parent, title: str, label: str, initial: str = "", placeholder: str = "",
           ok_text="确定") -> str | None:
    return _PromptDialog(parent, title, label, initial, placeholder, ok_text).run()


class TextDialog(tk.Toplevel):
    """长文本 / 富说明对话框（只读，可滚动）。"""

    def __init__(self, parent, title: str, heading: str, body: str, *, subtitle: str = "",
                 width=760, height=660):
        super().__init__(parent)
        self.withdraw()
        self.title(title)
        self.configure(bg=C["bg"])
        wrap = tk.Frame(self, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=24, pady=20)
        tk.Label(wrap, text=heading, bg=C["bg"], fg=C["text"], font=theme.f("h1"), anchor="w").pack(fill="x")
        if subtitle:
            tk.Label(wrap, text=subtitle, bg=C["bg"], fg=C["muted"], font=theme.f("small"), anchor="w",
                     justify="left", wraplength=width - 60).pack(fill="x", pady=(4, 10))
        card = tk.Frame(wrap, bg=C["panel"], highlightbackground=C["border"], highlightthickness=1)
        card.pack(fill="both", expand=True)
        txt = tk.Text(card, bg=C["panel"], fg=C["text_soft"], font=theme.f("body"), wrap="word",
                      relief="flat", bd=0, padx=16, pady=12, spacing1=2, spacing3=6, cursor="arrow",
                      highlightthickness=0, insertbackground=C["panel"])
        sb = ttk.Scrollbar(card, orient="vertical", command=txt.yview, style="Panel.Vertical.TScrollbar")
        txt.configure(yscrollcommand=sb.set)
        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        # 简单排版：以 # 开头的行加粗，以 - 开头的行略缩进
        txt.tag_configure("h", font=theme.f("h3"), foreground=C["text"], spacing1=10, spacing3=2)
        txt.tag_configure("code", font=theme.f("mono"), foreground=C["purple"], background=C["panel_alt"])
        txt.tag_configure("dim", foreground=C["muted"], font=theme.f("small"))
        for line in body.split("\n"):
            if line.startswith("## "):
                txt.insert("end", line[3:] + "\n", "h")
            elif line.startswith("`") and line.endswith("`") and len(line) > 1:
                txt.insert("end", line + "\n", "code")
            else:
                txt.insert("end", line + "\n")
        txt.configure(state="disabled")
        row = tk.Frame(wrap, bg=C["bg"])
        row.pack(fill="x", pady=(14, 0))
        make_button(row, "关闭", self.destroy, kind="accent").pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        with_bind = _bind_wheel(txt, sb)
        self.update_idletasks()
        center_window(self, parent, width, height)

    def show(self):
        self.deiconify()
        try:
            self.transient(self.master.winfo_toplevel())
            self.grab_set()
        except Exception:
            pass
        self.wait_window()


def _bind_wheel(text_widget, scrollbar):
    def on_wheel(e):
        delta = getattr(e, "delta", 0)
        if delta:
            text_widget.yview_scroll(-int(delta / 40), "units")

    text_widget.bind("<MouseWheel>", on_wheel)
    return True


def text_dialog(parent, title: str, heading: str, body: str, *, subtitle: str = "",
                width=760, height=660):
    TextDialog(parent, title, heading, body, subtitle=subtitle, width=width, height=height).show()