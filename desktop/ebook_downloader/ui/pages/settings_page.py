"""设置页：下载目录、并发/重试策略、搜索、书源冷却、网络代理与数据目录。"""

from __future__ import annotations

import os
import shutil
import tkinter as tk
from tkinter import filedialog, ttk

from ... import APP_TITLE, __version__
from ...core import paths
from ...core import settings as settings_mod
from .. import dialogs, images, theme
from ..theme import C
from ..widgets import Card, Divider, ScrollableFrame, SegmentedControl, Switch, make_button
from .base import BasePage, page_header


class SettingsPage(BasePage):
    def build(self) -> None:
        self.fields: dict[str, tuple] = {}
        self._sec_icons: list = []
        _h, right, _sub = page_header(
            self, "设置", "下载目录、并发与重试策略、搜索与书源冷却、网络代理等。修改后点击右上角「保存设置」生效。")
        make_button(right, "保存设置", self._save, kind="accent", icon="check").pack(side="right")

        self.scroll = ScrollableFrame(self, bg=C["bg"], scrollbar_style="Vertical.TScrollbar")
        self.scroll.pack(fill="both", expand=True, padx=30, pady=(0, 20))
        inner = self.scroll.inner

        # ---------------- 下载 ----------------
        box = self._section(inner, "下载", "下载目录保存生成好的 TXT / EPUB；并发任务数越大同时下载的书越多，章节线程数越大单本书下载越快，但更容易被站点限流。", icon="download")
        self._entry_row(box, "download_dir", "下载目录",
                        [("浏览…", self._browse_dir, "secondary"), ("打开", self._open_dir, "secondary")])
        self._combo_row(box, "max_parallel_tasks", "同时下载任务数", ["1", "2", "3", "4"], 6,
                        "逐本下载设为1；同时下载任务越多越快，但也更容易被书源限流。")
        self._combo_row(box, "chapter_workers", "章节下载线程数（多线程）", ["1", "2", "3", "4", "6", "8", "12", "16"], 6,
                        "单任务并发抓正文的线程数，1为顺序；越大越快但越易限流（番茄书源仍串行）。")
        self._combo_row(box, "max_retries", "章节失败重试次数", [str(i) for i in range(0, 7)], 6,
                        "章节失败后自动重试次数（指数退避）；仍失败可稍后「重试失败章节」。")
        self._combo_row(box, "retry_backoff", "重试退避基数（秒）", ["0.3", "0.5", "0.8", "1.0", "1.5", "2.0"], 6,
                        "第n次失败后按「基数×2^(n-1)」秒退避再重试（最长8秒）。")

        # ---------------- 搜索 ----------------
        box = self._section(inner, "搜索", "统一搜索会并发查询所有已启用书源，再进行结果去重合并。", icon="search")
        self._combo_row(box, "search_workers", "搜索并发书源数", ["1", "2", "4", "6", "8", "12", "16", "24"], 6,
                        "同时查询的书源数量，过大时部分站点可能返回 429 限流。")
        self._combo_row(box, "search_limit", "每个书源最多取结果数", ["10", "20", "30", "50", "80", "100"], 6, "")
        self._combo_row(box, "search_deadline", "搜索时限（秒）", ["0", "10", "15", "20", "25", "30", "45", "60"], 6,
                        "到时限先返回已收集结果，慢书源标为超时跳过（0表示等到全部返回）。")
        self._combo_row(box, "health_threshold", "书源连续失败冷却阈值", [str(i) for i in range(1, 11)], 6,
                        "一个书源连续请求失败达到这个次数后，会在一段时间内被自动跳过，避免反复拖慢搜索。")
        self._combo_row(box, "health_cooldown", "冷却时长（秒）", ["30", "60", "90", "120", "300", "600", "1800"], 6,
                        "冷却期间该源标注「冷却中」，到期自动恢复；测试成功立即恢复。")

        # ---------------- 网络 ----------------
        box = self._section(inner, "网络", "书源请求超时、重试与请求头都在各书源的 JSON 里单独配置；这里设置全局代理。", icon="globe", tint=C["purple"])
        self._entry_row(box, "proxy", "代理地址", [],
                        hint="留空为直连 / 系统代理；也可填 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080")
        row = tk.Frame(box, bg=C["panel"])
        row.pack(fill="x", pady=(10, 0))
        row.grid_columnconfigure(0, minsize=270, weight=0)
        lt = tk.Frame(row, bg=C["panel"])
        lt.grid(row=0, column=0, sticky="w")
        tk.Label(lt, text="自动继续下载", bg=C["panel"], fg=C["text"], font=theme.f("body_bold"),
                 anchor="w").pack(anchor="w")
        tk.Label(lt, text="启动应用时自动继续排队中的下载任务", bg=C["panel"], fg=C["muted"],
                 font=theme.f("small"), anchor="w", justify="left").pack(anchor="w", pady=(3, 0))
        self.auto_resume_var = tk.BooleanVar(value=True)
        self.auto_switch = Switch(row, variable=self.auto_resume_var, bg=C["panel"])
        self.auto_switch.grid(row=0, column=1, sticky="w", padx=(12, 0))

        # ---------------- 番茄账号 ----------------
        box = self._section(inner, "番茄账号", "内置「番茄小说」书源的登录账号。登录后下载番茄书源时会带上你的账号 Cookie（账号可读的章节也能取到）；登录在可浏览的 Edge 窗口里完成，不用手动复制 Cookie。", icon="user", tint="#E5683F")
        row = tk.Frame(box, bg=C["panel"])
        row.pack(fill="x", pady=(2, 0))
        row.grid_columnconfigure(0, minsize=270, weight=0)
        tk.Label(row, text="登录状态", bg=C["panel"], fg=C["text"], font=theme.f("body_bold"),
                 width=12, anchor="w").grid(row=0, column=0, sticky="w")
        self.fq_state_lbl = tk.Label(row, text="未登录", bg=C["panel"], fg=C["text_soft"],
                                     font=theme.f("small"), anchor="w")
        self.fq_state_lbl.grid(row=0, column=1, sticky="w", padx=(12, 0))
        make_button(row, "打开番茄账号…", self._open_fq_account, kind="secondary", small=True,
                    icon="user").grid(row=0, column=2, sticky="e", padx=(10, 0))

        # ---------------- 数据与关于 ----------------
        box = self._section(inner, "数据与关于", "所有书源、书架与任务记录都保存在本机数据目录的 SQLite 数据库里，不会上传到任何服务器。", icon="database", tint=C["success"])
        row = tk.Frame(box, bg=C["panel"])
        row.pack(fill="x", pady=(2, 0))
        row.grid_columnconfigure(0, minsize=270, weight=1)
        row.grid_columnconfigure(1, weight=1)
        tk.Label(row, text="数据目录", bg=C["panel"], fg=C["text"], font=theme.f("body_bold"),
                 anchor="w").grid(row=0, column=0, sticky="w")
        tk.Label(row, text=str(paths.data_dir()), bg=C["panel"], fg=C["text_soft"], font=theme.f("small"),
                 anchor="w").grid(row=0, column=1, sticky="w", padx=(12, 10))
        dbtns = tk.Frame(row, bg=C["panel"])
        dbtns.grid(row=0, column=2, sticky="e")
        make_button(dbtns, "清理缓存", self._clear_cache, kind="secondary", small=True,
                    icon="refresh").pack(side="left", padx=(0, 6))
        make_button(dbtns, "打开", self._open_data_dir, kind="secondary", small=True).pack(side="left")
        Divider(box).pack(fill="x", pady=(16, 12))
        about = tk.Frame(box, bg=C["panel"])
        about.pack(fill="x")
        logo = images.logo_photo(34)
        self._about_logo = logo
        tk.Label(about, image=logo, bg=C["panel"], bd=0).pack(side="left", padx=(0, 12))
        ab_txt = tk.Frame(about, bg=C["panel"])
        ab_txt.pack(side="left", fill="x", expand=True)
        tk.Label(ab_txt, text=f"{APP_TITLE}  v{__version__}", bg=C["panel"], fg=C["text"],
                 font=theme.f("body_bold"), anchor="w").pack(anchor="w")
        tk.Label(ab_txt, text="电子书下载与本地书架桌面应用  ·  支持自定义书源规则与 Legado 常用字段导入",
                 bg=C["panel"], fg=C["muted"], font=theme.f("small"), anchor="w").pack(anchor="w", pady=(2, 0))

        self.on_show()

    # ------------------------------------------------------------------ 构建辅助
    def _section(self, parent, title: str, desc: str, icon: str | None = None, tint: str | None = None) -> tk.Frame:
        card = Card(parent, radius=16, shadow_alpha=16)
        card.pack(fill="x", pady=(0, 14))
        inner = tk.Frame(card, bg=C["panel"])
        inner.pack(fill="x", padx=22, pady=18)
        head = tk.Frame(inner, bg=C["panel"])
        head.pack(fill="x")
        if icon:
            tint = tint or C["accent"]
            img = images.badge_photo(icon, tint, images.mix(tint, "#FFFFFF", 0.88), 36, 19)
            self._sec_icons.append(img)
            tk.Label(head, image=img, bg=C["panel"], bd=0).pack(side="left", padx=(0, 11))
        tk.Label(head, text=title, bg=C["panel"], fg=C["text"], font=theme.f("h2"), anchor="w").pack(side="left")
        if desc:
            tk.Label(inner, text=desc, bg=C["panel"], fg=C["muted"], font=theme.f("small"), anchor="w",
                     justify="left", wraplength=880).pack(fill="x", pady=(10, 12))
        Divider(inner).pack(fill="x", pady=(0, 6))
        return inner

    def _entry_row(self, parent, key: str, label: str, buttons: list, hint: str = ""):
        row = tk.Frame(parent, bg=C["panel"])
        row.pack(fill="x", pady=8)
        row.grid_columnconfigure(0, minsize=270, weight=0)
        row.grid_columnconfigure(1, weight=1)
        lt = tk.Frame(row, bg=C["panel"])
        lt.grid(row=0, column=0, sticky="w", padx=(0, 14))
        tk.Label(lt, text=label, bg=C["panel"], fg=C["text"], font=theme.f("body_bold"), anchor="w").pack(anchor="w")
        if hint:
            tk.Label(lt, text=hint, bg=C["panel"], fg=C["muted"], font=theme.f("small"), anchor="w",
                     justify="left", wraplength=250).pack(anchor="w", pady=(4, 0))
        ent = tk.Entry(row, bg=C["panel_alt"], fg=C["text"], font=theme.f("body"), relief="flat",
                       highlightthickness=1, highlightbackground=C["border"], highlightcolor=C["accent"],
                       insertbackground=C["text"])
        ent.grid(row=0, column=1, sticky="ew", ipady=7, ipadx=8, pady=2)
        if buttons:
            bb = tk.Frame(row, bg=C["panel"])
            bb.grid(row=0, column=2, sticky="e", padx=(10, 0))
            for i, (text, cmd, kind) in enumerate(buttons):
                make_button(bb, text, cmd, kind=kind, small=True).pack(side="left", padx=((0 if i == 0 else 6), 0))
        self.fields[key] = ("entry", ent, label)
        return ent

    def _combo_row(self, parent, key: str, label: str, values: list[str], width: int, hint: str = ""):
        row = tk.Frame(parent, bg=C["panel"])
        row.pack(fill="x", pady=8)
        row.grid_columnconfigure(0, minsize=270, weight=0)
        row.grid_columnconfigure(1, weight=1)
        lt = tk.Frame(row, bg=C["panel"])
        lt.grid(row=0, column=0, sticky="nw", padx=(0, 14))
        tk.Label(lt, text=label, bg=C["panel"], fg=C["text"], font=theme.f("body_bold"), anchor="w").pack(anchor="w")
        if hint:
            tk.Label(lt, text=hint, bg=C["panel"], fg=C["muted"], font=theme.f("small"), anchor="w",
                     justify="left", wraplength=250).pack(anchor="w", pady=(4, 0))
        seg = SegmentedControl(row, values, height=30, font_key="small_bold", bg=C["panel"])
        seg.grid(row=0, column=1, sticky="w", padx=(12, 0), pady=2)
        self.fields[key] = ("combo", seg, label)

    # ------------------------------------------------------------------ 数据装载 / 保存
    def on_show(self) -> None:
        for key, (kind, widget, _label) in self.fields.items():
            val = settings_mod.get(self.settings, key)
            if kind == "entry":
                widget.delete(0, "end")
                widget.insert(0, "" if val is None else str(val))
            else:
                widget.set(str(val))
        try:
            self.auto_resume_var.set(bool(settings_mod.get(self.settings, "auto_resume")))
        except Exception:
            pass
        self._refresh_fq_state()

    def _save(self) -> None:
        values = {}
        for key, (kind, widget, label) in self.fields.items():
            raw = widget.get().strip() if kind in ("entry", "combo") else ""
            if key == "download_dir":
                if not raw:
                    dialogs.error(self, "设置无效", "下载目录不能为空，请填写一个文件夹路径。")
                    return
                raw = os.path.expanduser(raw)
                try:
                    os.makedirs(raw, exist_ok=True)
                except Exception as e:
                    dialogs.error(self, "下载目录不可用", f"无法创建或访问目录：\n{raw}\n\n{e}\n\n请换一个目录。")
                    return
                values[key] = raw
                continue
            if key == "proxy":
                if raw and not raw.lower().startswith(("http://", "https://", "socks5://", "socks5h://", "socks4://")):
                    dialogs.error(self, "代理地址格式不正确",
                                  "代理地址需要以 http://、https://、socks5:// 或 socks4:// 开头。\n例如 http://127.0.0.1:7890")
                    return
                values[key] = raw
                continue
            try:
                if key == "retry_backoff":
                    v = float(raw)
                else:
                    v = int(float(raw))
            except Exception:
                dialogs.error(self, "设置无效", f"「{label}」需要填写数字。")
                return
            values[key] = v
        values["auto_resume"] = bool(self.auto_resume_var.get())
        try:
            for k, v in values.items():
                settings_mod.set_value(self.settings, k, v)
            self.app.refresh_health_settings()
            self.app.health.reset_all()
        except Exception as e:
            dialogs.error(self, "保存设置失败", str(e))
            return
        self.on_show()
        self.app.toast("设置已保存并生效", "success")
        self.app.pages.get("sources").on_show() if self.app.pages.get("sources") else None

    # ------------------------------------------------------------------ 按钮
    def _browse_dir(self) -> None:
        cur = self.fields["download_dir"][1].get().strip() or str(paths.default_download_dir())
        try:
            os.makedirs(cur, exist_ok=True)
        except Exception:
            pass
        d = filedialog.askdirectory(parent=self, initialdir=cur if os.path.isdir(cur) else str(paths.data_dir()),
                                    title="选择下载目录")
        if d:
            ent = self.fields["download_dir"][1]
            ent.delete(0, "end")
            ent.insert(0, os.path.normpath(d))

    def _open_dir(self) -> None:
        d = self.fields["download_dir"][1].get().strip()
        if d:
            try:
                os.makedirs(d, exist_ok=True)
            except Exception:
                pass
            self.app.reveal_path(d)

    def _refresh_fq_state(self) -> None:
        try:
            from ...core import fanqie_account
            state, text = fanqie_account.status()
            color = {"logged_in": C["success"], "expired": C["warn"]}.get(state, C["muted"])
            self.fq_state_lbl.configure(text=text, fg=color)
        except Exception:
            pass

    def _open_fq_account(self) -> None:
        try:
            from ..fanqie_account_dialog import FanqieAccountDialog
            FanqieAccountDialog(self, self.app).show()
        except Exception as e:
            dialogs.error(self, "打开番茄账号面板失败", str(e))
        self._refresh_fq_state()

    def _open_data_dir(self) -> None:
        self.app.reveal_path(str(paths.data_dir()))

    def _clear_cache(self) -> None:
        d = paths.cache_dir()
        ok = dialogs.confirm(self, "清理封面缓存", f"将删除封面缓存目录里的文件：\n{d}\n\n不会影响书架与已下载的电子书。",
                             ok_text="清理", danger=True)
        if not ok:
            return
        removed = 0
        try:
            for name in os.listdir(d):
                p = os.path.join(d, name)
                try:
                    if os.path.isdir(p):
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        os.remove(p)
                    removed += 1
                except Exception:
                    pass
        except Exception:
            pass
        try:
            self.app._cover_cache.clear()
        except Exception:
            pass
        self.app.toast(f"封面缓存已清理（{removed} 项）", "success")