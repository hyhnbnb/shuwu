"""Yiove 书源仓库（shuyuan.yiove.com · 书源合集）在线导入对话框。

数据来自站点的公开接口：
  - 合集列表  GET https://shuyuan-api.yiove.com/shuyuan/book-source-collections?page=1&page_size=20
  - 合集内容  GET https://shuyuan-api.yiove.com/import/book-source-collection/<合集 id>   （Legado 书源数组）
转换结果直接写入本机书源库；含 JavaScript 规则或非文本类的书源会自动跳过并在结果里说明。
"""

from __future__ import annotations

import json
import threading
import tkinter as tk
import uuid
from tkinter import ttk

from ..core import net
from ..core import source as source_mod
from ..core.errors import friendly_error
from . import dialogs, theme
from .theme import C
from .widgets import Card, Divider, Pill, make_button, truncate

API_BASE = "https://shuyuan-api.yiove.com"
LIST_PATH = "/shuyuan/book-source-collections"
IMPORT_PATH = "/import/book-source-collection/{cid}"
PAGE_SIZE = 20
SITE_URL = "https://shuyuan.yiove.com/book-source-collections?page={page}&page_size={size}"
_API_HEADERS = {"Accept": "application/json", "Referer": "https://shuyuan.yiove.com/"}


def _fmt_views(n) -> str:
    try:
        n = int(n)
    except Exception:
        return "—"
    if n >= 10000:
        return f"{n / 10000:.1f} 万"
    return str(n)


class RepoDialog(tk.Toplevel):
    def __init__(self, page, app):
        super().__init__(page.winfo_toplevel())
        self.page = page
        self.app = app
        self._req = uuid.uuid4().hex[:10]
        self._closed = False
        self._busy = False
        self._collections: list[dict] = []
        self._page_no = 1
        self._pages = 1
        self._total = 0
        self._selected: dict | None = None
        self._parsed: list | None = None          # 当前选中合集转换后的 ParsedSource 列表
        self._conv = {}                             # 当前选中合集的统计
        self._importing = False

        self.withdraw()
        self.title("Yiove 书源仓库 · 书源合集导入")
        self.configure(bg=C["bg"])
        self.resizable(False, False)

        wrap = tk.Frame(self, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=22, pady=18)

        head = tk.Frame(wrap, bg=C["bg"])
        head.pack(fill="x")
        tk.Label(head, text="Yiove 书源仓库", bg=C["bg"], fg=C["text"], font=theme.f("h1")).pack(side="left")
        self.pill = Pill(head, "在线合集", bg=C["accent_soft"], fg=C["accent"])
        self.pill.pack(side="left", padx=(10, 0))
        tk.Label(wrap, text="来源：shuyuan.yiove.com/book-source-collections（每页 20 个合集，"
                            "与网址的 page / page_size 参数一致）。选中合集即可预览转换结果并导入。",
                 bg=C["bg"], fg=C["muted"], font=theme.f("small"), anchor="w", justify="left",
                 wraplength=740).pack(fill="x", pady=(4, 10))

        # ---------------- 合集列表卡片 ----------------
        card = Card(wrap)
        card.pack(fill="x")
        bar = tk.Frame(card, bg=C["panel"])
        bar.pack(fill="x", padx=12, pady=(10, 6))
        self.refresh_btn = make_button(bar, "刷新", self._reload, kind="secondary", small=True)
        self.refresh_btn.pack(side="left")
        make_button(bar, "◀ 上一页", lambda: self._load(self._page_no - 1), kind="ghost", small=True).pack(side="left", padx=(8, 0))
        self.page_lbl = tk.Label(bar, text="第 1 / 1 页", bg=C["panel"], fg=C["text_soft"], font=theme.f("small"))
        self.page_lbl.pack(side="left", padx=8)
        self.next_btn = make_button(bar, "下一页 ▶", lambda: self._load(self._page_no + 1), kind="ghost", small=True)
        self.next_btn.pack(side="left")
        self.count_lbl = tk.Label(bar, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"))
        self.count_lbl.pack(side="right")

        box = tk.Frame(card, bg=C["panel"])
        box.pack(fill="x", padx=6, pady=(0, 8))
        self.tree = ttk.Treeview(box, columns=("name", "total", "views", "desc"), show="headings",
                                 selectmode="browse", height=9)
        for col, text, w, anchor, stretch in (("name", "合集名称", 190, "w", False),
                                              ("total", "书源数", 62, "center", False),
                                              ("views", "浏览", 62, "center", False),
                                              ("desc", "简介", 380, "w", True)):
            self.tree.heading(col, text=text, anchor=anchor)
            self.tree.column(col, width=w, anchor=anchor, stretch=stretch)
        ysb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview, style="Panel.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="x", expand=True, padx=(6, 0))
        ysb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        # ---------------- 转换预览 / 状态 ----------------
        self.info = tk.Label(wrap, text="正在获取合集列表…", bg=C["panel_alt"], fg=C["text_soft"],
                             font=theme.f("small"), anchor="w", justify="left", wraplength=720,
                             padx=14, pady=10)
        self.info.pack(fill="x", pady=(12, 0))

        btns = tk.Frame(wrap, bg=C["bg"])
        btns.pack(fill="x", pady=(12, 0))
        self.enable_var = tk.BooleanVar(value=False)
        tk.Checkbutton(btns, text="导入后启用这些书源", variable=self.enable_var, bg=C["bg"],
                       activebackground=C["bg"], fg=C["text_soft"], selectcolor=C["panel"],
                       font=theme.f("small"), highlightthickness=0, bd=0, cursor="hand2").pack(side="left")
        self.close_btn = make_button(btns, "关闭", self.close, kind="secondary")
        self.close_btn.pack(side="right")
        self.import_all_btn = make_button(btns, "导入本页全部合集…", self._import_page, kind="secondary")
        self.import_all_btn.pack(side="right", padx=(0, 8))
        self.import_btn = make_button(btns, "导入所选合集", self._import_selected, kind="accent")
        self.import_btn.pack(side="right", padx=(0, 8))
        self.import_btn.configure(state="disabled")

        dialogs.center_window(self, page, 880, 660)
        self.protocol("WM_DELETE_WINDOW", self.close)
        app.register_listener(self._on_event)
        self.after(60, lambda: self._load(1))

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

    def _fit(self):
        """按当前内容调整窗口高度，避免底部按钮被裁掉。"""
        try:
            self.update_idletasks()
            w = max(880, self.winfo_reqwidth())
            h = max(660, self.winfo_reqheight())
            if self.winfo_width() != w or self.winfo_height() != h:
                dialogs.center_window(self, self.page, w, h)
        except Exception:
            pass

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

    # ------------------------------------------------------------------ 事件（后台线程 → UI）
    def _emit(self, **payload):
        payload["req"] = self._req
        self.app.post_event(payload)

    def _set_busy(self, busy: bool):
        self._busy = busy
        st = ("disabled" if busy else "normal")
        try:
            self.refresh_btn.configure(state=st)
            if not self._importing:
                self.import_all_btn.configure(state=st)
        except Exception:
            pass

    # ------------------------------------------------------------------ 合集列表
    def _reload(self):
        self._load(self._page_no)

    def _load(self, page_no: int):
        if self._busy or self._importing or page_no < 1 or (self._pages and page_no > self._pages):
            return
        self._set_busy(True)
        self.info.configure(text=f"正在获取合集列表（第 {page_no} 页）…", fg=C["text_soft"])

        def work():
            try:
                url = f"{API_BASE}{LIST_PATH}?page={page_no}&page_size={PAGE_SIZE}"
                res = net.fetch_text(url, timeout=20, retries=1, headers=_API_HEADERS)
                data = json.loads(res.text)
                self._emit(type="repo_list", page=page_no, data=data, error="")
            except Exception as e:
                self._emit(type="repo_list", page=page_no, data=None, error=friendly_error(e))

        threading.Thread(target=work, name="shuwu-repo-list", daemon=True).start()

    def _apply_list(self, ev: dict):
        self._set_busy(False)
        err = ev.get("error") or ""
        if err:
            self.info.configure(text=f"获取合集列表失败：{err}", fg=C["danger"])
            return
        data = ev.get("data") or {}
        items = data.get("items") or []
        self._collections = items
        self._page_no = int(ev.get("page") or 1)
        self._pages = max(1, int(data.get("pages") or 1))
        self._total = int(data.get("total") or len(items))
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for i, it in enumerate(items):
            desc = " ".join(str(it.get("description") or "").split())
            self.tree.insert("", "end", iid=str(i), values=(
                str(it.get("name") or "未命名合集"), it.get("total", 0),
                _fmt_views(it.get("view_total")), truncate(desc, 120) or "—"))
        self.page_lbl.configure(text=f"第 {self._page_no} / {self._pages} 页")
        self.count_lbl.configure(text=f"共 {self._total} 个合集 · 本页 {len(items)} 个")
        self._selected = None
        self._parsed = None
        self._conv = {}
        self._update_buttons()
        self.info.configure(text=f"已获取第 {self._page_no} 页的 {len(items)} 个合集。选中一个合集查看可转换的书源数量。",
                            fg=C["text_soft"])
        self._fit()

    # ------------------------------------------------------------------ 选中合集 → 获取并转换
    def _on_select(self, _e=None):
        if self._busy or self._importing:
            return
        sel = self.tree.selection()
        if not sel:
            return
        try:
            col = self._collections[int(sel[0])]
        except Exception:
            return
        if self._selected and self._selected.get("id") == col.get("id") and self._parsed is not None:
            return
        self._selected = col
        self._parsed = None
        self._conv = {}
        self._update_buttons()
        total = int(col.get("total") or 0)
        self.info.configure(text=f"正在获取并转换「{truncate(col.get('name'), 30)}」（{total} 个书源）… 大合集可能需要十几秒",
                            fg=C["text_soft"])
        cid = col.get("id")
        name = col.get("name")

        def work():
            try:
                url = API_BASE + IMPORT_PATH.format(cid=cid)
                res = net.fetch_text(url, timeout=120, retries=1, headers=_API_HEADERS)
                items, errs = source_mod.parse_import_text(res.text)
                ok_items = [it for it in items if it.spec]
                js = sum(1 for it in items if (not it.spec) and "JavaScript" in (it.error or ""))
                other = sum(1 for it in items if not it.spec) - js
                conv = {"name": name, "total_items": len(items), "ok": len(ok_items), "js": js,
                        "other": max(0, other), "errs": errs[:2],
                        "warn": sum(1 for it in ok_items if it.warnings)}
                self._emit(type="repo_convert", cid=cid, ok=True, parsed=ok_items, conv=conv, error="")
            except Exception as e:
                self._emit(type="repo_convert", cid=cid, ok=False, parsed=None, conv=None,
                           error=friendly_error(e))

        threading.Thread(target=work, name="shuwu-repo-convert", daemon=True).start()

    def _apply_convert(self, ev: dict):
        col = self._selected or {}
        if ev.get("cid") != col.get("id"):
            return
        if not ev.get("ok"):
            self._parsed = None
            self._conv = {}
            self.info.configure(text=f"获取「{truncate(col.get('name'), 26)}」失败：{ev.get('error')}",
                                fg=C["danger"])
            self._update_buttons()
            return
        conv = ev.get("conv") or {}
        parsed = ev.get("parsed") or []
        self._parsed = parsed
        self._conv = conv
        existing = 0
        try:
            for it in parsed:
                if self.db_get(it.spec["id"]):
                    existing += 1
        except Exception:
            existing = 0
        txt = (f"「{truncate(col.get('name'), 26)}」：原始 {conv.get('total_items', 0)} 个书源 → "
               f"可转换 {conv.get('ok', 0)} 个（其中 {existing} 个已存在，导入时按内容更新）")
        extra = []
        if conv.get("js"):
            extra.append(f"含 JavaScript {conv['js']} 个（跳过）")
        if conv.get("other"):
            extra.append(f"规则无法转换 {conv['other']} 个（跳过）")
        if conv.get("warn"):
            extra.append(f"{conv['warn']} 个有部分规则未转换")
        if extra:
            txt += "；" + "，".join(extra)
        if not parsed:
            txt += "。没有可导入的书源，换一个合集试试吧。"
        self.info.configure(text=txt, fg=(C["text_soft"] if parsed else C["warn"]))
        self._update_buttons()
        self._fit()

    def db_get(self, sid: str):
        try:
            return self.app.db.get_source(sid)
        except Exception:
            return None

    def _update_buttons(self):
        if self._closed:
            return
        try:
            if self._importing:
                self.import_btn.configure(state="disabled")
                self.import_all_btn.configure(state="disabled")
                return
            if self._parsed:
                self.import_btn.configure(state="normal", text=f"导入所选合集（{len(self._parsed)}）")
            else:
                self.import_btn.configure(state="disabled", text="导入所选合集")
            self.import_all_btn.configure(state=("normal" if self._collections and not self._busy else "disabled"))
        except Exception:
            pass

    # ------------------------------------------------------------------ 导入
    def _upsert_specs(self, parsed: list, enable: bool) -> tuple[int, int, int]:
        """把转换好的书源写入书源库。返回 (新增, 更新, 未变跳过)。"""
        n_add = n_upd = n_skip = 0
        db = self.app.db
        for it in parsed:
            spec = it.spec
            sid = spec["id"]
            old = db.get_source(sid)
            if old is not None:
                cur = dict(old["spec"])
                a, b = dict(spec), dict(cur)
                a["enabled"] = b["enabled"] = True
                if a == b:
                    n_skip += 1
                    continue
                db.upsert_source(spec, enabled=bool(enable) or bool(old["enabled"]), keep_test=False)
                n_upd += 1
            else:
                db.upsert_source(spec, enabled=enable, keep_test=False)
                n_add += 1
            try:
                self.app.health.reset(sid)
            except Exception:
                pass
        return n_add, n_upd, n_skip

    def _import_selected(self):
        if not self._parsed or self._importing:
            return
        parsed = list(self._parsed)
        enable = bool(self.enable_var.get())
        self._importing = True
        self._update_buttons()
        self.info.configure(text=f"正在导入 {len(parsed)} 个书源…", fg=C["text_soft"])

        def work():
            try:
                a, u, k = self._upsert_specs(parsed, enable)
                self._emit(type="repo_import", ok=True, n_add=a, n_upd=u, n_skip=k,
                           text=f"导入完成：新增 {a} 个 · 更新 {u} 个 · 未变跳过 {k} 个"
                                f"{'（已启用）' if enable else '（未启用，可在书源列表里筛选后批量启用）'}",
                           error="")
            except Exception as e:
                self._emit(type="repo_import", ok=False, error=friendly_error(e))

        threading.Thread(target=work, name="shuwu-repo-import", daemon=True).start()

    def _apply_import(self, ev: dict):
        self._importing = False
        if ev.get("ok"):
            self.info.configure(text="✔ " + str(ev.get("text") or "导入完成"), fg=C["success"])
            self._fit()
            try:
                self.page._refresh_list()
                self.page.app.toast(str(ev.get("text") or "书源导入完成"), "success")
            except Exception:
                pass
            self._update_buttons()
        else:
            self.info.configure(text=f"✖ 导入失败：{ev.get('error')}", fg=C["danger"])
            self._update_buttons()

    def _import_page(self):
        if self._importing or self._busy or not self._collections:
            return
        total_raw = sum(int(c.get("total") or 0) for c in self._collections)
        if not dialogs.confirm(self, "导入本页全部合集",
                               f"将依次获取并导入第 {self._page_no} 页的 {len(self._collections)} 个合集"
                               f"（页面上合计 {total_raw} 个书源，数据量较大，可能耗时数十秒到数分钟）。\n\n"
                               "只导入本应用能转换的文本类书源（含 JavaScript 的会自动跳过），"
                               "去重后写入书源库。导入后可在书源列表里筛选、批量启用。",
                               ok_text="开始导入"):
            return
        cols = list(self._collections)
        enable = bool(self.enable_var.get())
        self._importing = True
        self._update_buttons()

        def work():
            n_add = n_upd = n_skip = 0
            failed = 0
            for i, col in enumerate(cols, 1):
                self._emit(type="repo_progress", i=i, n=len(cols), name=col.get("name", ""),
                           n_add=n_add, n_upd=n_upd)
                try:
                    url = API_BASE + IMPORT_PATH.format(cid=col.get("id"))
                    res = net.fetch_text(url, timeout=180, retries=1, headers=_API_HEADERS)
                    items, _errs = source_mod.parse_import_text(res.text)
                    parsed = [it for it in items if it.spec]
                    a, u, k = self._upsert_specs(parsed, enable)
                    n_add += a
                    n_upd += u
                    n_skip += k
                except Exception:
                    failed += 1
            self._emit(type="repo_import", ok=True, n_add=n_add, n_upd=n_upd, n_skip=n_skip,
                       text=f"本页合集导入完成：新增 {n_add} 个 · 更新 {n_upd} 个 · 未变跳过 {n_skip} 个"
                            + (f" · {failed} 个合集获取失败" if failed else "")
                            + ("" if enable else "（均为停用状态，可在书源列表筛选后批量启用）"),
                       error="")

        threading.Thread(target=work, name="shuwu-repo-import-all", daemon=True).start()

    # repo_progress 事件（在上面 _on_event 中转发）
    def _on_event(self, ev: dict):
        if self._closed or ev.get("req") != self._req:
            return
        t = ev.get("type")
        if t == "repo_list":
            self._apply_list(ev)
        elif t == "repo_convert":
            self._apply_convert(ev)
        elif t == "repo_import":
            self._apply_import(ev)
        elif t == "repo_progress":
            self.info.configure(
                text=f"正在导入第 {ev.get('i')}/{ev.get('n')} 个合集：{truncate(ev.get('name'), 24)} …"
                     f"（已新增 {ev.get('n_add', 0)} 个，更新 {ev.get('n_upd', 0)} 个）",
                fg=C["text_soft"])
            self._fit()