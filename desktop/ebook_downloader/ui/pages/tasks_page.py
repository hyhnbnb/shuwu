"""下载队列页：任务卡片、进度、暂停/继续/取消、失败重试/跳过、失败章节与日志面板。"""

from __future__ import annotations

import os
import tkinter as tk
from datetime import datetime
from tkinter import ttk

from ...core import settings as settings_mod
from .. import images, theme
from ..theme import C
from ..widgets import (Card, Divider, Pill, ProgressBar, ScrollableFrame, bind_all_children,
                       make_button, truncate)
from .base import BasePage, page_header

STATE_META = {
    "queued": ("等待中", C["panel_alt"], C["muted"], "clock"),
    "running": ("下载中", C["accent_soft"], C["accent"], "download"),
    "pausing": ("正在暂停", C["warn_soft"], C["warn"], "pause"),
    "paused": ("已暂停", C["warn_soft"], C["warn"], "pause"),
    "cancelling": ("正在取消", C["warn_soft"], C["warn"], "cross"),
    "cancelled": ("已取消", C["panel_alt"], C["muted"], "cross"),
    "failed": ("失败", C["danger_soft"], C["danger"], "alert"),
    "done": ("已完成", C["success_soft"], C["success"], "check"),
}

BAR_COLOR = {"queued": C["border_strong"], "running": C["accent"], "pausing": C["warn"], "paused": C["warn"],
             "cancelling": C["warn"], "cancelled": C["muted"], "failed": C["danger"], "done": C["success"]}


def _elapsed_str(task: dict) -> str:
    st = task.get("started_at")
    if not st:
        return "—"
    try:
        start = datetime.strptime(st, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return "—"
    if task["state"] in ("running", "pausing", "cancelling"):
        end = datetime.now()
    else:
        try:
            end = datetime.strptime(task.get("updated_at") or st, "%Y-%m-%d %H:%M:%S")
        except Exception:
            end = datetime.now()
    secs = max(0, int((end - start).total_seconds()))
    return f"{secs // 60:02d}:{secs % 60:02d}"


class TaskCard:
    def __init__(self, page: "TasksPage", task: dict):
        self.page = page
        self.app = page.app
        self.tid = task["id"]
        self.state = None
        self.btns: list = []
        self.frame = Card(page.scroll.inner, radius=14, border=C["border"], shadow=True,
                          shadow_alpha=18, cursor="hand2")
        self.frame.pack(fill="x", pady=(0, 10), padx=2)
        inner = tk.Frame(self.frame, bg=C["panel"])
        inner.pack(fill="x", padx=16, pady=(13, 12))
        self.inner = inner

        head = tk.Frame(inner, bg=C["panel"])
        head.pack(fill="x")

        # 状态图标圆盘
        self.disc_photo = images.badge_photo("download", C["accent"], C["accent_soft"])
        self.disc = tk.Label(head, image=self.disc_photo, bg=C["panel"], bd=0)
        self.disc.pack(side="left")

        tbox = tk.Frame(head, bg=C["panel"])
        tbox.pack(side="left", fill="x", expand=True, padx=(12, 0))
        row1 = tk.Frame(tbox, bg=C["panel"])
        row1.pack(fill="x")
        self.title_lbl = tk.Label(row1, text="", bg=C["panel"], fg=C["text"], font=theme.f("body_bold"), anchor="w")
        self.title_lbl.pack(side="left")
        self.badge = Pill(row1, "", fg=C["muted"], bg=C["panel_alt"], height=20, padx=9)
        self.badge.pack(side="left", padx=(10, 0))

        self.meta_lbl = tk.Label(tbox, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"),
                                 anchor="w", justify="left")
        self.meta_lbl.pack(anchor="w", pady=(4, 0))

        row3 = tk.Frame(inner, bg=C["panel"])
        row3.pack(fill="x", pady=(11, 0))
        self.bar = ProgressBar(row3, height=7, bg=C["panel"], width=120)
        self.bar.pack(side="left", fill="x", expand=True, pady=3)
        self.pct_lbl = tk.Label(row3, text="0 / 0", bg=C["panel"], fg=C["text_soft"], font=theme.f("small_bold"))
        self.pct_lbl.pack(side="right", padx=(12, 0))

        bot = tk.Frame(inner, bg=C["panel"])
        bot.pack(fill="x", pady=(10, 0))
        self.btn_box = tk.Frame(bot, bg=C["panel"])
        self.btn_box.pack(side="right")
        self.status_lbl = tk.Label(bot, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"),
                                   anchor="w", justify="left")
        self.status_lbl.pack(side="left", fill="x", expand=True, padx=(0, 8))
        bot.bind("<Configure>", lambda e, lbl=self.status_lbl, bb=self.btn_box: lbl.configure(
            wraplength=max(120, e.width - bb.winfo_reqwidth() - 12)), add="+")

        self._click_widgets = [inner, head, self.disc, tbox, row1, self.title_lbl, self.meta_lbl,
                               row3, self.bar, self.pct_lbl, bot, self.status_lbl, self.badge]
        bind_all_children(self.frame, lambda e, t=self.tid: page._select(t))
        self.refresh(task)

    def refresh(self, task: dict):
        state = task["state"]
        state_changed = (state != self.state) or (self.state is None)
        self.state = state
        self.task = task
        total = max(0, int(task.get("total") or 0))
        done = min(total, int(task.get("done") or 0)) if total else int(task.get("done") or 0)
        failed = int(task.get("failed") or 0)
        skipped = int(task.get("skipped") or 0)

        title_txt = truncate(task.get("title") or "未命名", 30)
        self.title_lbl.configure(text=title_txt)
        label, bg, fg, icon = STATE_META.get(state, STATE_META["queued"])
        self.badge.set(label, fg=fg, bg=bg)
        self.disc_photo = images.badge_photo(icon, fg, bg)
        self.disc.configure(image=self.disc_photo)

        meta = " · ".join(x for x in [
            truncate(task.get("author") or "未知作者", 8),
            truncate(task.get("source_name") or "未知来源", 8),
            (task.get("fmt") or "txt").upper(),
            f"创建 {(task.get('created_at') or '')[5:16]}",
        ] if x)
        self.meta_lbl.configure(text=meta)

        frac = (done / total) if total else (1.0 if state == "done" else 0.0)
        color = BAR_COLOR.get(state, C["accent"])
        if state in ("running", "pausing", "cancelling"):
            self.bar.set(frac, gradient=(C["accent"], C["accent_2"]))
        else:
            self.bar.set(frac, color=color)
        pct = int(round(frac * 100))
        extra = []
        if failed:
            extra.append(f"失败 {failed}")
        if skipped:
            extra.append(f"跳过 {skipped}")
        self.pct_lbl.configure(text=f"{done}/{total} 章 · {pct}%" + ((" · " + " · ".join(extra)) if extra else ""))

        el = _elapsed_str(task)
        if state == "running":
            secs = 0
            try:
                secs = max(1, (datetime.now() - datetime.strptime(task.get("started_at"), "%Y-%m-%d %H:%M:%S")).total_seconds())
            except Exception:
                pass
            rate = done / secs if secs else 0
            workers = settings_mod.get(self.page.settings, "chapter_workers")
            txt = f"正在下载 · {workers} 线程并发 · 已用 {el} · 约 {rate:.1f} 章/秒"
            color = C["text_soft"]
        elif state == "queued":
            txt = "排队等待中…" + (f"（当前同时下载 {settings_mod.get(self.page.settings, 'max_parallel_tasks')} 个任务）")
            color = C["muted"]
        elif state == "pausing":
            txt = "正在暂停（等待当前章节完成）…"
            color = C["warn"]
        elif state == "cancelling":
            txt = "正在取消（等待当前请求结束）…"
            color = C["warn"]
        elif state == "paused":
            txt = f"已暂停 · 已完成 {done}/{total} 章，点击「继续」从中断处恢复"
            color = C["warn"]
        elif state == "cancelled":
            txt = f"已取消 · 已完成 {done}/{total} 章，点击「继续」可从断点恢复"
            color = C["muted"]
        elif state == "failed":
            txt = task.get("error") or "任务失败"
            color = C["danger"]
        elif state == "done":
            txt = f"已完成 · 用时 {el} · {truncate(task.get('output_path') or '', 44)}"
            color = C["success"]
        else:
            txt, color = "", C["muted"]
        self.status_lbl.configure(text=txt, fg=color)

        if state_changed:
            self._build_buttons(state)

    # ------------------------------------------------------------------ 按钮
    def _act(self, name: str, *args):
        self.page._act(name, self.tid, *args)

    def _build_buttons(self, state: str):
        for w in self.btn_box.winfo_children():
            w.destroy()
        specs: list[tuple[str, str, object, bool]] = []
        if state == "running":
            specs = [("暂停", "secondary", lambda: self._act("pause"), True),
                     ("取消", "danger", lambda: self._act("cancel"), True)]
        elif state == "pausing":
            specs = [("暂停", "secondary", None, False), ("取消", "danger", lambda: self._act("cancel"), True)]
        elif state == "cancelling":
            specs = [("取消", "danger", None, False)]
        elif state == "queued":
            specs = [("取消", "danger", lambda: self._act("cancel"), True)]
        elif state == "paused":
            specs = [("移除", "ghost", lambda: self._act("remove"), True),
                     ("取消", "secondary", lambda: self._act("cancel"), True),
                     ("继续", "accent", lambda: self._act("resume"), True)]
        elif state == "failed":
            specs = [("移除", "ghost", lambda: self._act("remove"), True),
                     ("跳过失败完成", "secondary", lambda: self._act("skip_failed"), True),
                     ("重试失败章节", "accent", lambda: self._act("retry_failed"), True)]
        elif state == "cancelled":
            specs = [("移除", "ghost", lambda: self._act("remove"), True),
                     ("继续", "accent", lambda: self._act("resume"), True)]
        elif state == "done":
            specs = [("移除", "ghost", lambda: self._act("remove"), True),
                     ("打开文件夹", "secondary", lambda: self._act("open_folder"), True),
                     ("打开文件", "accent", lambda: self._act("open_file"), True)]
        for text, kind, cmd, enabled in specs:
            btn = make_button(self.btn_box, text, cmd, kind=kind, small=True)
            btn.pack(side="right", padx=(6, 0))
            if not enabled:
                btn.configure(state="disabled")
            self.btns.append(btn)

    def set_selected(self, selected: bool):
        try:
            self.frame.set_border(C["accent"] if selected else C["border"], 2 if selected else 1)
        except Exception:
            pass


class TasksPage(BasePage):
    def build(self) -> None:
        self.cards: dict[str, TaskCard] = {}
        self._order: list[str] = []
        self.selected: str | None = None
        self._detail_tid: str | None = None
        self._last_log_len = -1
        self._built = False

        _h, right, _sub = page_header(
            self, "下载队列",
            "后台下载、自动重试与断点续传都在这里；关闭应用时未完成的任务会暂停，下次启动可继续。")
        self.summary_box = tk.Frame(right, bg=C["bg"])
        self.summary_box.pack(side="right")

        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=32, pady=(0, 24))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=3, minsize=420)
        body.grid_columnconfigure(1, weight=2, minsize=320)

        self.scroll = ScrollableFrame(body, bg=C["bg"], scrollbar_style="Vertical.TScrollbar")
        self.scroll.grid(row=0, column=0, sticky="nsew", padx=(0, 14))

        # ---------------- 右栏：选中任务详情（失败章节 + 日志） ----------------
        self.detail_card = Card(body)
        self.detail_card.grid(row=0, column=1, sticky="nsew")
        dtop = tk.Frame(self.detail_card, bg=C["panel"])
        dtop.pack(fill="x", padx=18, pady=(14, 12))
        self.detail_title = tk.Label(dtop, text="任务详情", bg=C["panel"], fg=C["text"],
                                     font=theme.f("h2"), anchor="w")
        self.detail_title.pack(anchor="w")
        self.detail_sub = tk.Label(dtop, text="点击左侧任务卡片查看失败章节和下载日志", bg=C["panel"],
                                   fg=C["muted"], font=theme.f("small"), anchor="w", justify="left")
        self.detail_sub.pack(fill="x", pady=(5, 0))
        self.detail_card.bind("<Configure>", lambda e: self.detail_sub.configure(
            wraplength=max(220, e.width - 40)), add="+")
        Divider(self.detail_card).pack(fill="x")

        dbody = tk.Frame(self.detail_card, bg=C["panel"])
        dbody.pack(fill="both", expand=True, padx=18, pady=(12, 16))

        self.fail_title = tk.Label(dbody, text="失败章节", bg=C["panel"], fg=C["text_soft"],
                                   font=theme.f("small_bold"), anchor="w")
        self.fail_title.pack(fill="x")
        self.fail_box = tk.Frame(dbody, bg=C["panel"], height=148)
        self.fail_box.pack(fill="x", pady=(6, 14))
        self.fail_box.pack_propagate(False)
        self.fail_tree = ttk.Treeview(self.fail_box, columns=("idx", "title", "err"), show="headings",
                                      style="Compact.Treeview", height=4, selectmode="browse")
        self.fail_tree.heading("idx", text="#", anchor="center")
        self.fail_tree.heading("title", text="章节", anchor="w")
        self.fail_tree.heading("err", text="失败原因", anchor="w")
        self.fail_tree.column("idx", width=36, minwidth=32, stretch=False, anchor="center")
        self.fail_tree.column("title", width=110, minwidth=70, stretch=True, anchor="w")
        self.fail_tree.column("err", width=150, minwidth=90, stretch=True, anchor="w")
        self.fail_sb = ttk.Scrollbar(self.fail_box, orient="vertical", command=self.fail_tree.yview,
                                     style="Panel.Vertical.TScrollbar")
        self.fail_tree.configure(yscrollcommand=self.fail_sb.set)
        self.fail_tree.pack(side="left", fill="both", expand=True)
        self.fail_sb.pack(side="right", fill="y")
        self.fail_empty = tk.Label(self.fail_box, text="没有失败章节", bg=C["panel"], fg=C["muted"],
                                   font=theme.f("small"))

        tk.Label(dbody, text="下载日志", bg=C["panel"], fg=C["text_soft"], font=theme.f("small_bold"),
                 anchor="w").pack(fill="x")
        self.log_card = Card(dbody, surface=C["code_bg"], border=C["code_bg"], radius=10, shadow=False)
        self.log_card.pack(fill="both", expand=True, pady=(6, 0))
        log_wrap = tk.Frame(self.log_card, bg=C["code_bg"])
        log_wrap.pack(fill="both", expand=True, padx=6, pady=6)
        self.log_text = tk.Text(log_wrap, bg=C["code_bg"], fg=C["code_fg"], font=theme.f("mono_small"),
                                relief="flat", bd=0, padx=8, pady=6, wrap="word", height=8,
                                insertbackground=C["code_bg"], highlightthickness=0,
                                selectbackground=C["code_sel"], selectforeground="#FFFFFF", cursor="arrow")
        lsb = ttk.Scrollbar(log_wrap, orient="vertical", command=self.log_text.yview,
                            style="Code.Vertical.TScrollbar")
        self.log_text.configure(yscrollcommand=lsb.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        lsb.pack(side="right", fill="y")
        self.log_text.insert("end", "（选择任务后显示日志）")
        self.log_text.configure(state="disabled")

    # ------------------------------------------------------------------ 生命周期
    def on_show(self) -> None:
        self.refresh_all()

    def on_event(self, ev: dict) -> None:
        t = ev.get("type")
        if t not in ("task_update", "task_done", "task_removed", "task_log"):
            return
        tid = ev.get("task_id")
        if t == "task_log":
            if tid == self._detail_tid:
                self._render_logs()
            return
        self.refresh_all()
        if tid == self.selected or t == "task_removed":
            self._sync_detail()

    # ------------------------------------------------------------------ 动作
    def _act(self, name: str, tid: str, *args):
        mgr = self.app.manager
        try:
            if name == "pause":
                mgr.pause(tid)
            elif name == "cancel":
                mgr.cancel(tid)
            elif name == "resume":
                if not mgr.resume(tid):
                    self.app.toast("当前状态无法继续，请稍后再试", "warn")
            elif name == "retry_failed":
                n = mgr.retry_failed(tid)
                self.app.toast(f"已重新排队 {n} 个失败章节开始重试" if n else "没有需要重试的失败章节", "info")
            elif name == "skip_failed":
                task = self.db.get_task(tid)
                if task and task["state"] == "failed":
                    n = mgr.skip_failed(tid)
                    self.app.toast(f"已跳过 {n} 个失败章节，继续生成电子书" if n else "没有可跳过的失败章节", "info")
                elif task and task.get("error") and task["state"] in ("paused", "cancelled"):
                    mgr.resume(tid)
            elif name == "remove":
                task = self.db.get_task(tid)
                if task and task["state"] in ("running", "pausing", "cancelling"):
                    self.app.toast("任务正在运行，请先暂停或取消后再移除", "warn")
                    return
                if mgr.remove(tid):
                    if self.selected == tid:
                        self.selected = None
                    self.app.toast("已移除任务记录（书架中的电子书不受影响）", "info")
            elif name == "open_file":
                task = self.db.get_task(tid)
                if task and task.get("output_path"):
                    self.app.open_file(task["output_path"])
            elif name == "open_folder":
                task = self.db.get_task(tid)
                if task and task.get("output_path"):
                    self.app.reveal_path(task["output_path"])
        except Exception as e:
            self.app.toast(f"操作失败：{e}", "error")
        self.refresh_all()
        self._sync_detail()

    # ------------------------------------------------------------------ 刷新
    def refresh_all(self) -> None:
        try:
            tasks = self.db.list_tasks()
        except Exception:
            return
        ids = [t["id"] for t in tasks]
        self._update_summary(tasks)
        if self.selected not in ids:
            self.selected = ids[0] if ids else None
        if (not self._built) or ids != self._order or set(self.cards) != set(ids):
            self._rebuild(tasks)
            self._built = True
        else:
            for t in tasks:
                card = self.cards.get(t["id"])
                if card:
                    card.refresh(t)
        for tid, card in self.cards.items():
            card.set_selected(tid == self.selected)
        self._sync_detail()

    def _update_summary(self, tasks: list[dict]):
        for w in self.summary_box.winfo_children():
            w.destroy()
        running = sum(1 for t in tasks if t["state"] in ("running", "pausing", "cancelling"))
        queued = sum(1 for t in tasks if t["state"] == "queued")
        done = sum(1 for t in tasks if t["state"] == "done")
        failed = sum(1 for t in tasks if t["state"] == "failed")
        paused = sum(1 for t in tasks if t["state"] == "paused") + sum(1 for t in tasks if t["state"] == "cancelled")
        if not tasks:
            tk.Label(self.summary_box, text="暂无下载任务", bg=C["bg"], fg=C["muted"],
                     font=theme.f("small")).pack(side="right")
            return
        chips = []
        if running:
            chips.append((f"进行中 {running}", C["accent"], C["accent_soft"]))
        if queued:
            chips.append((f"等待 {queued}", C["text_soft"], C["panel"]))
        if paused:
            chips.append((f"已暂停 {paused}", C["warn"], C["warn_soft"]))
        if done:
            chips.append((f"已完成 {done}", C["success"], C["success_soft"]))
        if failed:
            chips.append((f"失败 {failed}", C["danger"], C["danger_soft"]))
        for text, fg, bg in reversed(chips):
            Pill(self.summary_box, text, fg=fg, bg=bg, height=24, padx=10).pack(side="right", padx=(6, 0))

    def _rebuild(self, tasks: list[dict]):
        try:
            pos = self.scroll.canvas.yview()[0]
        except Exception:
            pos = 0.0
        for w in self.scroll.inner.winfo_children():
            w.destroy()
        self.cards = {}
        self._order = [t["id"] for t in tasks]
        if not tasks:
            self._build_empty_state()
        else:
            for t in tasks:
                self.cards[t["id"]] = TaskCard(self, t)
        try:
            self.scroll.canvas.configure(scrollregion=self.scroll.canvas.bbox("all"))
            self.scroll.canvas.yview_moveto(pos)
        except Exception:
            pass

    def _build_empty_state(self):
        box = tk.Frame(self.scroll.inner, bg=C["bg"])
        box.pack(pady=(70, 20), anchor="center")
        icon = images.badge_photo("download", C["accent"], C["accent_soft"], 72, 32)
        self._empty_disc = icon
        tk.Label(box, image=icon, bg=C["bg"], bd=0).pack()
        tk.Label(box, text="还没有下载任务", bg=C["bg"], fg=C["text"], font=theme.f("h2")).pack(pady=(14, 6))
        tk.Label(box, text="去搜索页找到喜欢的书，打开详情后点击「下载整本」或「下载选中章节」。\n"
                           "任务会在这里显示进度，失败章节可重试或跳过，暂停后下次也能继续。",
                 bg=C["bg"], fg=C["muted"], font=theme.f("small"), justify="center").pack()
        make_button(box, "去搜索好书", lambda: self.app.show_page("search"), kind="accent").pack(pady=(18, 0))

    # ------------------------------------------------------------------ 选中与详情
    def _select(self, tid: str):
        if tid not in self.cards or tid == self.selected:
            return
        self.selected = tid
        for t, card in self.cards.items():
            card.set_selected(t == tid)
        self._sync_detail()

    def _sync_detail(self):
        task = self.db.get_task(self.selected) if self.selected else None
        if task is None:
            self._detail_tid = None
            self.detail_title.configure(text="任务详情")
            self.detail_sub.configure(text="点击左侧任务卡片查看失败章节和下载日志")
            self._set_fail_rows([])
            self._set_log_text("（选择任务后显示日志）")
            return
        tid = task["id"]
        if tid != self._detail_tid:
            self._detail_tid = tid
            self._last_log_len = -1
        self.detail_title.configure(text=f"任务详情 · 《{truncate(task['title'], 16)}》")
        self.detail_sub.configure(
            text=f"进度 {task['done']}/{task['total']} 章 · 失败 {task['failed']} · 跳过 {task['skipped']}\n"
                 f"来源 {truncate(task['source_name'] or '未知', 14)} · {(task['fmt'] or 'txt').upper()}")
        failed = self.db.list_chapters(tid, states=("failed",))
        self.fail_title.configure(text=f"失败章节（{len(failed)}）" if failed else "失败章节")
        self._set_fail_rows(failed)
        self._render_logs()

    def _set_fail_rows(self, rows: list[dict]):
        for iid in self.fail_tree.get_children():
            self.fail_tree.delete(iid)
        if not rows:
            self.fail_tree.pack_forget()
            self.fail_sb.pack_forget()
            self.fail_empty.pack(expand=True)
            self.fail_empty.configure(text="没有失败章节")
            return
        self.fail_empty.pack_forget()
        if not self.fail_tree.winfo_ismapped():
            self.fail_tree.pack(side="left", fill="both", expand=True)
            self.fail_sb.pack(side="right", fill="y")
        for r in rows:
            self.fail_tree.insert("", "end", values=(r["idx"] + 1, truncate(r["title"], 14),
                                                     truncate(r.get("error") or "", 40)))

    def _render_logs(self):
        if not self._detail_tid:
            return
        lines = self.app.manager.get_logs(self._detail_tid)
        if len(lines) == self._last_log_len:
            return
        self._last_log_len = len(lines)
        text = "\n".join(lines[-200:]) if lines else "（暂无日志）"
        self._set_log_text(text)

    def _set_log_text(self, text: str):
        try:
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.insert("end", text)
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        except Exception:
            pass