"""源仓 yuancang.cc 在线书源导入对话框（阅读平台 / 书源分类）。

数据来自站点的公开接口：
  - 书源列表  GET  https://yuancang.cc/api/v1/sources?page=1&page_size=100&category_id=1&sort=popular&q=关键词
  - 批量导出  POST https://yuancang.cc/api/v1/export   {"ids":[...], "type":"source"}
              → data.export_url（合并的 Legado JSON 数组）
  - 单个下载  GET  https://yuancang.cc/api/v1/sources/<id>/download
转换结果（Legado → 本应用书源）直接写入本机书源库；含 JavaScript 规则、漫画/文件类型的会自动跳过并统计。
"""

from __future__ import annotations

import json
import re
import threading
import tkinter as tk
import uuid
from tkinter import ttk

from ..core import net
from ..core import source as source_mod
from ..core.errors import friendly_error
from . import dialogs, theme
from .theme import C
from .widgets import Card, PlaceholderEntry, make_button, truncate

API_BASE = "https://yuancang.cc"
LIST_PATH = "/api/v1/sources"
EXPORT_PATH = "/api/v1/export"
CATEGORY_ID = 1          # 阅读平台 → 书源
PAGE_SIZE = 100
SORTS = {
    "最多下载": "popular",
    "最新发布": "newest",
    "最近更新": "updated",
    "评分最高": "rating",
    "收藏最多": "favorite",
}
_HEADERS = {
    "Accept": "application/json",
    "Referer": "https://yuancang.cc/platform/1?cat=%E4%B9%A6%E6%BA%90",
    "Origin": "https://yuancang.cc",
}
_API_HEADERS = {"User-Agent": net.DEFAULT_UA, **_HEADERS}

# 在线导入时同样过滤明显的成人 / 非文本类书源
_BLOCK_RE = re.compile(
    r"🔞|🈲|18禁|18\+|r18|nsfw|成人|色情|情色|涩|瑟瑟|里番|黄漫|黄文|h文|肉文|禁漫|工口|绅士|"
    r"福利|约炮|裸聊|招嫖|卖淫|po18|po文学|海棠|漫蛙|禁书|黄片|伦理片|无码|有码|幼女|"
    r"短剧|视频|漫画|听书|音乐|壁纸|图库|磁力|种子|网盘|直播|写真|影视|电影",
    re.I,
)


def _adult_or_skip(name: str, desc: str = "") -> bool:
    return bool(_BLOCK_RE.search(f"{name or ''} {desc or ''}"))


def _fmt_count(n) -> str:
    try:
        n = int(n or 0)
    except Exception:
        return "—"
    if n >= 10000:
        return f"{n / 10000:.1f}万"
    return str(n)


class YuancangDialog(tk.Toplevel):
    def __init__(self, page, app):
        super().__init__(page.winfo_toplevel())
        self.page = page
        self.app = app
        self._req = uuid.uuid4().hex[:10]
        self._closed = False
        self._busy = False
        self._importing = False
        self._items: list[dict] = []
        self._page_no = 1
        self._pages = 1
        self._total = 0
        self._sort_label = "最多下载"
        self._keyword = ""

        self.withdraw()
        self.title("源仓 yuancang.cc · 书源导入（阅读 / 书源）")
        self.configure(bg=C["bg"])
        self.resizable(False, False)

        wrap = tk.Frame(self, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=22, pady=18)

        head = tk.Frame(wrap, bg=C["bg"])
        head.pack(fill="x")
        tk.Label(head, text="源仓 yuancang.cc", bg=C["bg"], fg=C["text"], font=theme.f("h1")).pack(side="left")
        tk.Label(head, text="阅读 · 书源", bg=C["accent_soft"], fg=C["accent"], font=theme.f("tiny_bold"),
                 padx=8, pady=2).pack(side="left", padx=(10, 0))
        tk.Label(wrap, text="来源：yuancang.cc/platform/1?cat=书源（全站书源，每页 100 个）。"
                            "选中一个或多个书源导入，或一键导入本页全部可转换书源；含 JavaScript 规则、"
                            "听书/漫画/文件类书源会自动跳过并统计。",
                 bg=C["bg"], fg=C["muted"], font=theme.f("small"), anchor="w", justify="left",
                 wraplength=860).pack(fill="x", pady=(4, 10))

        # ---------------- 工具栏 + 列表 ----------------
        card = Card(wrap)
        card.pack(fill="x")
        bar = tk.Frame(card, bg=C["panel"])
        bar.pack(fill="x", padx=12, pady=(10, 8))
        self.refresh_btn = make_button(bar, "刷新", lambda: self._load(self._page_no), kind="secondary", small=True)
        self.refresh_btn.pack(side="left")
        self.query = PlaceholderEntry(bar, placeholder="搜书源名 / 简介，回车搜索…", font=theme.f("small"), width=26)
        self.query.pack(side="left", padx=(8, 0), ipady=3)
        self.query.bind("<Return>", lambda e: self._search())
        make_button(bar, "搜索", self._search, kind="secondary", small=True).pack(side="left", padx=(6, 0))
        self.sort_box = ttk.Combobox(bar, state="readonly", width=8, values=list(SORTS.keys()),
                                     font=theme.f("small"))
        self.sort_box.set(self._sort_label)
        self.sort_box.pack(side="left", padx=(10, 0))
        self.sort_box.bind("<<ComboboxSelected>>", lambda e: self._change_sort())

        # 分页放在第二行
        pbar = tk.Frame(card, bg=C["panel"])
        pbar.pack(fill="x", padx=12, pady=(0, 8))
        make_button(pbar, "◀ 上一页", lambda: self._load(self._page_no - 1), kind="ghost", small=True).pack(side="left")
        self.page_lbl = tk.Label(pbar, text="第 1 / 1 页", bg=C["panel"], fg=C["text_soft"], font=theme.f("small"))
        self.page_lbl.pack(side="left", padx=8)
        make_button(pbar, "下一页 ▶", lambda: self._load(self._page_no + 1), kind="ghost", small=True).pack(side="left")
        self.count_lbl = tk.Label(pbar, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"))
        self.count_lbl.pack(side="right")

        box = tk.Frame(card, bg=C["panel"])
        box.pack(fill="x", padx=6, pady=(0, 8))
        self.tree = ttk.Treeview(box, columns=("name", "hot", "rate", "updated", "desc"), show="headings",
                                 selectmode="extended", height=11)
        for col, text, w, anchor, stretch in (
                ("name", "书源名称", 220, "w", False), ("hot", "下载", 64, "center", False),
                ("rate", "评分", 54, "center", False), ("updated", "更新", 86, "center", False),
                ("desc", "简介 / 分组", 420, "w", True)):
            self.tree.heading(col, text=text, anchor=anchor)
            self.tree.column(col, width=w, anchor=anchor, stretch=stretch)
        ysb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview, style="Panel.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="x", expand=True, padx=(6, 0))
        ysb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._update_buttons())

        # ---------------- 状态 ----------------
        self.info = tk.Label(wrap, text="正在获取书源列表…", bg=C["panel_alt"], fg=C["text_soft"],
                             font=theme.f("small"), anchor="w", justify="left", wraplength=840,
                             padx=14, pady=10)
        self.info.pack(fill="x", pady=(12, 0))

        btns = tk.Frame(wrap, bg=C["bg"])
        btns.pack(fill="x", pady=(12, 0))
        self.enable_var = tk.BooleanVar(value=False)
        tk.Checkbutton(btns, text="导入后启用这些书源（默认先停用，导入后可在书源列表筛选后批量启用）",
                       variable=self.enable_var, bg=C["bg"], activebackground=C["bg"], fg=C["text_soft"],
                       selectcolor=C["panel"], font=theme.f("small"), highlightthickness=0, bd=0,
                       cursor="hand2").pack(side="left")
        make_button(btns, "关闭", self.close, kind="secondary").pack(side="right")
        self.import_all_btn = make_button(btns, "导入本页全部", self._import_page, kind="secondary")
        self.import_all_btn.pack(side="right", padx=(0, 8))
        self.import_btn = make_button(btns, "导入所选书源", self._import_selected, kind="accent")
        self.import_btn.pack(side="right", padx=(0, 8))
        self.import_btn.configure(state="disabled")

        dialogs.center_window(self, page, 920, 700)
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

    def _emit(self, **payload):
        payload["req"] = self._req
        self.app.post_event(payload)

    def _set_info(self, text: str, color: str | None = None):
        try:
            self.info.configure(text=text, fg=(color or C["text_soft"]))
        except Exception:
            pass

    def _set_busy(self, busy: bool):
        self._busy = busy
        self._update_buttons()

    def _update_buttons(self):
        if self._closed:
            return
        try:
            st = "disabled" if (self._busy or self._importing) else "normal"
            self.refresh_btn.configure(state=st)
            self.import_all_btn.configure(state=(st if self._items else "disabled"))
            try:
                n = len(self.tree.selection())
            except Exception:
                n = 0
            if n and st == "normal":
                self.import_btn.configure(state="normal", text=f"导入所选书源（{n}）")
            else:
                self.import_btn.configure(state="disabled", text="导入所选书源")
        except Exception:
            pass

    # ------------------------------------------------------------------ 列表加载
    def _search(self):
        self._keyword = self.query.value()
        self._load(1)

    def _change_sort(self):
        self._sort_label = self.sort_box.get() or "最多下载"
        self._load(1)

    def _load(self, page_no: int):
        if self._busy or self._importing or page_no < 1:
            return
        if self._pages and page_no > self._pages:
            return
        self._set_busy(True)
        self._set_info(f"正在获取第 {page_no} 页书源列表…")
        sort = SORTS.get(self._sort_label, "popular")
        kw = self._keyword

        def work():
            try:
                url = (f"{API_BASE}{LIST_PATH}?page={page_no}&page_size={PAGE_SIZE}"
                       f"&category_id={CATEGORY_ID}&sort={sort}")
                if kw:
                    from urllib.parse import quote
                    url += f"&q={quote(kw)}"
                res = net.fetch_text(url, timeout=25, retries=1, headers=_API_HEADERS)
                data = json.loads(res.text)
                self._emit(type="yc_list", page=page_no, data=data, error="")
            except Exception as e:
                self._emit(type="yc_list", page=page_no, data=None, error=friendly_error(e))

        threading.Thread(target=work, name="shuwu-yc-list", daemon=True).start()

    def _apply_list(self, ev: dict):
        self._set_busy(False)
        err = ev.get("error") or ""
        if err:
            self._set_info(f"获取书源列表失败：{err}", C["danger"])
            return
        raw = ev.get("data") or {}
        data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
        data = data or {}
        items = data.get("items") or []
        self._items = items
        self._page_no = int(ev.get("page") or 1)
        total = int(data.get("total") or len(items))
        self._total = total
        self._pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for i, it in enumerate(items):
            tags = " ".join(str(x) for x in (it.get("tag_list") or []))
            desc = " ".join(str(it.get("description") or "").split())
            sub = (tags + " · " + desc).strip(" ·") or "—"
            upd = str(it.get("updated_at") or "")[5:16].replace("T", " ")
            rate = it.get("avg_rating") or 0
            try:
                rate_txt = f"{float(rate):.1f}" if float(rate) > 0 else "—"
            except Exception:
                rate_txt = "—"
            self.tree.insert("", "end", iid=str(it.get("id")), values=(
                str(it.get("name") or "未命名"), _fmt_count(it.get("download_count")),
                rate_txt, upd, truncate(sub, 90)))
        self.page_lbl.configure(text=f"第 {self._page_no} / {self._pages} 页")
        self.count_lbl.configure(text=f"共 {total} 个书源 · 本页 {len(items)} 个")
        if items:
            self._set_info("选中一个或多个书源（按住 Ctrl / Shift 可多选）后点「导入所选书源」，"
                           "或直接点「导入本页全部」批量转换导入。")
        else:
            self._set_info("没有找到匹配的书源，换个关键词试试。", C["warn"])
        self._update_buttons()

    # ------------------------------------------------------------------ 导入
    def _import_selected(self):
        if self._importing or self._busy:
            return
        ids = []
        for iid in self.tree.selection():
            try:
                ids.append(int(iid))
            except Exception:
                pass
        if not ids:
            return
        self._start_import(ids)

    def _import_page(self):
        if self._importing or self._busy or not self._items:
            return
        ids = [int(it["id"]) for it in self._items if it.get("id") is not None]
        if not ids:
            return
        self._start_import(ids)

    def _upsert_specs(self, parsed: list, enable: bool) -> tuple[int, int, int]:
        n_add = n_upd = n_skip = 0
        db = self.app.db
        seen: set[str] = set()
        for it in parsed:
            spec = it.spec
            sid = spec["id"]
            if sid in seen:
                continue
            seen.add(sid)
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

    def _start_import(self, ids: list[int]):
        self._importing = True
        self._update_buttons()
        enable = bool(self.enable_var.get())
        self._set_info(f"正在导出并转换 {len(ids)} 个书源…（数据量较大时需要一点时间）")

        def work():
            try:
                body = json.dumps({"ids": ids, "type": "source"})
                res = net.fetch_text(
                    API_BASE + EXPORT_PATH, method="POST", body=body,
                    headers={**_API_HEADERS, "Content-Type": "application/json"},
                    timeout=90, retries=1)
                resp = json.loads(res.text)
                exp = (resp.get("data") or {}) if isinstance(resp, dict) else {}
                url = str(exp.get("export_url") or "").replace("http://", "https://")
                if not url:
                    raise RuntimeError(f"导出接口未返回下载地址（{resp.get('msg') or resp}）")
                file_res = net.fetch_text(url, timeout=180, retries=1,
                                          headers={"Accept": "application/json", "User-Agent": net.DEFAULT_UA})
                items, _errs = source_mod.parse_import_text(file_res.text)
                ok_items = []
                blocked = 0
                js = 0
                other = 0
                for it in items:
                    if it.spec:
                        if _adult_or_skip(it.raw_name or str(it.spec.get("name") or "")):
                            blocked += 1
                            continue
                        ok_items.append(it)
                    elif "JavaScript" in (it.error or ""):
                        js += 1
                    else:
                        other += 1
                a, u, k = self._upsert_specs(ok_items, enable)
                skipped_note = ""
                if blocked or js or other:
                    parts = []
                    if js:
                        parts.append(f"含 JavaScript {js} 个")
                    if other:
                        parts.append(f"规则不支持/非文本类 {other} 个")
                    if blocked:
                        parts.append(f"非文本或已过滤 {blocked} 个")
                    skipped_note = "；跳过 " + "、".join(parts)
                text = (f"✔ 本次请求 {len(ids)} 个书源 → 可转换 {len(ok_items)} 个："
                        f"新增 {a} 个 · 更新 {u} 个 · 未变跳过 {k} 个{skipped_note}"
                        f"{'（已启用）' if enable else '（均为停用状态，可在书源列表筛选后批量启用）'}")
                self._emit(type="yc_done", ok=True, text=text, error="")
            except Exception as e:
                self._emit(type="yc_done", ok=False, text="", error=friendly_error(e))

        threading.Thread(target=work, name="shuwu-yc-import", daemon=True).start()

    def _apply_done(self, ev: dict):
        self._importing = False
        if ev.get("ok"):
            self._set_info(str(ev.get("text") or "导入完成"), C["success"])
            try:
                self.page._refresh_list()
            except Exception:
                pass
            try:
                self.app.toast("源仓书源导入完成", "success")
            except Exception:
                pass
        else:
            self._set_info(f"✖ 导入失败：{ev.get('error')}", C["danger"])
        self._update_buttons()

    # ------------------------------------------------------------------ 事件
    def _on_event(self, ev: dict):
        if self._closed or ev.get("req") != self._req:
            return
        t = ev.get("type")
        if t == "yc_list":
            self._apply_list(ev)
        elif t == "yc_done":
            self._apply_done(ev)
