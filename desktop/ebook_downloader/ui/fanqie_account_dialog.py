"""番茄账号对话框：「可浏览登录」窗口 + 账号状态展示。

入口：
  - 书源页右上角「番茄账号」按钮
  - 设置页「番茄账号」分区里的「打开番茄账号面板…」

登录流程：点「登录番茄账号（可浏览）」→ 后台线程启动 fanqie_login.BrowserLoginSession
（本机 Edge 的独立浏览窗口，打开 fanqienovel.com 登录页）→ 每 ~1 秒轮询登录状态 →
检测到有效 sessionid 后保存账号并自动关闭登录窗口。
"""

from __future__ import annotations

import threading
import time
import tkinter as tk
import uuid

from ..core import fanqie_account, fanqie_login
from ..core.errors import friendly_error
from . import dialogs, images, theme
from .theme import C
from .widgets import Card, Pill, make_button, truncate


def _fmt_ts(ts) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts)))
    except Exception:
        return "—"


class FanqieAccountDialog(tk.Toplevel):
    def __init__(self, page, app):
        super().__init__(page.winfo_toplevel())
        self.page = page
        self.app = app
        self._req = uuid.uuid4().hex[:10]
        self._closed = False
        self._stop = threading.Event()
        self._session: fanqie_login.BrowserLoginSession | None = None
        self._worker: threading.Thread | None = None
        self._login_on = False
        self._busy_probe = False
        self._imgs: list = []

        self.withdraw()
        self.title("番茄账号")
        self.configure(bg=C["bg"])
        self.resizable(False, False)

        wrap = tk.Frame(self, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=22, pady=18)

        # ---------------- 标题 ----------------
        head = tk.Frame(wrap, bg=C["bg"])
        head.pack(fill="x")
        tk.Label(head, text="番茄账号", bg=C["bg"], fg=C["text"], font=theme.f("h1")).pack(side="left")
        Pill(head, "可浏览登录", bg=C["accent_soft"], fg=C["accent"]).pack(side="left", padx=(10, 0))
        make_button(head, "关闭", self.close, kind="secondary", small=True).pack(side="right")
        tk.Label(wrap, text="登录后，内置「番茄小说」书源（engine=fanqie）取正文时会带上你的账号 Cookie。"
                            "登录在可浏览的浏览窗口里完成，不用手动复制 Cookie。",
                 bg=C["bg"], fg=C["muted"], font=theme.f("small"), anchor="w", justify="left",
                 wraplength=600).pack(fill="x", pady=(4, 12))

        # ---------------- 账号状态卡片 ----------------
        card = Card(wrap)
        card.pack(fill="x")
        body = tk.Frame(card, bg=C["panel"])
        body.pack(fill="x", padx=18, pady=16)

        top = tk.Frame(body, bg=C["panel"])
        top.pack(fill="x")
        self.avatar_lbl = tk.Label(top, bg=C["panel"], bd=0)
        self.avatar_lbl.pack(side="left", padx=(0, 14))
        col = tk.Frame(top, bg=C["panel"])
        col.pack(side="left", fill="x", expand=True)
        self.state_lbl = tk.Label(col, text="未登录", bg=C["panel"], fg=C["text"], font=theme.f("h2"),
                                  anchor="w")
        self.state_lbl.pack(anchor="w")
        self.sub_lbl = tk.Label(col, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"),
                                anchor="w", justify="left")
        self.sub_lbl.pack(anchor="w", pady=(3, 0))
        self.state_pill = Pill(top, "未登录", fg=C["muted"], bg=C["panel_alt"])
        self.state_pill.pack(side="right", anchor="n")

        btns = tk.Frame(body, bg=C["panel"])
        btns.pack(fill="x", pady=(14, 0))
        self.login_btn = make_button(btns, "登录番茄账号（可浏览）", self._on_login_btn, kind="accent")
        self.login_btn.pack(side="left")
        self.refresh_btn = make_button(btns, "刷新状态", self._do_probe, kind="secondary")
        self.refresh_btn.pack(side="left", padx=(8, 0))
        self.logout_btn = make_button(btns, "退出登录", self._do_logout, kind="danger")
        self.logout_btn.pack(side="left", padx=(8, 0))
        self.manual_btn = make_button(btns, "手动粘贴 Cookie…", self._open_manual, kind="secondary")
        self.manual_btn.pack(side="right")

        self.note_lbl = tk.Label(body, text="", bg=C["panel"], fg=C["muted"], font=theme.f("small"),
                                 anchor="w", justify="left", wraplength=600)
        self.note_lbl.pack(fill="x", pady=(12, 0))

        # ---------------- 使用说明 ----------------
        tip = Card(wrap, surface=C["panel_alt"], border=C["border"], radius=14, shadow=False)
        tip.pack(fill="x", pady=(12, 0))
        tin = tk.Frame(tip, bg=C["panel_alt"])
        tin.pack(fill="x", padx=18, pady=14)
        tk.Label(tin, text="怎么登录", bg=C["panel_alt"], fg=C["text"], font=theme.f("body_bold"),
                 anchor="w").pack(anchor="w")
        steps = [
            "1. 点「登录番茄账号（可浏览）」：用本机 Microsoft Edge 打开一个独立的登录浏览窗口（不影响你日常的浏览器）。",
            "2. 在窗口里用番茄小说 App 扫码，或手机号 + 验证码登录；窗口里可以正常浏览。",
            "3. 登录成功后这里会自动检测并保存账号，登录窗口自动关闭；之后下载番茄书源会自动带上账号 Cookie。",
        ]
        for s in steps:
            tk.Label(tin, text=s, bg=C["panel_alt"], fg=C["text_soft"], font=theme.f("small"),
                     anchor="w", justify="left", wraplength=580).pack(fill="x", pady=(5, 0))
        tk.Label(tin, text="Cookie 只保存在本机数据目录 fanqie/account.json，只发给番茄官方接口；随时可以点「退出登录」清除。",
                 bg=C["panel_alt"], fg=C["muted"], font=theme.f("tiny"), anchor="w", justify="left",
                 wraplength=580).pack(fill="x", pady=(8, 0))

        self.update_idletasks()
        h = max(430, self.winfo_reqheight() + 4)
        dialogs.center_window(self, page, 660, h)
        self.protocol("WM_DELETE_WINDOW", self.close)
        app.register_listener(self._on_event)
        self.after(60, self._refresh)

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
        self._stop.set()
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
        # 登录窗口的关闭由后台线程收尾（worker 退出循环后会 session.close()）
        try:
            if self.page is not None and hasattr(self.page, "_refresh_fq_btn"):
                self.page._refresh_fq_btn()
        except Exception:
            pass

    # ------------------------------------------------------------------ 事件
    def _emit(self, **payload):
        payload["req"] = self._req
        self.app.post_event(payload)

    def _on_event(self, ev: dict):
        if self._closed or ev.get("req") != self._req:
            return
        t = ev.get("type")
        if t == "fq_login":
            self._on_login_state(ev)
        elif t == "fq_acct_probe":
            self._busy_probe = False
            if ev.get("ok"):
                u = ev.get("user") or {}
                self._set_note("登录状态有效：" + (u.get("name") or u.get("id") or "番茄账号"), "ok")
            else:
                self._set_note(ev.get("err") or "登录状态已失效，请重新登录", "error")
            self._refresh()

    # ------------------------------------------------------------------ 渲染
    def _set_note(self, text: str, kind: str = "info"):
        colors = {"info": C["text_soft"], "ok": C["success"], "warn": C["warn"],
                  "error": C["danger"]}
        try:
            self.note_lbl.configure(text=text, fg=colors.get(kind, C["text_soft"]))
        except Exception:
            pass

    def _refresh(self):
        state, _text = fanqie_account.status()
        d = fanqie_account.load() or {}
        u = fanqie_account.user(d)
        logged = state == "logged_in"
        if logged:
            self.state_lbl.configure(text=u["name"] or "已登录")
            sub = []
            if u["id"]:
                sub.append(f"UID {u['id']}")
            if d.get("saved_at"):
                sub.append("登录于 " + _fmt_ts(d["saved_at"]))
            sub.append("方式：" + ("浏览窗口" if d.get("via") == "browser" else "手动粘贴 Cookie"))
            self.sub_lbl.configure(text="  ·  ".join(sub))
            self.state_pill.set(text="登录有效", fg=C["success"], bg=C["success_soft"])
            badge = images.badge_photo("user", C["accent"], C["accent_soft"], 46, 22)
        elif state == "expired":
            self.state_lbl.configure(text="登录已过期")
            self.sub_lbl.configure(text=(u["name"] or "番茄账号") + " 的登录状态已过期，请重新登录")
            self.state_pill.set(text="已过期", fg=C["danger"], bg=C["danger_soft"])
            badge = images.badge_photo("user", C["warn"], C["warn_soft"], 46, 22)
        else:
            self.state_lbl.configure(text="未登录")
            self.sub_lbl.configure(text="还没有登录番茄账号：内置番茄书源按匿名设备下载免费章节。")
            self.state_pill.set(text="未登录", fg=C["muted"], bg=C["panel_alt"])
            badge = images.badge_photo("user", "#8C99B6", "#EDF0F6", 46, 22)
        self._imgs.append(badge)
        self.avatar_lbl.configure(image=badge)
        self._update_buttons()
        # 书源页右上角的「番茄账号」按钮跟着变（未登录 ↔ 已登录：昵称）
        try:
            if self.page is not None and hasattr(self.page, "_refresh_fq_btn"):
                self.page._refresh_fq_btn()
        except Exception:
            pass

    def _update_buttons(self):
        state, _ = fanqie_account.status()
        logged = state == "logged_in"
        if self._login_on:
            self.login_btn.configure(text="取消登录（关闭登录窗口）", state="normal", kind="danger")
            self.refresh_btn.configure(state="disabled")
            self.logout_btn.configure(state="disabled")
            self.manual_btn.configure(state="disabled")
        else:
            self.login_btn.configure(text="登录番茄账号（可浏览）", state="normal", kind="accent")
            self.refresh_btn.configure(state=("disabled" if (self._busy_probe or not logged) else "normal"))
            self.logout_btn.configure(state=("normal" if logged else "disabled"))
            self.manual_btn.configure(state="normal")

    # ------------------------------------------------------------------ 登录（可浏览窗口）
    def _on_login_btn(self):
        if self._login_on:
            self._cancel_login()
        else:
            self._start_login()

    def _start_login(self):
        if self._login_on:
            return
        self._login_on = True
        self._stop.clear()
        self._set_note("正在打开登录窗口…", "info")
        self._update_buttons()

        def work():
            sess = fanqie_login.BrowserLoginSession()
            self._session = sess
            try:
                sess.start()
            except fanqie_login.BrowserNotFound as e:
                self._emit(type="fq_login", state="error", message=str(e))
                return
            except Exception as e:  # noqa: BLE001
                self._emit(type="fq_login", state="error", message=f"打开登录窗口失败：{friendly_error(e)}")
                return
            while not self._stop.is_set():
                try:
                    r = sess.poll()
                except Exception as e:  # noqa: BLE001
                    r = {"state": "error", "message": f"登录窗口异常：{friendly_error(e)}"}
                payload = dict(r)
                payload["type"] = "fq_login"
                self._emit(**payload)
                if r.get("state") in ("logged_in", "closed", "error"):
                    break
                self._stop.wait(fanqie_login.POLL_INTERVAL)
            try:
                sess.close()
            except Exception:
                pass
            if self._session is sess:
                self._session = None

        self._worker = threading.Thread(target=work, name="shuwu-fq-login", daemon=True)
        self._worker.start()

    def _cancel_login(self):
        self._stop.set()
        self._login_on = False
        self._set_note("已取消登录（登录窗口正在关闭）", "info")
        self._update_buttons()

    def _finish_login(self):
        self._login_on = False
        self._stop.set()
        self._update_buttons()

    def _on_login_state(self, ev: dict):
        state = ev.get("state")
        if state == "starting":
            self._set_note("正在打开登录窗口…", "info")
        elif state == "waiting":
            note = ev.get("note") or ""
            title = ev.get("title") or ""
            if not note:
                if title and not ev.get("cookie_seen"):
                    note = f"等待登录… 请在登录窗口里完成登录（当前页面：{truncate(title, 28)}）"
                else:
                    note = "等待登录… 请在打开的登录窗口里扫码或输入手机号登录（窗口可以正常浏览）"
            self._set_note(note, "info")
        elif state == "logged_in":
            try:
                fanqie_account.save_account(ev.get("cookies") or {}, ev.get("user") or {},
                                            via="browser", expires=ev.get("expires") or {})
            except Exception as e:  # noqa: BLE001
                self._finish_login()
                self._set_note(f"已检测到登录，但保存账号失败：{friendly_error(e)}", "error")
                return
            u = ev.get("user") or {}
            who = u.get("name") or u.get("id") or "番茄账号"
            self._finish_login()
            self._set_note(f"已登录并保存：{who}（登录窗口已自动关闭）", "ok")
            self.app.toast(f"已登录番茄账号：{who}", "success")
            self._refresh()
        elif state == "closed":
            self._finish_login()
            self._set_note(ev.get("message") or "登录窗口已关闭（未检测到登录）", "warn")
            self._update_buttons()
        elif state == "error":
            self._finish_login()
            self._set_note(ev.get("message") or "打开登录窗口失败", "error")

    # ------------------------------------------------------------------ 刷新状态 / 退出
    def _do_probe(self):
        if self._busy_probe:
            return
        if not fanqie_account.is_logged_in():
            self._set_note("还没有可用的登录状态，请先登录。", "warn")
            return
        self._busy_probe = True
        self._set_note("正在向番茄服务器确认登录状态…", "info")
        self._update_buttons()

        def work():
            try:
                ok, user, err = fanqie_account.probe()
            except Exception as e:  # noqa: BLE001
                ok, user, err = False, {}, friendly_error(e)
            self._emit(type="fq_acct_probe", ok=ok, user=user, err=err)

        threading.Thread(target=work, name="shuwu-fq-probe", daemon=True).start()

    def _do_logout(self):
        if not fanqie_account.is_logged_in() and fanqie_account.status()[0] == "none":
            return
        ok = dialogs.confirm(
            self, "退出番茄账号",
            "将删除本机保存的番茄账号 Cookie。\n\n"
            "退出后，内置番茄书源恢复为匿名设备：免费章节照常可下，账号相关权限不再生效。",
            ok_text="退出登录", cancel_text="取消", danger=True)
        if not ok:
            return
        fanqie_account.logout()
        self._set_note("已退出登录，本机保存的账号 Cookie 已清除。", "info")
        self._refresh()
        self.app.toast("已退出番茄账号登录", "success")

    # ------------------------------------------------------------------ 手动粘贴 Cookie
    def _open_manual(self):
        if self._login_on:
            return
        dlg = _CookiePasteDialog(self, self.app)
        dlg.show()

    def after_manual_login(self, user: dict):
        """手动粘贴 Cookie 验证成功后的回调（由 _CookiePasteDialog 调用）。"""
        u = user or {}
        who = u.get("name") or u.get("id") or "番茄账号"
        self._set_note(f"已用 Cookie 登录并保存：{who}", "ok")
        self.app.toast(f"已登录番茄账号：{who}", "success")
        self._refresh()


# ---------------------------------------------------------------------------
# 手动粘贴 Cookie 的子弹窗
# ---------------------------------------------------------------------------

class _CookiePasteDialog(tk.Toplevel):
    def __init__(self, parent: FanqieAccountDialog, app):
        super().__init__(parent)
        self.parent_dialog = parent
        self.app = app
        self._req = uuid.uuid4().hex[:10]
        self._closed = False
        self._busy = False

        self.withdraw()
        self.title("手动粘贴番茄 Cookie")
        self.configure(bg=C["bg"])
        self.resizable(False, False)
        wrap = tk.Frame(self, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=22, pady=18)
        tk.Label(wrap, text="手动粘贴 Cookie", bg=C["bg"], fg=C["text"], font=theme.f("h1"),
                 anchor="w").pack(fill="x")
        tk.Label(wrap, text="如果浏览器登录窗口用不了，可以在浏览器里登录 fanqienovel.com 后，"
                            "按 F12 → Network（或 Application → Cookies）复制整串 Cookie，粘到下面。"
                            "整串里至少要含 sessionid=…",
                 bg=C["bg"], fg=C["muted"], font=theme.f("small"), anchor="w", justify="left",
                 wraplength=560).pack(fill="x", pady=(4, 8))
        self.text = tk.Text(wrap, height=6, width=72, bg=C["panel"], fg=C["text"], font=theme.f("mono"),
                            relief="flat", highlightthickness=1, highlightbackground=C["border"],
                            highlightcolor=C["accent"], wrap="word", insertbackground=C["text"],
                            padx=8, pady=6)
        self.text.pack(fill="x")
        self.err_lbl = tk.Label(wrap, text="", bg=C["bg"], fg=C["danger"], font=theme.f("small"),
                                anchor="w", justify="left", wraplength=560)
        self.err_lbl.pack(fill="x", pady=(6, 0))
        row = tk.Frame(wrap, bg=C["bg"])
        row.pack(fill="x", pady=(10, 0))
        self.ok_btn = make_button(row, "验证并登录", self._submit, kind="accent")
        self.ok_btn.pack(side="right")
        self.cancel_btn = make_button(row, "取消", self._close, kind="secondary")
        self.cancel_btn.pack(side="right", padx=(0, 8))

        self.update_idletasks()
        dialogs.center_window(self, parent, 600, max(300, self.winfo_reqheight() + 4))
        self.protocol("WM_DELETE_WINDOW", self._close)
        app.register_listener(self._on_event)
        self.after(80, lambda: self.text.focus_set())

    def show(self):
        self.deiconify()
        try:
            self.transient(self.master)
            self.grab_set()
            self.focus_set()
        except Exception:
            pass
        self.wait_window()

    def _close(self):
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

    def _submit(self):
        if self._busy:
            return
        raw = self.text.get("1.0", "end").strip()
        ck = fanqie_account.parse_cookie_string(raw)
        if not ck.get("sessionid"):
            self.err_lbl.configure(text="Cookie 里没有 sessionid：请确认复制的是 fanqienovel.com 登录后的整串 Cookie。")
            return
        self._busy = True
        try:
            self.ok_btn.configure(state="disabled")
        except Exception:
            pass
        self.err_lbl.configure(text="正在向番茄服务器验证 Cookie…", fg=C["text_soft"])

        def work():
            try:
                ok, user, err = fanqie_account.verify_cookies(ck)
            except Exception as e:  # noqa: BLE001
                ok, user, err = False, {}, friendly_error(e)
            self.app.post_event({"type": "fq_manual_verify", "req": self._req, "ok": ok,
                                 "user": user, "err": err, "cookies": ck})

        threading.Thread(target=work, name="shuwu-fq-manual", daemon=True).start()

    def _on_event(self, ev: dict):
        if self._closed or ev.get("req") != self._req or ev.get("type") != "fq_manual_verify":
            return
        self._busy = False
        try:
            self.ok_btn.configure(state="normal")
        except Exception:
            pass
        if ev.get("ok"):
            try:
                fanqie_account.save_account(ev.get("cookies") or {}, ev.get("user") or {}, via="cookie")
            except Exception as e:  # noqa: BLE001
                self.err_lbl.configure(text=f"保存账号失败：{friendly_error(e)}", fg=C["danger"])
                return
            user = ev.get("user") or {}
            self._close()
            self.parent_dialog.after_manual_login(user)
        else:
            self.err_lbl.configure(text="验证失败：" + (ev.get("err") or "Cookie 无效或已过期"), fg=C["danger"])