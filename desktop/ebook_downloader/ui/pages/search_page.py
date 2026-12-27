"""搜索页：统一搜索、结果去重合并、书源状态与详情入口。"""

from __future__ import annotations

import threading
import time
import tkinter as tk
import traceback
import uuid
from tkinter import ttk

from ...core import settings as settings_mod
from ...core.engine import SearchSession, dedupe_offers
from ...core.errors import friendly_error
from .. import images, theme
from ..theme import C
from ..widgets import (Card, CoverCanvas, Divider, Pill, PlaceholderEntry, RoundButton,
                       ScrollableFrame, SegmentedControl, bind_all_children, make_button,
                       mini_cover, truncate)
from .base import BasePage, page_header

HINTS = ["星海", "山城", "旧书店", "量子"]


class _BannerTextProxy:
    """让横幅上的副标题文字像 Label 一样支持 .configure(text=...)。"""

    def __init__(self, fn):
        self._fn = fn

    def configure(self, **kw):
        if "text" in kw:
            self._fn(kw["text"])


class _ResultRow(tk.Frame):
    """搜索结果列表中的一行：迷你封面 + 书名 + 作者/书源数 + 箭头。"""

    def __init__(self, page: "SearchPage", group: dict):
        self.page = page
        self.group = group
        self.key = group["key"]
        self._selected = False
        self._hover = False
        super().__init__(page.rows_frame, bg=C["panel"], cursor="hand2")
        self.pack(fill="x", padx=10, pady=2)

        self.bar = tk.Frame(self, bg=C["panel"], width=3)
        self.bar.pack(side="left", fill="y", padx=(2, 0))
        self.bar.pack_propagate(False)

        ch = (group.get("title") or "书")[:1]
        self._cover_url = str(group.get("cover_url") or "").strip()
        self._cover_img = mini_cover(ch, 40, 54, 5, title=group.get("title") or "")
        self.cover = tk.Label(self, image=self._cover_img, bg=C["panel"], bd=0, highlightthickness=0)
        self.cover.pack(side="left", padx=(10, 12), pady=8)
        if self._cover_url:
            page.app.request_cover(self._cover_url, self._apply_real_cover)

        self.text = tk.Frame(self, bg=C["panel"])
        self.text.pack(side="left", fill="x", expand=True)
        self.title = tk.Label(self.text, text=truncate(group.get("title") or "未命名", 30),
                              bg=C["panel"], fg=C["text"], font=theme.f("body_bold"), anchor="w")
        self.title.pack(anchor="w")
        n_src = len(group.get("sources") or [])
        sub = f"{group.get('author') or '未知作者'}  ·  {n_src} 个书源"
        self.sub = tk.Label(self.text, text=sub, bg=C["panel"], fg=C["muted"], font=theme.f("small"),
                            anchor="w")
        self.sub.pack(anchor="w", pady=(2, 0))

        self.chev = tk.Label(self, text="›", bg=C["panel"], fg=C["border_strong"],
                             font=("Segoe UI", 15), bd=0)
        self.chev.pack(side="right", padx=(6, 12))

        self._bg_widgets = [self, self.bar, self.cover, self.text, self.title, self.sub, self.chev]
        bind_all_children(self, lambda e: page._select_group(self.key))
        for w in [self] + list(self._desc()):
            try:
                w.bind("<Double-1>", lambda e: page._open_detail_for(self.key), add="+")
            except Exception:
                pass

    def _apply_real_cover(self, img):
        """书源返回封面图时替换占位小封面（无封面或加载失败才用通用占位封面）。"""
        if img is None:
            return
        try:
            if self.winfo_exists():
                ph = images.photo(images.cover_from_pil(img, 40, 54, 5))
                self._cover_img = ph
                self.cover.configure(image=ph)
        except Exception:
            pass

    def _desc(self):
        return [self.cover, self.text, self.title, self.sub, self.chev, self.bar]

    def _apply(self):
        if self._selected:
            bg, bar, tfg, sfg, cfg, chf = C["accent_soft"], C["accent"], C["accent"], C["text_soft"], \
                C["accent"], C["accent"]
        elif self._hover:
            bg, bar, tfg, sfg, cfg, chf = C["hover"], C["border_strong"], C["text"], C["muted"], \
                C["border_strong"], C["muted"]
        else:
            bg, bar, tfg, sfg, cfg, chf = C["panel"], C["panel"], C["text"], C["muted"], \
                C["border_strong"], C["muted"]
        for w in self._bg_widgets:
            try:
                w.configure(bg=bg)
            except Exception:
                pass
        try:
            self.bar.configure(bg=bar)
            self.title.configure(fg=tfg)
            self.sub.configure(fg=sfg)
            self.chev.configure(fg=chf)
        except Exception:
            pass

    def set_selected(self, selected: bool):
        if selected != self._selected:
            self._selected = selected
            self._apply()

    def set_hover(self, hover: bool):
        if hover != self._hover:
            self._hover = hover
            self._apply()
        if hover and not self._selected:
            try:
                self.chev.configure(fg=C["muted"])
            except Exception:
                pass

    def bind_hover(self):
        for w in [self] + list(self._desc()):
            w.bind("<Enter>", lambda e: self.set_hover(True), add="+")
            w.bind("<Leave>", lambda e: self.set_hover(False), add="+")


class SearchPage(BasePage):
    def build(self) -> None:
        self.session: SearchSession | None = None
        self.session_id = ""
        self.keyword = ""
        self.searching = False
        self.result_offers: list = []
        self.groups: list[dict] = []
        self.source_status: dict[str, dict] = {}
        self.selected_key: str | None = None
        self.selected_offer_idx = 0
        self._rows: dict[str, _ResultRow] = {}
        self._row_limit = 60
        self._search_t0 = 0.0
        self._search_total = 0
        self._search_active = 0
        self._last_elapsed = 0.0
        self._flush_job = None
        self._dirty_status = False
        self._dirty_tree = False

        # ---------------- 顶部渐变横幅 ----------------
        self._banner_sub_text = "同时搜索所有已启用的书源，自动按「书名 + 作者」合并重复结果"
        self._banner_img = None
        self._banner_photo = None
        self._banner_job = None
        self.banner_canvas = tk.Canvas(self, height=124, bg=C["bg"], highlightthickness=0, bd=0)
        self.banner_canvas.pack(fill="x", padx=32, pady=(22, 16))
        self.banner_canvas.bind("<Configure>", self._schedule_banner)
        self.subtitle = _BannerTextProxy(self._set_banner_subtitle)

        # ---------------- 搜索卡片 ----------------
        bar_card = Card(self, radius=18)
        bar_card.pack(fill="x", padx=32, pady=(0, 16))
        bar_in = tk.Frame(bar_card, bg=C["panel"])
        bar_in.pack(fill="x", padx=16, pady=(14, 10))

        field = Card(bar_in, surface=C["panel_alt"], border=C["border"], radius=14, shadow=False)
        field.pack(fill="x")
        self._search_icon = images.icon_photo("search", C["accent"], 20)
        tk.Label(field, image=self._search_icon, bg=C["panel_alt"], bd=0).pack(side="left", padx=(14, 8))
        self.entry = PlaceholderEntry(field, placeholder="输入书名、作者或关键词，按 Enter 搜索…",
                                      font=theme.f("entry_lg"), bg=C["panel_alt"])
        self.entry.pack(side="left", fill="x", expand=True, ipady=10)
        self.entry.bind("<Return>", lambda e: self._do_search())
        self.search_btn = make_button(field, "搜索", lambda: self._do_search(), kind="accent", width=114, icon="search")
        self.search_btn.pack(side="right", padx=(8, 8), pady=6)

        hint_row = tk.Frame(bar_card, bg=C["panel"])
        hint_row.pack(fill="x", padx=20, pady=(0, 12))
        tk.Label(hint_row, text="热门搜索", bg=C["panel"], fg=C["muted"], font=theme.f("small")).pack(side="left")
        for kw in HINTS:
            chip = RoundButton(hint_row, text=kw, command=lambda k=kw: self._hint_search(k), kind="chip",
                               small=True)
            chip.pack(side="left", padx=(8, 0))

        # ---------------- 主体：左结果 / 右状态 + 预览 ----------------
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=32, pady=(0, 26))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=3, minsize=400, uniform="search")
        body.grid_columnconfigure(1, weight=2, minsize=296, uniform="search")

        left = Card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        lh = tk.Frame(left, bg=C["panel"])
        lh.pack(fill="x", padx=18, pady=(14, 10))
        tk.Label(lh, text="搜索结果", bg=C["panel"], fg=C["text"], font=theme.f("h3")).pack(side="left")
        self.count_lbl = tk.Label(lh, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"))
        self.count_lbl.pack(side="left", padx=(10, 0))
        self.sort_box = SegmentedControl(lh, ["综合排序", "最多书源", "按书名"], height=28,
                                         command=lambda _v=None: self._render_tree(), bg=C["panel"])
        self.sort_box.set("综合排序")
        self.sort_box.pack(side="right")
        Divider(left).pack(fill="x")

        self.list_box = tk.Frame(left, bg=C["panel"])
        self.list_box.pack(fill="both", expand=True)
        self.results_wrap = ScrollableFrame(self.list_box, bg=C["panel"],
                                            scrollbar_style="Panel.Vertical.TScrollbar")
        self.results_wrap.pack(fill="both", expand=True, pady=(4, 6))
        self.rows_frame = self.results_wrap.inner

        self.empty_box = tk.Frame(self.list_box, bg=C["panel"])
        self._empty_icon = images.badge_photo("open_book", C["accent"], C["accent_soft"], 64, 28)
        tk.Label(self.empty_box, image=self._empty_icon, bg=C["panel"], bd=0).pack(pady=(0, 14))
        self.empty_label = tk.Label(self.empty_box, text="", bg=C["panel"], fg=C["muted"],
                                    font=theme.f("body"), justify="center", pady=2)
        self.empty_label.pack()
        self._show_empty(True, "输入关键词开始搜索吧～\n也可以点上面的示例词快速体验")

        # ---------------- 右栏 ----------------
        right_col = tk.Frame(body, bg=C["bg"])
        right_col.grid(row=0, column=1, sticky="nsew")
        right_col.grid_columnconfigure(0, weight=1)
        right_col.grid_rowconfigure(1, weight=1)
        right_col.bind("<Configure>", self._on_right_col_resize, add="+")
        self._right_col = right_col

        status_card = Card(right_col)
        status_card.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        rh = tk.Frame(status_card, bg=C["panel"])
        rh.pack(fill="x", padx=18, pady=(13, 8))
        tk.Label(rh, text="书源状态", bg=C["panel"], fg=C["text"], font=theme.f("h3")).pack(side="left")
        self.status_hint = tk.Label(rh, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"))
        self.status_hint.pack(side="right")
        # 状态区放进封顶高度的滚动区：启用了上百个书源时也不会把下方「书籍预览 + 获取详情与目录」
        # 那张卡片挤出可视范围（内容少时自动收缩到实际高度）
        self.status_scroll = ScrollableFrame(status_card, bg=C["panel"],
                                             scrollbar_style="Panel.Vertical.TScrollbar",
                                             max_height=188)
        self.status_scroll.pack(fill="x", padx=18, pady=(0, 8))
        self.status_box = tk.Frame(self.status_scroll.inner, bg=C["panel"])
        self.status_box.pack(fill="x", pady=(0, 2))
        self.error_box = tk.Frame(self.status_scroll.inner, bg=C["panel"])
        self.error_box.pack(fill="x", pady=(0, 4))

        right = Card(right_col)
        right.grid(row=1, column=0, sticky="nsew")
        self.preview = tk.Frame(right, bg=C["panel"])
        self.preview.pack(fill="both", expand=True, padx=18, pady=14)

        # 底部操作区固定在预览面板底部：先 pack(side="bottom")，窗口变矮/简介变长都不会把按钮挤掉
        self.preview_bar = tk.Frame(self.preview, bg=C["panel"])
        self.preview_bar.pack(side="bottom", fill="x", pady=(10, 0))
        tk.Label(self.preview_bar, text="双击左侧结果也可以直接打开详情", bg=C["panel"], fg=C["muted"],
                 font=theme.f("tiny")).pack(side="bottom", pady=(6, 0))
        self.detail_btn = make_button(self.preview_bar, "获取详情与目录  →", self._open_detail, kind="accent")
        self.detail_btn.pack(fill="x")
        # 上半部分可滚动：简介长 / 书源多时只滚动内容
        self.preview_scroll = ScrollableFrame(self.preview, bg=C["panel"],
                                              scrollbar_style="Panel.Vertical.TScrollbar")
        self.preview_scroll.pack(fill="both", expand=True)
        self.preview_inner = self.preview_scroll.inner

        self._render_status()
        self._render_preview()

    # ------------------------------------------------------------------ 横幅绘制
    def _set_banner_subtitle(self, text: str):
        self._banner_sub_text = str(text or "")
        self._schedule_banner()

    def _schedule_banner(self, _e=None):
        if self._banner_job is not None:
            try:
                self.after_cancel(self._banner_job)
            except Exception:
                pass
        self._banner_job = self.after(25, self._draw_banner)

    def _draw_banner(self):
        self._banner_job = None
        try:
            cv = self.banner_canvas
            w, h = cv.winfo_width(), cv.winfo_height()
            if w < 20 or h < 20:
                return
            img = images.banner_background(w, h, radius=20, bg=C["bg"]).convert("RGB")
            d = images.ImageDraw.Draw(img)
            ft_title = images.kai_font(34)
            ft_sub = images.pil_font(14, bold=False)
            d.text((32, 24), "发现好书", font=ft_title, fill=(248, 241, 226))
            sub = self._banner_sub_text if len(self._banner_sub_text) <= 58 else self._banner_sub_text[:57] + "…"
            d.text((33, 82), sub, font=ft_sub, fill=(216, 203, 179))
            self._banner_photo = images.photo(img)
            cv.delete("all")
            cv.create_image(0, 0, anchor="nw", image=self._banner_photo)
        except Exception:
            pass

    # ------------------------------------------------------------------ 展示辅助
    def _update_subtitle(self):
        try:
            _total, enabled_n = self.db.count_sources()
        except Exception:
            enabled_n = 0
        try:
            cooling = self.app.health.cooling_count()
        except Exception:
            cooling = 0
        txt = f"已启用 {enabled_n} 个书源"
        if cooling:
            txt += f"（其中 {cooling} 个异常冷却中）"
        txt += " · 同时搜索并自动按「书名 + 作者」合并重复结果"
        self.subtitle.configure(text=txt)

    def on_show(self) -> None:
        self._update_subtitle()

    def _show_empty(self, show: bool, text: str | None = None):
        if text is not None:
            self.empty_label.configure(text=text)
        if show:
            self.empty_box.place(relx=0.5, rely=0.46, anchor="center")
            self.empty_box.lift()
        else:
            self.empty_box.place_forget()

    def _hint_search(self, kw: str):
        self.entry.set_value(kw)
        self._do_search(kw)

    # ------------------------------------------------------------------ 搜索
    def _do_search(self, kw: str | None = None):
        keyword = (kw if kw is not None else self.entry.value()).strip()
        if not keyword:
            self.app.toast("先输入书名、作者或关键词哦～", "warn")
            self.entry.focus_set()
            return
        if self.entry.value() != keyword:
            self.entry.set_value(keyword)
        sources = self.db.list_enabled_specs()   # 只取已启用书源的 spec（几千个书源时也不慢）
        if not sources:
            self.app.toast("还没有启用的书源，先去「书源」页启用或导入一个吧", "warn")
            return
        if self.session is not None:
            self.session.cancel()
        self.session_id = uuid.uuid4().hex[:10]
        self.keyword = keyword
        self.result_offers = []
        self.groups = []
        self.selected_key = None
        self.selected_offer_idx = 0
        self._auto_key = None       # 流式搜索时自动选中的项（用户没点选过）
        self._row_limit = 60
        self.searching = True
        self._search_t0 = time.monotonic()
        self._search_total = len(sources)
        self._search_active = 0
        self._last_elapsed = 0.0
        self.source_status = {s.get("id", ""): {"name": s.get("name", ""), "state": "searching",
                                                "text": "搜索中…", "color": C["accent"], "ms": 0}
                              for s in sources}
        self._render_status()
        self._render_tree()
        self._render_preview()
        self._show_empty(True, f"正在搜索 {len(sources)} 个书源…")
        self.count_lbl.configure(text=f"正在搜索 {len(sources)} 个书源…")
        self.search_btn.configure(state="disabled", text="搜索中…")
        opts = {"proxy": settings_mod.get(self.settings, "proxy") or "",
                "retry_backoff": float(settings_mod.get(self.settings, "retry_backoff"))}
        sess = SearchSession(
            keyword, sources, opts=opts, health=self.app.health,
            max_workers=int(settings_mod.get(self.settings, "search_workers")),
            limit=int(settings_mod.get(self.settings, "search_limit")),
            deadline=float(settings_mod.get(self.settings, "search_deadline") or 0),
            events=self.app.events_queue.put, session_id=self.session_id)
        self.session = sess
        threading.Thread(target=sess.run, name="shuwu-search-session", daemon=True).start()

    def on_event(self, ev: dict):
        if ev.get("type") != "search_event" or ev.get("session_id") != self.session_id:
            return
        kind = ev.get("kind")
        if kind == "started":
            self._search_active = int(ev.get("active", 0))
            for sid, st in self.source_status.items():
                if st["state"] == "searching":
                    st["text"] = "等待中…"
            self._schedule_flush(status=True, tree=False)
        elif kind == "source_done":
            sid = ev.get("source_id", "")
            st = self.source_status.get(sid)
            if st is not None:
                if ev.get("ok"):
                    cnt = int(ev.get("count", 0))
                    st["state"] = "ok"
                    st["ms"] = int(round(float(ev.get("elapsed", 0)) * 1000))
                    st["text"] = f"{cnt} 条 · {st['ms']} ms"
                    st["color"] = C["success"] if cnt else C["muted"]
                elif ev.get("skipped"):
                    st["state"] = "skipped"
                    st["text"] = truncate(ev.get("error", "已跳过"), 16)
                    st["color"] = C["warn"]
                else:
                    st["state"] = "error"
                    st["error"] = ev.get("error", "搜索失败")
                    st["ms"] = int(round(float(ev.get("elapsed", 0)) * 1000))
                    st["text"] = f"失败 · {st['ms']} ms"
                    st["color"] = C["danger"]
            offers = ev.get("offers") or []
            if offers:
                self.result_offers.extend(offers)
                self._regroup()
                self._schedule_flush(status=True, tree=True)
            else:
                self._schedule_flush(status=True, tree=False)
        elif kind == "done":
            self.searching = False
            self._last_elapsed = float(ev.get("elapsed", 0))
            self._search_t0 = 0.0
            try:
                self.search_btn.configure(state="normal", text="搜 索")
            except Exception:
                pass
            self._flush_now()

    def _schedule_flush(self, *, status: bool = True, tree: bool = False):
        """合并刷新：大量书源并发返回时只打脏标记，由主窗口节拍（on_tick）统一刷新。"""
        if status:
            self._dirty_status = True
        if tree:
            self._dirty_tree = True

    def on_tick(self) -> None:
        if self._dirty_status or self._dirty_tree:
            self._flush_now()

    def _flush_now(self):
        if self._dirty_status:
            self._dirty_status = False
            self._render_status()
        if self._dirty_tree:
            self._dirty_tree = False
            self._render_tree()
        if not self.searching:
            self._auto_reselect_top()
            self._update_summary()

    def _update_summary(self):
        if not self.searching:
            n_offer = len(self.result_offers)
            if self.groups:
                self.count_lbl.configure(
                    text=f"找到 {len(self.groups)} 本书 · {n_offer} 条结果 · 用时 {self._last_elapsed:.2f}s")
            else:
                self.count_lbl.configure(text=f"用时 {self._last_elapsed:.2f}s")

    def _regroup(self):
        self.groups = dedupe_offers(self.result_offers, self.keyword)

    def _sorted_groups(self):
        mode = self.sort_box.get() if hasattr(self, "sort_box") else "综合排序"
        gs = list(self.groups)
        if mode == "最多书源":
            gs.sort(key=lambda g: (-len(g["offers"]), -g["score"], g["title"]))
        elif mode == "按书名":
            gs.sort(key=lambda g: g["title"])
        return gs

    # ------------------------------------------------------------------ 渲染：结果列表
    def _render_tree(self):
        selected = self.selected_key
        try:
            pos = self.results_wrap.canvas.yview()[0]
        except Exception:
            pos = 0.0
        for w in self.rows_frame.winfo_children():
            w.destroy()
        self._rows = {}
        groups = self._sorted_groups()
        shown = groups[:self._row_limit]
        for g in shown:
            row = _ResultRow(self, g)
            row.bind_hover()
            self._rows[g["key"]] = row
        if len(groups) > len(shown):
            # 结果很多时只渲染前 N 本，避免一次创建上千行拖慢界面
            foot = tk.Frame(self.rows_frame, bg=C["panel"])
            foot.pack(fill="x", padx=8, pady=(4, 10))
            tk.Label(foot, text=f"已显示前 {len(shown)} 本，共 {len(groups)} 本",
                     bg=C["panel"], fg=C["muted"], font=theme.f("small")).pack(side="left")
            make_button(foot, "显示更多…", self._show_more_rows, kind="secondary", small=True).pack(side="right")
        if selected and selected in self._rows:
            pass
        elif groups and not selected:
            self.selected_key = groups[0]["key"]
            self.selected_offer_idx = 0
            self._auto_key = self.selected_key
        for k, row in self._rows.items():
            row.set_selected(k == self.selected_key)
        try:
            self.results_wrap.canvas.update_idletasks()
            self.results_wrap.canvas.configure(scrollregion=self.results_wrap.canvas.bbox("all"))
            self.results_wrap.canvas.yview_moveto(pos)
        except Exception:
            pass
        # 空状态
        if self.groups:
            self._show_empty(False)
        elif not self.searching:
            if self._search_has_errors():
                self._show_empty(True, "没有找到相关书籍\n部分书源搜索失败，详情见右侧「书源状态」")
            else:
                self._show_empty(True, f"没有找到与「{self.keyword}」相关的书籍\n换个关键词，或检查书源是否可用")
        self._update_summary()
        self._render_preview()

    def _show_more_rows(self):
        self._row_limit += 60
        self._render_tree()

    def _auto_reselect_top(self):
        """搜索完成后：当前选中的若还是流式阶段的自动选择，改选综合排序第一的结果。"""
        if not self._auto_key:
            return
        gs = self._sorted_groups()
        if not gs:
            return
        top = gs[0]["key"]
        if top == self.selected_key:
            self._auto_key = None
            return
        self.selected_key = top
        self.selected_offer_idx = 0
        for k, row in self._rows.items():
            row.set_selected(k == top)
        try:
            if top in self._rows:
                self.results_wrap.canvas.yview_moveto(0.0)
        except Exception:
            pass
        self._render_preview()

    def _search_has_errors(self) -> bool:
        return any(st.get("state") == "error" for st in self.source_status.values())

    def _select_group(self, key: str):
        self._auto_key = None       # 用户亲手选的，之后不再自动改选
        if key == self.selected_key:
            return
        self.selected_key = key
        self.selected_offer_idx = 0
        for k, row in self._rows.items():
            row.set_selected(k == key)
        self._render_preview()

    # ------------------------------------------------------------------ 渲染：书源状态
    def _render_status(self):
        for w in self.status_box.winfo_children():
            w.destroy()
        for w in self.error_box.winfo_children():
            w.destroy()
        if not self.source_status:
            tk.Label(self.status_box, text="尚未搜索。启用书源后在搜索框输入关键词即可。", bg=C["panel"],
                     fg=C["muted"], font=theme.f("small"), anchor="w", justify="left",
                     wraplength=330).pack(fill="x", pady=4)
            self.status_hint.configure(text="")
            return
        ok_n = sum(1 for s in self.source_status.values() if s["state"] == "ok")
        done_n = sum(1 for s in self.source_status.values() if s["state"] in ("ok", "error", "skipped"))
        total_n = len(self.source_status)
        try:
            elapsed = (time.monotonic() - self._search_t0) if (self.searching and self._search_t0) else self._last_elapsed
        except Exception:
            elapsed = 0
        self.status_hint.configure(
            text=(f"已完成 {done_n}/{total_n} · {elapsed:.1f}s" if self.searching else f"{ok_n}/{total_n} 个书源有响应"))

        items = list(self.source_status.items())
        for sid, st in items[:6]:
            row = tk.Frame(self.status_box, bg=C["panel"])
            row.pack(fill="x", pady=2)
            tk.Label(row, text="●", bg=C["panel"], fg=st["color"], font=theme.f("tiny")).pack(side="left")
            tk.Label(row, text=truncate(st["name"], 15), bg=C["panel"], fg=C["text_soft"],
                     font=theme.f("small"), anchor="w").pack(side="left", padx=(5, 4))
            tk.Label(row, text=st["text"], bg=C["panel"], fg=st["color"], font=theme.f("small"),
                     anchor="e").pack(side="right")
        if len(items) > 6:
            more = len(items) - 6
            tk.Label(self.status_box, text=f"… 另有 {more} 个书源未在此列出", bg=C["panel"], fg=C["muted"],
                     font=theme.f("tiny"), anchor="w").pack(fill="x", padx=(12, 0))

        errors = [(st["name"], st.get("error", "")) for st in self.source_status.values() if st["state"] == "error"]
        if errors:
            box = tk.Frame(self.error_box, bg=C["danger_soft"])
            box.pack(fill="x", pady=(4, 0))
            inner = tk.Frame(box, bg=C["danger_soft"])
            inner.pack(fill="x", padx=10, pady=8)
            tk.Label(inner, text=f"⚠ {len(errors)} 个书源搜索失败（已自动略过，不影响其他书源）",
                     bg=C["danger_soft"], fg=C["danger"], font=theme.f("tiny_bold"), anchor="w").pack(fill="x")
            for name, err in errors[:2]:
                tk.Label(inner, text=f"· {truncate(name, 14)}：{truncate(err, 54)}", bg=C["danger_soft"],
                         fg=C["danger"], font=theme.f("tiny"), anchor="w", justify="left",
                         wraplength=330).pack(fill="x", pady=(3, 0))

    def _on_right_col_resize(self, e=None):
        """右栏变矮时（小窗口/高缩放），状态区高度跟着封顶，把空间让给下方书籍预览与按钮。"""
        try:
            h = int(getattr(e, "height", 0) or self._right_col.winfo_height())
            mh = max(84, min(188, int(h * 0.30)))
            if mh != getattr(self, "_status_max_h", 0):
                self._status_max_h = mh
                self.status_scroll._max_height = mh
                self.status_scroll._on_inner_configure()
        except Exception:
            pass

    # ------------------------------------------------------------------ 渲染：右侧预览
    def _group_by_key(self, key: str | None):
        if not key:
            return None
        for g in self.groups:
            if g["key"] == key:
                return g
        return None

    def _render_preview(self):
        box = self.preview_inner
        for w in box.winfo_children():
            w.destroy()
        self.preview_scroll.scroll_to_top()
        g = self._group_by_key(self.selected_key)
        if g is None:
            self._render_preview_hint()
            return
        self.detail_btn.configure(state="normal")
        offers = g["offers"]
        if self.selected_offer_idx >= len(offers):
            self.selected_offer_idx = 0
        # ---- 顶部：封面 + 元信息 ----
        top = tk.Frame(box, bg=C["panel"])
        top.pack(fill="x")
        cover = CoverCanvas(top, width=104, height=144, bg=C["panel"])
        cover.pack(side="left")
        cover.show_placeholder(title=g["title"] or "书")
        info = tk.Frame(top, bg=C["panel"])
        info.pack(side="left", fill="both", expand=True, padx=(16, 0))
        _pw = self.preview.winfo_width()
        _tw = max(120, (int(_pw) if _pw > 50 else 336) - 36 - 100 - 16 - 24)
        tk.Label(info, text=g["title"], bg=C["panel"], fg=C["text"], font=theme.f("h1"),
                 anchor="w", justify="left", wraplength=_tw).pack(anchor="w")
        tk.Label(info, text=g["author"] or "未知作者", bg=C["panel"], fg=C["muted"],
                 font=theme.f("small"), anchor="w").pack(anchor="w", pady=(5, 0))
        pills = tk.Frame(info, bg=C["panel"])
        pills.pack(anchor="w", pady=(10, 0))
        n_src = len(g["sources"])
        Pill(pills, f"{n_src} 个书源", fg=C["accent"], bg=C["accent_soft"]).pack(side="left")
        # 窄列时（小窗口）只保留一个胶囊，避免第二个胶囊被卡片边缘裁掉
        if _tw >= 170:
            Pill(pills, "已去重合并", fg=C["success"], bg=C["success_soft"]).pack(side="left", padx=(6, 0))
        if g.get("latest"):
            tk.Label(info, text=f"最新：{truncate(g['latest'], 20)}", bg=C["panel"], fg=C["muted"],
                     font=theme.f("tiny"), anchor="w").pack(anchor="w", pady=(10, 0))

        intro = (g.get("intro") or "").strip()
        if intro:
            _iw = int(self.preview.winfo_width() or 336)
            tk.Label(box, text=truncate(intro, 112), bg=C["panel"], fg=C["text_soft"],
                     font=theme.f("small"), anchor="w", justify="left",
                     wraplength=max(180, _iw - 40)).pack(fill="x", pady=(12, 0))

        # ---- 选择书源 ----
        tk.Label(box, text=f"选择书源（{len(offers)} 个结果）", bg=C["panel"], fg=C["text_soft"],
                 font=theme.f("small_bold"), anchor="w").pack(fill="x", pady=(14, 6))
        for i, o in enumerate(offers[:4]):
            sel = (i == self.selected_offer_idx)
            surf = C["accent_soft"] if sel else C["panel_alt"]
            border = C["accent"] if sel else C["border"]
            row = Card(box, surface=surf, border=border, radius=11, shadow=False, cursor="hand2")
            row.pack(fill="x", pady=3)
            inner = tk.Frame(row, bg=surf)
            inner.pack(fill="x", padx=12, pady=8)
            dot = tk.Label(inner, text="●" if sel else "○", bg=surf, fg=C["accent"] if sel else C["muted"],
                           font=theme.f("small"))
            dot.pack(side="left")
            name = tk.Label(inner, text=truncate(o.source_name or o.source_id, 20), bg=surf,
                            fg=C["accent"] if sel else C["text_soft"], font=theme.f("small_bold"), anchor="w")
            name.pack(side="left", padx=(6, 0))
            grp = tk.Label(inner, text=truncate(o.source_group or "", 10), bg=surf, fg=C["muted"],
                           font=theme.f("tiny"))
            grp.pack(side="right")
            for w in (row, inner, dot, name, grp):
                w.bind("<Button-1>", lambda e, idx=i: self._select_offer(idx))
                w.bind("<Double-1>", lambda e, idx=i: self._select_offer(idx, open_detail=True))
        if len(offers) > 4:
            tk.Label(box, text=f"… 另有 {len(offers) - 4} 个来源未显示（可在书源页调整后重试搜索）",
                     bg=C["panel"], fg=C["muted"], font=theme.f("tiny"), anchor="w").pack(fill="x")

        # ---- 封面异步加载 ----
        url = g.get("cover_url") or ""
        if url:
            key = g["key"]

            def on_cover(img, _key=key, _cover=cover):
                try:
                    if img is not None and self.selected_key == _key and _cover.winfo_exists():
                        _cover.show_image(img)
                except Exception:
                    pass

            self.app.request_cover(url, on_cover)

    def _render_preview_hint(self):
        self.detail_btn.configure(state="disabled")
        box = tk.Frame(self.preview_inner, bg=C["panel"])
        box.pack(expand=True, fill="both")
        icon = images.icon_photo("open_book", "#B9C3D8", 40)
        self._hint_icon = icon
        tk.Label(box, image=icon, bg=C["panel"], bd=0).pack(pady=(26, 8))
        tk.Label(box, text="在左侧选择一本书", bg=C["panel"], fg=C["text_soft"], font=theme.f("body_bold")).pack()
        tk.Label(box, text="这里会显示书籍简介、可用书源，\n并可一键获取详情与目录后下载。", bg=C["panel"],
                 fg=C["muted"], font=theme.f("small"), justify="center").pack(pady=(8, 0))

    def _select_offer(self, idx: int, open_detail: bool = False):
        self.selected_offer_idx = idx
        self._render_preview()
        if open_detail:
            self._open_detail()

    # ------------------------------------------------------------------ 打开详情
    def _open_detail_for(self, key: str):
        self._select_group(key)
        self._open_detail()

    def _open_detail(self):
        g = self._group_by_key(self.selected_key)
        if not g or not g.get("offers"):
            return
        idx = min(self.selected_offer_idx, len(g["offers"]) - 1)
        offer = g["offers"][idx]
        row = self.db.get_source(offer.source_id)
        if row is None:
            self.app.toast("这个书源已被删除，换一个来源试试", "warn")
            return
        if not row["enabled"]:
            self.app.toast("该书源当前已停用，仍尝试用它的规则获取详情", "warn")
        from ..book_dialog import BookDetailDialog
        dlg = BookDetailDialog(self.app, self, row["spec"], offer)
        dlg.show()