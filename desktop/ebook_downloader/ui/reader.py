"""内置阅读器窗口：本地 TXT / EPUB 离线阅读 + 书源在线按章阅读。

特性：
  * 目录面板（可筛选章节）、上一章 / 下一章、← → 快捷键翻章、滚轮 / PageUp / PageDown 翻页；
  * 字号 A- / A+（11–30 磅）、四种阅读主题（纸白 / 暖黄 / 护眼 / 夜间），设置持久化；
  * 在线阅读按需抓取章节并内存缓存、自动预取下一章；加载失败可就地重试；
  * 阅读进度（章节 + 章内位置）按「书」记录在 SQLite，下次打开自动回到上次位置；
  * 本地书与在线书共用同一本书的进度键（与书架 shelf_id 一致）。
"""

from __future__ import annotations

import threading
import traceback
from collections import OrderedDict
from tkinter import font as tkfont
from tkinter import ttk
import tkinter as tk

from ..core import engine
from ..core import reader as reader_core
from ..core import settings as settings_mod
from ..core.errors import friendly_error
from . import dialogs, theme
from .theme import C
from .widgets import Card, PlaceholderEntry, make_button, truncate

READER_THEMES = {
    "paper": {"label": "纸白", "bg": "#FBF8F0", "panel": "#F2EDE1", "text": "#2B2A27",
              "muted": "#8E8677", "accent": "#9A7440", "border": "#E6DFD0", "sel": "#EDE2CC",
              "hover": "#F0E9DA", "danger": "#C0392B", "bar": "#CFD6E2", "bar_hover": "#AEB8CB"},
    "sepia": {"label": "暖黄", "bg": "#F2E4C4", "panel": "#EADCB9", "text": "#3B2C1A",
              "muted": "#8C7658", "accent": "#9A6B2F", "border": "#DCCBA3", "sel": "#DFC99C",
              "hover": "#E4D4AE", "danger": "#B03A2E", "bar": "#BFAE8C", "bar_hover": "#A89876"},
    "green": {"label": "护眼", "bg": "#CCE8CF", "panel": "#C2DEBF", "text": "#22382A",
              "muted": "#5E7F68", "accent": "#2F6B45", "border": "#B4D3B1", "sel": "#A9D3AE",
              "hover": "#B7DAB4", "danger": "#B03A2E", "bar": "#8FB592", "bar_hover": "#7BA47F"},
    "dark": {"label": "夜间", "bg": "#161A22", "panel": "#1D222D", "text": "#C7D0DE",
             "muted": "#7D889B", "accent": "#8C9BFF", "border": "#2A3140", "sel": "#33405C",
             "hover": "#252C3A", "danger": "#FF8A80", "bar": "#3A455A", "bar_hover": "#4E5D7A"},
}
THEME_ORDER = ["paper", "sepia", "green", "dark"]
LABEL_TO_THEME = {v["label"]: k for k, v in READER_THEMES.items()}
FONT_MIN, FONT_MAX = 11, 30
CACHE_LIMIT = 12
AUTO_SAVE_MS = 700


def _reader_family() -> str:
    """正文优先用宋体 / 思源宋体，更像纸质书；没有则退回界面字体。"""
    try:
        fams = set(tkfont.families())
    except Exception:
        return theme.FONT_FAMILY
    for name in ("Source Han Serif SC", "Noto Serif CJK SC", "Songti SC", "SimSun",
                 theme.FONT_FAMILY, "Microsoft YaHei UI", "PingFang SC"):
        if name in fams:
            return name
    return theme.FONT_FAMILY


class ReaderWindow(tk.Toplevel):
    """阅读窗口（非模态）。同一本书只开一个窗口。"""

    _live: dict[str, "ReaderWindow"] = {}

    # ------------------------------------------------------------------ 打开入口
    @classmethod
    def open_local(cls, app, parent, entry: dict):
        """从书架打开本地电子书（TXT / EPUB）。"""
        path = entry.get("file_path") or ""
        key = reader_core.book_key(entry.get("source_id") or "", entry.get("book_url") or "",
                                   entry.get("id") or "", entry.get("title") or "")
        ex = cls._live.get(key)
        if ex is not None and cls._usable(ex):
            return ex._focus()
        try:
            chapters = reader_core.load_local_book(path, entry.get("file_format") or "")
        except Exception as e:
            dialogs.error(parent, "无法打开电子书",
                          f"读取《{entry.get('title') or '未命名'}》失败：\n{e}")
            return None
        titles = [t for t, _ in chapters]
        contents = [c for _, c in chapters]
        fmt = (entry.get("file_format") or "").lower()
        if not fmt:
            fmt = "epub" if str(path).lower().endswith(".epub") else "txt"
        return cls(app, parent, entry=entry, title=entry.get("title") or "未命名",
                   author=entry.get("author") or "", mode="local", titles=titles, contents=contents,
                   book_key=key, source_name=entry.get("source_name") or "", path_fmt=fmt, path=path)

    @classmethod
    def open_online(cls, app, parent, source: dict, detail: engine.BookDetail, chapters: list,
                    start_chapter: int | None = None):
        """从书籍详情弹窗打开在线阅读：按章从书源实时抓取正文，无需先下载。"""
        chapters = list(chapters or [])
        if not chapters:
            dialogs.error(parent, "无法在线阅读", "这本书没有可阅读的章节（目录为空）。")
            return None
        key = reader_core.book_key(detail.source_id, detail.book_url, title=detail.name)
        ex = cls._live.get(key)
        if ex is not None and cls._usable(ex):
            return ex._focus()
        offer = engine.Offer(source_id=detail.source_id, source_name=detail.source_name or "",
                             name=detail.name or "", author=detail.author or "",
                             book_url=detail.book_url or "", cover_url=detail.cover_url or "",
                             intro=detail.intro or "", extra={"key": ""})
        titles = [str(c.title or f"第{i + 1}章") for i, c in enumerate(chapters)]
        return cls(app, parent, entry=None, title=detail.name or "未命名", author=detail.author or "",
                   mode="online", titles=titles, contents=[None] * len(titles), raw_chapters=chapters,
                   source=source, detail=detail, offer=offer, source_name=detail.source_name or "",
                   book_key=key, start_chapter=start_chapter)

    # ------------------------------------------------------------------ 初始化
    def __init__(self, app, parent, *, entry: dict | None = None, title: str = "", author: str = "",
                 mode: str = "local", titles: list[str] | None = None, contents: list | None = None,
                 raw_chapters: list | None = None, source: dict | None = None,
                 detail: engine.BookDetail | None = None, offer: engine.Offer | None = None,
                 source_name: str = "", book_key: str = "", path_fmt: str = "", path: str = "",
                 start_chapter: int | None = None):
        super().__init__(app)
        self.withdraw()
        self.app = app
        self._alive = True
        self._title = title or "未命名"
        self._author = author or ""
        self._source_name = source_name or ""
        self._mode = "online" if mode == "online" else "local"
        self._titles: list[str] = list(titles or [])
        self._contents: list[str] = list(contents or [])
        self._raw_chapters = list(raw_chapters or [])
        self._source = source
        self._detail = detail
        self._offer = offer
        self._path_fmt = (path_fmt or "").lower()
        self._path = path
        self.key = book_key or reader_core.book_key(title=self._title)
        self._wid = f"{id(self):x}"
        self._idx: int | None = None
        self._cache: "OrderedDict[int, str]" = OrderedDict()
        self._pending: set[int] = set()
        self._err = ""
        self._want_frac = 0.0
        self._cancel = threading.Event()
        self._save_job = None
        self._toc_job = None
        self._syncing_toc = False

        # 阅读偏好
        try:
            size = int(settings_mod.get(app.settings, "reader_font_size"))
        except Exception:
            size = 17
        self._size = max(FONT_MIN, min(FONT_MAX, size))
        theme_name = str(settings_mod.get(app.settings, "reader_theme") or "paper")
        self._theme_name = theme_name if theme_name in READER_THEMES else "paper"
        try:
            self._toc_open = bool(settings_mod.get(app.settings, "reader_toc_open"))
        except Exception:
            self._toc_open = True

        self._family = _reader_family()
        self._font = tkfont.Font(root=self, family=self._family, size=self._size)
        self._title_font = tkfont.Font(root=self, family=self._family, size=self._size + 9, weight="bold")

        self.title(f"阅读 · {truncate(self._title, 26)}")
        self.configure(bg=C["bg"])
        self.minsize(880, 580)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1180, max(960, sw - 80)), min(820, max(640, sh - 110))
        dialogs.center_window(self, parent or app, w, h)
        try:
            if parent is not None:
                self.transient(parent.winfo_toplevel())
        except Exception:
            pass

        self._build_ui()
        self._apply_theme()
        self.app.register_listener(self._on_event)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda e: self.close())
        ReaderWindow._live[self.key] = self

        # 恢复上次阅读位置
        total = len(self._titles)
        if total:
            if start_chapter is not None:
                start = max(0, min(total - 1, int(start_chapter)))
                frac = 0.0
            else:
                prog = reader_core.get_progress(self.app.db, self.key)
                start = min(max(0, int(prog.get("chapter") or 0)), total - 1)
                frac = float(prog.get("frac") or 0.0)
                if start > 0 or frac > 0:
                    self._resumed = True
            self.go(start, frac, save=False)
        self.deiconify()
        try:
            self.text.focus_set()
        except Exception:
            pass

    @staticmethod
    def _usable(win) -> bool:
        try:
            return bool(win._alive and win.winfo_exists())
        except Exception:
            return False

    def _focus(self):
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
        except Exception:
            pass
        return self

    # ------------------------------------------------------------------ 界面搭建
    def _build_ui(self) -> None:
        # ---- 顶栏 ----
        header = tk.Frame(self, bg=C["panel"], height=58)
        header.pack(fill="x")
        header.pack_propagate(False)
        hl = tk.Frame(header, bg=C["panel"])
        hl.pack(side="left", fill="y", padx=(14, 0))
        make_button(hl, "← 返回", self.close, kind="secondary", small=True).pack(side="left")
        self.h_title = tk.Label(hl, text=truncate(self._title, 24), bg=C["panel"], fg=C["text"],
                                font=theme.f("h3"), anchor="w")
        self.h_title.pack(side="left", padx=(14, 0))
        byline = self._author or self._source_name
        if byline:
            tk.Label(hl, text=f"· {truncate(byline, 14)}", bg=C["panel"], fg=C["muted"],
                     font=theme.f("small")).pack(side="left", padx=(8, 0))

        hr = tk.Frame(header, bg=C["panel"])
        hr.pack(side="right", padx=(0, 14))
        labels = [READER_THEMES[k]["label"] for k in THEME_ORDER]
        self.theme_box = ttk.Combobox(hr, state="readonly", width=4, values=labels, font=theme.f("small"))
        self.theme_box.set(READER_THEMES[self._theme_name]["label"])
        self.theme_box.pack(side="right")
        self.theme_box.bind("<<ComboboxSelected>>", self._on_theme_combo)
        make_button(hr, "A+", lambda: self._change_font(1), kind="ghost", small=True).pack(side="right")
        self.size_lbl = tk.Label(hr, text=str(self._size), bg=C["panel"], fg=C["muted"],
                                 font=theme.f("tiny_bold"), width=2)
        self.size_lbl.pack(side="right")
        make_button(hr, "A-", lambda: self._change_font(-1), kind="ghost", small=True).pack(side="right")
        self.btn_toc = make_button(hr, "目录", self._toggle_toc, kind=("accent" if self._toc_open else "secondary"),
                                   small=True)
        self.btn_toc.pack(side="right", padx=(0, 12))
        tk.Frame(self, bg=C["border"], height=1).pack(fill="x")

        # ---- 底栏（先于主体 pack，保证始终可见）----
        footer = tk.Frame(self, bg=C["panel"], height=54)
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)
        footer.grid_columnconfigure(1, weight=1)
        self.btn_prev = make_button(footer, "← 上一章", self._prev_chapter, kind="secondary", small=True)
        self.btn_prev.grid(row=0, column=0, padx=(14, 0), pady=12, sticky="w")
        self.btn_next = make_button(footer, "下一章 →", self._next_chapter, kind="secondary", small=True)
        self.btn_next.grid(row=0, column=2, padx=(0, 14), pady=12, sticky="e")
        mid = tk.Frame(footer, bg=C["panel"])
        mid.grid(row=0, column=1, pady=12)
        self.pos_lbl = tk.Label(mid, text="", bg=C["panel"], fg=C["text_soft"], font=theme.f("small_bold"))
        self.pos_lbl.pack(side="left")
        self.status_lbl = tk.Label(mid, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"))
        self.status_lbl.pack(side="left", padx=(12, 0))
        self.btn_retry = make_button(mid, "重试本章", self._retry_chapter, kind="accent", small=True)

        # ---- 主体：左目录 + 右阅读区 ----
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True)

        self.toc_wrap = tk.Frame(body, bg=C["bg"], width=280)
        self.toc_wrap.pack_propagate(False)
        self.toc_panel = Card(self.toc_wrap, radius=14, shadow=False)
        self.toc_panel.pack(fill="both", expand=True)
        ti = tk.Frame(self.toc_panel, bg=C["panel"])
        ti.pack(fill="both", expand=True, padx=10, pady=10)
        thead = tk.Frame(ti, bg=C["panel"])
        thead.pack(fill="x", pady=(2, 8))
        tk.Label(thead, text="目录", bg=C["panel"], fg=C["text"], font=theme.f("h3")).pack(side="left")
        self.toc_count = tk.Label(thead, text="", bg=C["panel"], fg=C["muted"], font=theme.f("tiny"))
        self.toc_count.pack(side="right")
        self.toc_filter = PlaceholderEntry(ti, placeholder="筛选章节…", font=theme.f("small"),
                                           bg=C["panel_alt"], width=22)
        self.toc_filter.pack(fill="x", ipady=4, ipadx=6, pady=(0, 8))
        self.toc_filter.bind("<KeyRelease>", lambda e: self._schedule_toc_fill())
        tbox = tk.Frame(ti, bg=C["panel"])
        tbox.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tbox, columns=("n", "t"), show="", selectmode="browse",
                                 style="Compact.Treeview", height=14)
        self.tree.column("n", width=42, minwidth=36, stretch=False, anchor="center")
        self.tree.column("t", width=190, minwidth=120, stretch=True, anchor="w")
        tsb = ttk.Scrollbar(tbox, orient="vertical", command=self.tree.yview,
                            style="Panel.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=tsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        tsb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_toc_select)

        self.stage = tk.Frame(body, bg=C["bg"])
        self.stage.pack(side="left", fill="both", expand=True, padx=14, pady=14)
        self.paper = tk.Frame(self.stage, bg=READER_THEMES[self._theme_name]["bg"],
                              highlightthickness=1, highlightbackground=READER_THEMES[self._theme_name]["border"])
        self.paper.pack(fill="both", expand=True)
        self.text = tk.Text(self.paper, wrap="word", bd=0, relief="flat", highlightthickness=0,
                            padx=46, pady=30, cursor="arrow", state="disabled", takefocus=1)
        self.vbar = ttk.Scrollbar(self.paper, orient="vertical", command=self.text.yview,
                                  style="Reader.Vertical.TScrollbar")
        self.text.configure(yscrollcommand=self.vbar.set)
        self.text.pack(side="left", fill="both", expand=True)
        self.vbar.pack(side="right", fill="y")
        self._bind_text_keys()
        self._apply_toc_visibility()
        self._fill_toc()
        self._update_labels()

    def _bind_text_keys(self) -> None:
        t = self.text

        def key(fn):
            def handler(_e=None):
                fn()
                return "break"
            return handler

        t.bind("<Left>", key(self._prev_chapter))
        t.bind("<Right>", key(self._next_chapter))
        t.bind("<Prior>", lambda e: self._scroll_cmd(-1, "pages"))
        t.bind("<Next>", lambda e: self._scroll_cmd(1, "pages"))
        t.bind("<space>", lambda e: self._scroll_cmd(1, "pages"))
        t.bind("<Shift-space>", lambda e: self._scroll_cmd(-1, "pages"))
        t.bind("<Up>", lambda e: self._scroll_cmd(-2, "units"))
        t.bind("<Down>", lambda e: self._scroll_cmd(2, "units"))
        t.bind("<Home>", lambda e: self._scroll_cmd("start"))
        t.bind("<End>", lambda e: self._scroll_cmd("end"))
        t.bind("<MouseWheel>", self._on_wheel, add="+")

    # ------------------------------------------------------------------ 主题 / 外观
    def _theme(self) -> dict:
        return READER_THEMES.get(self._theme_name, READER_THEMES["paper"])

    def _apply_theme(self) -> None:
        t = self._theme()
        try:
            self.paper.configure(bg=t["bg"], highlightbackground=t["border"])
            self.text.configure(bg=t["bg"], fg=t["text"], insertbackground=t["text"],
                                selectbackground=t["sel"], selectforeground=t["text"])
            st = ttk.Style(self)
            try:
                layout = st.layout("Panel.Vertical.TScrollbar")
                if layout:
                    st.layout("Reader.Vertical.TScrollbar", layout)
            except Exception:
                pass
            st.configure("Reader.Vertical.TScrollbar", background=t["bar"], troughcolor=t["bg"],
                         bordercolor=t["bg"], lightcolor=t["bar"], darkcolor=t["bar"], arrowcolor=t["bg"],
                         relief="flat", width=9, borderwidth=0)
            st.map("Reader.Vertical.TScrollbar", background=[("active", t["bar_hover"]),
                                                             ("pressed", t["bar_hover"])])
            st.configure("Compact.Treeview", rowheight=34)
            st.map("Compact.Treeview", background=[("selected", t["sel"])],
                   foreground=[("selected", t["text"])])
        except Exception:
            pass

    def _on_theme_combo(self, _e=None):
        label = self.theme_box.get()
        name = LABEL_TO_THEME.get(label)
        if name:
            self._set_theme(name)

    def _set_theme(self, name: str) -> None:
        if name not in READER_THEMES or name == self._theme_name:
            return
        frac = self._current_frac()
        self._theme_name = name
        try:
            settings_mod.set_value(self.app.settings, "reader_theme", name)
        except Exception:
            pass
        try:
            self.theme_box.set(READER_THEMES[name]["label"])
        except Exception:
            pass
        self._apply_theme()
        self._rerender(frac)

    def _change_font(self, delta: int) -> None:
        new = max(FONT_MIN, min(FONT_MAX, self._size + delta))
        if new == self._size:
            return
        frac = self._current_frac()
        self._size = new
        try:
            self._font.configure(size=new)
            self._title_font.configure(size=new + 9)
        except Exception:
            pass
        try:
            self.size_lbl.configure(text=str(new))
            settings_mod.set_value(self.app.settings, "reader_font_size", new)
        except Exception:
            pass
        self._rerender(frac)

    # ------------------------------------------------------------------ 目录
    def _schedule_toc_fill(self):
        if self._toc_job is not None:
            try:
                self.after_cancel(self._toc_job)
            except Exception:
                pass
        self._toc_job = self.after(120, self._fill_toc)

    def _fill_toc(self):
        self._toc_job = None
        if not self._alive:
            return
        kw = self.toc_filter.value().lower() if hasattr(self, "toc_filter") else ""
        try:
            self.tree.delete(*self.tree.get_children())
        except Exception:
            return
        shown = 0
        for i, t in enumerate(self._titles):
            if kw and kw not in str(t).lower():
                continue
            shown += 1
            self.tree.insert("", "end", iid=str(i), values=(str(i + 1), t))
        total = len(self._titles)
        txt = f"共 {total} 章"
        if kw:
            txt = f"筛到 {shown} / {total} 章"
        try:
            self.toc_count.configure(text=txt)
        except Exception:
            pass
        self._select_toc_current()

    def _select_toc_current(self):
        if self._idx is None:
            return
        iid = str(self._idx)
        try:
            if self.tree.exists(iid):
                self._syncing_toc = True
                self.tree.selection_set(iid)
                self.tree.see(iid)
        except Exception:
            pass
        finally:
            self._syncing_toc = False

    def _on_toc_select(self, _e=None):
        if self._syncing_toc:
            return
        try:
            sel = self.tree.selection()
        except Exception:
            return
        if not sel:
            return
        try:
            idx = int(sel[0])
        except Exception:
            return
        if idx != self._idx:
            self.go(idx, 0.0)

    def _toggle_toc(self):
        self._toc_open = not self._toc_open
        try:
            settings_mod.set_value(self.app.settings, "reader_toc_open", self._toc_open)
        except Exception:
            pass
        self._apply_toc_visibility()

    def _apply_toc_visibility(self):
        try:
            if self._toc_open:
                if not self.toc_wrap.winfo_ismapped():
                    self.toc_wrap.pack(side="left", fill="y", padx=(14, 0), pady=14, before=self.stage)
                self.btn_toc.configure(kind="accent")
            else:
                self.toc_wrap.pack_forget()
                self.btn_toc.configure(kind="secondary")
        except Exception:
            pass

    # ------------------------------------------------------------------ 章节切换
    def _prev_chapter(self):
        if self._idx is not None and self._idx > 0:
            self.go(self._idx - 1, 0.0)

    def _next_chapter(self):
        if self._idx is not None and self._idx < len(self._titles) - 1:
            self.go(self._idx + 1, 0.0)

    def _retry_chapter(self):
        if self._idx is None:
            return
        idx = self._idx
        self._err = ""
        self._pending.discard(idx)
        self._request_chapter(idx)
        self._show_loading(idx)
        self._update_labels()

    def go(self, idx: int, frac: float = 0.0, save: bool = True) -> None:
        total = len(self._titles)
        if total <= 0 or not (0 <= idx < total):
            return
        if save and self._idx is not None and self._idx != idx:
            self._save_progress()
        self._idx = idx
        self._want_frac = max(0.0, min(1.0, float(frac or 0.0)))
        self._err = ""
        self._select_toc_current()
        self._update_labels()
        self._update_window_title()
        if self._mode == "local":
            self._render_content(self._titles[idx], self._contents[idx] if idx < len(self._contents) else "")
            self._scroll_to(self._want_frac)
            self._want_frac = 0.0
            self._save_progress(frac)
            self._focus_text()
        else:
            self._save_progress(frac)
            if idx in self._cache:
                self._render_content(self._titles[idx], self._cache[idx])
                self._scroll_to(self._want_frac)
                self._want_frac = 0.0
                self._update_labels()
                self._focus_text()
                self._prefetch(idx + 1)
            else:
                self._show_loading(idx)
                self._request_chapter(idx)

    def _focus_text(self):
        try:
            self.text.focus_set()
        except Exception:
            pass

    def _update_window_title(self):
        try:
            if self._idx is not None:
                self.title(f"阅读 · {truncate(self._title, 22)} · 第 {self._idx + 1} 章")
            else:
                self.title(f"阅读 · {truncate(self._title, 24)}")
        except Exception:
            pass

    def _update_labels(self):
        if not self._alive:
            return
        total = len(self._titles)
        idx = self._idx if self._idx is not None else 0
        if total:
            frac = self._current_frac()
            overall = ((idx + frac) / total) * 100.0
            self.pos_lbl.configure(text=f"第 {idx + 1} / {total} 章 · 全书 {overall:.1f}%")
        try:
            self.btn_prev.configure(state=("normal" if idx > 0 else "disabled"))
            self.btn_next.configure(state=("normal" if idx < total - 1 else "disabled"))
        except Exception:
            pass
        if self._mode == "online":
            if self._err:
                s, color = "在线阅读 · 加载失败", C["danger"]
            elif self._idx in self._cache:
                s, color = ("在线阅读 · 已缓存" if self._source_name else "在线阅读 · 已缓存"), C["muted"]
            else:
                s, color = "在线阅读 · 正在加载本章…", C["muted"]
            try:
                if self._err:
                    if not self.btn_retry.winfo_ismapped():
                        self.btn_retry.pack(side="left", padx=(12, 0))
                elif self.btn_retry.winfo_ismapped():
                    self.btn_retry.pack_forget()
            except Exception:
                pass
        else:
            s, color = (f"本地阅读 · {self._path_fmt.upper()}" if self._path_fmt else "本地阅读"), C["muted"]
        try:
            self.status_lbl.configure(text=s, fg=color)
        except Exception:
            pass

    # ------------------------------------------------------------------ 正文渲染
    def _configure_tags(self) -> None:
        t = self._theme()
        txt = self.text
        txt.tag_configure("title", font=self._title_font, foreground=t["text"], justify="center",
                          spacing1=14, spacing3=10)
        txt.tag_configure("body", font=self._font, foreground=t["text"], justify="left",
                          spacing1=3, spacing2=5, spacing3=9)
        txt.tag_configure("meta", font=theme.f("tiny"), foreground=t["muted"], justify="center",
                          spacing3=6)
        txt.tag_configure("msg", font=theme.f("body"), foreground=t["muted"], justify="center",
                          spacing1=36, spacing3=4, spacing2=6)
        txt.tag_configure("msg_err", font=theme.f("body"), foreground=t["danger"], justify="center",
                          spacing1=36, spacing3=4, spacing2=6)

    def _reset_text(self) -> None:
        t = self._theme()
        self.text.configure(state="normal", bg=t["bg"], fg=t["text"], insertbackground=t["text"],
                            selectbackground=t["sel"], selectforeground=t["text"])
        self.text.delete("1.0", "end")
        self._configure_tags()

    def _render_content(self, title: str, content: str) -> None:
        self._reset_text()
        txt = self.text
        txt.insert("end", (title or "").strip() + "\n", ("title",))
        txt.insert("end", "·  ·  ·\n\n", ("meta",))
        body = content or ""
        n = 0
        for raw in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            p = raw.strip("\u3000 \t")
            if not p:
                continue
            if not p.startswith(("\u3000", " ", "“", "「", "（", "《")):
                p = "\u3000\u3000" + p
            txt.insert("end", p + "\n", ("body",))
            n += 1
        if n == 0:
            txt.insert("end", "（本章暂无正文）\n", ("msg",))
        txt.configure(state="disabled")
        try:
            txt.yview_moveto(0.0)
        except Exception:
            pass

    def _render_message(self, msg: str, error: bool = False) -> None:
        self._reset_text()
        self.text.insert("end", msg, ("msg_err" if error else "msg",))
        self.text.configure(state="disabled")

    def _show_loading(self, idx: int) -> None:
        self._render_message(f"正在加载《{self._titles[idx]}》…\n\n正在从书源抓取正文，请稍候。")

    def _rerender(self, frac: float) -> None:
        if self._idx is None:
            return
        idx = self._idx
        try:
            if self._mode == "local" or idx in self._cache:
                if self._mode == "local":
                    content = self._contents[idx] if idx < len(self._contents) else ""
                else:
                    content = self._cache[idx]
                self._render_content(self._titles[idx], content)
                self._scroll_to(frac)
            elif self._err:
                self._render_message(f"本章加载失败\n\n{self._err}\n\n点击下方「重试本章」再试一次。", error=True)
                self._scroll_to(frac)
            else:
                self._show_loading(idx)
                self._scroll_to(frac)
        except Exception:
            traceback.print_exc()

    # ------------------------------------------------------------------ 滚动与进度
    def _scroll_to(self, frac: float) -> None:
        try:
            self.update_idletasks()
            self.text.yview_moveto(max(0.0, min(1.0, float(frac or 0.0))))
            self.text.update_idletasks()
        except Exception:
            pass

    def _current_frac(self) -> float:
        try:
            top, _bottom = self.text.yview()
            return max(0.0, min(1.0, float(top)))
        except Exception:
            return 0.0

    def _scroll_cmd(self, count, what: str | None = None):
        try:
            if count == "start":
                self.text.yview_moveto(0.0)
            elif count == "end":
                self.text.yview_moveto(1.0)
            else:
                self.text.yview_scroll(int(count), what or "units")
        except Exception:
            pass
        self._schedule_save()
        return "break"

    def _on_wheel(self, e):
        try:
            delta = getattr(e, "delta", 0)
            if delta:
                self.text.yview_scroll(-int(delta / 120) * 3, "units")
        except Exception:
            pass
        self._schedule_save()
        return "break"

    def _schedule_save(self):
        if not self._alive:
            return
        if self._save_job is not None:
            try:
                self.after_cancel(self._save_job)
            except Exception:
                pass
        self._save_job = self.after(AUTO_SAVE_MS, self._on_save_tick)

    def _on_save_tick(self):
        self._save_job = None
        self._save_progress()
        self._update_labels()

    def _save_progress(self, frac: float | None = None) -> None:
        if self._idx is None:
            return
        if frac is None:
            frac = self._current_frac()
        reader_core.save_progress(self.app.db, self.key, self._idx, frac)

    # ------------------------------------------------------------------ 在线章节抓取
    def _request_chapter(self, idx: int) -> None:
        if self._mode != "online" or not self._raw_chapters:
            return
        if idx in self._cache or idx in self._pending:
            return
        if not (0 <= idx < len(self._raw_chapters)):
            return
        self._pending.add(idx)
        raw = self._raw_chapters[idx]
        source = self._source
        detail = self._detail
        offer = self._offer

        def work():
            ok, payload = False, ""
            try:
                if not self._cancel.is_set():
                    cctx = engine._chapter_ctx(detail, offer, raw)
                    opts = {"proxy": settings_mod.get(self.app.settings, "proxy") or "",
                            "retry_backoff": 0.5}
                    text = engine.fetch_chapter_content(source, raw.url, opts=opts,
                                                        cancel=self._cancel, ctx=cctx)
                    ok, payload = True, text or ""
            except Exception as e:
                ok, payload = False, friendly_error(e)
            if self._alive:
                self.app.post_event({"type": "reader_chapter", "wid": self._wid, "idx": idx,
                                     "ok": ok, "text": payload})

        threading.Thread(target=work, name=f"shuwu-read-{idx}", daemon=True).start()

    def _prefetch(self, idx: int) -> None:
        if self._mode != "online":
            return
        if 0 <= idx < len(self._titles) and idx not in self._cache and idx not in self._pending:
            self._request_chapter(idx)

    def _on_event(self, ev: dict) -> None:
        if not self._alive or ev.get("type") != "reader_chapter" or ev.get("wid") != self._wid:
            return
        try:
            idx = int(ev.get("idx"))
        except Exception:
            return
        self._pending.discard(idx)
        if ev.get("ok"):
            self._cache[idx] = ev.get("text") or ""
            self._trim_cache(keep=idx)
            if idx == self._idx:
                self._err = ""
                self._render_content(self._titles[idx], self._cache[idx])
                self._scroll_to(self._want_frac)
                self._want_frac = 0.0
                self._save_progress()
                self._update_labels()
                self._focus_text()
                self._prefetch(idx + 1)
        else:
            if idx == self._idx:
                self._err = str(ev.get("text") or "加载失败")
                self._render_message(f"本章加载失败\n\n{self._err}\n\n点击下方「重试本章」再试一次。",
                                     error=True)
                self._update_labels()

    def _trim_cache(self, keep: int) -> None:
        try:
            self._cache.move_to_end(keep)
        except Exception:
            pass
        while len(self._cache) > CACHE_LIMIT:
            old, val = self._cache.popitem(last=False)
            if old == keep:
                self._cache[old] = val
                break

    # ------------------------------------------------------------------ 关闭
    def close(self) -> None:
        if not self._alive:
            return
        self._alive = False
        try:
            self._save_progress()
        except Exception:
            pass
        if self._save_job is not None:
            try:
                self.after_cancel(self._save_job)
            except Exception:
                pass
            self._save_job = None
        self._cancel.set()
        try:
            self.app.unregister_listener(self._on_event)
        except Exception:
            pass
        if ReaderWindow._live.get(self.key) is self:
            ReaderWindow._live.pop(self.key, None)
        try:
            self.app.post_event({"type": "read_progress", "key": self.key})
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
