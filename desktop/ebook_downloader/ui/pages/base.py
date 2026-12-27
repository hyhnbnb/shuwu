"""页面基类与页头构造函数。"""

from __future__ import annotations

import tkinter as tk

from .. import theme
from ..theme import C


class BasePage(tk.Frame):
    def __init__(self, app, parent):
        super().__init__(parent, bg=C["bg"])
        self.app = app
        self.build()

    def build(self) -> None:  # pragma: no cover - 子类实现
        raise NotImplementedError

    def on_show(self) -> None:
        pass

    def on_event(self, ev: dict) -> None:
        pass

    def on_tick(self) -> None:
        """主窗口事件循环的节拍回调（约 20 次/秒），页面可在此做合并刷新。"""
        pass

    @property
    def db(self):
        return self.app.db

    @property
    def settings(self):
        return self.app.settings


def page_header(parent, title: str, subtitle: str = ""):
    """页面顶部：左侧大标题/副标题，右侧操作区（返回 right 容器供调用方放置按钮）。"""
    header = tk.Frame(parent, bg=C["bg"])
    header.pack(fill="x", padx=32, pady=(26, 18))
    left = tk.Frame(header, bg=C["bg"])
    left.pack(side="left", fill="x", expand=True)
    tk.Label(left, text=title, bg=C["bg"], fg=C["text"], font=theme.f("display"), anchor="w").pack(anchor="w")
    sub = None
    if subtitle:
        sub = tk.Label(left, text=subtitle, bg=C["bg"], fg=C["muted"], font=theme.f("small"),
                       anchor="w", justify="left")
        sub.pack(anchor="w", pady=(7, 0))
    right = tk.Frame(header, bg=C["bg"])
    right.pack(side="right", anchor="e")
    return header, right, sub