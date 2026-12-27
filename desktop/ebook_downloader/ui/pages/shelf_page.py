"""本地书架页：封面网格、书籍详情、打开/定位/删除、文件校验。"""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import ttk

from ...core import reader as reader_core
from ...core import settings as settings_mod
from .. import dialogs, images, theme
from ..reader import ReaderWindow
from ..theme import C
from ..widgets import (Card, CoverCanvas, Divider, Pill, PlaceholderEntry, ProgressBar,
                       ScrollableFrame, SegmentedControl, bind_all_children, human_size, make_button,
                       truncate)
from .base import BasePage, page_header

SORTS = ["最近下载", "按书名", "按作者", "按大小"]
SORT_LABELS = {"按书名": "书名", "按作者": "作者", "按大小": "大小"}
TILE_W = 176


class _BookTile(Card):
    def __init__(self, page: "ShelfPage", entry: dict, missing: bool):
        super().__init__(page.grid_frame, surface=C["panel"], border=C["border"], radius=14,
                         shadow=True, shadow_alpha=14, cursor="hand2")
        self.page = page
        self.entry = entry
        self.eid = entry["id"]
        self._selected = False
        body = tk.Frame(self, bg=C["panel"])
        body.pack(padx=12, pady=(12, 10), fill="both", expand=True)
        self.body = body

        self.cover = CoverCanvas(body, width=120, height=164, bg=C["panel"])
        self.cover.pack(anchor="center")
        title = entry.get("title") or "未命名"
        self.cover.show_placeholder(title=title)
        url = entry.get("cover_url") or ""
        if url:
            item_id = self.eid

            def on_cover(img, _id=item_id, _cover=self.cover):
                try:
                    if img is not None and _cover.winfo_exists():
                        _cover.show_image(img)
                except Exception:
                    pass

            page.app.request_cover(url, on_cover)

        self.title_lbl = tk.Label(body, text=truncate(title, 22), bg=C["panel"], fg=C["text"],
                                  font=theme.f("body_bold"), anchor="w", justify="left", wraplength=140)
        self.title_lbl.pack(fill="x", pady=(11, 0))
        self.author_lbl = tk.Label(body, text=truncate(entry.get("author") or "未知作者", 12), bg=C["panel"],
                                   fg=C["muted"], font=theme.f("small"), anchor="w")
        self.author_lbl.pack(fill="x", pady=(3, 0))

        meta = tk.Frame(body, bg=C["panel"])
        meta.pack(fill="x", pady=(9, 0))
        fmt = (entry.get("file_format") or "txt").lower()
        fmt_fg, fmt_bg = (C["purple"], C["purple_soft"]) if fmt == "epub" else (C["accent"], C["accent_soft"])
        self.fmt_pill = Pill(meta, fmt.upper(), fg=fmt_fg, bg=fmt_bg, height=20, padx=8)
        self.fmt_pill.pack(side="left")
        if missing:
            self.miss_pill = Pill(meta, "文件缺失", fg=C["danger"], bg=C["danger_soft"], height=20, padx=8)
            self.miss_pill.pack(side="left", padx=(5, 0))
        self.size_lbl = tk.Label(meta, text=human_size(entry.get("file_size") or 0), bg=C["panel"],
                                 fg=C["muted"], font=theme.f("tiny"))
        self.size_lbl.pack(side="right")

        self._paint_widgets = [self, body, self.cover, self.title_lbl, self.author_lbl, meta,
                               self.fmt_pill, self.size_lbl] + (
            [self.miss_pill] if missing else [])
        bind_all_children(self, lambda e, _id=self.eid: page._select(_id))
        for w in [self, body, self.cover, self.title_lbl, self.author_lbl, meta, self.fmt_pill,
                  self.size_lbl]:
            # 双击封面卡片：直接在应用内阅读（「打开电子书」按钮仍可用系统默认程序打开）
            w.bind("<Double-1>", lambda e, _id=self.eid: page._read_id(_id), add="+")

    def set_selected(self, selected: bool):
        if selected == self._selected:
            return
        self._selected = selected
        self.set_border(C["accent"] if selected else C["border"], 2 if selected else 1)


class ShelfPage(BasePage):
    def build(self) -> None:
        self._all: list[dict] = []
        self._visible: list[dict] = []
        self._missing: set[str] = set()
        self.selected_id: str | None = None
        self._tiles: dict[str, _BookTile] = {}
        self._cols = 0
        self._sig = None
        self._layout_job = None

        _h, right, self.subtitle = page_header(
            self, "我的书架", "下载完成的电子书会保存在这里，可直接打开阅读或管理文件。")
        make_button(right, "打开下载目录", self._open_download_dir, kind="secondary", small=True, icon="folder").pack(side="right")

        # ---------------- 筛选栏 ----------------
        toolbar = Card(self, radius=14)
        toolbar.pack(fill="x", padx=32, pady=(0, 14))
        tb = tk.Frame(toolbar, bg=C["panel"])
        tb.pack(fill="x", padx=14, pady=10)
        self._f_icon = images.icon_photo("search", C["muted"], 17)
        tk.Label(tb, image=self._f_icon, bg=C["panel"], bd=0).pack(side="left", padx=(2, 6))
        self.filter = PlaceholderEntry(tb, placeholder="筛选书名 / 作者…", font=theme.f("small"), width=28)
        self.filter.pack(side="left", ipady=4)
        self.filter.bind("<KeyRelease>", lambda e: self._apply_filter())
        self.sort_box = SegmentedControl(tb, SORTS, labels=SORT_LABELS, height=30, bg=C["panel"],
                                         command=lambda _v=None: self._apply_filter())
        self.sort_box.set(SORTS[0])
        self.sort_box.pack(side="right")
        self.count_lbl = tk.Label(tb, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"))
        self.count_lbl.pack(side="right", padx=(0, 14))

        # ---------------- 主体 ----------------
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=32, pady=(0, 26))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=0, minsize=328)

        left = Card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        self.list_box = tk.Frame(left, bg=C["panel"])
        self.list_box.pack(fill="both", expand=True)
        self.scroll = ScrollableFrame(self.list_box, bg=C["panel"], scrollbar_style="Panel.Vertical.TScrollbar")
        self.scroll.pack(fill="both", expand=True, padx=(6, 2), pady=(6, 4))
        self.grid_frame = self.scroll.inner
        self.grid_frame.bind("<Configure>", self._on_grid_configure, add="+")
        self.scroll.canvas.bind("<Configure>", lambda e: self._schedule_layout(), add="+")

        self.empty_box = tk.Frame(self.list_box, bg=C["panel"])
        self._empty_icon = images.badge_photo("open_book", C["accent"], C["accent_soft"], 64, 28)
        tk.Label(self.empty_box, image=self._empty_icon, bg=C["panel"], bd=0).pack(pady=(0, 10))
        self.empty_label = tk.Label(self.empty_box, text="", bg=C["panel"], fg=C["muted"],
                                    font=theme.f("body"), justify="center")
        self.empty_label.pack()
        self.empty_btn = make_button(self.empty_box, "去搜索好书", lambda: self.app.show_page("search"),
                                     kind="accent", small=True)

        # ---------------- 右侧详情 ----------------
        self.detail_card = Card(body)
        self.detail_card.grid(row=0, column=1, sticky="nsew")
        self.detail_box = tk.Frame(self.detail_card, bg=C["panel"])
        self.detail_box.pack(fill="both", expand=True)
        # 操作栏固定在底部：先 pack(side="bottom")，窗口再矮、内容再长也不会把按钮挤掉
        self.detail_actions = tk.Frame(self.detail_box, bg=C["panel"])
        self.detail_actions.pack(side="bottom", fill="x", padx=20, pady=(10, 16))
        self.detail_actions.grid_columnconfigure(0, weight=1)
        self.detail_actions.grid_columnconfigure(1, weight=1)
        # 2×2：在线阅读（应用内阅读）/ 系统打开，文件夹 / 删除
        self.btn_read = make_button(self.detail_actions, "在线阅读", self._read_selected,
                                    kind="accent", small=True)
        self.btn_read.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.btn_open = make_button(self.detail_actions, "打开电子书", self._open_selected,
                                    kind="secondary", small=True)
        self.btn_open.grid(row=0, column=1, sticky="ew")
        self.btn_reveal = make_button(self.detail_actions, "文件夹", self._reveal_selected,
                                      kind="secondary", small=True)
        self.btn_reveal.grid(row=1, column=0, sticky="ew", padx=(0, 6), pady=(6, 0))
        self.btn_del = make_button(self.detail_actions, "删除", self._delete_selected,
                                   kind="danger", small=True)
        self.btn_del.grid(row=1, column=1, sticky="ew", pady=(6, 0))
        # 上部内容放进滚动区：书名 / 简介 / 路径再长也只是滚动，不会顶掉按钮
        self.detail_scroll = ScrollableFrame(self.detail_box, bg=C["panel"],
                                             scrollbar_style="Panel.Vertical.TScrollbar")
        self.detail_scroll.pack(fill="both", expand=True, padx=(20, 6), pady=(16, 0))
        self.detail_box_inner = self.detail_scroll.inner
        self._render_detail()
        self.refresh()

    # ------------------------------------------------------------------ 数据
    def on_show(self) -> None:
        self.refresh()

    def on_event(self, ev: dict) -> None:
        if ev.get("type") in ("task_done", "task_removed", "task_update"):
            if self.winfo_ismapped():
                self.refresh()
        elif ev.get("type") == "read_progress":
            # 阅读窗口关闭 / 切章后刷新右侧详情里的阅读进度
            if self.winfo_ismapped():
                self._render_detail()

    def refresh(self) -> None:
        try:
            self._all = self.db.list_shelf()
        except Exception:
            self._all = []
        self._missing = set()
        for e in self._all:
            p = e.get("file_path") or ""
            if not p or not os.path.exists(p):
                self._missing.add(e["id"])
        self._apply_filter()
        self._update_subtitle()

    def _update_subtitle(self) -> None:
        total_size = sum(int(e.get("file_size") or 0) for e in self._all)
        missing = len(self._missing)
        txt = f"共 {len(self._all)} 本 · 占用 {human_size(total_size)} · 下载目录：{truncate(settings_mod.download_dir(self.settings), 60)}"
        if missing:
            txt += f" · ⚠ {missing} 个文件缺失"
        self.subtitle.configure(text=txt)

    def _apply_filter(self) -> None:
        kw = self.filter.value().lower()
        items = [e for e in self._all if not kw or kw in (e.get("title") or "").lower()
                 or kw in (e.get("author") or "").lower()]
        mode = self.sort_box.get()
        if mode == "按书名":
            items.sort(key=lambda e: e.get("title") or "")
        elif mode == "按作者":
            items.sort(key=lambda e: (e.get("author") or "", e.get("title") or ""))
        elif mode.startswith("按大小"):
            items.sort(key=lambda e: -int(e.get("file_size") or 0))
        self._visible = items
        if self.selected_id and self.selected_id not in {e["id"] for e in items}:
            self.selected_id = None
        if not self.selected_id and items:
            self.selected_id = items[0]["id"]
        self._render_grid()
        self._render_detail()

    # ------------------------------------------------------------------ 网格
    def _on_grid_configure(self, _e=None):
        self._schedule_layout()

    def _schedule_layout(self):
        if self._layout_job is not None:
            try:
                self.after_cancel(self._layout_job)
            except Exception:
                pass
        self._layout_job = self.after(60, self._layout_now)

    def _layout_now(self, force: bool = False):
        self._layout_job = None
        if not self.winfo_exists():
            return
        w = max(self.scroll.canvas.winfo_width(), 1)
        cols = max(1, (w - 12) // TILE_W)
        if not force and cols == self._cols and self._tiles:
            return
        self._cols = cols
        for c in range(cols):
            self.grid_frame.grid_columnconfigure(c, weight=1, uniform="tile")
        i = 0
        for e in self._visible:
            tile = self._tiles.get(e["id"])
            if tile is None:
                continue
            tile.grid(row=i // cols, column=i % cols, padx=4, pady=4, sticky="n")
            i += 1
        # 清掉多余额度列
        for c in range(cols, 12):
            try:
                self.grid_frame.grid_columnconfigure(c, weight=0)
            except Exception:
                pass
        try:
            self.scroll.canvas.configure(scrollregion=self.scroll.canvas.bbox("all"))
        except Exception:
            pass

    def _render_grid(self):
        sig = [(e["id"], e.get("updated_at"), e.get("file_size"), e["id"] in self._missing)
               for e in self._visible]
        if sig != self._sig:
            self._sig = sig
            for w in self.grid_frame.winfo_children():
                w.destroy()
            self._tiles = {}
            for e in self._visible:
                tile = _BookTile(self, e, e["id"] in self._missing)
                self._tiles[e["id"]] = tile
            self._cols = 0
            self._layout_now(force=True)
            self.scroll.scroll_to_top()
        for eid, tile in self._tiles.items():
            tile.set_selected(eid == self.selected_id)
        # 数量与空状态
        self.count_lbl.configure(text=f"显示 {len(self._visible)} / {len(self._all)} 本")
        if not self._all:
            self._show_empty(True, "书架还是空的\n在搜索页找到喜欢的书，下载完成后就会出现在这里～", True)
        elif not self._visible:
            self._show_empty(True, f"没有匹配「{self.filter.value()}」的电子书", False)
        else:
            self._show_empty(False)

    def _show_empty(self, show: bool, text: str = "", with_btn: bool = False):
        if show:
            self.empty_label.configure(text=text)
            self.empty_box.place(relx=0.5, rely=0.46, anchor="center")
            if with_btn:
                self.empty_btn.pack(pady=(14, 0))
            else:
                self.empty_btn.pack_forget()
            self.empty_box.lift()
        else:
            self.empty_box.place_forget()

    # ------------------------------------------------------------------ 选择
    def _select(self, eid: str):
        if eid not in self._tiles:
            return
        if eid == self.selected_id:
            return
        self.selected_id = eid
        for k, tile in self._tiles.items():
            tile.set_selected(k == eid)
        self._render_detail()

    def _open_id(self, eid: str):
        self._select(eid)
        self._open_selected()

    def _current(self) -> dict | None:
        if not self.selected_id:
            return None
        for e in self._all:
            if e["id"] == self.selected_id:
                return e
        return None

    # ------------------------------------------------------------------ 右侧详情
    def _set_actions(self, e: dict | None) -> None:
        """根据当前选中项更新底部操作按钮：无选中或文件缺失时禁用「在线阅读」。"""
        if e is None:
            self.btn_read.configure(state="disabled")
            self.btn_open.configure(state="disabled")
            self.btn_reveal.configure(state="disabled")
            self.btn_del.configure(state="disabled")
            return
        missing = e["id"] in self._missing
        self.btn_read.configure(state=("disabled" if missing else "normal"))
        self.btn_open.configure(state="normal", kind="secondary")
        self.btn_reveal.configure(state="normal")
        self.btn_del.configure(state="normal")

    def _render_detail(self) -> None:
        box = self.detail_box_inner
        for w in box.winfo_children():
            w.destroy()
        self.detail_scroll.scroll_to_top()
        e = self._current()
        self._set_actions(e)
        if e is None:
            icon = images.icon_photo("shelf", "#B9C3D8", 40)
            self._d_icon = icon
            tk.Label(box, image=icon, bg=C["panel"], bd=0).pack(pady=(70, 10))
            tk.Label(box, text="选择一本书查看详情", bg=C["panel"], fg=C["text_soft"],
                     font=theme.f("body_bold")).pack()
            tk.Label(box, text="这里会显示封面、文件位置，\n并可以直接打开或删除。", bg=C["panel"],
                     fg=C["muted"], font=theme.f("small"), justify="center").pack(pady=(8, 0))
            return
        missing = e["id"] in self._missing
        cover_wrap = tk.Frame(box, bg=C["panel"])
        cover_wrap.pack(anchor="center")
        self._cover = CoverCanvas(cover_wrap, width=116, height=160, bg=C["panel"])
        self._cover.pack()
        self._cover.show_placeholder(title=(e.get("title") or "书"))
        url = e.get("cover_url") or ""
        if url:
            item_id = e["id"]

            def on_cover(img, _id=item_id, _cover=self._cover):
                try:
                    if img is not None and self.selected_id == _id and _cover.winfo_exists():
                        _cover.show_image(img)
                except Exception:
                    pass

            self.app.request_cover(url, on_cover)

        tk.Label(box, text=e.get("title") or "未命名", bg=C["panel"], fg=C["text"],
                 font=theme.f("h1"), wraplength=250, justify="center").pack(pady=(12, 3))
        tk.Label(box, text=f"作者：{e.get('author') or '未知作者'}", bg=C["panel"], fg=C["muted"],
                 font=theme.f("small")).pack()

        pills = tk.Frame(box, bg=C["panel"])
        pills.pack(pady=(10, 0))
        fmt = (e.get("file_format") or "txt").lower()
        Pill(pills, f"{fmt.upper()} 电子书", fg=(C["purple"] if fmt == "epub" else C["accent"]),
             bg=(C["purple_soft"] if fmt == "epub" else C["accent_soft"])).pack(side="left")
        if missing:
            Pill(pills, "文件缺失", fg=C["danger"], bg=C["danger_soft"]).pack(side="left", padx=(6, 0))
        else:
            Pill(pills, "可离线阅读", fg=C["success"], bg=C["success_soft"]).pack(side="left", padx=(6, 0))

        Divider(box).pack(fill="x", pady=(12, 10))

        grid = tk.Frame(box, bg=C["panel"])
        grid.pack(fill="x")
        grid.grid_columnconfigure(1, weight=1)
        prog = reader_core.get_progress(self.db, reader_core.book_key(
            e.get("source_id") or "", e.get("book_url") or "", e.get("id") or "", e.get("title") or ""))
        total_ch = int(e.get("chapter_count") or 0)
        if prog.get("chapter") or prog.get("frac"):
            read_txt = f"第 {int(prog['chapter']) + 1} 章"
            if total_ch:
                pct = min(100.0, (int(prog["chapter"]) + float(prog.get("frac") or 0.0)) / total_ch * 100.0)
                read_txt += f" / {total_ch} 章 · {pct:.0f}%"
        else:
            read_txt = "尚未开始"
        rows = [
            ("阅读进度", read_txt),
            ("大小", f"{human_size(e.get('file_size') or 0)} · {e.get('chapter_count') or 0} 章"),
            ("字数", f"约 {int(e.get('word_count') or 0):,} 字" if e.get("word_count") else "—"),
            ("来源", truncate(e.get("source_name") or "未知", 20)),
            ("下载时间", e.get("updated_at") or "—"),
        ]
        for i, (k, v) in enumerate(rows):
            ridx = i if i == 0 else i + 1
            tk.Label(grid, text=k, bg=C["panel"], fg=C["muted"], font=theme.f("small"), anchor="w").grid(
                row=ridx, column=0, sticky="nw", pady=3, padx=(0, 12))
            tk.Label(grid, text=v, bg=C["panel"], fg=C["text_soft"], font=theme.f("small"), anchor="w",
                     justify="left", wraplength=196).grid(row=ridx, column=1, sticky="w", pady=3)
        # 阅读进度细条（紧贴阅读进度值下方）
        rfrac = 0.0
        if prog.get("chapter") or prog.get("frac"):
            rfrac = min(1.0, (int(prog["chapter"]) + float(prog.get("frac") or 0.0)) / max(1, total_ch))
        pb = ProgressBar(grid, height=5, bg=C["panel"], width=160)
        pb.set(rfrac, gradient=(C["accent"], C["accent_2"]))
        pb.grid(row=1, column=1, sticky="ew", pady=(2, 4))
        grid.grid_columnconfigure(1, weight=1)

        path = e.get("file_path") or ""
        tk.Label(box, text="文件位置", bg=C["panel"], fg=C["muted"], font=theme.f("tiny_bold"),
                 anchor="w").pack(fill="x", pady=(12, 4))
        loc = Card(box, surface=C["panel_alt"], border=C["border"], radius=10, shadow=False)
        loc.pack(fill="x")
        tk.Label(loc, text=path or "（无）", bg=C["panel_alt"], fg=C["text_soft"], font=theme.f("tiny"),
                 anchor="w", justify="left", wraplength=240, padx=10, pady=7).pack(fill="x")

        intro = (e.get("intro") or "").strip()
        if intro:
            tk.Label(box, text=truncate(intro, 52), bg=C["panel"], fg=C["muted"], font=theme.f("tiny"),
                     anchor="w", justify="left", wraplength=252).pack(fill="x", pady=(10, 0))

        if missing:
            warn = tk.Frame(box, bg=C["warn_soft"])
            warn.pack(fill="x", pady=(10, 0))
            tk.Label(warn, text="⚠ 文件已不在原位置，可能被移动或删除。可以打开所在文件夹找找，或移除这条记录。",
                     bg=C["warn_soft"], fg=C["warn"], font=theme.f("tiny"), justify="left", wraplength=232,
                     padx=10, pady=8).pack(fill="x")
        # 底部留一点空白，滚到底时不贴按钮栏
        tk.Frame(box, bg=C["panel"], height=14).pack(fill="x")

    # ------------------------------------------------------------------ 操作
    def _open_download_dir(self) -> None:
        d = settings_mod.download_dir(self.settings)
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
        self.app.reveal_path(d)

    def _read_id(self, eid: str):
        self._select(eid)
        self._read_selected()

    def _read_selected(self) -> None:
        """在应用内阅读选中的电子书（本地 TXT / EPUB）。"""
        e = self._current()
        if not e:
            return
        if e["id"] in self._missing:
            self.app.toast("电子书文件缺失，无法阅读；可在「文件夹」里找找，或重新下载", "warn")
            return
        ReaderWindow.open_local(self.app, self, e)

    def _open_selected(self) -> None:
        e = self._current()
        if e:
            self.app.open_file(e.get("file_path") or "")

    def _reveal_selected(self) -> None:
        e = self._current()
        if e:
            self.app.reveal_path(e.get("file_path") or "")

    def _delete_selected(self) -> None:
        e = self._current()
        if not e:
            return
        exists = bool(e.get("file_path")) and os.path.exists(e["file_path"])
        msg = f"确定要把《{e.get('title')}》从书架移除吗？"
        if exists:
            msg += "\n文件仍保存在本地，你可以勾选下方选项一并删除。"
        ok, del_file = dialogs.confirm_with_check(
            self, "删除电子书", msg,
            checkbox_text=("同时删除本地文件（删除后不可恢复）" if exists else "同时删除本地文件（文件已不存在）"),
            ok_text="删除", cancel_text="取消", danger=True)
        if not ok:
            return
        try:
            self.db.delete_shelf(e["id"])
        except Exception as ex:
            self.app.toast(f"删除记录失败：{ex}", "error")
            return
        if del_file and exists:
            try:
                os.remove(e["file_path"])
            except Exception as ex:
                self.app.toast(f"记录已删除，但文件删除失败：{ex}", "warn")
                self.selected_id = None
                self.refresh()
                return
        self.selected_id = None
        self.refresh()
        self.app.toast("已从书架移除" + ("，本地文件也已删除" if (del_file and exists) else ""), "success")