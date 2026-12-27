"""「番茄找书」页：手机版搜书 + 番茄分类书库 + 个人云端书架同步。

- 搜书：走手机 App 搜索接口（过滤有声书）；输入书籍 ID / 链接 / App 分享短链直接定位；
- 分类书库：浏览番茄官方分类书库（性别/分类/状态/排序/翻页），书名与简介经详情接口还原为无混淆原文；
- 我的书架：登录番茄账号后一键同步你番茄账号里的云端书架与阅读进度，可单本或批量一键下载到本地；
- 每张书卡都支持「一键下载」（后台拉详情与目录后直接进下载队列）与「详情 / 选章」。
"""

from __future__ import annotations

import threading
import traceback
import uuid

import tkinter as tk

from ...core import fanqie_library as FL
from ...core import fanqie_mobile as FM
from ...core.errors import friendly_error
from .. import dialogs, images, theme
from ..theme import C
from ..widgets import (Card, CoverCanvas, Pill, PlaceholderEntry, ScrollableFrame,
                       SegmentedControl, make_button, truncate)
from .base import BasePage, page_header

HOT_KEYWORDS = ["十日终焉", "剑来", "异兽迷城", "我在精神病院学斩神", "仙逆", "斗破苍穹"]

MODES = ["search", "library", "shelf"]
MODE_LABELS = {"search": "关键词搜书", "library": "分类书库", "shelf": "我的番茄书架"}


class _BookCard:
    def __init__(self, page: "FanqieMobilePage", book: dict):
        self.page = page
        self.book = book
        self.bid = book["book_id"]
        self._hover = False

        self.card = Card(page.list_inner, surface=C["panel"], radius=15, shadow=True,
                         shadow_alpha=14, border=C["border"])
        self.card.pack(fill="x", pady=(0, 12), padx=2)
        inner = tk.Frame(self.card, bg=C["panel"])
        inner.pack(fill="x", padx=18, pady=(14, 16))
        inner.grid_columnconfigure(1, weight=1)
        self.inner = inner

        # ---- 左：封面 ----
        cover_box = tk.Frame(inner, bg=C["panel"])
        cover_box.grid(row=0, column=0, sticky="n", padx=(0, 16))
        self.cover = CoverCanvas(cover_box, width=88, height=120, bg=C["panel"], radius=6)
        self.cover.pack()
        self.cover.show_placeholder(title=book.get("name") or "书")
        url = book.get("cover_url") or ""
        if url:
            def on_cover(img, _cv=self.cover):
                try:
                    if img is not None and _cv.winfo_exists():
                        _cv.show_image(img)
                except Exception:
                    pass

            page.app.request_cover(url, on_cover)

        # ---- 中：书名 / 标签 / 元信息 / 简介 ----
        mid = tk.Frame(inner, bg=C["panel"])
        mid.grid(row=0, column=1, sticky="nsew")
        self.mid = mid

        row1 = tk.Frame(mid, bg=C["panel"])
        row1.pack(fill="x")
        self.title_lbl = tk.Label(row1, text=truncate(book.get("name") or "未命名", 26),
                                  bg=C["panel"], fg=C["text"], font=theme.f("h2"), anchor="w")
        self.title_lbl.pack(side="left")
        self.status_pill = Pill(row1, "", fg=C["success"], bg=C["success_soft"], height=21, padx=8)
        st = book.get("status") or ""
        if st:
            is_serial = "连载" in st
            self.status_pill.set(st, fg=(C["warn"] if is_serial else C["success"]),
                                 bg=(C["warn_soft"] if is_serial else C["success_soft"]))
            self.status_pill.pack(side="left", padx=(10, 0))
        if book.get("score"):
            self.score_pill = Pill(row1, f"{book['score']} 分", fg=C["accent"], bg=C["accent_soft"],
                                   height=21, padx=8)
            self.score_pill.pack(side="left", padx=(6, 0))

        meta_parts = [book.get("author") or "未知作者"]
        if book.get("category"):
            meta_parts.append(truncate(book["category"], 10))
        if book.get("word_count_text"):
            meta_parts.append(book["word_count_text"])
        if book.get("chapter_count"):
            meta_parts.append(f"{book['chapter_count']} 章")
        self.meta_lbl = tk.Label(mid, text="  ·  ".join(meta_parts), bg=C["panel"], fg=C["text_soft"],
                                 font=theme.f("small"), anchor="w", justify="left")
        self.meta_lbl.pack(fill="x", pady=(6, 0))

        if book.get("cloud_progress_text"):
            self.cloud_lbl = tk.Label(mid, text="☁ 云端阅读：" + truncate(book["cloud_progress_text"], 48),
                                      bg=C["panel"], fg=C["accent"], font=theme.f("small"), anchor="w")
            self.cloud_lbl.pack(fill="x", pady=(5, 0))
        else:
            self.cloud_lbl = None

        intro = book.get("intro") or "（暂无简介）"
        self.intro_lbl = tk.Label(mid, text=truncate(intro, 92), bg=C["panel"], fg=C["muted"],
                                  font=theme.f("small"), anchor="w", justify="left", wraplength=480)
        self.intro_lbl.pack(fill="x", pady=(7, 0))

        def _fit_wrap(e):
            wl = max(220, e.width - 4)
            if abs(int(self.intro_lbl.cget("wraplength")) - wl) > 2:
                self.intro_lbl.configure(wraplength=wl)

        self.intro_lbl.bind("<Configure>", _fit_wrap, add="+")
        if book.get("latest") and not book.get("cloud_progress_text"):
            tk.Label(mid, text=f"最新：{truncate(book['latest'], 32)}", bg=C["panel"], fg=C["muted"],
                     font=theme.f("tiny"), anchor="w").pack(fill="x", pady=(5, 0))

        # ---- 右：在读人数 + 一键下载 + 详情 ----
        act = tk.Frame(inner, bg=C["panel"], width=150)
        act.grid(row=0, column=2, sticky="ns", padx=(14, 0))
        act.grid_propagate(False)
        act.grid_columnconfigure(0, weight=1)
        self.act = act
        rct = book.get("read_count_text") or ""
        self.read_lbl = tk.Label(act, text=rct or "番茄小说", bg=C["panel"],
                                 fg=(C["accent"] if rct else C["muted"]), font=theme.f("small_bold"))
        self.read_lbl.grid(row=0, column=0, pady=(0, 8))

        self.dl_btn = make_button(act, "一键下载", self._on_download, kind="accent", icon="download")
        self.dl_btn.grid(row=1, column=0, sticky="ew")
        self.info_btn = make_button(act, "详情 / 选章", self._on_detail, kind="secondary", small=True,
                                    icon="open_book")
        self.info_btn.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.hint_lbl = tk.Label(act, text="", bg=C["panel"], fg=C["success"], font=theme.f("tiny"),
                                 anchor="center")
        self.hint_lbl.grid(row=3, column=0, pady=(6, 0))

        for w in (self.card, inner, cover_box, self.cover, mid, row1, self.title_lbl, self.meta_lbl, self.intro_lbl):
            w.bind("<Enter>", lambda e: self._set_hover(True), add="+")
            w.bind("<Leave>", lambda e: self._set_hover(False), add="+")

    def _set_hover(self, inside: bool):
        if not inside and self.card.winfo_exists():
            x, y = self.card.winfo_pointerxy()
            rx, ry = self.card.winfo_rootx(), self.card.winfo_rooty()
            rw, rh = self.card.winfo_width(), self.card.winfo_height()
            if rx <= x < rx + rw and ry <= y < ry + rh:
                return
        try:
            self.card.set_border(C["accent_2"] if inside else C["border"], 1)
        except Exception:
            pass

    def set_busy(self, busy: bool):
        self.dl_btn.configure(state=("disabled" if busy else "normal"),
                              text=("正在加入…" if busy else "一键下载"))
        if busy:
            self.hint_lbl.configure(text="拉取目录中", fg=C["muted"])
        else:
            self.hint_lbl.configure(text="")

    def set_done_hint(self, text: str, ok: bool = True):
        self.hint_lbl.configure(text=truncate(text, 12), fg=(C["success"] if ok else C["danger"]))
        self.dl_btn.configure(state="normal", text="再次下载" if ok else "一键下载")

    def _on_download(self):
        self.page.one_click_download(self.bid)

    def _on_detail(self):
        self.page.open_detail(self.bid)


class FanqieMobilePage(BasePage):
    def build(self) -> None:
        self.spec = FM.source_spec()
        self.mode = "search"
        self.books: list[dict] = []
        self._cards: dict[str, _BookCard] = {}
        self._books_by_mode: dict[str, list[dict]] = {"search": [], "library": [], "shelf": []}
        self._searching = False
        self._search_rid = ""
        self._lib_loading = False
        self._shelf_loading = False
        self._shelf_batch_running = False
        self._pending_dl: set[str] = set()
        self._lib = {"category_id": -1, "page": 1, "has_more": True, "total": 0}
        self._cat_btns: dict[int, object] = {}
        self._cats_loaded = False
        self._last_shelf_login = False

        _h, right, _sub = page_header(
            self, "番茄找书",
            "手机版搜书、番茄分类书库直接浏览，登录后还能把你番茄账号里的书架同步进来一键下载。")
        make_button(right, "查看下载队列", lambda: self.app.show_page("tasks"),
                    kind="ghost", small=True, icon="download").pack(side="right", padx=(8, 0))
        self.account_btn = make_button(right, "番茄账号", self._open_account, kind="secondary", small=True,
                                       icon="user")
        self.account_btn.pack(side="right", padx=(8, 0))
        fmt_box = tk.Frame(right, bg=C["bg"])
        fmt_box.pack(side="right")
        tk.Label(fmt_box, text="格式", bg=C["bg"], fg=C["muted"], font=theme.f("small")).pack(side="left", padx=(0, 6))
        self.fmt_box = SegmentedControl(fmt_box, ["epub", "txt"], labels={"epub": "EPUB", "txt": "TXT"},
                                        value="epub", height=30, bg=C["bg"])
        self.fmt_box.pack(side="left")

        # ---------------- 模式切换 + 账号状态条 ----------------
        mode_card = Card(self, radius=16, shadow=False, shadow_alpha=12)
        mode_card.pack(fill="x", padx=32, pady=(0, 12))
        mc_in = tk.Frame(mode_card, bg=C["panel"])
        mc_in.pack(fill="x", padx=14, pady=10)
        self.mode_seg = SegmentedControl(mc_in, MODES, labels=MODE_LABELS, value="search",
                                         height=30, font_key="small_bold", bg=C["panel"],
                                         command=lambda _v=None: self._switch_mode(self.mode_seg.get()))
        self.mode_seg.pack(side="left")

        self.acct_login_btn = make_button(mc_in, "登录番茄", self._open_account, kind="accent", small=True,
                                          icon="user")
        self.acct_login_btn.pack(side="right", padx=(8, 0))
        self.acct_state_lbl = tk.Label(mc_in, text="● 番茄账号未登录", bg=C["panel"], fg=C["muted"],
                                       font=theme.f("small"), anchor="w")
        self.acct_state_lbl.pack(side="right")

        # ---------------- 三种模式的面板容器 ----------------
        self.panels_host = tk.Frame(self, bg=C["bg"])
        self.panels_host.pack(fill="x", padx=32, pady=(0, 12))

        # 1) 搜书面板
        self.search_panel = Card(self.panels_host, radius=18, shadow_alpha=16)
        bar_in = tk.Frame(self.search_panel, bg=C["panel"])
        bar_in.pack(fill="x", padx=16, pady=(14, 10))
        field = Card(bar_in, surface=C["panel_alt"], border=C["border"], radius=14, shadow=False)
        field.pack(fill="x")
        self._s_icon = images.icon_photo("search", C["accent"], 20)
        tk.Label(field, image=self._s_icon, bg=C["panel_alt"], bd=0).pack(side="left", padx=(14, 8))
        self.entry = PlaceholderEntry(field, placeholder="输入书名 / 作者，或粘贴番茄书籍链接、书籍 ID、App 分享短链…",
                                      font=theme.f("body"), bg=C["panel_alt"])
        self.entry.pack(side="left", fill="x", expand=True, ipady=10)
        self.entry.bind("<Return>", lambda e: self.start_search())
        self.search_btn = make_button(field, "搜 索", self.start_search, kind="accent", width=108, icon="search")
        self.search_btn.pack(side="right", padx=(8, 8), pady=6)

        hint_row = tk.Frame(self.search_panel, bg=C["panel"])
        hint_row.pack(fill="x", padx=20, pady=(0, 12))
        tk.Label(hint_row, text="热门找书", bg=C["panel"], fg=C["muted"], font=theme.f("small")).pack(side="left")
        for kw in HOT_KEYWORDS:
            chip = make_button(hint_row, kw, command=lambda k=kw: self._quick(k), kind="chip", small=True)
            chip.pack(side="left", padx=(7, 0))
        tk.Label(hint_row, text="手机 App 书库 · 自动过滤有声书", bg=C["panel"], fg=C["muted"],
                 font=theme.f("tiny")).pack(side="right")

        # 2) 分类书库筛选面板
        self.library_panel = Card(self.panels_host, radius=18, shadow_alpha=14)
        lp_in = tk.Frame(self.library_panel, bg=C["panel"])
        lp_in.pack(fill="x", padx=16, pady=(12, 12))

        frow1 = tk.Frame(lp_in, bg=C["panel"])
        frow1.pack(fill="x", pady=(0, 10))
        self.gender_seg = SegmentedControl(frow1, ["-1", "1", "0"],
                                           labels={"-1": "全部", "1": "男生", "0": "女生"},
                                           value="-1", height=28, bg=C["panel"],
                                           command=lambda _v=None: self._on_lib_filter_change())
        self.status_seg = SegmentedControl(frow1, ["-1", "1", "0"],
                                           labels={"-1": "全部状态", "1": "连载中", "0": "已完结"},
                                           value="-1", height=28, bg=C["panel"],
                                           command=lambda _v=None: self._on_lib_filter_change())
        self.sort_seg = SegmentedControl(frow1, ["0", "1", "2"],
                                         labels={"0": "最热", "1": "最新", "2": "字数"},
                                         value="0", height=28, bg=C["panel"],
                                         command=lambda _v=None: self._on_lib_filter_change())
        tk.Label(frow1, text="频道", bg=C["panel"], fg=C["muted"], font=theme.f("small")).pack(side="left", padx=(0, 6))
        self.gender_seg.pack(side="left")
        tk.Label(frow1, text="状态", bg=C["panel"], fg=C["muted"], font=theme.f("small")).pack(side="left", padx=(12, 6))
        self.status_seg.pack(side="left")
        tk.Label(frow1, text="排序", bg=C["panel"], fg=C["muted"], font=theme.f("small")).pack(side="left", padx=(12, 6))
        self.sort_seg.pack(side="left")

        self.next_btn = make_button(frow1, "下一页", lambda: self._lib_turn(1), kind="secondary", small=True)
        self.next_btn.pack(side="right")
        self.page_lbl = tk.Label(frow1, text="第 1 页", bg=C["panel"], fg=C["text_soft"],
                                 font=theme.f("small_bold"), width=8)
        self.page_lbl.pack(side="right")
        self.prev_btn = make_button(frow1, "上一页", lambda: self._lib_turn(-1), kind="secondary", small=True)
        self.prev_btn.pack(side="right")

        # 分类横滑条
        cat_row = tk.Frame(lp_in, bg=C["panel"])
        cat_row.pack(fill="x")
        tk.Label(cat_row, text="分类", bg=C["panel"], fg=C["muted"], font=theme.f("small")).pack(side="left", padx=(0, 8))
        make_button(cat_row, "›", command=lambda: self._scroll_cats(5), kind="ghost", small=True,
                    width=30).pack(side="right")
        make_button(cat_row, "‹", command=lambda: self._scroll_cats(-5), kind="ghost", small=True,
                    width=30).pack(side="right")
        self.cat_canvas = tk.Canvas(cat_row, bg=C["panel"], height=34, bd=0, highlightthickness=0)
        self.cat_canvas.pack(side="left", fill="x", expand=True)
        self.cat_canvas.bind("<MouseWheel>", lambda e: self._scroll_cats(-int(e.delta / 120) * 3))
        self.cat_inner = tk.Frame(self.cat_canvas, bg=C["panel"])
        self._cat_win = self.cat_canvas.create_window(0, 0, window=self.cat_inner, anchor="nw")
        self.cat_inner.bind("<Configure>", lambda e: self.cat_canvas.configure(
            scrollregion=self.cat_canvas.bbox("all")))
        self._build_category_chips([{"id": -1, "name": "全部"}])

        # 3) 我的云端书架面板
        self.shelf_panel = Card(self.panels_host, radius=18, shadow_alpha=14)
        sp_in = tk.Frame(self.shelf_panel, bg=C["panel"])
        sp_in.pack(fill="x", padx=18, pady=(14, 14))
        left_sp = tk.Frame(sp_in, bg=C["panel"])
        left_sp.pack(side="left", fill="x", expand=True)
        self.shelf_title_lbl = tk.Label(left_sp, text="同步你番茄账号里的书架", bg=C["panel"], fg=C["text"],
                                        font=theme.f("h3"), anchor="w")
        self.shelf_title_lbl.pack(anchor="w")
        self.shelf_desc_lbl = tk.Label(
            left_sp,
            text="登录后拉取你番茄账号里的书架和云端阅读进度（只读同步，不改动手机上的书架）。",
            bg=C["panel"], fg=C["muted"], font=theme.f("small"), anchor="w", justify="left", wraplength=520)
        self.shelf_desc_lbl.pack(anchor="w", fill="x", pady=(5, 0))
        right_sp = tk.Frame(sp_in, bg=C["panel"])
        right_sp.pack(side="right", padx=(12, 0))
        self.dl_all_btn = make_button(right_sp, "全部一键下载", self.download_all_shelf,
                                      kind="secondary", small=True, icon="download")
        self.dl_all_btn.pack(side="right", padx=(8, 0))
        self.sync_shelf_btn = make_button(right_sp, "同步书架", self.load_shelf,
                                          kind="accent", small=True, icon="refresh")
        self.sync_shelf_btn.pack(side="right")

        # ---------------- 操作反馈条 ----------------
        self.fb_card = Card(self, radius=12, shadow=False, surface=C["panel_alt"], border=C["border"])
        self.fb_card.pack(fill="x", padx=32, pady=(0, 12))
        fb_in = tk.Frame(self.fb_card, bg=C["panel_alt"])
        fb_in.pack(fill="x", padx=14, pady=8)
        self._fb_inner = fb_in
        self.fb_icon = tk.Label(fb_in, text="●", bg=C["panel_alt"], fg=C["muted"], font=theme.f("small"))
        self.fb_icon.pack(side="left")
        self.fb_lbl = tk.Label(
            fb_in, text="点书卡右侧「一键下载」直接开始下载整本；「详情 / 选章」可自选章节或在线试读。",
            bg=C["panel_alt"], fg=C["text_soft"], font=theme.f("small"), anchor="w", justify="left")
        self.fb_lbl.pack(side="left", fill="x", expand=True, padx=(8, 0))

        # ---------------- 结果列表（三模式共用） ----------------
        self.list_wrap = ScrollableFrame(self, bg=C["bg"], scrollbar_style="Vertical.TScrollbar")
        self.list_wrap.pack(fill="both", expand=True, padx=30, pady=(0, 20))
        self.list_inner = self.list_wrap.inner
        self.list_inner.grid_columnconfigure(0, weight=1)

        self.empty_box = tk.Frame(self, bg=C["bg"])
        self._empty_icon = images.badge_photo("open_book", C["accent"], C["accent_soft"], 68, 30)
        tk.Label(self.empty_box, image=self._empty_icon, bg=C["bg"], bd=0).pack(pady=(0, 12))
        self.empty_title = tk.Label(self.empty_box, text="搜一搜番茄手机版书库", bg=C["bg"], fg=C["text"],
                                    font=theme.f("h2"))
        self.empty_title.pack()
        self.empty_sub = tk.Label(self.empty_box,
                                  text="支持书名、作者关键词，也可直接粘贴书籍 ID、网页链接或 App 分享短链\n找到书后点「一键下载」，不用手动选章节",
                                  bg=C["bg"], fg=C["muted"], font=theme.f("small"), justify="center")
        self.empty_sub.pack(pady=(8, 0))
        self.empty_btn = make_button(self.empty_box, "立即登录番茄账号", self._open_account, kind="accent",
                                     small=True, icon="user")
        # 默认不 pack empty_btn，进入未登录书架态时再显示

        self._apply_mode_visibility()
        self._refresh_account_btn()

    # ------------------------------------------------------------------ 通用辅助
    def on_show(self) -> None:
        self._refresh_account_btn()

    def _refresh_fq_btn(self):
        """FanqieAccountDialog.close() 会自动调用此方法（弹窗关闭后刷新登录态并按需同步书架）。"""
        was_logged = self._is_logged()
        self._refresh_account_btn()
        now_logged = self._is_logged()
        if self.mode == "shelf":
            if now_logged and (not self._books_by_mode.get("shelf") or not self._last_shelf_login):
                self.load_shelf()
            elif not now_logged:
                self._render_shelf_login_prompt()
        self._last_shelf_login = now_logged
        _ = was_logged

    def _is_logged(self) -> bool:
        try:
            from ...core import fanqie_account
            state, _ = fanqie_account.status()
            return state == "logged_in"
        except Exception:
            return False

    def _refresh_account_btn(self):
        try:
            from ...core import fanqie_account
            state, text = fanqie_account.status()
            logged = state == "logged_in"
            short = text if len(text) <= 10 else text[:10]
            self.account_btn.configure(text=short, kind=("secondary" if not logged else "chip"))
            self.acct_state_lbl.configure(text=("● " + text if logged else "● 番茄账号未登录（登录可同步书架）"),
                                          fg=(C["success"] if logged else C["muted"]))
            self.acct_login_btn.configure(text=("账号管理" if logged else "登录番茄"),
                                          kind=("secondary" if logged else "accent"))
            self._last_shelf_login = logged
        except Exception:
            pass

    def _set_feedback(self, text: str, kind: str = "info"):
        try:
            bg = C["panel_alt"] if kind == "info" else (C["success_soft"] if kind == "success" else C["danger_soft"])
            fg = C["text_soft"] if kind == "info" else (C["success"] if kind == "success" else C["danger"])
            dot = C["muted"] if kind == "info" else fg
            self.fb_card._surface = bg
            self.fb_card._size = (0, 0)
            self.fb_card._render()
            for w in (self._fb_inner, self.fb_lbl, self.fb_icon):
                w.configure(bg=bg)
            self.fb_lbl.configure(text=text, fg=fg)
            self.fb_icon.configure(fg=dot)
        except Exception:
            pass

    def _quick(self, kw: str):
        if self.mode != "search":
            self.mode_seg.set("search")
            self._switch_mode("search")
        self.entry.set_value(kw)
        self.start_search()

    def _open_account(self):
        try:
            from ..fanqie_account_dialog import FanqieAccountDialog
            FanqieAccountDialog(self, self.app).show()
        except Exception as e:
            dialogs.error(self, "打开番茄账号面板失败", str(e))
        self._refresh_fq_btn()

    # ------------------------------------------------------------------ 模式切换
    def _switch_mode(self, mode: str):
        if mode not in MODES:
            return
        self.mode = mode
        if self.mode_seg.get() != mode:
            self.mode_seg.set(mode)
        self._apply_mode_visibility()
        cached = self._books_by_mode.get(mode) or []
        if mode == "library":
            self._ensure_library_loaded()
            return
        if mode == "shelf":
            if not self._is_logged():
                self._render_shelf_login_prompt()
            elif not cached and not self._shelf_loading:
                self.load_shelf()
            else:
                self._render_results(cached, kw="") if cached else self._render_shelf_login_prompt()
            return
        # search 模式
        if cached:
            self._render_results(cached, kw="")
        else:
            self._render_initial_empty()

    def _apply_mode_visibility(self):
        for m in MODES:
            panel = getattr(self, f"{m}_panel")
            if m == self.mode:
                panel.pack(fill="x")
            else:
                panel.pack_forget()

    def _render_initial_empty(self):
        self.books = []
        self._clear_cards()
        self.empty_title.configure(text="搜一搜番茄手机版书库")
        self.empty_sub.configure(text="支持书名、作者关键词，也可直接粘贴书籍 ID、网页链接或 App 分享短链\n找到书后点「一键下载」，不用手动选章节")
        self.empty_btn.pack_forget()
        self._place_empty_box()
        self._set_feedback("点书卡右侧「一键下载」直接开始下载整本；「详情 / 选章」可自选章节或在线试读。")

    # ------------------------------------------------------------------ 分类书库
    def _build_category_chips(self, cats: list[dict]):
        for w in self.cat_inner.winfo_children():
            w.destroy()
        self._cat_btns = {}
        for c in cats:
            cid = int(c["id"])
            b = make_button(self.cat_inner, c["name"], command=lambda _c=cid: self._select_category(_c),
                            kind="chip", small=True)
            b.pack(side="left", padx=(0, 6))
            self._cat_btns[cid] = b
        self._mark_active_category()

    def _mark_active_category(self):
        cur = int(self._lib["category_id"])
        for cid, b in self._cat_btns.items():
            try:
                b.configure(kind=("accent" if cid == cur else "chip"))
            except Exception:
                pass

    def _scroll_cats(self, units: int):
        try:
            self.cat_canvas.xview_scroll(int(units), "units")
        except Exception:
            pass

    def _select_category(self, cid: int):
        self._lib["category_id"] = int(cid)
        self._lib["page"] = 1
        self._mark_active_category()
        self.load_library(page=1)

    def _on_lib_filter_change(self):
        self._lib["page"] = 1
        if self.mode == "library":
            self.load_library(page=1)

    def _lib_turn(self, delta: int):
        p = int(self._lib["page"])
        if delta < 0 and p <= 1:
            return
        if delta > 0 and not self._lib.get("has_more"):
            self.app.toast("已经是最后一页啦", "info")
            return
        self.load_library(page=p + delta)

    def _update_lib_nav(self):
        loading = self._lib_loading
        p = int(self._lib["page"])
        self.page_lbl.configure(text=f"第 {p} 页")
        self.prev_btn.configure(state=("disabled" if (loading or p <= 1) else "normal"))
        self.next_btn.configure(state=("disabled" if (loading or not self._lib.get("has_more", True)) else "normal"))

    def _ensure_library_loaded(self):
        self._update_lib_nav()
        if not self._cats_loaded:
            self._cats_loaded = True

            def load_cats():
                cats = [{"id": -1, "name": "全部"}]
                err = ""
                try:
                    data = FL.fetch_categories()
                    cats.extend(data.get("main") or [])
                except Exception as e:
                    err = str(e)
                self.app.events_queue.put({"type": "fqm_cats_done", "cats": cats, "error": err})

            threading.Thread(target=load_cats, name="shuwu-fqm-cats", daemon=True).start()
        if self._books_by_mode.get("library"):
            self._render_results(self._books_by_mode["library"], kw="")
            self._set_feedback(f"分类书库 · 第 {self._lib['page']} 页（本页 {len(self.books)} 本），可切换上方分类/筛选或点「下一页」。")
            self._update_lib_nav()
        elif not self._lib_loading:
            self.load_library(page=1)

    def load_library(self, page: int | None = None):
        if self._lib_loading:
            return
        if page is not None:
            self._lib["page"] = max(1, int(page))
        p = int(self._lib["page"])
        cid = int(self._lib["category_id"])
        gender = int(self.gender_seg.get() or -1)
        cs = int(self.status_seg.get() or -1)
        sort = int(self.sort_seg.get() or 0)

        self._lib_loading = True
        self._update_lib_nav()
        self.empty_title.configure(text="正在加载分类书库…")
        self.empty_sub.configure(text="从番茄书库拉取并还原书籍信息")
        self.empty_btn.pack_forget()
        self._place_empty_box()
        self._set_feedback(f"正在拉取番茄分类书库第 {p} 页（每页 18 本，自动还原书名与简介）…")

        def work():
            try:
                r = FL.fetch_library_page(category_id=cid, gender=gender, creation_status=cs,
                                          sort=sort, page=p, page_size=18)
                self.app.events_queue.put({"type": "fqm_lib_done", "ok": True, "books": r["books"],
                                           "page": r["page"], "has_more": r["has_more"],
                                           "total": r.get("total") or 0, "cid": cid})
            except Exception as e:
                self.app.events_queue.put({"type": "fqm_lib_done", "ok": False, "books": [],
                                           "page": p, "has_more": False, "error": friendly_error(e)})

        threading.Thread(target=work, name="shuwu-fqm-library", daemon=True).start()

    # ------------------------------------------------------------------ 我的云端书架
    def _render_shelf_login_prompt(self):
        self.books = []
        self._clear_cards()
        self.empty_title.configure(text="登录番茄账号后，把云端书架同步进来")
        self.empty_sub.configure(
            text="登录后一键读取你番茄账号里的书架与云端阅读进度\n单本或全部一键下载到本地书架，离线阅读、导出 EPUB / TXT")
        self.empty_btn.pack(pady=(14, 0))
        self._place_empty_box()
        self.dl_all_btn.configure(state="disabled")
        self.shelf_title_lbl.configure(text="当前未登录番茄账号")
        self._set_feedback("尚未登录番茄账号。点击「登录番茄」或「立即登录番茄账号」完成登录后自动同步书架。", "info")

    def load_shelf(self):
        from ...core import fanqie_account
        cookie = fanqie_account.cookie_header()
        if not cookie:
            self._render_shelf_login_prompt()
            self.app.toast("请先登录番茄账号再同步书架", "warn")
            return
        if self._shelf_loading:
            self.app.toast("正在同步书架中，请稍候…", "info")
            return
        self._shelf_loading = True
        self.sync_shelf_btn.configure(state="disabled", text="同步中…")
        self.empty_title.configure(text="正在同步你的番茄云端书架…")
        self.empty_sub.configure(text="正在读取书架列表、云端阅读进度并补全书籍封面")
        self.empty_btn.pack_forget()
        self._place_empty_box()
        self._set_feedback("正在连接番茄账号，拉取你的云端书架与阅读进度…")

        def work():
            try:
                r = FL.fetch_account_shelf(cookie)
                self.app.events_queue.put({"type": "fqm_shelf_done", "ok": True,
                                           "books": r["books"], "user": r.get("user") or {},
                                           "total_in_shelf": r.get("total_in_shelf", 0)})
            except FL.FanqieAuthError as e:
                self.app.events_queue.put({"type": "fqm_shelf_done", "ok": False, "auth": True,
                                           "error": str(e), "books": []})
            except Exception as e:
                self.app.events_queue.put({"type": "fqm_shelf_done", "ok": False, "auth": False,
                                           "error": friendly_error(e), "books": []})

        threading.Thread(target=work, name="shuwu-fqm-shelf", daemon=True).start()

    def download_all_shelf(self):
        books = list(self.books or [])
        if self.mode != "shelf" or not books:
            self.app.toast("书架还是空的，先同步番茄书架吧", "info")
            return
        if self._shelf_batch_running:
            self.app.toast("书架批量下载任务已在进行中", "info")
            return
        fmt = self.fmt_box.get()
        if not dialogs.confirm(self, "全部一键下载",
                               f"确定把番茄云端书架里的 {len(books)} 本书全部加入下载队列吗？\n"
                               f"格式：{fmt.upper()}。未登录付费章会自动跳过，已下载过的书会自动跳过重复章节。",
                               ok_text="全部下载"):
            return
        self._shelf_batch_running = True
        self.dl_all_btn.configure(state="disabled", text="批量加入中…")
        source = self.spec
        manager = self.app.manager
        self._set_feedback(f"开始把 {len(books)} 本书依次拉取目录并加入下载队列…", "info")

        def work():
            ok_cnt, fail_cnt, skip_ch = 0, 0, 0
            for i, b in enumerate(books, 1):
                bid = b["book_id"]
                try:
                    offer = FM.book_to_offer(source, b)
                    _tid, total, skipped = FM.submit_one_click(manager, source, offer, fmt=fmt)
                    ok_cnt += 1
                    skip_ch += int(skipped or 0)
                    self.app.events_queue.put({"type": "fqm_dl_done", "bid": bid, "ok": True, "quiet": True,
                                               "msg": f"《{b['name']}》已加入队列（{total} 章）",
                                               "name": b["name"], "total": total, "skipped": skipped})
                except Exception as e:
                    fail_cnt += 1
                    self.app.events_queue.put({"type": "fqm_dl_done", "bid": bid, "ok": False, "quiet": True,
                                               "msg": f"《{b['name']}》加入失败：{friendly_error(e)}",
                                               "name": b["name"]})
                self.app.events_queue.put({"type": "fqm_batch_progress", "i": i, "n": len(books),
                                           "ok": ok_cnt, "fail": fail_cnt})
                time_sleep = 0.6
                threading.Event().wait(time_sleep)
            summary = (f"书架批量加入完成：成功 {ok_cnt} 本，失败 {fail_cnt} 本"
                       + (f"，共自动跳过 {skip_ch} 个付费章节" if skip_ch else "")
                       + "。请到「下载队列」查看下载进度。")
            self.app.events_queue.put({"type": "fqm_batch_done", "msg": summary, "fail": fail_cnt})

        threading.Thread(target=work, name="shuwu-fqm-shelf-batch", daemon=True).start()

    # ------------------------------------------------------------------ 搜索
    def start_search(self):
        if self.mode != "search":
            self.mode_seg.set("search")
            self._switch_mode("search")
        kw = self.entry.value().strip()
        if not kw:
            self.app.toast("先输入书名、作者或书籍链接哦～", "warn")
            self.entry.focus_set()
            return
        if self._searching:
            self.app.toast("正在搜索中，请稍候…", "info")
            return
        self._searching = True
        self._search_rid = uuid.uuid4().hex[:10]
        rid = self._search_rid
        self.search_btn.configure(state="disabled", text="搜索中…")
        is_link = bool(FM.extract_book_id_from_url(kw)) or kw.isdigit() or "http" in kw or "/t/" in kw
        self._set_feedback(f"正在{'解析链接并获取书籍信息' if is_link else '从番茄手机版书库搜索'}「{truncate(kw, 20)}」…")
        self.empty_title.configure(text="正在查找…")
        self.empty_sub.configure(text="连接番茄手机版接口中，请稍候")
        self.empty_btn.pack_forget()
        self._place_empty_box()
        for c in self.list_inner.winfo_children():
            c.destroy()
        self._cards = {}

        def work():
            books = []
            err = ""
            try:
                books = FM.lookup_by_id_or_link(kw, source=self.spec)
                if not books:
                    books = FM.search_mobile(kw, limit=10)
            except Exception as e:
                err = friendly_error(e)
            self.app.events_queue.put({"type": "fqm_search_done", "rid": rid, "kw": kw,
                                       "books": books, "error": err})

        threading.Thread(target=work, name="shuwu-fqm-search", daemon=True).start()

    # ------------------------------------------------------------------ 一键下载与详情
    def one_click_download(self, bid: str):
        book = next((b for b in self.books if b["book_id"] == bid), None)
        if not book:
            return
        if bid in self._pending_dl:
            self.app.toast(f"《{book['name']}》正在获取目录加入队列，请稍候…", "info")
            return
        self._pending_dl.add(bid)
        card = self._cards.get(bid)
        if card:
            card.set_busy(True)
        fmt = self.fmt_box.get()
        self._set_feedback(f"正在为《{book['name']}》拉取详情与目录，准备一键下载（{fmt.upper()}）…")
        source = self.spec
        manager = self.app.manager

        def work():
            try:
                offer = FM.book_to_offer(source, book)
                _tid, total, skipped = FM.submit_one_click(manager, source, offer, fmt=fmt)
                msg = f"已加入下载队列：《{book['name']}》 · {total} 章 · {fmt.upper()}"
                if skipped:
                    msg += f"（已自动跳过 {skipped} 个付费章节）"
                self.app.events_queue.put({"type": "fqm_dl_done", "bid": bid, "ok": True, "msg": msg,
                                           "name": book["name"], "total": total, "skipped": skipped})
            except Exception as e:
                traceback.print_exc()
                self.app.events_queue.put({"type": "fqm_dl_done", "bid": bid, "ok": False,
                                           "msg": f"《{book['name']}》一键下载失败：{friendly_error(e)}",
                                           "name": book["name"]})

        threading.Thread(target=work, name="shuwu-fqm-dl", daemon=True).start()

    def open_detail(self, bid: str):
        book = next((b for b in self.books if b["book_id"] == bid), None)
        if not book:
            return
        offer = FM.book_to_offer(self.spec, book)
        try:
            from ..book_dialog import BookDetailDialog
            dlg = BookDetailDialog(self.app, self, self.spec, offer)
            dlg.show()
        except Exception as e:
            dialogs.error(self, "打开书籍详情失败", friendly_error(e))

    # ------------------------------------------------------------------ 事件回调
    def on_event(self, ev: dict):
        et = ev.get("type")
        if et == "fqm_search_done":
            if ev.get("rid") != self._search_rid:
                return
            self._searching = False
            self.search_btn.configure(state="normal", text="搜 索")
            self._books_by_mode["search"] = ev.get("books") or []
            if self.mode == "search":
                self._render_results(self._books_by_mode["search"], ev.get("error") or "", ev.get("kw") or "")
        elif et == "fqm_cats_done":
            cats = ev.get("cats") or [{"id": -1, "name": "全部"}]
            if not self.cat_inner.winfo_exists():
                return
            self._build_category_chips(cats)
            if self.mode == "library" and ev.get("error"):
                self._set_feedback(f"分类列表获取失败（{ev['error']}），已先显示全部书库，可直接点「同步/翻页」重试。", "error")
        elif et == "fqm_lib_done":
            self._lib_loading = False
            self._update_lib_nav()
            if ev.get("ok"):
                books = ev.get("books") or []
                self._books_by_mode["library"] = books
                if self.mode == "library":
                    self._render_results(books, kw="")
                    if books:
                        self._set_feedback(
                            f"分类书库 · 第 {ev['page']} 页（本页 {len(books)} 本，约共 {ev.get('total', 0)} 本）"
                            " · 切换分类或点右上角「下一页」继续找书。", "success")
                    else:
                        self._set_feedback("该分类筛选下没有更多书籍了，换个分类或筛选条件试试。", "info")
            elif self.mode == "library":
                self._render_results([], ev.get("error") or "", "")
        elif et == "fqm_shelf_done":
            self._shelf_loading = False
            self.sync_shelf_btn.configure(state="normal", text="刷新书架")
            if ev.get("ok"):
                books = ev.get("books") or []
                self._books_by_mode["shelf"] = books
                u = ev.get("user") or {}
                self.dl_all_btn.configure(state=("normal" if books else "disabled"),
                                          text="全部一键下载")
                self.shelf_title_lbl.configure(text=f"已同步「{u.get('name') or '番茄'}」的云端书架（{len(books)} 本）")
                self.shelf_desc_lbl.configure(text="点「一键下载」把书保存到本地；书名下方是云端阅读进度（只读同步，不修改手机书架）。")
                if self.mode == "shelf":
                    if books:
                        self._render_results(books, kw="")
                        self._set_feedback(f"已同步你番茄账号里的 {len(books)} 本书 · 可单本下载，也可点右上角「全部一键下载」。", "success")
                    else:
                        self._render_results([], kw="")
                        self._set_feedback("你的番茄云端书架里暂时没有书（或没有读取到），可先在番茄 App 里收藏几本书再来刷新。", "info")
            elif self.mode == "shelf":
                if ev.get("auth"):
                    self._render_shelf_login_prompt()
                    self._set_feedback(f"登录状态失效：{ev.get('error') or ''}，请重新登录。", "error")
                else:
                    self._render_results([], ev.get("error") or "拉取书架失败", "")
        elif et == "fqm_batch_progress":
            self._set_feedback(f"正在把书架书籍加入下载队列：{ev.get('i')}/{ev.get('n')}（成功 {ev.get('ok')}，失败 {ev.get('fail')}）…")
        elif et == "fqm_batch_done":
            self._shelf_batch_running = False
            self.dl_all_btn.configure(state="normal", text="全部一键下载")
            self._set_feedback(ev.get("msg") or "批量加入完成", "success" if not ev.get("fail") else "error")
            self.app.toast("书架书籍已批量加入下载队列", "success")
        elif et == "fqm_dl_done":
            bid = ev.get("bid")
            self._pending_dl.discard(bid)
            card = self._cards.get(bid)
            ok = bool(ev.get("ok"))
            msg = ev.get("msg") or ""
            if card and card.card.winfo_exists():
                card.set_done_hint("已加入队列" if ok else "加入失败", ok)
            if not ev.get("quiet"):
                self._set_feedback(msg, "success" if ok else "error")
                self.app.toast(msg if len(msg) <= 46 else ("已加入下载队列，点上方「查看下载队列」查看" if ok else msg),
                               "success" if ok else "error")

    def _place_empty_box(self):
        try:
            self.empty_box.place(in_=self.list_wrap, relx=0.5, rely=0.08, anchor="n")
        except Exception:
            pass

    def _clear_cards(self):
        for w in self.list_inner.winfo_children():
            w.destroy()
        self._cards = {}

    def _render_results(self, books: list[dict], error: str = "", kw: str = ""):
        self.books = books
        self._clear_cards()
        if error:
            self.empty_title.configure(text="没有成功加载")
            self.empty_sub.configure(text=f"{error}\n可以稍后重试，或换个筛选条件")
            self.empty_btn.pack_forget()
            self._place_empty_box()
            if self.mode != "library":
                self._set_feedback(f"加载失败：{error}", "error")
            else:
                self._set_feedback(f"书库加载失败：{error}", "error")
            return
        if not books:
            if self.mode == "shelf":
                self.empty_title.configure(text="云端书架里暂时没有可显示的书")
                self.empty_sub.configure(text="先在番茄 App 里把喜欢的书加入书架，再回来点「刷新书架」")
            else:
                self.empty_title.configure(text=f"没有找到「{truncate(kw, 18)}」相关的文字书")
                self.empty_sub.configure(text="手机 App 搜索每次返回前 10 条热门结果（有声书已过滤）\n试试更完整的书名或作者名，或直接粘贴书籍链接 / ID")
            self.empty_btn.pack_forget()
            self._place_empty_box()
            self._set_feedback("没有找到匹配的文字书，换个关键词或分类试试。", "info")
            return
        self.empty_box.place_forget()
        for b in books:
            self._cards[b["book_id"]] = _BookCard(self, b)
        if self.mode == "search":
            self._set_feedback(f"找到 {len(books)} 本书（来自番茄手机版书库）· 点右侧「一键下载」直接开始下载整本。", "info")
