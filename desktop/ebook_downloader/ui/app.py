"""书屋 主窗口：Canvas 自绘侧栏、页面容器、事件泵、Toast。"""

from __future__ import annotations

import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from collections import deque

from .. import APP_TITLE, __version__
from ..core import net, paths, source as source_mod
from ..core import settings as settings_mod
from ..core.db import Database
from ..core.downloader import DownloadManager
from ..core.engine import SourceHealth
from ..core.settings import Settings
from . import dialogs, images, theme
from .pages.shelf_page import ShelfPage
from .pages.search_page import SearchPage
from .pages.fanqie_mobile_page import FanqieMobilePage
from .pages.settings_page import SettingsPage
from .pages.sources_page import SourcesPage
from .pages.tasks_page import TasksPage
from .theme import C
from .widgets import widget_bg

SIDEBAR_W = 244

# (页面 key, 图标名, 文案)
NAV_ITEMS = [
    ("search", "search", "搜索"),
    ("fanqie", "open_book", "番茄找书"),
    ("shelf", "shelf", "书架"),
    ("tasks", "download", "下载队列"),
    ("sources", "sources", "书源"),
    ("settings", "settings", "设置"),
]

NAV_X = 16
NAV_W = SIDEBAR_W - NAV_X * 2
NAV_H = 48
NAV_GAP = 8
NAV_TOP = 146

NAV_ICON_COLOR = {"normal": "#A39682", "hover": "#F3EBDD", "active": "#FFFFFF"}
NAV_TEXT_COLOR = {"normal": C["sidebar_fg"], "hover": "#EDF1FC", "active": "#FFFFFF"}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_TITLE} · 电子书下载")
        # 窗口尺寸按屏幕自适应：小屏（1366x768、缩放 125%）上也不会超出屏幕被截断
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        win_w = min(1280, max(980, sw - 80))
        win_h = min(830, max(620, sh - 110))
        pos_x = max(0, (sw - win_w) // 2)
        pos_y = max(0, (sh - win_h) // 3)
        self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.minsize(min(1040, win_w), min(640, win_h))
        self.configure(bg=C["bg"])
        theme.init_theme(self)
        try:
            _icon = paths.icon_path()
            if _icon.exists():
                self.iconbitmap(default=str(_icon))
        except Exception:
            pass

        self.events_queue: queue.Queue = queue.Queue()
        self.db = Database(str(paths.db_path()))
        self._migrate_legacy_download_dir()
        self.settings = Settings(self.db)
        self.health = SourceHealth()
        self.refresh_health_settings()
        self.manager = DownloadManager(self.db, self.settings, self.events_queue.put)
        self._seed_first_run()
        self.manager.startup_recover()

        self._listeners: list = []
        self._cover_cache: dict = {}
        self._cover_cbs: dict = {}
        self._cover_seq = 0
        self._toasts: deque = deque()
        self._toast_showing = False
        self._current_page = "search"
        self._closing = False

        # 侧栏绘制状态
        self._nav_draw: dict[str, dict] = {}
        self._nav_hover_key: str | None = None
        self._side_photo = None
        self._side_img = None
        self._side_h = 0
        self._side_resize_job = None
        self._q_ids: dict = {}
        self._queue_state: dict = {}

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.report_callback_exception = self._tk_exception
        self.show_page("search")
        self._refresh_sidebar_queue()
        notice = getattr(self, "_seed_notice", "")
        if notice:
            self.after(700, lambda: self.toast(notice, "success"))
        # 事件泵用「自建 Tcl 命令 + after」的稳定节拍器驱动：
        # tkinter 的 after 回调里再 self.after(...) 重新调度时，Tcl 命令名按 id() 生成可能被回收复用，
        # 上一个回调收尾时会把新注册的命令删掉，导致整条定时链断掉（表现为搜索时界面“卡死”不动）。
        self._tick_name = f"shuwu_tick_{id(self)}"
        self.tk.createcommand(self._tick_name, self._on_tick_cmd)
        self.tk.call("after", 50, self._tick_name)
        # 启动后在空闲时间把其余页面提前建好：第一次点导航到「书源」等页面时不必现建（书源多时现建要 1 秒+）
        self._prebuild_queue = ["fanqie", "sources", "tasks", "shelf", "settings"]
        self._last_act = time.monotonic()
        try:
            self.bind_all("<KeyPress>", self._note_activity, add="+")
            self.bind_all("<ButtonPress>", self._note_activity, add="+")
        except Exception:
            pass
        self.after(350, self._prebuild_next_page)

    def _migrate_legacy_download_dir(self) -> None:
        """旧版默认下载目录（含品牌名）改名为新目录，并同步数据库里的文件路径。"""
        try:
            old = paths.legacy_download_dir()
            new = paths.default_download_dir()
            if old.resolve() == new.resolve():
                return
            if old.exists() and not new.exists():
                try:
                    old.rename(new)
                except OSError:
                    import shutil

                    shutil.move(str(old), str(new))
            if old.exists() and new.exists():
                import shutil

                for name in os.listdir(old):
                    src = os.path.join(str(old), name)
                    dst = os.path.join(str(new), name)
                    if not os.path.exists(dst):
                        shutil.move(src, dst)
            if not old.exists() or new.exists():
                self.db.relocate_paths(str(old), str(new))
                kv = self.db.kv_get("setting:download_dir")
                if isinstance(kv, str) and kv.strip():
                    kp = os.path.normcase(os.path.normpath(kv))
                    ko = os.path.normcase(os.path.normpath(str(old)))
                    if kp == ko or kp.startswith(ko + os.sep):
                        rel = os.path.relpath(kv, str(old))
                        self.db.kv_set("setting:download_dir", str(new) if rel == "." else os.path.join(str(new), rel))
                try:
                    if old.exists() and not os.listdir(old):
                        old.rmdir()
                except Exception:
                    pass
        except Exception:
            traceback.print_exc()

    def _note_activity(self, _e=None):
        self._last_act = time.monotonic()

    def _prebuild_next_page(self):
        """空闲时逐个预建其余页面（建好 + 先跑一次 on_show 热身）。用户在用 / 正在搜索时先让一让。"""
        if self._closing or not getattr(self, "_prebuild_queue", None):
            return
        sp = self.pages.get("search")
        busy = bool(sp is not None and getattr(sp, "searching", False))
        if busy or (time.monotonic() - getattr(self, "_last_act", 0.0)) < 0.8:
            try:
                self.after(450, self._prebuild_next_page)
            except Exception:
                pass
            return
        key = self._prebuild_queue.pop(0)
        try:
            pg = self._ensure_page(key)
            pg.on_show()
            # 预建的页面是新建的 grid 子控件，默认叠在当前页之上：建完要把当前页重新抬回最上层
            cur = self.pages.get(self._current_page)
            if cur is not None and cur is not pg:
                cur.tkraise()
            self.update_idletasks()
        except Exception:
            traceback.print_exc()
        if self._prebuild_queue:
            try:
                self.after(150, self._prebuild_next_page)
            except Exception:
                pass

    def _on_tick_cmd(self):
        if self._closing:
            return
        try:
            self._pump()
        finally:
            try:
                self.tk.call("after", 50, self._tick_name)
            except Exception:
                pass

    # ------------------------------------------------------------------ 初始化
    def refresh_health_settings(self) -> None:
        try:
            self.health.threshold = int(settings_mod.get(self.settings, "health_threshold"))
            self.health.cooldown = float(settings_mod.get(self.settings, "health_cooldown"))
        except Exception:
            pass

    def _seed_first_run(self) -> None:
        # 1) 首次启动：写入两个本地演示书源
        if not self.db.kv_get("seed_done"):
            try:
                p = paths.examples_dir() / "demo_sources.json"
                if p.exists():
                    items, _errs = source_mod.parse_import_text(p.read_text(encoding="utf-8"))
                    for it in items:
                        if it.spec and not self.db.get_source(it.spec["id"]):
                            self.db.upsert_source(it.spec)
            except Exception:
                traceback.print_exc()
            self.db.kv_set("seed_done", True)
        # 2) 随包附带的 Yiove 书源仓库第 1 页书源包（examples/yiove_page1.json）：
        #    独立标记 pack_seeded——已装过旧版本（seed_done 已是 true）的用户升级后也能拿到这批书源。
        #    全部写入书源库（停用状态），其中联网验证过可用的默认启用。
        if not self.db.kv_get("pack_seeded"):
            try:
                pack = paths.repo_pack_path()
                if pack.exists():
                    data = json.loads(pack.read_text(encoding="utf-8"))
                    specs = data.get("sources") or []
                    verified = {str(u).lower().rstrip("/") for u in (data.get("verified_urls") or [])}
                    added, enabled_n = self.db.seed_source_pack(specs, verified)
                    if added:
                        self._seed_notice = (
                            f"已导入 Yiove 书源仓库第 1 页合集书源 {added} 个（其中 {enabled_n} 个联网验证可用，已默认启用）")
                self.db.kv_set("pack_seeded", True)
            except Exception:
                traceback.print_exc()

        # 3) 内置「番茄小说」书源（examples/fanqie.json，书源字段 engine=fanqie）。
        #    独立标记 fanqie_seeded——旧版本升级上来的用户也能拿到；已存在同 id 书源时不覆盖。
        if not self.db.kv_get("fanqie_seeded"):
            try:
                p = paths.examples_dir() / "fanqie.json"
                if p.exists():
                    items, _errs = source_mod.parse_import_text(p.read_text(encoding="utf-8"))
                    added = 0
                    for it in items:
                        if it.spec and not self.db.get_source(it.spec["id"]):
                            self.db.upsert_source(it.spec)
                            added += 1
                    if added:
                        self._seed_notice = "已添加内置书源「番茄小说」：搜索/目录走网页接口，正文由内置引擎按 App 网关取回并解密"
                self.db.kv_set("fanqie_seeded", True)
            except Exception:
                traceback.print_exc()

        # 4) 源仓 yuancang.cc「阅读 · 书源」随包书源（examples/yuancang_sources.json）：
        #    独立标记 yuancang_seeded——已装过旧版本的用户升级后也能拿到这批书源；
        #    verified_urls 里联网验证过（搜索+详情/目录+首章正文）的书源默认启用，其余停用。
        if not self.db.kv_get("yuancang_seeded"):
            try:
                p = paths.yuancang_pack_path()
                if p.exists():
                    data = json.loads(p.read_text(encoding="utf-8"))
                    specs = data.get("sources") or []
                    verified = {str(u).lower().rstrip("/") for u in (data.get("verified_urls") or [])}
                    added, enabled_n = self.db.seed_source_pack(specs, verified)
                    if added:
                        self._seed_notice = (
                            f"已导入源仓 yuancang.cc 书源 {added} 个（其中 {enabled_n} 个已验证可用，已默认启用）")
                self.db.kv_set("yuancang_seeded", True)
            except Exception:
                traceback.print_exc()

        # 5) 内置「番茄小说·手机版」书源（App 手机书库搜索，配「番茄找书」页一键下载）。
        if not self.db.kv_get("fanqie_mobile_seeded"):
            try:
                from ..core import fanqie_mobile
                if fanqie_mobile.seed_source(self.db):
                    self._seed_notice = "已添加内置书源「番茄小说·手机版」：App 手机书库找书与一键下载（见左侧「番茄找书」）"
                self.db.kv_set("fanqie_mobile_seeded", True)
            except Exception:
                traceback.print_exc()

    # ------------------------------------------------------------------ 界面搭建
    def _build_ui(self) -> None:
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)

        self.sidebar = tk.Canvas(self, width=SIDEBAR_W, height=700, bg=C["sidebar"],
                                 highlightthickness=0, bd=0)
        self.sidebar.grid(row=0, column=0, sticky="ns")
        self.sidebar.bind("<Configure>", self._on_sidebar_configure)
        # 整块导航区域都可点、可悬停：未选中项的胶囊图只有 1x1 透明图，光靠 item 的 tag_bind
        # 只有图标/文字字形能点到，这里在 Canvas 控件层面按坐标命中
        self.sidebar.bind("<Button-1>", self._on_sidebar_click)
        self.sidebar.bind("<Motion>", self._on_sidebar_motion)
        self.sidebar.bind("<Leave>", self._on_sidebar_leave)

        self.container = tk.Frame(self, bg=C["bg"])
        self.container.grid(row=0, column=1, sticky="nsew")
        self.container.grid_rowconfigure(0, weight=1)
        self.container.grid_columnconfigure(0, weight=1)

        self.pages = {}
        # 页面按需创建（切到哪页才建哪页）：启动时只建搜索页，启动更快
        self._page_classes = {"search": SearchPage, "fanqie": FanqieMobilePage, "shelf": ShelfPage,
                              "tasks": TasksPage, "sources": SourcesPage, "settings": SettingsPage}

        # Toast 浮层（放在最上层，按需 place）
        self.toast_canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=C["bg"])
        self._toast_photo = None

    # ------------------------------------------------------------------ 侧栏
    def _on_sidebar_configure(self, _e=None):
        if self._side_resize_job is not None:
            try:
                self.after_cancel(self._side_resize_job)
            except Exception:
                pass
        self._side_resize_job = self.after(24, self._draw_sidebar)

    def _draw_sidebar(self):
        self._side_resize_job = None
        c = self.sidebar
        try:
            h = c.winfo_height()
            w = c.winfo_width() or SIDEBAR_W
        except Exception:
            return
        if h < 60:
            return
        if abs(h - self._side_h) < 2 and self._nav_draw:
            return
        self._side_h = h
        c.delete("all")
        self._nav_draw = {}
        self._q_ids = {}

        self._side_img = images.sidebar_background(w, h)
        self._side_photo = images.photo(self._side_img)
        c.create_image(0, 0, anchor="nw", image=self._side_photo)

        # ---- 品牌 ----
        logo = images.logo_photo(48)
        self._side_logo = logo
        c.create_image(24, 28, anchor="nw", image=logo)
        c.create_text(24 + 48 + 13, 45, text=APP_TITLE, anchor="w", fill="#F8F2E6",
                      font=theme.f("brand"))
        c.create_text(24 + 48 + 14, 78, text="电子书下载 · 本地书架", anchor="w", fill="#A99C87",
                      font=theme.f("small"))
        # 品牌区分隔细线
        sep = images.cached(("sidebar_sep", NAV_W),
                            lambda: images.rounded_image(NAV_W, 2, 1, fill=(255, 255, 255, 18)))
        c.create_image(NAV_X, 102, anchor="nw", image=sep)

        # ---- 分组标题 ----
        c.create_text(NAV_X + 10, 120, text="导  航", anchor="w", fill="#8B7F6D",
                      font=theme.f("tiny_bold"))

        # ---- 导航项 ----
        for i, (key, icon, label) in enumerate(list(NAV_ITEMS)):
            y = NAV_TOP + i * (NAV_H + NAV_GAP)
            self._draw_nav_item(key, icon, label, NAV_X, y)

        # ---- 底部：队列卡片 ----
        card_h = 84
        qy = h - 46 - card_h
        qx = NAV_X
        card = images.cached(("qcard", NAV_W, card_h),
                             lambda: images.rounded_image(NAV_W, card_h, 14, fill=(255, 255, 255, 16),
                                                         outline=(255, 255, 255, 26)))
        self._q_card = card
        qtag = "navqueue"
        self._q_ids["card"] = c.create_image(qx, qy, anchor="nw", image=card, tags=(qtag,))
        self._q_ids["title"] = c.create_text(qx + 16, qy + 13, text="下载队列", anchor="nw",
                                              fill="#B0A38E", font=theme.f("tiny_bold"), tags=(qtag,))
        self._q_ids["count"] = c.create_text(qx + NAV_W - 16, qy + 13, text="", anchor="ne",
                                              fill="#F5D4C2", font=theme.f("tiny_bold"), tags=(qtag,))
        self._q_ids["text"] = c.create_text(qx + 16, qy + 36, text="队列空闲", anchor="nw",
                                             fill="#F5EFE3", font=theme.f("small"), tags=(qtag,))
        track = images.cached(("qtrack", NAV_W - 32),
                              lambda: images.rounded_image(NAV_W - 32, 5, 2.5, fill=(255, 255, 255, 32)))
        self._q_ids["track"] = c.create_image(qx + 16, qy + 62, anchor="nw", image=track, tags=(qtag,))
        self._q_ids["fill"] = c.create_image(qx + 16, qy + 62, anchor="nw", image=self._tiny_blank(),
                                              tags=(qtag,))
        # 热点区域上再盖一层透明矩形，保证整卡响应点击
        c.tag_bind(qtag, "<Button-1>", lambda e: self.show_page("tasks"))
        c.tag_bind(qtag, "<Enter>", lambda e: self._queue_hover(True))
        c.tag_bind(qtag, "<Leave>", lambda e: self._queue_hover(False))

        # ---- 底部版权 ----
        c.create_text(w / 2, h - 22, text=f"数据仅保存在本机 · v{__version__}", anchor="center",
                      fill="#7F7262", font=theme.f("tiny"))

        if self._queue_state:
            self._apply_queue_state()

    def _tiny_blank(self):
        if not hasattr(self, "_blank_photo"):
            self._blank_photo = images.photo(images.Image.new("RGBA", (1, 1), (0, 0, 0, 0)))
        return self._blank_photo

    def _nav_pill(self, state: str):
        if state == "active":
            return images.cached(("navpill", "active_v2", NAV_W, NAV_H),
                                 lambda: images.rounded_image(NAV_W, NAV_H, 13,
                                                              gradient=("#C43B28", "#DC5A35"), direction="h"))
        if state == "hover":
            return images.cached(("navpill", "hover", NAV_W, NAV_H),
                                 lambda: images.rounded_image(NAV_W, NAV_H, 13, fill=(255, 255, 255, 18)))
        return self._tiny_blank()

    def _draw_nav_item(self, key: str, icon: str, label: str, x: int, y: int):
        c = self.sidebar
        state = self._nav_state(key)
        tag = f"nav-{key}"
        tags = ("navitem", tag)
        pid = c.create_image(x, y, anchor="nw", image=self._nav_pill(state), tags=tags)
        iid_icon = c.create_image(x + 18, y + (NAV_H - 20) // 2, anchor="nw",
                                  image=images.icon_photo(icon, NAV_ICON_COLOR[state], 20), tags=tags)
        iid_text = c.create_text(x + 48, y + NAV_H / 2, text=label, anchor="w",
                                 fill=NAV_TEXT_COLOR[state],
                                 font=theme.f("nav_bold" if state == "active" else "nav"), tags=tags)
        iid_chev = c.create_image(x + NAV_W - 22, y + (NAV_H - 14) // 2, anchor="nw",
                                  image=(images.icon_photo("chevron", "#FFE3D3", 14) if state == "active"
                                         else self._tiny_blank()), tags=tags)
        self._nav_draw[key] = {"pill": pid, "icon": iid_icon, "text": iid_text,
                               "chev": iid_chev, "icon_name": icon}
        c.tag_bind(tag, "<Button-1>", lambda e, k=key: self.show_page(k))
        c.tag_bind(tag, "<Enter>", lambda e, k=key: self._sidebar_hover(k))
        c.tag_bind(tag, "<Leave>", lambda e, k=key: self._sidebar_hover(None))
        try:
            c.tag_bind(tag, "<Enter>", lambda e: c.configure(cursor="hand2"), add="+")
            c.tag_bind(tag, "<Leave>", lambda e: c.configure(cursor=""), add="+")
        except Exception:
            pass

    def _nav_index_at(self, x: int, y: int) -> str | None:
        """侧栏坐标 -> 导航项 key（整块胶囊区域，空白处也算）。"""
        if not (NAV_X <= x <= NAV_X + NAV_W):
            return None
        for i, (key, _icon, _label) in enumerate(NAV_ITEMS):
            top = NAV_TOP + i * (NAV_H + NAV_GAP)
            if top <= y < top + NAV_H:
                return key
        return None

    def _on_sidebar_click(self, e) -> None:
        key = self._nav_index_at(e.x, e.y)
        if key:
            self.show_page(key)

    def _on_sidebar_motion(self, e) -> None:
        self._sidebar_hover(self._nav_index_at(e.x, e.y))

    def _on_sidebar_leave(self, _e=None) -> None:
        self._sidebar_hover(None)
        self._queue_hover(False)

    def _nav_state(self, key: str) -> str:
        if key == self._current_page:
            return "active"
        if key == self._nav_hover_key:
            return "hover"
        return "normal"

    def _apply_nav_item(self, key: str):
        d = self._nav_draw.get(key)
        if not d:
            return
        state = self._nav_state(key)
        c = self.sidebar
        try:
            c.itemconfigure(d["pill"], image=self._nav_pill(state))
            c.itemconfigure(d["icon"], image=images.icon_photo(d["icon_name"], NAV_ICON_COLOR[state], 20))
            c.itemconfigure(d["text"], fill=NAV_TEXT_COLOR[state],
                            font=theme.f("nav_bold" if state == "active" else "nav"))
            if d.get("chev") is not None:
                c.itemconfigure(d["chev"], image=(
                    images.icon_photo("chevron", "#FFE3D3", 14) if state == "active" else self._tiny_blank()))
        except Exception:
            pass

    def _sidebar_hover(self, key: str | None) -> None:
        if key == self._nav_hover_key:
            return
        prev = self._nav_hover_key
        self._nav_hover_key = key
        for k in {prev, key}:
            if k:
                self._apply_nav_item(k)

    def _queue_hover(self, inside: bool) -> None:
        if not self._q_ids.get("card"):
            return
        c = self.sidebar
        try:
            if inside:
                img = images.cached(("qcard_hover_v2", NAV_W, 84),
                                    lambda: images.rounded_image(NAV_W, 84, 14, fill=(255, 255, 255, 26),
                                                                outline=(255, 255, 255, 42)))
            else:
                img = getattr(self, "_q_card", None)
            if img is not None:
                c.itemconfigure(self._q_ids["card"], image=img)
        except Exception:
            pass

    # ------------------------------------------------------------------ 导航
    def _ensure_page(self, key: str):
        page = self.pages.get(key)
        if page is None:
            cls = self._page_classes.get(key)
            if cls is None:
                return None
            page = cls(self, self.container)
            page.grid(row=0, column=0, sticky="nsew")
            self.pages[key] = page
        return page

    def show_page(self, key: str) -> None:
        if key not in self._page_classes:
            return
        page = self._ensure_page(key)
        if page is None:
            return
        self._current_page = key
        for k in list(self._nav_draw):
            self._apply_nav_item(k)
        page.tkraise()
        try:
            page.on_show()
        except Exception:
            traceback.print_exc()

    # ------------------------------------------------------------------ 事件分发
    def _pump(self) -> None:
        if self._closing:
            return
        try:
            for _ in range(300):
                ev = self.events_queue.get_nowait()
                self._dispatch(ev)
        except queue.Empty:
            pass
        except Exception:
            traceback.print_exc()
        # 节拍：让已创建的页面做合并刷新（搜索页的结果列表等；未实现的页面 on_tick 为空操作）
        for pg in list(self.pages.values()):
            try:
                pg.on_tick()
            except Exception:
                traceback.print_exc()

    def _dispatch(self, ev: dict) -> None:
        etype = ev.get("type")
        if etype == "toast":
            self.toast(ev.get("text", ""), ev.get("kind", "info"))
            return
        if etype == "cover_done":
            rid = ev.get("req_id")
            item = self._cover_cbs.pop(rid, None)
            if ev.get("image") is not None and ev.get("url"):
                self._cover_cache[ev["url"]] = ev["image"]
            if item:
                try:
                    item[1](ev.get("image"))
                except Exception:
                    pass
            return
        if etype in ("task_update", "task_done", "task_removed", "task_log"):
            self._refresh_sidebar_queue()
        for fn in list(self._listeners):
            try:
                fn(ev)
            except Exception:
                traceback.print_exc()
        for page in self.pages.values():
            try:
                page.on_event(ev)
            except Exception:
                traceback.print_exc()

    def register_listener(self, fn) -> None:
        if fn not in self._listeners:
            self._listeners.append(fn)

    def unregister_listener(self, fn) -> None:
        try:
            self._listeners.remove(fn)
        except ValueError:
            pass

    def post_event(self, ev: dict) -> None:
        self.events_queue.put(ev)

    def _tk_exception(self, exc, val, tb):
        traceback.print_exception(exc, val, tb)
        try:
            self.toast(f"界面出现异常：{val}", "error")
        except Exception:
            pass

    # ------------------------------------------------------------------ 侧栏队列状态
    def _refresh_sidebar_queue(self) -> None:
        try:
            tasks = self.db.list_tasks()
        except Exception:
            return
        active = [t for t in tasks if t["state"] in ("running", "pausing", "cancelling")]
        queued = [t for t in tasks if t["state"] == "queued"]
        failed = [t for t in tasks if t["state"] == "failed"]
        if active:
            t = active[0]
            frac = (t["done"] or 0) / max(1, t["total"] or 1)
            state_txt = {"running": "正在下载", "pausing": "正在暂停", "cancelling": "正在取消"}.get(
                t["state"], "下载中")
            self._queue_state = {"text": f"{state_txt}《{self._short(t['title'], 8)}》", "frac": frac,
                                 "color": C["accent"], "color2": C["accent_2"],
                                 "count": f"{t['done']}/{t['total']}"}
        elif queued:
            self._queue_state = {"text": f"排队中 · {len(queued)} 个任务", "frac": 0.0,
                                 "color": C["accent"], "color2": C["accent_2"], "count": str(len(queued))}
        elif failed:
            self._queue_state = {"text": f"{len(failed)} 个任务等待处理", "frac": 1.0,
                                 "color": "#FF6B70", "color2": "#E5484D", "count": "!"}
        else:
            self._queue_state = {"text": "队列空闲", "frac": 0.0, "color": C["accent"],
                                 "color2": C["accent_2"], "count": ""}
        self._apply_queue_state()

    def _apply_queue_state(self) -> None:
        st = self._queue_state
        ids = self._q_ids
        if not st or not ids.get("text"):
            return
        c = self.sidebar
        try:
            c.itemconfigure(ids["text"], text=self._short(st.get("text", ""), 15), fill="#F5EFE3")
            c.itemconfigure(ids["count"], text=st.get("count", ""))
            frac = max(0.0, min(1.0, float(st.get("frac") or 0)))
            tw = NAV_W - 32
            fw = int(round(tw * frac))
            if fw >= 3:
                color, color2 = st.get("color", C["accent"]), st.get("color2", "#F09A4A")
                img = images.rounded_image(max(5, fw), 5, 2.5, gradient=(color2, color), direction="h")
                ph = images.photo(img)
                self._queue_fill_photo = ph
                c.itemconfigure(ids["fill"], image=ph)
            else:
                c.itemconfigure(ids["fill"], image=self._tiny_blank())
        except Exception:
            pass

    @staticmethod
    def _short(s: str, n: int) -> str:
        s = str(s or "")
        return s if len(s) <= n else s[: n - 1] + "…"

    # ------------------------------------------------------------------ Toast
    def toast(self, msg: str, kind: str = "info") -> None:
        self._toasts.append((str(msg), kind))
        if not self._toast_showing:
            self._next_toast()

    def _next_toast(self) -> None:
        if not self._toasts or self._closing:
            self._toast_showing = False
            try:
                self.toast_canvas.place_forget()
            except Exception:
                pass
            return
        msg, kind = self._toasts.popleft()
        self._toast_showing = True
        try:
            self._draw_toast(msg or " ", kind)
        except Exception:
            traceback.print_exc()
            self._toast_showing = False
            return
        self.after(2500, self._hide_toast)

    def _draw_toast(self, msg: str, kind: str) -> None:
        fills = {"info": ("#2B241D", "#1E1914"), "success": ("#2E7D5B", "#24684B"),
                 "warn": ("#B57317", "#9B6212"), "error": ("#C43B28", "#A82E1E")}
        icons = {"info": "spark", "success": "check", "warn": "alert", "error": "alert"}
        c1, c2 = fills.get(kind, fills["info"])
        font = theme.f("body_bold")
        text = msg if len(msg) <= 64 else msg[:63] + "…"
        try:
            tw = font.measure(text)
        except Exception:
            tw = 13 * len(text)
        w = int(tw + 16 + 8 + 16 + 22)
        h = 40
        total_w = max(self.winfo_width(), 1)
        total_h = max(self.winfo_height(), 1)
        x = SIDEBAR_W + max(12, (total_w - SIDEBAR_W - w) // 2)
        y = max(12, total_h - h - 22)

        # 取样下方控件背景色，让圆角边缘自然融合
        surround = C["bg"]
        try:
            ww = self.winfo_containing(self.winfo_rootx() + x + w // 2, self.winfo_rooty() + y + h // 2)
            if ww is not None:
                surround = widget_bg(ww, C["bg"])
        except Exception:
            pass

        from PIL import Image as _Img

        base = _Img.new("RGB", (w, h), images.rgb(surround))
        pill = images.rounded_image(w, h, h / 2, gradient=(c1, c2), direction="h")
        base.paste(pill, (0, 0), pill)
        self._toast_photo = images.photo(base)
        cv = self.toast_canvas
        cv.configure(width=w, height=h, bg=surround)
        cv.delete("all")
        cv.create_image(0, 0, anchor="nw", image=self._toast_photo)
        ic = images.icon_photo(icons.get(kind, "info"), "#FFFFFF", 16)
        self._toast_icon = ic
        cv.create_image(18, (h - 16) // 2, anchor="nw", image=ic)
        cv.create_text(18 + 16 + 8, h / 2, text=text, anchor="w", fill="#FFFFFF", font=font)
        cv.place(x=x, y=y)
        try:
            # Canvas.lift 是 tag_raise；这里用 Tk 的窗口 raise 把浮层抬到最上层
            cv.tk.call("raise", cv._w)
        except Exception:
            pass

    def _hide_toast(self) -> None:
        try:
            self.toast_canvas.place_forget()
        except Exception:
            pass
        self.after(80, self._next_toast)

    # ------------------------------------------------------------------ 封面异步加载
    def request_cover(self, url: str, callback) -> None:
        """异步抓取封面图；callback(pil_image 或 None)。"""
        if not url:
            try:
                callback(None)
            except Exception:
                pass
            return
        if url in self._cover_cache:
            try:
                callback(self._cover_cache[url])
            except Exception:
                pass
            return
        self._cover_seq += 1
        rid = self._cover_seq
        self._cover_cbs[rid] = (url, callback)
        proxy = settings_mod.get(self.settings, "proxy") or ""

        def work():
            img = None
            try:
                data = net.fetch_bytes(url, timeout=10.0, proxy=proxy)
                from PIL import Image
                img = Image.open(io.BytesIO(data))
                img.load()
            except Exception:
                img = None
            self.events_queue.put({"type": "cover_done", "req_id": rid, "url": url, "image": img})

        threading.Thread(target=work, name="shuwu-cover", daemon=True).start()

    # ------------------------------------------------------------------ 文件操作
    def open_file(self, path: str) -> bool:
        p = str(path or "")
        if not p or not os.path.exists(p):
            self.toast("文件不存在，可能已被移动或删除", "warn")
            return False
        try:
            if sys.platform.startswith("win"):
                os.startfile(p)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", p])
            else:
                subprocess.Popen(["xdg-open", p])
            return True
        except Exception as e:
            self.toast(f"打开文件失败：{e}", "error")
            return False

    def reveal_path(self, path: str) -> bool:
        p = os.path.normpath(str(path or ""))
        try:
            if not os.path.exists(p):
                d = os.path.dirname(p)
                if os.path.isdir(d):
                    p = d
                else:
                    self.toast("文件所在位置不存在", "warn")
                    return False
            if sys.platform.startswith("win"):
                if os.path.isdir(p):
                    os.startfile(p)  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(["explorer", f"/select,{p}"])
            elif sys.platform == "darwin":
                if os.path.isdir(p):
                    subprocess.Popen(["open", p])
                else:
                    subprocess.Popen(["open", "-R", p])
            else:
                subprocess.Popen(["xdg-open", p if os.path.isdir(p) else os.path.dirname(p)])
            return True
        except Exception as e:
            self.toast(f"打开文件夹失败：{e}", "error")
            return False

    # ------------------------------------------------------------------ 退出
    def on_close(self) -> None:
        try:
            tasks = self.db.list_tasks()
            active = [t for t in tasks if t["state"] in ("running", "pausing", "queued")]
            if active:
                ok = dialogs.confirm(
                    self, "退出书屋",
                    f"还有 {len(active)} 个下载任务未完成。退出后任务会自动暂停，下次启动可以点击「继续」恢复下载。\n\n确定要退出吗？",
                    ok_text="退出", cancel_text="继续下载", danger=True)
                if not ok:
                    return
        except Exception:
            pass
        self._closing = True
        try:
            sp = self.pages.get("sources")
            if sp is not None:
                sp.shutdown()
        except Exception:
            pass
        try:
            self.manager.shutdown()
        except Exception:
            pass
        try:
            self.db.close()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


def run() -> None:
    app = App()
    app.mainloop()