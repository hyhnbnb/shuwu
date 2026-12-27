"""书源管理页：列表、编辑（JSON）、新建模板、导入/导出、启用停用、测试、更新、演示服务控制。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import uuid
from tkinter import filedialog, ttk
from urllib.parse import urlparse

from ...core import engine, net, paths
from ...core import settings as settings_mod
from ...core import source as source_mod
from ...core.errors import SourceConfigError, friendly_error
from .. import dialogs, theme
from ..theme import C
from ..widgets import Card, Divider, PlaceholderEntry, make_button, truncate
from .base import BasePage, page_header

RULE_HELP = """书源是一个 JSON 对象，用声明式选择器描述「怎么搜索、怎么取详情、怎么取目录、怎么取正文」，不执行 JavaScript。

## 一、书源基本字段
- id：唯一标识（2–48 位字母/数字/_-.），导入同 ID 的书源会覆盖更新
- name / version / group / description：名称、版本、分组、说明
- baseUrl：站点根地址；提取到的相对地址会基于它补全为绝对地址
- updateUrl：可选，指向「返回同 ID 书源 JSON」的地址，供「更新书源」使用
- testKeyword：可选，「测试书源」时使用的搜索关键词（不填则用「书」）
- engine（可选）：内置正文引擎。目前只支持 fanqie：番茄小说的正文在官方 App 的签名接口里、网页声明式规则取不到，填 "engine": "fanqie" 后「正文」环节交给内置引擎（匿名设备池 + 请求签名 + AES 解密）；此时 content.content 写占位 @raw 即可。仅内置「番茄小说」书源使用，其他站点请留空。
- request：headers（请求头）、timeout（超时秒数）、retries（搜索/详情/目录请求失败后的重试次数）、delay（同一书源两次请求的最小间隔秒数）、encoding（auto 或 utf-8 / gbk 等）

## 二、四个环节
- search：url（搜索地址模板）、method / body（可选，POST 用）、list（结果列表选择器）、fields（name、author、bookUrl、coverUrl、intro、latest）
- detail：url（默认 {{bookUrl}}）、fields（name、author、coverUrl、intro、status、wordCount、lastChapter、tocUrl、contentUrl）
- toc：url（默认用详情里的 tocUrl 或 bookUrl）、list、fields（title、url）；list 留空 = 整本单章模式
- content：url（默认 {{chapterUrl}}）、content（正文选择器）
所有字段都可以留空：留空的详情字段会沿用搜索结果的对应信息。

## 三、选择器语法
- 默认或 @css: 按 CSS 解析 HTML：tag、.class、#id、[attr=value]、后代（空格）、>、+、~、:first-child、:nth-child(n)、:contains("文字")、:not(...)、逗号分组
  末尾追加 @属性 取属性：h3 a@text、img@src、a@href、div@html、span@ownText；.0 / .1 表示取第几个匹配（兼容 Legado）
- @json: 轻量 JSONPath：$.books[*]、$.title、$['image/jpeg']、$..name、[0]、[-1]、[*]（暂不支持 [?()] 过滤表达式）
- @xpath: 直接写 XPath：//div[@id='content']/p/text()
- @regex: 在原始响应文本中匹配；有捕获组取第 1 组，列表模式下取全部匹配
- @raw：整段原始响应（纯文本正文）；@html / @text：节点 HTML 或文本
- A || B：依次尝试，先得到非空结果的生效（例：@json:$.a || @json:$.b）
- 选择器##正则##替换：对结果做正则替换，可连续多组；替换中用 $1 引用捕获组
  例：@css:h1@text##^《(.*)》$##$1    @css:p.author@text##^作者[:：]\\s*##

## 四、地址模板与变量
- search.url 中可用 {{key}}（关键词，默认自动 URL 编码；{{key|raw}} 不编码）与 {{page}}
- 各地址模板可用 {{bookUrl}}、{{tocUrl}}、{{chapterUrl}}、{{name}}、{{author}}、{{baseUrl}} 以及搜索结果里的字段
- detail.fields 可写 tocUrl / contentUrl 来指定目录/正文的取址
- 过滤器：{{key|url}} URL 编码、{{key|raw}} 原样、|lower、|upper、|trim
- 列表字段模板里可直接内联取值：tpl:/api/book/{{@json:$.id}}

## 五、Legado（阅读）书源
- 可导入常见 Legado 字段：bookSourceName、bookSourceUrl、searchUrl（含 ,{method,body,charset,headers} 选项）、ruleSearch、ruleBookInfo、ruleToc、ruleContent.content
- tag.a、class.foo、id.bar、@href、@text、@html、text、href 等写法会尽量自动转换
- 含 JavaScript（<js> / @js:）的规则不支持；必需字段含 JS 时该书源会被拒绝导入并说明原因

## 六、常见失败与处理
- 搜索无结果：先换关键词；用「测试书源」看是哪一步失败（搜索 / 详情 / 目录 / 正文）
- 正文为空：正文选择器可能失效、章节需要登录或被站点拦截 → 修改规则、换来源或稍后重试
- 请求超时 / 403 / 429：检查网络或代理、调大 request.delay、降低搜索并发；连续失败的书源会自动冷却
- 书源失效后的更新：配置 updateUrl 后点「更新书源」，或用「导入」导入同 ID 的新版本 JSON 覆盖
- 内置「番茄小说」书源（engine=fanqie）：正文由内置引擎按官方 App 网关逐章取回并解密，约 1–2 秒/章；被限流时会自动注册新的匿名设备并放慢节奏。页头「番茄账号」可打开可浏览的登录窗口登录番茄账号（登录后取正文会带上账号 Cookie）。付费章节（needPay=1）拿不到正文，下载时会记为失败章节，可「跳过失败章节完成」其余章节。设备池文件在数据目录的 fanqie/devices.json。"""

_STEP_NAMES = ["配置校验", "搜索", "详情", "目录", "正文"]


# ===========================================================================
# 书源测试报告对话框
# ===========================================================================

class TestReportDialog(tk.Toplevel):
    def __init__(self, app, parent, name: str, keyword: str, req_id: str):
        super().__init__(parent)
        self.app = app
        self._req = req_id
        self._closed = False
        self.report: dict | None = None
        self.withdraw()
        self.title(f"测试书源 · {name}")
        self.configure(bg=C["bg"])
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)

        wrap = tk.Frame(self, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=24, pady=20)
        tk.Label(wrap, text="书源测试", bg=C["bg"], fg=C["text"], font=theme.f("h1"), anchor="w").pack(fill="x")
        tk.Label(wrap, text=f"「{truncate(name, 40)}」 · 测试关键词：「{keyword}」 · 依次验证 配置 → 搜索 → 详情 → 目录 → 正文",
                 bg=C["bg"], fg=C["muted"], font=theme.f("small"), anchor="w", justify="left",
                 wraplength=640).pack(fill="x", pady=(4, 10))

        card = Card(wrap)
        card.pack(fill="x")
        self.rows: dict[str, dict] = {}
        box = tk.Frame(card, bg=C["panel"])
        box.pack(fill="x", padx=18, pady=12)
        for i, sname in enumerate(_STEP_NAMES):
            if i:
                Divider(box).pack(fill="x", pady=5)
            head = tk.Frame(box, bg=C["panel"])
            head.pack(fill="x")
            glyph = tk.Label(head, text="⏳", bg=C["panel"], fg=C["muted"], font=theme.f("body_bold"), width=2)
            glyph.pack(side="left")
            tk.Label(head, text=sname, bg=C["panel"], fg=C["text"], font=theme.f("body_bold"), anchor="w").pack(side="left")
            ms = tk.Label(head, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"))
            ms.pack(side="right")
            detail = tk.Label(box, text="等待中…", bg=C["panel"], fg=C["muted"], font=theme.f("small"),
                              anchor="w", justify="left", wraplength=590)
            detail.pack(fill="x", padx=(24, 0), pady=(2, 2))
            self.rows[sname] = {"glyph": glyph, "ms": ms, "detail": detail}

        self.banner = tk.Label(wrap, text="正在测试，请稍候…", bg=C["panel_alt"], fg=C["text_soft"],
                               font=theme.f("body_bold"), anchor="w", padx=16, pady=12, justify="left",
                               wraplength=620)
        self.banner.pack(fill="x", pady=(12, 0))
        btns = tk.Frame(wrap, bg=C["bg"])
        btns.pack(fill="x", pady=(14, 0))
        self.close_btn = make_button(btns, "关闭", self.close, kind="secondary")
        self.close_btn.pack(side="right")

        dialogs.center_window(self, parent, 680, 560)
        self.protocol("WM_DELETE_WINDOW", self.close)
        app.register_listener(self._on_event)

    def show(self):
        self.deiconify()
        try:
            self.transient(self.master.winfo_toplevel())
            self.grab_set()
            self.focus_set()
        except Exception:
            pass
        self.wait_window()
        return self.report

    def _on_event(self, ev: dict):
        if self._closed or ev.get("req_id") != self._req:
            return
        if ev.get("type") == "test_step":
            self._apply_step(ev.get("step") or {})
        elif ev.get("type") == "test_done":
            self._finish(ev.get("report") or {})

    def _apply_step(self, st: dict):
        row = self.rows.get(st.get("name", ""))
        if not row:
            return
        ok = bool(st.get("ok"))
        row["glyph"].configure(text=("✔" if ok else "✖"), fg=(C["success"] if ok else C["danger"]))
        row["ms"].configure(text=f"{st.get('ms', 0)} ms")
        row["detail"].configure(text=st.get("detail") or "（无输出）", fg=(C["text_soft"] if ok else C["danger"]))

    def _finish(self, rep: dict):
        self.report = rep
        for row in self.rows.values():
            if row["glyph"].cget("text") == "⏳":
                row["glyph"].configure(text="–", fg=C["muted"])
                row["detail"].configure(text="未执行（前一步未通过）", fg=C["muted"])
        total = sum(int(s.get("ms") or 0) for s in rep.get("steps", []))
        if rep.get("ok"):
            self.banner.configure(text=f"✔ 测试通过 —— 5 个环节全部正常，总耗时 {total} ms。", bg=C["success_soft"], fg=C["success"])
        else:
            self.banner.configure(text=f"✖ 测试未通过 —— {truncate(rep.get('error') or '未知错误', 170)}",
                                  bg=C["danger_soft"], fg=C["danger"])
        self.close_btn.configure(style="Accent.TButton")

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


# ===========================================================================
# 新建书源模板选择
# ===========================================================================

class TemplateDialog(tk.Toplevel):
    OPTIONS = [
        ("json", "JSON 接口书源", "目标站点的搜索、详情、目录、正文都是 JSON 接口（用 @json: JSONPath 取值）。"),
        ("html", "HTML 网站书源", "目标站点是普通网页（用 CSS 选择器解析搜索页、详情页、目录页、正文页）。"),
        ("blank", "空白书源", "从零开始填写全部规则，适合已经熟悉规则的进阶用户。"),
    ]

    def __init__(self, parent):
        super().__init__(parent)
        self.result: str | None = None
        self.withdraw()
        self.title("新建书源")
        self.configure(bg=C["bg"])
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        wrap = tk.Frame(self, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=24, pady=20)
        tk.Label(wrap, text="选择书源模板", bg=C["bg"], fg=C["text"], font=theme.f("h1"), anchor="w").pack(fill="x")
        tk.Label(wrap, text="模板会生成一份可直接编辑的示例规则，保存前可以先点「测试书源」验证。",
                 bg=C["bg"], fg=C["muted"], font=theme.f("small"), anchor="w").pack(fill="x", pady=(4, 12))
        for kind, title, desc in self.OPTIONS:
            card = Card(wrap, surface=C["panel"], border=C["border"], radius=12, shadow=False, cursor="hand2")
            card.pack(fill="x", pady=5)
            inner = tk.Frame(card, bg=C["panel"])
            inner.pack(fill="x", padx=16, pady=11)
            tk.Label(inner, text=title, bg=C["panel"], fg=C["text"], font=theme.f("body_bold"), anchor="w").pack(fill="x")
            tk.Label(inner, text=desc, bg=C["panel"], fg=C["muted"], font=theme.f("small"), anchor="w",
                     justify="left", wraplength=520).pack(fill="x", pady=(3, 0))
            for w in (card, inner) + tuple(inner.winfo_children()):
                w.bind("<Button-1>", lambda e, k=kind: self._pick(k))
                w.bind("<Enter>", lambda e, c=card: c.set_border(C["accent"]))
                w.bind("<Leave>", lambda e, c=card: c.set_border(C["border"]))
        row = tk.Frame(wrap, bg=C["bg"])
        row.pack(fill="x", pady=(12, 0))
        make_button(row, "取消", self._cancel).pack(side="right")
        self.bind("<Escape>", lambda e: self._cancel())
        dialogs.center_window(self, parent, 620, 420)
        self.protocol("WM_DELETE_WINDOW", self._cancel)

    def _pick(self, kind: str):
        self.result = kind
        self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()

    def show(self):
        self.deiconify()
        try:
            self.grab_set()
            self.focus_set()
        except Exception:
            pass
        self.wait_window()
        return self.result


# ===========================================================================
# 导入预览对话框
# ===========================================================================

class ImportPreviewDialog(tk.Toplevel):
    def __init__(self, parent, plan: list[dict], notes: list[str]):
        super().__init__(parent)
        self.confirmed = False
        self.withdraw()
        self.title("导入书源预览")
        self.configure(bg=C["bg"])
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        wrap = tk.Frame(self, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=24, pady=20)
        tk.Label(wrap, text="导入预览", bg=C["bg"], fg=C["text"], font=theme.f("h1"), anchor="w").pack(fill="x")
        n_add = sum(1 for p in plan if p["action"] == "add")
        n_upd = sum(1 for p in plan if p["action"] == "update")
        n_skip = sum(1 for p in plan if p["action"] == "skip")
        n_bad = sum(1 for p in plan if p["action"] == "invalid")
        tk.Label(wrap, text=f"可导入：新增 {n_add} 个 · 更新 {n_upd} 个 · 跳过 {n_skip} 个 · 无效 {n_bad} 个",
                 bg=C["bg"], fg=C["muted"], font=theme.f("small"), anchor="w").pack(fill="x", pady=(4, 10))

        card = Card(wrap)
        card.pack(fill="both", expand=True)
        txt = tk.Text(card, bg=C["panel"], fg=C["text_soft"], font=theme.f("small"), wrap="word",
                      relief="flat", bd=0, padx=14, pady=10, height=12, width=78, cursor="arrow",
                      highlightthickness=0, spacing1=2, spacing3=4)
        sb = ttk.Scrollbar(card, orient="vertical", command=txt.yview, style="Panel.Vertical.TScrollbar")
        txt.configure(yscrollcommand=sb.set)
        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        txt.tag_configure("add", foreground=C["success"], font=theme.f("small_bold"))
        txt.tag_configure("update", foreground=C["warn"], font=theme.f("small_bold"))
        txt.tag_configure("skip", foreground=C["muted"], font=theme.f("small_bold"))
        txt.tag_configure("bad", foreground=C["danger"], font=theme.f("small_bold"))
        txt.tag_configure("dim", foreground=C["muted"], font=theme.f("tiny"))
        for p in plan:
            tag = {"add": "add", "update": "update", "skip": "skip", "invalid": "bad"}[p["action"]]
            txt.insert("end", p["line"] + "\n", tag)
            if p.get("sub"):
                txt.insert("end", "    " + p["sub"] + "\n", "dim")
        for n in notes:
            txt.insert("end", n + "\n", "bad")
        txt.configure(state="disabled")

        row = tk.Frame(wrap, bg=C["bg"])
        row.pack(fill="x", pady=(14, 0))
        importable = n_add + n_upd
        make_button(row, f"确认导入（{importable} 个）" if importable else "关闭", self._ok,
                    kind=("accent" if importable else "secondary")).pack(side="right")
        if importable:
            make_button(row, "取消", self._cancel).pack(side="right", padx=(0, 8))
        self.bind("<Escape>", lambda e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        dialogs.center_window(self, parent, 720, 560)

    def _ok(self):
        self.confirmed = True
        self.destroy()

    def _cancel(self):
        self.confirmed = False
        self.destroy()

    def show(self) -> bool:
        self.deiconify()
        try:
            self.grab_set()
            self.focus_set()
        except Exception:
            pass
        self.wait_window()
        return self.confirmed


# ===========================================================================
# 书源页面
# ===========================================================================

class SourcesPage(BasePage):
    ROW_LIMIT = 600          # 表格一次最多渲染的行数；其余用筛选框定位或点「显示更多」

    def build(self) -> None:
        self.rows: list[dict] = []
        self.row_map: dict[str, dict] = {}
        self.current_id: str | None = None
        self.current_is_new = False
        self._dirty = False
        self._set_text_loading = False
        self._select_guard = False
        self._req_import = ""
        self._req_update = ""
        self._demo_proc = None
        self._demo_running = False
        self._demo_check_busy = False
        self._original_text = ""
        self._filter_text = ""
        self._filter_job = None
        self._row_limit = self.ROW_LIMIT      # 表格一次最多渲染多少行（几千个书源时 Tk Treeview 会很慢）

        _h, right, _sub = page_header(
            self, "书源管理",
            "可配置的多书源规则：新建 / 导入 / 启用停用 / 测试 / 更新；支持本应用 JSON 规则与常用 Legado（阅读）书源字段。")
        make_button(right, "规则语法说明", self._show_rule_help, kind="secondary", small=True, icon="book").pack(side="right")
        self.fq_btn = make_button(right, "番茄账号 · 未登录", self._open_fanqie_account,
                                  kind="secondary", small=True)
        self.fq_btn.pack(side="right", padx=(0, 6))

        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=30, pady=(0, 22))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)
        body.grid_columnconfigure(0, weight=0, minsize=440)

        # ---------------- 左侧：书源列表 ----------------
        left = Card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        toolbar = tk.Frame(left, bg=C["panel"])
        toolbar.pack(fill="x", padx=14, pady=(12, 8))
        make_button(toolbar, "新建", self._new_source, kind="accent", small=True, icon="plus").pack(side="left")
        self.import_btn = make_button(toolbar, "导入 ▾", lambda: self._popup_import_menu(self.import_btn),
                                      kind="secondary", small=True)
        self.import_btn.pack(side="left", padx=(6, 0))
        make_button(toolbar, "导出", self._export_sources, kind="secondary", small=True).pack(side="left", padx=(6, 0))
        make_button(toolbar, "删除", self._delete_source, kind="danger", small=True, icon="trash").pack(side="right")

        # 筛选行：书源较多（例如导入书源仓库合集后上千个）时用来快速定位
        frow = tk.Frame(left, bg=C["panel"])
        frow.pack(fill="x", padx=14, pady=(0, 6))
        self.filter_entry = PlaceholderEntry(frow, placeholder="筛选：名称 / 分组 / ID…", font=theme.f("small"),
                                            bg=C["panel_alt"], fg=C["text"], highlightthickness=1,
                                            highlightbackground=C["border"], highlightcolor=C["accent"])
        self.filter_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.filter_entry.bind("<KeyRelease>", self._on_filter_key)
        self.batch_btn = make_button(frow, "批量 ▾", lambda: self._popup_batch_menu(self.batch_btn),
                                     kind="secondary", small=True)
        self.batch_btn.pack(side="right", padx=(6, 0))

        self.list_box = tk.Frame(left, bg=C["panel"])
        self.list_box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(self.list_box, columns=("name", "status", "version", "group"),
                                 show="headings", selectmode="browse", height=11)
        self.tree.heading("name", text="书源名称", anchor="w")
        self.tree.heading("status", text="状态", anchor="center")
        self.tree.heading("version", text="版本", anchor="center")
        self.tree.heading("group", text="分组", anchor="w")
        self.tree.column("name", width=172, minwidth=110, stretch=True, anchor="w")
        self.tree.column("status", width=56, minwidth=48, stretch=False, anchor="center")
        self.tree.column("version", width=50, minwidth=44, stretch=False, anchor="center")
        self.tree.column("group", width=72, minwidth=48, stretch=False, anchor="w")
        ysb = ttk.Scrollbar(self.list_box, orient="vertical", command=self.tree.yview,
                            style="Panel.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=(0, 6))
        ysb.pack(side="right", fill="y", pady=(0, 6))
        self.tree.tag_configure("disabled", foreground=C["muted"])
        self.tree.tag_configure("bad", foreground=C["danger"])
        self.tree.bind("<<TreeviewSelect>>", self._on_select_row)
        self.tree.bind("<Button-3>", self._popup_context_menu)

        self.empty_lbl = tk.Label(self.list_box, text="还没有书源\n点击左上角「新建」或「导入」添加书源吧～",
                                  bg=C["panel"], fg=C["muted"], font=theme.f("body"), justify="center")

        foot = tk.Frame(left, bg=C["panel"])
        foot.pack(fill="x", padx=14, pady=(2, 10))
        self.list_hint = tk.Label(foot, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"),
                                  anchor="w", justify="left", wraplength=280)
        self.list_hint.pack(side="left", fill="x", expand=True)
        foot.bind("<Configure>", lambda e: self.list_hint.configure(
            wraplength=max(160, e.width - (150 if self.more_btn.winfo_ismapped() else 12))), add="+")
        self.more_btn = make_button(foot, "显示更多", self._show_more_rows, kind="secondary", small=True)

        demo = Card(left, surface=C["panel_alt"], border=C["border"], radius=12, shadow=False)
        demo.pack(fill="x", padx=14, pady=(0, 14))
        demo_in = tk.Frame(demo, bg=C["panel_alt"])
        demo_in.pack(fill="x", padx=12, pady=9)
        self.demo_lbl = tk.Label(demo_in, text="本地演示服务：检测中…", bg=C["panel_alt"], fg=C["text_soft"],
                                 font=theme.f("small"), anchor="w")
        self.demo_lbl.pack(side="left")
        self.demo_btn = make_button(demo_in, "启动演示服务", self._toggle_demo, kind="secondary", small=True)
        self.demo_btn.pack(side="right")

        # ---------------- 右侧：书源编辑器 ----------------
        right_card = Card(body)
        right_card.grid(row=0, column=1, sticky="nsew")
        top = tk.Frame(right_card, bg=C["panel"])
        top.pack(fill="x", padx=18, pady=(12, 8))
        tleft = tk.Frame(top, bg=C["panel"])
        tleft.pack(fill="x")
        self.editor_title = tk.Label(tleft, text="请选择或新建一个书源", bg=C["panel"], fg=C["text"],
                                     font=theme.f("h3"), anchor="w", justify="left")
        self.editor_title.pack(anchor="w")
        self.editor_sub = tk.Label(tleft, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"),
                                   anchor="w", justify="left")
        self.editor_sub.pack(anchor="w", pady=(2, 0))
        tleft.bind("<Configure>", lambda e: (self.editor_title.configure(wraplength=max(160, e.width - 4)),
                                              self.editor_sub.configure(wraplength=max(160, e.width - 4))))
        tbtns = tk.Frame(top, bg=C["panel"])
        tbtns.pack(fill="x", pady=(9, 0))
        self.save_btn = make_button(tbtns, "保存并应用", self._save_source, kind="accent", small=True)
        self.save_btn.pack(side="right")
        self.test_btn = make_button(tbtns, "测试书源", self._test_source, kind="secondary", small=True)
        self.test_btn.pack(side="right", padx=(0, 6))
        self.update_btn = make_button(tbtns, "更新书源", self._update_source, kind="secondary", small=True)
        self.update_btn.pack(side="right", padx=(0, 6))
        self.toggle_btn = make_button(tbtns, "启用", self._toggle_enabled, kind="secondary", small=True)
        self.toggle_btn.pack(side="right", padx=(0, 6))

        self.editor_msg = tk.Label(right_card, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"),
                                   anchor="w", justify="left", wraplength=760)
        self.editor_msg.pack(fill="x", padx=18, pady=(0, 6))
        Divider(right_card).pack(fill="x")

        ed_outer = tk.Frame(right_card, bg=C["panel"])
        ed_outer.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        ed_card = Card(ed_outer, surface=C["code_bg"], border="#2B3654", radius=12, shadow=False)
        ed_card.pack(fill="both", expand=True)
        ed_wrap = tk.Frame(ed_card, bg=C["code_bg"])
        ed_wrap.pack(fill="both", expand=True, padx=8, pady=8)
        ed_wrap.grid_rowconfigure(0, weight=1)
        ed_wrap.grid_columnconfigure(0, weight=1)
        self.editor = tk.Text(ed_wrap, bg=C["code_bg"], fg=C["code_fg"], insertbackground="#FFFFFF",
                              selectbackground=C["code_sel"], selectforeground="#FFFFFF",
                              font=theme.f("mono"), relief="flat", bd=0, padx=14, pady=12, wrap="none",
                              undo=True, maxundo=200, tabs=("28",), highlightthickness=0,
                              inactiveselectbackground=C["code_sel"], insertwidth=2)
        ysb2 = ttk.Scrollbar(ed_wrap, orient="vertical", command=self.editor.yview,
                             style="Code.Vertical.TScrollbar")
        xsb = ttk.Scrollbar(ed_wrap, orient="horizontal", command=self.editor.xview,
                            style="Code.Horizontal.TScrollbar")
        self.editor.configure(yscrollcommand=ysb2.set, xscrollcommand=xsb.set)
        self.editor.grid(row=0, column=0, sticky="nsew")
        ysb2.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")
        self.editor.bind("<<Modified>>", self._on_editor_modified)
        self.editor.bind("<KeyRelease>", self._on_editor_key, add="+")
        # Ctrl+S 保存
        self.editor.bind("<Control-s>", lambda e: (self._save_source(), "break")[1])

        self._set_editor_controls_enabled(False)
        # 列表在 on_show 里统一刷新（页面按需创建时会紧跟着调用 on_show，这里不再重复刷新一遍）
        self._show_placeholder()
        self._update_demo_status_async()

    # ------------------------------------------------------------------ 列表与选择
    def on_show(self) -> None:
        cur = self.current_id if (self.current_id and not self.current_is_new) else None
        self._refresh_list(select_id=cur)
        if cur and self.row_map.get(cur):
            if not self._dirty:
                self._load_source(cur)
        elif not cur and self.rows:
            self._load_source(self.rows[0]["id"])
        self._update_demo_status_async()
        self._refresh_fq_btn()

    def _filter_match(self, r: dict, q: str) -> bool:
        if not q:
            return True
        ql = q.lower()
        return (ql in str(r.get("name") or "").lower()) or (ql in str(r.get("id") or "").lower())             or (ql in str(r.get("group") or "").lower())

    def _filtered_rows(self) -> list[dict]:
        q = (self._filter_text or "").strip()
        return [r for r in self.rows if self._filter_match(r, q)]

    def _on_filter_key(self, _e=None):
        if self._filter_job is not None:
            try:
                self.after_cancel(self._filter_job)
            except Exception:
                pass
        self._filter_job = self.after(180, self._apply_filter)

    def _apply_filter(self):
        """筛选只重画表格（过滤内存里的轻量列表），不再重新查数据库。"""
        self._filter_job = None
        try:
            self._filter_text = self.filter_entry.value() or ""
        except Exception:
            self._filter_text = ""
        self._row_limit = self.ROW_LIMIT      # 换了筛选条件，回到默认行数上限
        self._render_tree_rows(None)

    def _refresh_list(self, select_id: str | None = None):
        """从数据库重新读取书源（轻量字段，不解析 spec JSON），再交给 _render_tree_rows 画表。"""
        try:
            rows = self.db.list_sources_brief()
        except Exception:
            rows = []
        self.rows = rows
        self.row_map = {r["id"]: r for r in rows}
        self._render_tree_rows(select_id)

    def _show_more_rows(self):
        self._row_limit += 1000
        self._render_tree_rows(self.current_id if (self.current_id and not self.current_is_new) else None)

    def _render_tree_rows(self, select_id: str | None = None):
        q = (self._filter_text or "").strip()
        all_rows = [r for r in self.rows if self._filter_match(r, q)]
        rows = all_rows[:self._row_limit] if len(all_rows) > self._row_limit else all_rows
        self._select_guard = True
        try:
            kids = self.tree.get_children()
            if kids:
                self.tree.delete(*kids)
            # 几千行时逐行调用 Treeview.insert（每次走一遍 tkinter 的参数格式化）比较慢，
            # 这里直接用 tk.call 批量插入，约 5 倍快（4500 行 ≈ 0.02s）
            tk_call, tw = self.tree.tk.call, self.tree._w
            for r in rows:
                if not r["enabled"]:
                    status, tag = "停用", "disabled"
                elif r.get("last_test_ok") is True:
                    status, tag = "启用", ""
                elif r.get("last_test_ok") is False:
                    status, tag = "异常", "bad"
                else:
                    status, tag = "未测试", ""
                tk_call(tw, "insert", "", "end", "-id", r["id"], "-values",
                        (r["name"] or r["id"], status, r["version"] or "—", r["group"] or "—"),
                        "-tags", tag)
            if select_id and self.tree.exists(select_id):
                self.tree.selection_set(select_id)
                self.tree.see(select_id)
            else:
                self.tree.selection_remove(self.tree.selection())
            enabled_n = sum(1 for r in rows if r["enabled"])
            all_n = len(self.rows)
            all_enabled = sum(1 for r in self.rows if r["enabled"])
            if q:
                self.list_hint.configure(
                    text=f"筛选「{truncate(q, 12)}」：{len(all_rows)} / {all_n} 个 · 命中已启用 {enabled_n}")
            else:
                self.list_hint.configure(
                    text=f"共 {all_n} 个书源 · 已启用 {all_enabled} 个 · 右键快捷操作")
            # 书源很多时表格只渲染前 N 行（Tk 的 Treeview 几千行布局会卡）：提示 + 显示更多
            if len(all_rows) > len(rows):
                self.list_hint.configure(
                    text=self.list_hint.cget("text") + f"\n仅显示前 {len(rows)} 个，更多请点右侧按钮")
                if not self.more_btn.winfo_ismapped():
                    self.more_btn.pack(side="right", padx=(6, 0))
                self.more_btn.configure(text=f"显示更多（+1000）")
            else:
                if self.more_btn.winfo_ismapped():
                    self.more_btn.pack_forget()
            if rows:
                self.empty_lbl.place_forget()
            else:
                self.empty_lbl.place(relx=0.5, rely=0.42, anchor="center")
        finally:
            self._select_guard = False
        self._refresh_editor_meta()

    def _popup_batch_menu(self, btn):
        rows = self._filtered_rows()
        n = len(rows)
        q = (self._filter_text or "").strip()
        scope = f"筛选出的 {n} 个" if q else f"全部 {n} 个"
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label=f"启用{scope}书源" if n else "启用（当前无匹配）",
                         command=lambda: self._batch_set_enabled(True), state=("normal" if n else "disabled"))
        menu.add_command(label=f"停用{scope}书源" if n else "停用（当前无匹配）",
                         command=lambda: self._batch_set_enabled(False), state=("normal" if n else "disabled"))
        menu.add_separator()
        menu.add_command(label=f"删除{scope}书源…" if n else "删除（当前无匹配）",
                         command=self._batch_delete, state=("normal" if n else "disabled"))
        try:
            menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height() + 2)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def _batch_set_enabled(self, enabled: bool):
        rows = self._filtered_rows()
        if not rows:
            return
        sids = [r["id"] for r in rows]
        n = sum(1 for r in rows if bool(r["enabled"]) != bool(enabled))
        if n == 0:
            self.app.toast(f"这些书源已经全部是「{'启用' if enabled else '停用'}」状态啦", "info")
            return
        if enabled and n >= 200:
            # 一次启用好几百个书源会让搜索变慢（每个书源都要发请求），先确认一下
            if not dialogs.confirm(self, "启用大量书源",
                                   f"将启用 {n} 个书源。\n\n统一搜索会逐个查询所有已启用的书源，"
                                   f"书源太多时一次搜索会明显变慢（有「搜索时限」兜底，到点先返回已收集的结果）。\n\n"
                                   "建议只启用验证可用的书源，或先用筛选缩小范围再批量启用。确定要启用吗？",
                                   ok_text=f"仍要启用 {n} 个"):
                return
        try:
            self.app.configure(cursor="watch")
        except Exception:
            pass
        try:
            self.db.set_sources_enabled(sids, enabled)
        finally:
            try:
                self.app.configure(cursor="")
            except Exception:
                pass
        self._refresh_list(select_id=self.current_id if not self.current_is_new else None)
        self.app.toast(f"已{'启用' if enabled else '停用'} {n} 个书源", "success")

    def _batch_delete(self):
        rows = self._filtered_rows()
        if not rows:
            return
        q = (self._filter_text or "").strip()
        scope = f"当前筛选出的 {len(rows)} 个书源" if q else f"全部 {len(rows)} 个书源"
        if not dialogs.confirm(self, "批量删除书源",
                               f"确定要删除{scope}吗？\n此操作不可撤销，只删除书源规则，不会删除书架里已下载的电子书。",
                               ok_text="删除", danger=True):
            return
        sids = [r["id"] for r in rows]
        self.db.delete_sources(sids)
        self.current_id = None
        self.current_is_new = False
        self._dirty = False
        self._show_placeholder()
        self._refresh_list()
        self.app.toast(f"已删除 {len(sids)} 个书源", "warn")

    def _select_in_tree(self, sid: str | None):
        self._select_guard = True
        try:
            self.tree.selection_remove(*self.tree.selection()) if self.tree.selection() else None
            if sid and self.tree.exists(sid):
                self.tree.selection_set(sid)
                self.tree.see(sid)
        finally:
            self._select_guard = False

    def _on_select_row(self, _e=None):
        if self._select_guard:
            return
        sel = self.tree.selection()
        if not sel:
            return
        sid = sel[0]
        if sid == self.current_id and not self.current_is_new:
            return
        if not self._confirm_discard():
            self._select_in_tree(self.current_id if (self.current_id and not self.current_is_new) else None)
            return
        self._load_source(sid)

    def _confirm_discard(self) -> bool:
        if not self._dirty:
            return True
        return dialogs.confirm(self, "放弃未保存的修改？",
                               "当前编辑器里有尚未保存的修改，继续操作会丢失这些修改。",
                               ok_text="放弃修改", cancel_text="返回编辑", danger=True)

    def _load_source(self, sid: str):
        row = self.db.get_source(sid)
        if not row:
            return
        self.current_id = sid
        self.current_is_new = False
        spec = dict(row["spec"])
        spec["enabled"] = bool(row["enabled"])
        self._set_editor_text(json.dumps(spec, ensure_ascii=False, indent=2))
        try:
            self.editor.configure(state="normal")
        except Exception:
            pass
        self._set_editor_msg("")
        self._set_editor_controls_enabled(True)
        self._refresh_editor_meta()
        self._select_in_tree(sid)

    def _show_placeholder(self):
        self._set_editor_text(
            "// 还没有选中书源\n//\n// 在左侧点击一个书源即可查看并编辑它的规则；\n"
            "// 也可以点击「＋ 新建」选择模板，或「导入」从文件 / 剪贴板 / 链接导入书源。\n"
            "// 点击右上角「规则语法说明」查看选择器写法。")
        try:
            self.editor.configure(state="disabled")
        except Exception:
            pass
        self._set_editor_msg("")
        self._set_editor_controls_enabled(False)

    def _set_editor_controls_enabled(self, enabled: bool):
        for b in (self.save_btn, self.test_btn, self.update_btn, self.toggle_btn):
            try:
                b.configure(state=("normal" if enabled else "disabled"))
            except Exception:
                pass

    def _refresh_editor_meta(self):
        if self.current_is_new and self.current_id:
            self.editor_title.configure(text="新建书源（尚未保存）")
            self.editor_sub.configure(text=f"ID：{self.current_id} · 按模板修改规则后，点击「保存并应用」或先「测试书源」验证")
            try:
                self.toggle_btn.configure(text="启用", state="disabled")
                self.update_btn.configure(state="disabled")
            except Exception:
                pass
            return
        row = self.row_map.get(self.current_id or "")
        if not row:
            if not self.current_is_new:
                self.editor_title.configure(text="请选择或新建一个书源")
                self.editor_sub.configure(text="")
            return
        self.editor_title.configure(text=f"编辑书源 · {row['name']}")
        if row.get("last_test_at"):
            ok = bool(row.get("last_test_ok"))
            res = f"{'✔ 通过' if ok else '✖ 失败'}（{row.get('last_test_ms') or 0} ms，{row['last_test_at'][5:16]}）"
            if not ok and row.get("last_test_msg"):
                res += f" · {truncate(row['last_test_msg'], 48)}"
        else:
            res = "尚未测试"
        self.editor_sub.configure(
            text=f"ID：{row['id']} · 版本 {row['version'] or '—'} · 分组 {row['group'] or '—'} · 最近测试：{res}")
        try:
            self.toggle_btn.configure(text=("停用" if row["enabled"] else "启用"), state="normal")
            self.update_btn.configure(state="normal")
        except Exception:
            pass

    # ------------------------------------------------------------------ 编辑器文本与脏标记
    def _set_editor_text(self, text: str):
        self._set_text_loading = True
        try:
            self.editor.configure(state="normal")
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", text or "")
            self.editor.edit_reset()
            self.editor.edit_modified(False)
        finally:
            self._set_text_loading = False
        self._original_text = text or ""
        self._dirty = False

    def _editor_text(self) -> str:
        return self.editor.get("1.0", "end-1c")

    def _on_editor_modified(self, _e=None):
        if self._set_text_loading:
            try:
                self.editor.edit_modified(False)
            except Exception:
                pass
            return
        try:
            modified = bool(self.editor.edit_modified())
            self.editor.edit_modified(False)
        except Exception:
            return
        if modified:
            self._update_dirty()

    def _on_editor_key(self, _e=None):
        self._update_dirty()

    def _update_dirty(self):
        if self.current_id is None and not self.current_is_new:
            return
        try:
            text = self._editor_text()
        except Exception:
            return
        dirty = text != self._original_text
        if dirty != self._dirty:
            self._dirty = dirty
            if dirty:
                if self.current_is_new:
                    self._set_editor_msg("新书源尚未保存 —— 点击「保存并应用」写入书源列表", "warn")
                else:
                    self._set_editor_msg("● 有未保存的修改，记得点击「保存并应用」", "warn")
            else:
                self._set_editor_msg("")

    def _set_editor_msg(self, text: str, kind: str = "info"):
        colors = {"info": C["muted"], "warn": C["warn"], "ok": C["success"], "err": C["danger"]}
        try:
            self.editor_msg.configure(text=text or "", fg=colors.get(kind, C["muted"]))
        except Exception:
            pass

    # ------------------------------------------------------------------ 解析编辑器内容
    def _spec_from_editor(self) -> tuple[dict, list[str]]:
        text = self._editor_text().strip()
        if not text:
            raise SourceConfigError("编辑器内容为空")
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as e:
            raise SourceConfigError(f"JSON 语法错误：第 {e.lineno} 行第 {e.colno} 列 —— {e.msg}")
        except Exception as e:
            raise SourceConfigError(f"JSON 解析失败：{e}")
        if not isinstance(obj, dict):
            raise SourceConfigError("书源必须是一个 JSON 对象（以 { 开头、} 结尾）")
        warnings: list[str] = []
        if source_mod.looks_like_legado(obj):
            spec, warnings = source_mod.convert_legado_source(obj)
            spec = source_mod.normalize_source(spec)
        else:
            try:
                spec = source_mod.normalize_source(obj)
            except SourceConfigError:
                raise
            except Exception as e:
                raise SourceConfigError(f"书源字段格式有误：{e}")
        if self.current_is_new and self.current_id and not str(obj.get("id") or "").strip():
            spec["id"] = self.current_id
        errs = source_mod.validate_source(spec)
        if errs:
            more = f"（另有 {len(errs) - 3} 项）" if len(errs) > 3 else ""
            raise SourceConfigError("校验未通过：" + "；".join(errs[:3]) + more)
        return spec, warnings


    # ------------------------------------------------------------------ 保存
    def _save_source(self):
        if self.current_id is None and not self.current_is_new:
            return
        try:
            spec, warnings = self._spec_from_editor()
        except SourceConfigError as e:
            self._set_editor_msg(f"✖ {e}", "err")
            self.app.toast("保存失败：请先修正规则", "error")
            return
        sid = spec["id"]
        existing = self.db.get_source(sid)
        if self.current_is_new and existing is not None:
            ok = dialogs.confirm(self, "覆盖已有书源？",
                                 f"ID 为「{sid}」的书源已经存在：《{existing['name']}》。\n继续保存会用当前内容覆盖它。",
                                 ok_text="覆盖保存", cancel_text="返回修改", danger=True)
            if not ok:
                return
        if not self.current_is_new and self.current_id and sid != self.current_id:
            ok = dialogs.confirm(self, "书源 ID 已更改",
                                 f"ID 从「{self.current_id}」改成了「{sid}」。\n保存后会作为新书源添加，原书源仍然保留。是否继续？",
                                 ok_text="另存为新书源", cancel_text="返回修改")
            if not ok:
                return
            existing = self.db.get_source(sid)
        # enabled：已有书源以数据库里的启用状态为准；新书源用 JSON 里的 enabled（默认 true）
        enabled = bool(existing["enabled"]) if existing is not None else bool(spec.get("enabled", True))
        spec["enabled"] = enabled
        try:
            self.db.upsert_source(spec, enabled=enabled,
                                  keep_test=(existing is not None and sid == self.current_id))
        except Exception as e:
            self._set_editor_msg(f"✖ 保存失败：{e}", "err")
            dialogs.error(self, "保存失败", f"写入书源数据库时出错：\n{e}")
            return
        self.app.health.reset(sid)
        self.current_id = sid
        self.current_is_new = False
        self._load_source(sid)
        self._refresh_list(select_id=sid)
        msg = "✔ 书源已保存并通过校验"
        if warnings:
            msg += "（转换提示：" + "；".join(warnings[:2]) + "）"
        self._set_editor_msg(msg, "ok")
        self.app.toast(f"书源《{spec['name']}》已保存", "success")

    # ------------------------------------------------------------------ 启用 / 停用
    def _toggle_enabled(self):
        if self.current_is_new or not self.current_id:
            return
        row = self.db.get_source(self.current_id)
        if not row:
            return
        new_state = not row["enabled"]
        self.db.set_source_enabled(self.current_id, new_state)
        self.app.health.reset(self.current_id)
        self._refresh_list(select_id=self.current_id)
        if not self._dirty:
            self._load_source(self.current_id)
        else:
            self._refresh_editor_meta()
            self._set_editor_msg("● 已切换启用状态（以列表为准）· 编辑器里仍有未保存的修改", "warn")
        self.app.toast(f"已{'启用' if new_state else '停用'}《{row['name']}》", "success")

    # ------------------------------------------------------------------ 新建
    def _new_source(self):
        if not self._confirm_discard():
            return
        kind = TemplateDialog(self).show()
        if not kind:
            return
        try:
            spec = source_mod.source_template(kind)
        except Exception as e:
            dialogs.error(self, "创建模板失败", str(e))
            return
        base = spec["id"]
        sid, i = base, 2
        while self.db.get_source(sid):
            sid = f"{base}-{i}"
            i += 1
        spec["id"] = sid
        self.current_id = sid
        self.current_is_new = True
        self._set_editor_text(json.dumps(spec, ensure_ascii=False, indent=2))
        self._original_text = ""      # 新书源默认视为未保存
        self._dirty = True
        try:
            self.editor.configure(state="normal")
        except Exception:
            pass
        self._select_in_tree(None)
        self._set_editor_controls_enabled(True)
        self._refresh_editor_meta()
        self._set_editor_msg("新书源尚未保存 —— 修改后点击「保存并应用」；也可以先点「测试书源」验证规则", "warn")
        self.app.toast("已创建书源模板，修改规则后保存即可生效", "info")

    # ------------------------------------------------------------------ 删除
    def _delete_source(self):
        if not self.current_id or self.current_is_new:
            self.app.toast("先在左侧选中一个已保存的书源", "warn")
            return
        row = self.db.get_source(self.current_id)
        if not row:
            return
        active_tasks = 0
        try:
            for t in self.db.list_tasks():
                if t["source_id"] == row["id"] and t["state"] in ("queued", "running", "pausing", "cancelling", "paused"):
                    active_tasks += 1
        except Exception:
            pass
        msg = f"确定删除书源《{row['name']}》吗？\n删除后无法用它搜索和下载；已下载到书架的电子书不受影响。"
        if active_tasks:
            msg += f"\n\n注意：有 {active_tasks} 个未完成的下载任务在使用这个书源，删除后这些任务将无法继续。"
        if not dialogs.confirm(self, "删除书源", msg, ok_text="删除书源", cancel_text="取消", danger=True):
            return
        self.db.delete_source(row["id"])
        self.app.health.reset(row["id"])
        self.current_id = None
        self.current_is_new = False
        self._dirty = False
        self._refresh_list()
        if self.rows:
            self._load_source(self.rows[0]["id"])
        else:
            self._show_placeholder()
        self.app.toast(f"已删除书源《{row['name']}》", "success")

    # ------------------------------------------------------------------ 导入 / 导出
    def _popup_import_menu(self, btn):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="从文件导入…", command=self._import_from_file)
        menu.add_command(label="从剪贴板导入", command=self._import_from_clipboard)
        menu.add_command(label="从链接导入…", command=self._import_from_url)
        menu.add_separator()
        menu.add_command(label="从 Yiove 书源仓库导入…（在线合集）", command=self._open_repo_dialog)
        menu.add_command(label="从 源仓 yuancang.cc 导入…（在线书源）", command=self._open_yuancang_dialog)
        menu.add_command(label="导入随包示例书源（examples 目录）", command=self._import_examples)
        try:
            menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height() + 2)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def _refresh_fq_btn(self):
        """更新书源页右上角「番茄账号」按钮的文案（已登录 / 未登录）。"""
        try:
            from ...core import fanqie_account
            state, _text = fanqie_account.status()
            u = fanqie_account.user()
            if state == "logged_in":
                label = "番茄账号 · " + truncate(u.get("name") or "已登录", 10)
            elif state == "expired":
                label = "番茄账号 · 已过期"
            else:
                label = "番茄账号 · 未登录"
            self.fq_btn.configure(text=label)
        except Exception:
            pass

    def _open_fanqie_account(self):
        from ..fanqie_account_dialog import FanqieAccountDialog

        try:
            dlg = FanqieAccountDialog(self, self.app)
            dlg.show()
        except Exception as e:
            dialogs.error(self, "打开番茄账号面板失败", friendly_error(e))
        self._refresh_fq_btn()

    def _open_repo_dialog(self):
        from ..repo_dialog import RepoDialog

        try:
            dlg = RepoDialog(self, self.app)
            dlg.show()
        except Exception as e:
            dialogs.error(self, "打开书源仓库失败", friendly_error(e))

    def _open_yuancang_dialog(self):
        from ..yuancang_dialog import YuancangDialog

        try:
            dlg = YuancangDialog(self, self.app)
            dlg.show()
        except Exception as e:
            dialogs.error(self, "打开源仓导入失败", friendly_error(e))

    def _import_from_file(self):
        try:
            files = filedialog.askopenfilenames(
                parent=self, title="选择书源文件（JSON / TXT）",
                filetypes=[("书源文件", "*.json *.txt"), ("所有文件", "*.*")])
        except Exception:
            files = ()
        if not files:
            return
        parsed, errors = [], []
        for f in files:
            try:
                text = open(f, "r", encoding="utf-8-sig").read()
            except UnicodeDecodeError:
                try:
                    text = open(f, "r", encoding="gbk").read()
                except Exception as e:
                    errors.append(f"{os.path.basename(f)}：读取失败 {e}")
                    continue
            except Exception as e:
                errors.append(f"{os.path.basename(f)}：读取失败 {e}")
                continue
            items, errs = source_mod.parse_import_text(text)
            parsed.extend(items)
            errors.extend(f"{os.path.basename(f)}：{e}" for e in errs)
        self._import_preview(parsed, errors)

    def _import_from_clipboard(self):
        try:
            text = self.clipboard_get()
        except Exception:
            dialogs.info(self, "剪贴板为空", "剪贴板里没有文本内容。请先复制书源 JSON 再试。")
            return
        items, errs = source_mod.parse_import_text(text)
        self._import_preview(items, errs)

    def _import_from_url(self):
        url = dialogs.prompt(self, "从链接导入书源",
                             "输入书源 JSON 的地址（http:// 或 https:// 开头）：", initial="")
        if not url:
            return
        if not url.lower().startswith(("http://", "https://")):
            dialogs.error(self, "地址无效", "请输入以 http:// 或 https:// 开头的地址。")
            return
        self._req_import = uuid.uuid4().hex[:10]
        req = self._req_import
        self.app.toast("正在下载书源文件…", "info")
        proxy = settings_mod.get(self.settings, "proxy") or ""

        def work():
            try:
                res = net.fetch_text(url, timeout=20, retries=1, proxy=proxy)
                self.app.post_event({"type": "import_fetch_done", "req_id": req, "text": res.text, "error": ""})
            except Exception as e:
                self.app.post_event({"type": "import_fetch_done", "req_id": req, "text": "",
                                     "error": friendly_error(e)})

        threading.Thread(target=work, name="shuwu-import-url", daemon=True).start()

    def _import_examples(self):
        d = paths.examples_dir()
        if not d.exists():
            dialogs.info(self, "没有示例书源", f"未找到示例目录：\n{d}")
            return
        parsed, errors = [], []
        for f in sorted(d.glob("*.json")):
            try:
                text = f.read_text(encoding="utf-8-sig")
            except Exception as e:
                errors.append(f"{f.name}：读取失败 {e}")
                continue
            items, errs = source_mod.parse_import_text(text)
            parsed.extend(items)
            errors.extend(f"{f.name}：{e}" for e in errs)
        if not parsed:
            dialogs.info(self, "没有示例书源", "示例目录里没有可导入的书源文件。\n" + "\n".join(errors[:5]))
            return
        self._import_preview(parsed, errors)

    def _import_preview(self, parsed: list, errors: list[str]):
        plan: list[dict] = []
        for it in parsed:
            if it.error or not it.spec:
                plan.append({"action": "invalid", "spec": None,
                             "line": f"✖ 无效    {truncate(it.raw_name or '未命名条目', 30)} —— {truncate(it.error, 90)}"})
                continue
            spec = it.spec
            sid = spec["id"]
            existing = self.db.get_source(sid)
            sub = ("Legado 转换：" + "；".join(it.warnings[:2])) if it.warnings else ""
            if existing is not None:
                cur = dict(existing["spec"])
                cmp_new, cmp_old = dict(spec), dict(cur)
                cmp_new["enabled"] = cmp_old["enabled"] = True
                if cmp_new == cmp_old:
                    plan.append({"action": "skip", "spec": spec, "sub": sub,
                                 "line": f"– 跳过    {truncate(spec['name'], 26)}（{sid}）—— 已存在且内容完全相同"})
                    continue
                oldv, newv = existing.get("version") or "—", spec.get("version") or "—"
                ver = f"v{oldv} → v{newv}" if oldv != newv else f"版本相同（v{newv}），内容有差异"
                plan.append({"action": "update", "spec": spec, "sub": sub,
                             "line": f"↻ 更新    {truncate(spec['name'], 26)}（{sid}）—— {ver} · 保留当前启用状态"})
            else:
                plan.append({"action": "add", "spec": spec, "sub": sub,
                             "line": f"＋ 新增    {truncate(spec['name'], 26)}（{sid}）—— v{spec.get('version') or '1.0.0'} · "
                                     f"{'启用' if spec.get('enabled', True) else '停用'} · {'legado': 'Legado 规则', 'shuwu': '原生规则'}.get(it.origin, it.origin)"})
        dlg = ImportPreviewDialog(self, plan, errors[:6])
        if not dlg.show():
            return
        n_add = n_upd = 0
        first_target: str | None = None
        for p in plan:
            act, spec = p["action"], p["spec"]
            if act not in ("add", "update"):
                continue
            try:
                if act == "add":
                    self.db.upsert_source(spec, enabled=bool(spec.get("enabled", True)), keep_test=False)
                    n_add += 1
                else:
                    existing = self.db.get_source(spec["id"])
                    en = bool(existing["enabled"]) if existing else bool(spec.get("enabled", True))
                    self.db.upsert_source(spec, enabled=en, keep_test=False)
                    n_upd += 1
                self.app.health.reset(spec["id"])
                first_target = first_target or spec["id"]
            except Exception as e:
                errors.append(f"{spec.get('id')}：写入失败 {e}")
        target = first_target
        if target and self.db.get_source(target):
            self._dirty = False
            self._load_source(target)
            self._refresh_list(select_id=target)
        else:
            self._refresh_list()
        if n_add or n_upd:
            self.app.toast(f"导入完成：新增 {n_add} 个，更新 {n_upd} 个书源", "success")
        else:
            self.app.toast("没有书源被导入", "warn")

    def _export_sources(self):
        specs: list[dict] = []
        if self.current_id and not self.current_is_new and self.row_map.get(self.current_id):
            full = self.db.get_source(self.current_id) or {}
            s = dict(full.get("spec") or {})
            s["enabled"] = bool(self.row_map[self.current_id]["enabled"])
            specs = [s]
            default_name = f"shuwu-source-{self.current_id}.json"
        else:
            for r in self.db.list_sources():          # 导出全部需要完整 spec
                s = dict(r["spec"])
                s["enabled"] = bool(r["enabled"])
                specs.append(s)
            default_name = "shuwu-sources.json"
        if not specs:
            self.app.toast("还没有可导出的书源", "warn")
            return
        try:
            path = filedialog.asksaveasfilename(parent=self, title="导出书源", defaultextension=".json",
                                                initialfile=default_name, filetypes=[("JSON 文件", "*.json")])
        except Exception:
            path = ""
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(source_mod.export_sources(specs))
        except Exception as e:
            dialogs.error(self, "导出失败", str(e))
            return
        self.app.toast(f"已导出 {len(specs)} 个书源 → {os.path.basename(path)}", "success")


    # ------------------------------------------------------------------ 测试
    def _test_source(self):
        if self.current_id is None and not self.current_is_new:
            return
        try:
            spec, _warnings = self._spec_from_editor()
        except SourceConfigError as e:
            self._set_editor_msg(f"✖ {e}", "err")
            self.app.toast("测试前请先修正规则错误", "error")
            return
        self._set_editor_msg("测试中… 测试关键词可在书源 JSON 的 testKeyword 里修改", "info")
        keyword = str(spec.get("testKeyword") or "").strip() or "书"
        req = uuid.uuid4().hex[:10]
        opts = {"proxy": settings_mod.get(self.settings, "proxy") or ""}

        def work():
            def on_step(st):
                self.app.post_event({"type": "test_step", "req_id": req, "step": st})

            try:
                rep = engine.test_source(spec, keyword, opts=opts, on_step=on_step)
            except Exception as e:
                rep = {"ok": False, "steps": [], "keyword": keyword, "error": friendly_error(e)}
            self.app.post_event({"type": "test_done", "req_id": req, "report": rep})

        threading.Thread(target=work, name="shuwu-source-test", daemon=True).start()
        dlg = TestReportDialog(self.app, self, spec.get("name") or self.current_id or "书源", keyword, req)
        rep = dlg.show()
        if not rep:
            self._set_editor_msg("")
            return
        total_ms = sum(int(s.get("ms") or 0) for s in rep.get("steps", []))
        ok = bool(rep.get("ok"))
        if ok:
            self.app.health.reset(spec["id"])
        if self.db.get_source(spec["id"]):
            self.db.record_source_test(spec["id"], ok, (rep.get("error") or "通过"), total_ms)
        cur = self.current_id if (self.current_id and not self.current_is_new) else None
        self._refresh_list(select_id=cur)
        if ok:
            self._set_editor_msg(f"✔ 测试通过（{total_ms} ms）· 关键词「{keyword}」", "ok")
            self.app.toast(f"书源《{spec.get('name')}》测试通过", "success")
        else:
            self._set_editor_msg(f"✖ 测试未通过：{truncate(rep.get('error') or '', 120)}", "err")
            self.app.toast("书源测试未通过，可查看具体失败环节", "error")

    # ------------------------------------------------------------------ 更新
    def _update_source(self):
        if self.current_is_new or not self.current_id:
            self.app.toast("请先保存书源，再进行更新", "warn")
            return
        row = self.db.get_source(self.current_id)
        if not row:
            return
        url = str(row["spec"].get("updateUrl") or "").strip()
        if not url:
            dialogs.info(self, "未配置更新地址",
                         "这个书源没有填写 updateUrl 更新地址，无法在线检查更新。\n\n"
                         "两种更新方式：\n"
                         "1. 在书源 JSON 里填写 updateUrl（指向返回同 ID 书源 JSON 的地址），再点「更新书源」；\n"
                         "2. 用「导入」导入同 ID 的新版本 JSON 文件，会自动覆盖更新并保留启用状态。")
            return
        if self._dirty:
            if not dialogs.confirm(self, "有未保存的修改",
                                   "编辑器里有尚未保存的修改，更新书源会重新载入新版本内容并覆盖当前编辑。是否继续？",
                                   ok_text="继续更新", cancel_text="取消"):
                return
        self._req_update = uuid.uuid4().hex[:10]
        req = self._req_update
        proxy = settings_mod.get(self.settings, "proxy") or ""
        self.app.toast("正在检查书源更新…", "info")

        def work():
            try:
                res = net.fetch_text(url, timeout=20, retries=1, proxy=proxy)
                self.app.post_event({"type": "update_fetch_done", "req_id": req, "text": res.text, "error": ""})
            except Exception as e:
                self.app.post_event({"type": "update_fetch_done", "req_id": req, "text": "",
                                     "error": friendly_error(e)})

        threading.Thread(target=work, name="shuwu-source-update", daemon=True).start()

    def _handle_update_text(self, text: str, error: str):
        if error:
            dialogs.error(self, "检查更新失败", f"下载更新地址失败：\n{error}")
            return
        row = self.db.get_source(self.current_id or "")
        if not row:
            return
        items, errs = source_mod.parse_import_text(text)
        valid = [it for it in items if not it.error and it.spec]
        match = next((it for it in valid if it.spec["id"] == row["id"]), None)
        if match is None:
            other = valid[0].spec["id"] if valid else "无"
            dialogs.error(self, "更新内容不匹配",
                          f"更新地址返回的书源 ID 与当前书源不一致（当前：{row['id']}，返回：{other}）。\n"
                          f"{('解析提示：' + errs[0]) if errs else ''}\n为避免误覆盖，已取消更新。")
            return
        new_spec = dict(match.spec)
        # 更新源没有填写 updateUrl 时，沿用原书源的更新地址，方便下次继续检查更新
        if not str(new_spec.get("updateUrl") or "").strip() and row["spec"].get("updateUrl"):
            new_spec["updateUrl"] = row["spec"]["updateUrl"]
        old_ver, new_ver = row.get("version") or "—", new_spec.get("version") or "—"
        cmpv = source_mod.spec_version_cmp(new_spec.get("version") or "", row.get("version") or "")
        cmp_new, cmp_old = dict(new_spec), dict(row["spec"])
        for d in (cmp_new, cmp_old):
            d.pop("enabled", None)
        if cmp_new == cmp_old:
            dialogs.info(self, "已是最新版本", f"更新地址返回的书源与当前版本内容一致（v{old_ver}），无需更新。")
            return
        if cmpv > 0:
            title = "发现新版本"
            msg = f"书源《{row['name']}》有新版本：v{old_ver} → v{new_ver}。\n是否更新？启用状态会保留，最近测试结果会重置为未测试。"
        elif cmpv == 0:
            title = "内容有差异"
            msg = f"更新地址返回的书源版本号相同（v{new_ver}），但内容有差异。\n是否用新内容覆盖更新？"
        else:
            title = "返回的版本更旧"
            msg = f"更新地址返回的版本更旧：v{old_ver} → v{new_ver}。\n仍要用它覆盖当前书源吗？"
        if match.warnings:
            msg += "\n\n转换提示：" + "；".join(match.warnings[:3])
        if not dialogs.confirm(self, title, msg, ok_text="更新", cancel_text="取消", danger=(cmpv <= 0)):
            return
        try:
            self.db.upsert_source(new_spec, enabled=bool(row["enabled"]), keep_test=False)
        except Exception as e:
            dialogs.error(self, "更新失败", str(e))
            return
        self.app.health.reset(new_spec["id"])
        self.current_id = new_spec["id"]
        self.current_is_new = False
        self._dirty = False
        self._load_source(new_spec["id"])
        self._refresh_list(select_id=new_spec["id"])
        self._set_editor_msg(f"✔ 已更新到 v{new_ver}（原 v{old_ver}），请点「测试书源」验证新规则", "ok")
        self.app.toast(f"书源《{row['name']}》已更新到 v{new_ver}", "success")

    # ------------------------------------------------------------------ 事件
    def on_event(self, ev: dict):
        t = ev.get("type")
        if t == "import_fetch_done" and ev.get("req_id") == self._req_import:
            if ev.get("error"):
                dialogs.error(self, "下载书源失败", f"无法获取书源文件：\n{ev['error']}")
                return
            items, errs = source_mod.parse_import_text(ev.get("text") or "")
            self._import_preview(items, errs)
        elif t == "update_fetch_done" and ev.get("req_id") == self._req_update:
            self._handle_update_text(ev.get("text") or "", ev.get("error") or "")
        elif t == "demo_status":
            self._apply_demo_status(bool(ev.get("running")), bool(ev.get("external")))

    # ------------------------------------------------------------------ 右键菜单
    def _popup_context_menu(self, e):
        iid = self.tree.identify_row(e.y)
        if not iid:
            return
        self._select_guard = True
        try:
            self.tree.selection_set(iid)
        finally:
            self._select_guard = False
        if iid != self.current_id or self.current_is_new:
            if not self._confirm_discard():
                self._select_in_tree(self.current_id if (self.current_id and not self.current_is_new) else None)
                return
            self._load_source(iid)
        row = self.row_map.get(iid)
        if not row:
            return
        # 刷新后的智能菜：选中项可能刚刚改变启用状态
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label=("停用该书源" if row["enabled"] else "启用该书源"), command=self._toggle_enabled)
        menu.add_command(label="测试书源", command=self._test_source)
        menu.add_command(label="更新书源", command=self._update_source)
        menu.add_separator()
        menu.add_command(label="删除书源", command=self._delete_source)
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    # ------------------------------------------------------------------ 规则说明
    def _show_rule_help(self):
        dialogs.text_dialog(self, "书源规则语法说明", "书源规则语法说明", RULE_HELP,
                            subtitle="修改规则后先点「测试书源」，确认 搜索 → 详情 → 目录 → 正文 每一步都通过，再保存使用。",
                            width=800, height=680)

    # ------------------------------------------------------------------ 演示服务
    def _demo_port(self) -> tuple[str, int]:
        for r in self.rows:
            base = str(r.get("base_url") or "")
            u = urlparse(base)
            if u.hostname in ("127.0.0.1", "localhost") and u.port:
                return "127.0.0.1", int(u.port)
        return "127.0.0.1", int(os.environ.get("DEMO_PORT", "8765"))

    @staticmethod
    def _port_open(host: str, port: int, timeout: float = 0.3) -> bool:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.settimeout(timeout)
            return s.connect_ex((host, port)) == 0
        except Exception:
            return False
        finally:
            try:
                s.close()
            except Exception:
                pass

    def _update_demo_status_async(self):
        """后台探测本地演示服务是否在运行（同一时间只跑一个探测线程，避免反复建线程抢资源）。"""
        if getattr(self, "_demo_check_busy", False):
            return
        self._demo_check_busy = True
        host, port = self._demo_port()

        def work():
            try:
                running = self._port_open(host, port)
            except Exception:
                running = False
            self.app.post_event({"type": "demo_status", "running": running,
                                 "external": running and self._demo_proc is None})

        threading.Thread(target=work, name="shuwu-demo-check", daemon=True).start()

    def _apply_demo_status(self, running: bool, external: bool):
        self._demo_check_busy = False
        self._demo_running = running
        _, port = self._demo_port()
        if running:
            self.demo_lbl.configure(text=f"本地演示服务：运行中（127.0.0.1:{port}）", fg=C["success"])
            if self._demo_proc is not None and self._demo_proc.poll() is None:
                self.demo_btn.configure(text="停止演示服务", state="normal")
            else:
                self.demo_btn.configure(text="演示服务已在运行", state="disabled")
        else:
            if self._demo_proc is not None and self._demo_proc.poll() is not None:
                self._demo_proc = None
            self.demo_lbl.configure(text="本地演示服务：未启动（两个「演示书源」需要它）", fg=C["muted"])
            self.demo_btn.configure(text="启动演示服务", state="normal")

    def _toggle_demo(self):
        if self._demo_running:
            self._stop_demo()
        else:
            self._start_demo()

    def _start_demo(self):
        _, port = self._demo_port()
        if paths.is_frozen():
            # 打包成 exe 后没有 .py 脚本，由 exe 自身带 --demo-server 参数启动演示服务
            cmd = [sys.executable, "--demo-server", str(port)]
        else:
            script = paths.demo_server_script()
            if not script.exists():
                dialogs.error(self, "找不到演示服务脚本", f"未找到：\n{script}\n\n可以手动启动演示服务器，或导入自己的书源。")
                return
            cmd = [sys.executable, str(script), str(port)]
        try:
            kwargs = {}
            if sys.platform.startswith("win"):
                kwargs["creationflags"] = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                           | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            else:
                kwargs["start_new_session"] = True
            self._demo_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
        except Exception as e:
            dialogs.error(self, "启动演示服务失败", str(e))
            return
        self.demo_lbl.configure(text="本地演示服务：正在启动…", fg=C["warn"])
        self.demo_btn.configure(state="disabled")
        app = self.app

        def wait_ready():
            # exe 单文件版启动子进程需要先解包，给更宽松的等待时间
            end = time.monotonic() + 15.0
            ok = False
            while time.monotonic() < end:
                if self._port_open("127.0.0.1", port, 0.25):
                    ok = True
                    break
                if self._demo_proc is not None and self._demo_proc.poll() is not None:
                    break
                time.sleep(0.15)
            app.post_event({"type": "demo_status", "running": ok, "external": False})
            if ok:
                app.post_event({"type": "toast", "text": "本地演示服务已启动，可以去搜索页试试「星海」啦～", "kind": "success"})
            else:
                app.post_event({"type": "toast", "text": "演示服务启动超时或被端口占用，请检查", "kind": "error"})

        threading.Thread(target=wait_ready, name="shuwu-demo-wait", daemon=True).start()

    def _stop_demo(self):
        proc = self._demo_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()
            except Exception:
                pass
        self._demo_proc = None
        self.demo_lbl.configure(text="本地演示服务：已停止", fg=C["muted"])
        self.demo_btn.configure(text="启动演示服务", state="normal")
        self.app.toast("演示服务已停止", "info")
        self.after(500, self._update_demo_status_async)

    def shutdown(self):
        proc = self._demo_proc
        self._demo_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass