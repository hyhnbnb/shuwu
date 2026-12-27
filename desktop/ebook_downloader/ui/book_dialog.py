"""书籍详情与目录弹窗：解析详情/目录，勾选章节并加入下载队列。"""

from __future__ import annotations

import threading
import tkinter as tk
import uuid
from tkinter import ttk

from ..core import engine
from ..core import settings as settings_mod
from ..core.errors import friendly_error
from . import dialogs, theme
from .reader import ReaderWindow
from .theme import C
from .widgets import Card, CoverCanvas, Divider, Pill, PlaceholderEntry, make_button, truncate

CHECK_ON = "☑"
CHECK_OFF = "☐"


class BookDetailDialog(tk.Toplevel):
    def __init__(self, app, parent, source: dict, offer: engine.Offer):
        super().__init__(parent)
        self.app = app
        self.source = source
        self.offer = offer
        self.detail: engine.BookDetail | None = None
        self.chapters: list = []
        self.checked: set[int] = set()
        self.fmt = "txt"
        self.loading = True
        self._req = uuid.uuid4().hex[:10]
        self._closed = False
        self._fill_job = None

        self.withdraw()
        self.title(f"书籍详情 · {offer.name}")
        self.configure(bg=C["bg"])
        self.transient(parent.winfo_toplevel())
        self.minsize(900, 640)
        self._build_ui()
        dialogs.center_window(self, parent, 1020, 770)
        self.app.register_listener(self._on_event)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self._start_load()

    # ------------------------------------------------------------------ 界面
    def _build_ui(self):
        header = tk.Frame(self, bg=C["bg"])
        header.pack(fill="x", padx=26, pady=(18, 10))
        left = tk.Frame(header, bg=C["bg"])
        left.pack(side="left", fill="x", expand=True)
        self.title_lbl = tk.Label(left, text=self.offer.name, bg=C["bg"], fg=C["text"], font=theme.f("display"),
                                  anchor="w", justify="left")
        self.title_lbl.pack(anchor="w")
        self.meta_lbl = tk.Label(left, text=f"来源：{self.offer.source_name}  ·  作者：{self.offer.author or '未知'}",
                                 bg=C["bg"], fg=C["muted"], font=theme.f("small"), anchor="w")
        self.meta_lbl.pack(anchor="w", pady=(5, 0))
        make_button(header, "关闭", self.close, kind="secondary", small=True).pack(side="right", anchor="e")

        # ---------------- 书籍信息 ----------------
        info = Card(self, radius=18)
        info.pack(fill="x", padx=26)
        info_in = tk.Frame(info, bg=C["panel"])
        info_in.pack(fill="x", padx=20, pady=16)
        self.cover = CoverCanvas(info_in, width=112, height=156, bg=C["panel"])
        self.cover.pack(side="left")
        self.cover.show_placeholder(title=self.offer.name or "书")
        meta = tk.Frame(info_in, bg=C["panel"])
        meta.pack(side="left", fill="both", expand=True, padx=(20, 0))
        self.name_lbl = tk.Label(meta, text=self.offer.name, bg=C["panel"], fg=C["text"], font=theme.f("h2"),
                                 anchor="w", justify="left")
        self.name_lbl.pack(anchor="w")
        self.author_lbl = tk.Label(meta, text=f"作者：{self.offer.author or '未知'}", bg=C["panel"],
                                   fg=C["muted"], font=theme.f("small"), anchor="w")
        self.author_lbl.pack(anchor="w", pady=(4, 0))
        self.pills_row = tk.Frame(meta, bg=C["panel"])
        self.pills_row.pack(anchor="w", pady=(10, 0))
        self._build_pills()
        self.intro_lbl = tk.Label(meta, text="正在加载简介…", bg=C["panel"], fg=C["text_soft"],
                                  font=theme.f("small"), anchor="w", justify="left", wraplength=760)
        self.intro_lbl.pack(fill="x", anchor="w", pady=(10, 0))
        self.latest_lbl = tk.Label(meta, text="", bg=C["panel"], fg=C["muted"], font=theme.f("tiny"),
                                   anchor="w")
        self.latest_lbl.pack(anchor="w", pady=(5, 0))

        # ---------------- 底部操作栏（先 pack side="bottom"：窗口变矮时不会被目录挤掉） ----------------
        bottom = tk.Frame(self, bg=C["bg"])
        bottom.pack(side="bottom", fill="x", padx=26, pady=(12, 16))

        # ---------------- 目录 ----------------
        toc = Card(self, radius=18)
        toc.pack(fill="both", expand=True, padx=26, pady=(14, 0))
        toolbar = tk.Frame(toc, bg=C["panel"])
        toolbar.pack(fill="x", padx=18, pady=(13, 10))
        tk.Label(toolbar, text="目录", bg=C["panel"], fg=C["text"], font=theme.f("h3")).pack(side="left")
        self.count_lbl = tk.Label(toolbar, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"))
        self.count_lbl.pack(side="left", padx=(10, 0))
        self.filter = PlaceholderEntry(toolbar, placeholder="筛选章节…", font=theme.f("small"),
                                       bg=C["panel_alt"], width=16)
        self.filter.pack(side="right", padx=(8, 0), ipady=3, ipadx=4)
        self.filter.bind("<KeyRelease>", lambda e: self._schedule_fill())
        self.btn_none = make_button(toolbar, "全不选", lambda: self._check_all(False), kind="ghost", small=True)
        self.btn_none.pack(side="right", padx=(4, 0))
        self.btn_inv = make_button(toolbar, "反选", self._invert_checks, kind="ghost", small=True)
        self.btn_inv.pack(side="right", padx=(4, 0))
        self.btn_all_chk = make_button(toolbar, "全选", lambda: self._check_all(True), kind="ghost", small=True)
        self.btn_all_chk.pack(side="right", padx=(4, 0))
        Divider(toc).pack(fill="x")

        self.toc_body = tk.Frame(toc, bg=C["panel"])
        self.toc_body.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(self.toc_body, columns=("sel", "idx", "title"), show="headings",
                                 style="Compact.Treeview", selectmode="browse", height=9)
        self.tree.heading("sel", text="选", anchor="center")
        self.tree.heading("idx", text="#", anchor="center")
        self.tree.heading("title", text="章节标题", anchor="w")
        self.tree.column("sel", width=46, minwidth=40, stretch=False, anchor="center")
        self.tree.column("idx", width=56, minwidth=44, stretch=False, anchor="center")
        self.tree.column("title", width=640, minwidth=300, stretch=True, anchor="w")
        ysb = ttk.Scrollbar(self.toc_body, orient="vertical", command=self.tree.yview,
                            style="Panel.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=(0, 8))
        ysb.pack(side="right", fill="y", pady=(0, 8))
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", lambda e: self._toggle_selected_rows())

        self.overlay = tk.Frame(self.toc_body, bg=C["panel"])
        self.overlay_lbl = tk.Label(self.overlay, text="正在解析详情与目录…", bg=C["panel"], fg=C["text_soft"],
                                    font=theme.f("body"), justify="center")
        self.overlay_lbl.pack()
        self.retry_btn = make_button(self.overlay, "重新解析", self._start_load, kind="accent", small=True)
        self._show_overlay(True, "正在解析详情与目录…")

        # ---------------- 底部操作栏（框架已在目录之前创建并 pack） ----------------
        tk.Label(bottom, text="输出格式", bg=C["bg"], fg=C["muted"], font=theme.f("small")).pack(side="left")
        self.btn_fmt_txt = make_button(bottom, "TXT", lambda: self._set_fmt("txt"), kind="accent", small=True)
        self.btn_fmt_txt.pack(side="left", padx=(8, 4))
        self.btn_fmt_epub = make_button(bottom, "EPUB", lambda: self._set_fmt("epub"), kind="secondary", small=True)
        self.btn_fmt_epub.pack(side="left")
        self.sel_lbl = tk.Label(bottom, text="已选 0 章", bg=C["bg"], fg=C["text_soft"], font=theme.f("small"))
        self.sel_lbl.pack(side="left", padx=(16, 0))
        self.btn_sel = make_button(bottom, "下载选中章节", self._download_checked, kind="accent", icon="download")
        self.btn_sel.pack(side="right")
        self.btn_online = make_button(bottom, "在线阅读", self._read_online, kind="secondary", icon="book")
        self.btn_online.pack(side="right", padx=(0, 8))
        self.btn_whole = make_button(bottom, "下载整本", self._download_all, kind="secondary", icon="download")
        self.btn_whole.pack(side="right", padx=(0, 8))
        self._set_download_enabled(False)
        self._set_fmt("txt")

    def _build_pills(self):
        for w in self.pills_row.winfo_children():
            w.destroy()
        name = self.offer.name
        Pill(self.pills_row, f"来源 · {truncate(self.offer.source_name, 16)}", fg=C["accent"],
             bg=C["accent_soft"]).pack(side="left")
        if self.offer.source_group:
            Pill(self.pills_row, truncate(self.offer.source_group, 10), fg=C["muted"],
                 bg=C["panel_alt"]).pack(side="left", padx=(6, 0))

    def _show_overlay(self, show: bool, text: str = "", error: bool = False):
        if show:
            self.overlay_lbl.configure(text=text, fg=(C["danger"] if error else C["text_soft"]))
            if error:
                self.retry_btn.pack(pady=(12, 0))
            else:
                self.retry_btn.pack_forget()
            self.overlay.place(relx=0.5, rely=0.45, anchor="center")
            self.overlay.lift()
        else:
            self.overlay.place_forget()

    # ------------------------------------------------------------------ 加载
    def _start_load(self):
        self._req = uuid.uuid4().hex[:10]
        self.loading = True
        self.retry_btn.pack_forget()
        self._show_overlay(True, "正在解析详情与目录…")
        self._set_download_enabled(False)
        self.count_lbl.configure(text="")
        req = self._req
        source = self.source
        offer = self.offer
        app = self.app

        def work():
            opts = {"proxy": settings_mod.get(app.settings, "proxy") or "", "retry_backoff": 0.5}
            try:
                detail = engine.fetch_book_detail(source, offer, opts=opts)
                app.post_event({"type": "detail_loaded", "req_id": req, "detail": detail})
            except Exception as e:
                app.post_event({"type": "detail_error", "req_id": req, "error": friendly_error(e)})

        threading.Thread(target=work, name="shuwu-detail", daemon=True).start()

    def _on_event(self, ev: dict):
        if self._closed or ev.get("req_id") != self._req:
            return
        if ev.get("type") == "detail_loaded":
            self._apply_detail(ev["detail"])
        elif ev.get("type") == "detail_error":
            self._apply_error(ev.get("error", "解析失败"))

    def _apply_error(self, error: str):
        self.loading = False
        if not self.chapters:
            self._show_overlay(True, f"解析失败：\n{truncate(error, 160)}\n\n可以点「重新解析」重试，或关闭后换一个书源。", error=True)
        else:
            self._show_overlay(False)
            self.app.toast(f"解析失败：{truncate(error, 60)}", "error")

    def _apply_detail(self, d: engine.BookDetail):
        self.loading = False
        self.detail = d
        self.chapters = list(d.chapters or [])
        self.checked = set()
        self._req_cover(d.cover_url, d.name)

        self.title_lbl.configure(text=f"《{d.name}》")
        self.meta_lbl.configure(text=f"来源：{d.source_name}  ·  作者：{d.author or '未知'}")
        self.name_lbl.configure(text=d.name)
        self.author_lbl.configure(text=f"作者：{d.author or '未知'}")
        for w in self.pills_row.winfo_children():
            w.destroy()
        Pill(self.pills_row, f"来源 · {truncate(d.source_name or self.offer.source_name, 16)}",
             fg=C["accent"], bg=C["accent_soft"]).pack(side="left")
        if d.status:
            ok = any(k in d.status for k in ("完结", "完結", "已完", "全本", "完成", "Completed"))
            Pill(self.pills_row, truncate(d.status, 10), fg=(C["success"] if ok else C["warn"]),
                 bg=(C["success_soft"] if ok else C["warn_soft"])).pack(side="left", padx=(6, 0))
        if d.word_count:
            Pill(self.pills_row, f"字数 {truncate(d.word_count, 12)}", fg=C["muted"],
                 bg=C["panel_alt"]).pack(side="left", padx=(6, 0))
        Pill(self.pills_row, ("整本单章" if d.single else f"{len(self.chapters)} 章"), fg=C["purple"],
             bg=C["purple_soft"]).pack(side="left", padx=(6, 0))

        self.intro_lbl.configure(text=d.intro or "（暂无简介）")
        latest = d.last_chapter or (self.chapters[-1].title if self.chapters else "")
        self.latest_lbl.configure(text=(f"最新章节：{truncate(latest, 40)}" if latest else ""))

        if d.single:
            self.count_lbl.configure(text="该来源没有分章目录，将按整本（单章）下载")
            self.filter.configure(state="disabled")
        else:
            self.filter.configure(state="normal")
        self._show_overlay(False)
        self._fill_tree()
        self._set_download_enabled(True)
        self.btn_whole.configure(text=f"下载整本（{len(self.chapters)} 章）" if not d.single else "下载整本")

    def _req_cover(self, url: str, name: str):
        self.cover.show_placeholder(title=name or "书")
        if not url:
            return

        def cb(img):
            try:
                if img is not None and not self._closed and self.cover.winfo_exists():
                    self.cover.show_image(img)
            except Exception:
                pass

        self.app.request_cover(url, cb)

    # ------------------------------------------------------------------ 目录交互
    def _schedule_fill(self):
        if self._fill_job is not None:
            try:
                self.after_cancel(self._fill_job)
            except Exception:
                pass
        self._fill_job = self.after(120, self._fill_tree)

    def _fill_tree(self):
        self._fill_job = None
        if self._closed:
            return
        kw = self.filter.value().lower() if self.filter.cget("state") != "disabled" else ""
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        visible = 0
        for i, ch in enumerate(self.chapters):
            if kw and kw not in (ch.title or "").lower():
                continue
            visible += 1
            mark = CHECK_ON if i in self.checked else CHECK_OFF
            self.tree.insert("", "end", iid=str(i), values=(mark, str(i + 1), ch.title))
        if not self.detail:
            return
        if self.detail.single:
            self.count_lbl.configure(text="该来源没有分章目录，将按整本（单章）下载")
        elif kw:
            self.count_lbl.configure(text=f"共 {len(self.chapters)} 章 · 筛选到 {visible} 章")
        else:
            self.count_lbl.configure(text=f"共 {len(self.chapters)} 章")
        self._update_sel_label()

    def _on_tree_click(self, e):
        if self.loading or not self.chapters:
            return
        iid = self.tree.identify_row(e.y)
        col = self.tree.identify_column(e.x)
        if not iid:
            return
        if col in ("#1", "#3"):
            try:
                self._toggle(int(iid))
            except Exception:
                pass
            return "break"

    def _toggle_selected_rows(self):
        for iid in self.tree.selection():
            try:
                self._toggle(int(iid))
            except Exception:
                pass

    def _toggle(self, idx: int):
        if idx in self.checked:
            self.checked.discard(idx)
        else:
            self.checked.add(idx)
        if self.tree.exists(str(idx)):
            self.tree.set(str(idx), "sel", CHECK_ON if idx in self.checked else CHECK_OFF)
        self._update_sel_label()

    def _check_all(self, value: bool):
        if self.loading or not self.chapters:
            return
        if value:
            self.checked = set(range(len(self.chapters)))
        else:
            self.checked = set()
        for iid in self.tree.get_children():
            i = int(iid)
            self.tree.set(iid, "sel", CHECK_ON if i in self.checked else CHECK_OFF)
        self._update_sel_label()

    def _invert_checks(self):
        if self.loading or not self.chapters:
            return
        self.checked = set(range(len(self.chapters))) - self.checked
        for iid in self.tree.get_children():
            i = int(iid)
            self.tree.set(iid, "sel", CHECK_ON if i in self.checked else CHECK_OFF)
        self._update_sel_label()

    def _update_sel_label(self):
        n = len(self.checked)
        total = len(self.chapters)
        self.sel_lbl.configure(text=f"已选 {n} / {total} 章")
        if self.loading or total == 0:
            self.btn_sel.configure(state="disabled", text="下载选中章节")
            self.btn_whole.configure(state="disabled")
            self.btn_online.configure(state="disabled")
        else:
            self.btn_sel.configure(state=("normal" if n else "disabled"),
                                   text=(f"下载选中章节（{n}）" if n else "下载选中章节"))
            self.btn_whole.configure(state="normal")
            self.btn_online.configure(state="normal")

    def _set_download_enabled(self, enabled: bool):
        if not enabled:
            self.btn_sel.configure(state="disabled")
            self.btn_whole.configure(state="disabled")
            self.btn_online.configure(state="disabled")
        self.btn_all_chk.configure(state=("normal" if enabled else "disabled"))
        self.btn_inv.configure(state=("normal" if enabled else "disabled"))
        self.btn_none.configure(state=("normal" if enabled else "disabled"))

    def _set_fmt(self, fmt: str):
        self.fmt = fmt
        self.btn_fmt_txt.configure(style=("AccentSm.TButton" if fmt == "txt" else "SecondarySm.TButton"))
        self.btn_fmt_epub.configure(style=("AccentSm.TButton" if fmt == "epub" else "SecondarySm.TButton"))

    # ------------------------------------------------------------------ 下载
    def _read_online(self):
        """在线阅读：不下载整本，按章从书源实时抓取正文，直接在内置阅读器里看。"""
        if self.loading or self.detail is None or not self.chapters:
            return
        row = self.app.db.get_source(self.offer.source_id)
        source = row["spec"] if row else self.source
        if not isinstance(source, dict):
            self.app.toast("书源信息不可用，无法在线阅读", "error")
            return
        win = ReaderWindow.open_online(self.app, self, source, self.detail, self.chapters)
        if win is not None:
            self.close()

    def _download_all(self):
        if self.loading or not self.chapters:
            return
        self._download(list(self.chapters))

    def _download_checked(self):
        if self.loading or not self.chapters:
            return
        chs = [self.chapters[i] for i in sorted(self.checked) if 0 <= i < len(self.chapters)]
        if not chs:
            self.app.toast("先勾选要下载的章节哦～", "warn")
            return
        self._download(chs)

    def _download(self, chapters: list):
        if self.detail is None:
            return
        row = self.app.db.get_source(self.offer.source_id)
        source = row["spec"] if row else self.source
        try:
            self.app.manager.create_task(self.detail, source, chapters, self.fmt)
        except Exception as e:
            dialogs.error(self, "加入下载队列失败", friendly_error(e))
            return
        name = self.detail.name
        count = len(chapters)
        fmt = self.fmt.upper()
        self.close()
        self.app.toast(f"已加入下载队列：《{name}》· {count} 章 · {fmt}", "success")
        try:
            self.app.show_page("tasks")
        except Exception:
            pass

    # ------------------------------------------------------------------ 显示 / 关闭
    def show(self):
        self.deiconify()
        try:
            self.transient(self.master.winfo_toplevel())
            self.grab_set()
            self.focus_set()
        except Exception:
            pass
        self.wait_window()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.app.unregister_listener(self._on_event)
        except Exception:
            pass
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass