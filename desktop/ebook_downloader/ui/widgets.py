"""通用界面控件：圆角卡片、渐变按钮、胶囊标签、进度条、滚动容器、封面画布等。"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from . import images, theme
from .theme import C


def widget_bg(widget, default: str | None = None) -> str:
    """尽量取得父控件背景色，用于圆角图像的边缘混合。"""
    try:
        bg = widget.cget("bg")
        if bg:
            return str(bg)
    except Exception:
        pass
    try:
        return str(widget.winfo_toplevel().cget("bg"))
    except Exception:
        return default or C["bg"]


# ---------------------------------------------------------------------------
# 按钮
# ---------------------------------------------------------------------------

_BTN_HEIGHT = {"normal": 40, "small": 32}
_BTN_PADX = {"normal": 20, "small": 13}
_BTN_RADIUS = {"normal": 12, "small": 10}
_BTN_FONT = {"normal": "body_bold", "small": "small_bold"}


def _button_state_colors(kind: str, state: str, surround: str):
    """返回 (fill, border, fg)；fill 为 hex 字符串或 (起始色, 结束色) 渐变二元组。"""
    if kind == "accent":
        if state == "disabled":
            return "#E7DFCF", None, "#A99E8B"
        if state == "hover":
            return ("#CE4732", "#E66A3F"), None, "#FFFDF9"
        if state == "pressed":
            return ("#A92D1D", "#B84127"), None, "#FFFDF9"
        return ("#C43B28", "#D95836"), None, "#FFFDF9"
    if kind == "chip":
        if state == "disabled":
            return "#F5F1E8", "#ECE5D7", "#B5AB99"
        if state in ("hover", "pressed"):
            return C["accent_soft"], C["accent_soft_2"], C["accent"]
        return "#F4F0E7", "#E3DBCB", C["text_soft"]
    if kind == "danger":
        if state == "disabled":
            return "#F7F2EC", "#EFE6DA", "#BFB2A6"
        if state == "hover":
            return "#F9DCD3", "#EEB5A5", "#AC2A1B"
        if state == "pressed":
            return "#F5CABD", "#E8A18E", "#982316"
        return "#FBECE6", "#F0D2C6", "#BD3525"
    if kind == "ghost":
        if state == "disabled":
            return surround, None, "#B9AE9B"
        if state in ("hover", "pressed"):
            return images.mix(surround, C["accent"], 0.08 if state == "hover" else 0.13), None, C["accent"]
        return surround, None, C["text_soft"]
    # secondary
    if state == "disabled":
        return "#F6F2EA", "#E9E2D3", "#AEA391"
    if state == "hover":
        return "#FBF3EC", "#D9A28E", C["accent"]
    if state == "pressed":
        return "#F8E9DF", "#CF8E78", C["accent"]
    return "#FCFBF7", "#D3C9B5", C["text_soft"]


class RoundButton(tk.Canvas):
    """Canvas 自绘圆角按钮（Pillow 渲染渐变/描边/悬停态）。

    兼容常用接口：configure(text=..., state=..., style=..., command=...)、cget("text")、invoke()。
    """

    def __init__(self, parent, text: str = "", command=None, kind: str = "secondary",
                 small: bool = False, width: int | None = None, icon: str | None = None, **kw):
        self._kind = self._norm_kind(kind)
        self._small = bool(small)
        self._text = str(text)
        self._icon = icon
        self._command = command
        self._state = "normal"
        self._hover = False
        self._pressed = False
        self._surround = widget_bg(parent)
        self._photo = None
        self._size_key = None
        h = _BTN_HEIGHT["small" if small else "normal"]
        w = width or self._calc_w()
        super().__init__(parent, width=w, height=h, bg=self._surround, highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=0, **kw)
        self._apply_cursor()
        self.bind("<Configure>", lambda e: self._render())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Return>", lambda e: self.invoke())

    # ---- 状态与文本 ----
    @staticmethod
    def _norm_kind(kind: str) -> str:
        k = str(kind or "secondary").lower()
        if k in ("accent", "primary"):
            return "accent"
        if k in ("danger",):
            return "danger"
        if k in ("ghost", "link", "flat"):
            return "ghost"
        if k in ("chip", "tag"):
            return "chip"
        return "secondary"

    def _calc_w(self) -> int:
        f = theme.f(_BTN_FONT["small" if self._small else "normal"])
        try:
            tw = f.measure(self._text)
        except Exception:
            tw = 8 * len(self._text)
        icon_w = (21 if self._icon else 0)
        return int(tw + _BTN_PADX["small" if self._small else "normal"] * 2 + icon_w)

    def _apply_cursor(self):
        try:
            super().configure(cursor=("hand2" if self._state != "disabled" else "arrow"))
        except Exception:
            pass

    def _palette_state(self) -> str:
        if self._state == "disabled":
            return "disabled"
        if self._pressed:
            return "pressed"
        if self._hover:
            return "hover"
        return "normal"

    def _render(self, force: bool = False):
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 1 or h <= 1:
            w, h = int(self["width"]), int(self["height"])
        if w <= 1 or h <= 1:
            return
        state = self._palette_state()
        key = (w, h, self._kind, state, self._surround, self._small)
        if key == self._size_key and not force:
            return
        self._size_key = key
        fill, border, fg = _button_state_colors(self._kind, state, self._surround)
        if self._kind == "chip":
            radius = h / 2
        else:
            radius = _BTN_RADIUS["small" if self._small else "normal"]
        shadow_alpha = (56 if state == "hover" else 38) if (self._kind == "accent" and state != "pressed") else 0

        def build():
            return images.button_image(
                w, h, radius,
                fill=fill if not isinstance(fill, tuple) else None,
                gradient=fill if isinstance(fill, tuple) else None,
                border=border, bg=self._surround, shadow_alpha=shadow_alpha,
                sheen=(self._kind == "accent"),
            )

        self._photo = images.photo(build())
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._photo)
        f = theme.f(_BTN_FONT["small" if self._small else "normal"])
        sb = images.BUTTON_SHADOW_MARGIN if (shadow_alpha and h > 26) else 0
        cy = (h - sb) / 2
        if self._icon:
            icon_px = 15 if self._small else 17
            try:
                tw = f.measure(self._text)
            except Exception:
                tw = 9 * len(self._text)
            total = icon_px + 6 + tw
            ix = (w - total) / 2
            self.create_image(ix, cy - icon_px / 2, anchor="nw",
                              image=images.icon_photo(self._icon, fg, icon_px))
            self.create_text(ix + icon_px + 6, cy, text=self._text, fill=fg, font=f, anchor="w")
        else:
            self.create_text(w / 2, cy, text=self._text, fill=fg, font=f, anchor="center")

    def _on_enter(self, _e=None):
        if self._state == "disabled":
            return
        self._hover = True
        self._render(force=True)

    def _on_leave(self, _e=None):
        self._hover = False
        self._pressed = False
        self._render(force=True)

    def _on_press(self, e=None):
        if self._state == "disabled":
            return
        self._pressed = True
        self._render(force=True)

    def _on_release(self, e=None):
        if self._state == "disabled":
            return
        was = self._pressed
        self._pressed = False
        self._render(force=True)
        if was and e is not None:
            if 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
                self.invoke()

    def invoke(self):
        if self._state == "disabled":
            return
        if callable(self._command):
            try:
                self._command()
            except Exception:
                import traceback

                traceback.print_exc()

    # ---- tk 兼容接口 ----
    def configure(self, **kw):  # type: ignore[override]
        changed = False
        rest = {}
        for k, v in kw.items():
            if k == "text":
                if str(v) != self._text:
                    self._text = str(v)
                    changed = True
            elif k == "state":
                st = str(v)
                if st not in ("normal", "disabled"):
                    st = "normal"
                if st != self._state:
                    self._state = st
                    self._hover = False
                    self._pressed = False
                    self._apply_cursor()
                    changed = True
            elif k == "style":
                s = str(v)
                kind = "accent" if s.startswith("Accent") else ("danger" if s.startswith("Danger")
                                                                else ("ghost" if s.startswith("Ghost")
                                                                      else "secondary"))
                small = "Sm." in s or s.endswith("Sm")
                if kind != self._kind or small != self._small:
                    self._kind, self._small = kind, small
                    changed = True
            elif k == "command":
                self._command = v
            elif k == "kind":
                self._kind = self._norm_kind(v)
                changed = True
            elif k == "small":
                self._small = bool(v)
                changed = True
            elif k == "icon":
                if v != self._icon:
                    self._icon = v
                    changed = True
            else:
                rest[k] = v
        if rest:
            super().configure(**rest)
        if changed:
            try:
                super().configure(width=self._calc_w(), height=_BTN_HEIGHT["small" if self._small else "normal"])
            except Exception:
                pass
            self._render(force=True)
        return None

    config = configure

    def cget(self, key):  # type: ignore[override]
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        return super().cget(key)

    def __getitem__(self, key):
        return self.cget(key)


def make_button(parent, text, command=None, kind="secondary", small=False, icon=None, **kw):
    return RoundButton(parent, text=text, command=command, kind=kind, small=small, icon=icon, **kw)


# ---------------------------------------------------------------------------
# 分段选择器 & 开关
# ---------------------------------------------------------------------------


class SegmentedControl(tk.Canvas):
    """分段胶囊选择器（替代下拉框）：纸感轨道 + 选中暖白浮起胶囊（朱砂字）。

    兼容 Combobox 常用接口：``get()`` / ``set(value)``（``set`` 不触发 command）。
    ``command`` 回调签名为 ``command(value)``。
    """

    def __init__(self, parent, values, *, value=None, command=None, labels=None, height=32,
                 font_key="small_bold", bg=None, padx=3, **kw):
        self._values = [str(v) for v in (values or [])]
        self._labels = labels or {}
        self._value = str(value) if value is not None else (self._values[0] if self._values else "")
        self._command = command
        self._height = int(height)
        self._font_key = font_key
        self._padx = int(padx)
        self._surround = bg or widget_bg(parent)
        self._hover_idx = -1
        self._photo = None
        self._seg_ph = {}
        w = self._calc_w()
        super().__init__(parent, width=w, height=self._height, bg=self._surround,
                         highlightthickness=0, bd=0, cursor="hand2", **kw)
        self.bind("<Configure>", lambda e: self._render())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self._render()

    def _label(self, v: str) -> str:
        return str(self._labels.get(v, v))

    def _seg_widths(self) -> list[int]:
        f = theme.f(self._font_key)
        out = []
        for v in self._values:
            try:
                tw = f.measure(self._label(v))
            except Exception:
                tw = 10 * len(self._label(v))
            out.append(max(30, int(tw + 20)))
        return out

    def _calc_w(self) -> int:
        ws = self._seg_widths()
        return int(sum(ws) + self._padx * 2)

    def _render(self):
        try:
            w = self.winfo_width()
            h = self.winfo_height()
            if w <= 1:
                w = self._calc_w()
            if h <= 1:
                h = self._height
            track = images.surface_image(w, h, h / 2, fill=C["panel_alt"], border=C["border"],
                                         bg=self._surround, shadow=False)
            self._photo = images.photo(track)
            self.delete("all")
            self.create_image(0, 0, anchor="nw", image=self._photo)
            f = theme.f(self._font_key)
            ws = self._seg_widths()
            sh = h - self._padx * 2
            x = float(self._padx)
            for i, (v, sw) in enumerate(zip(self._values, ws)):
                sel = (v == self._value)
                if sel or i == self._hover_idx:
                    key = ("seg_pill", int(sw), int(sh), sel)
                    ph = images.cached(key, lambda sw=sw, sh=sh, sel=sel: images.rounded_image(
                        int(sw), int(sh), max(3, sh / 2 - 1),
                        fill=C["panel"] if sel else "#ECE6DA",
                        outline=C["border_strong"] if sel else None))
                    self.create_image(int(round(x)), self._padx, anchor="nw", image=ph)
                fg = C["accent"] if sel else (C["text"] if i == self._hover_idx else C["muted"])
                self.create_text(x + sw / 2, h / 2, text=self._label(v), fill=fg, font=f, anchor="center")
                x += sw
        except Exception:
            pass

    def _index_at(self, x: float) -> int:
        pos = float(self._padx)
        for i, sw in enumerate(self._seg_widths()):
            if pos <= x < pos + sw:
                return i
            pos += sw
        return -1

    def _on_motion(self, e):
        idx = self._index_at(e.x)
        if idx != self._hover_idx:
            self._hover_idx = idx
            self._render()

    def _on_leave(self, _e=None):
        if self._hover_idx != -1:
            self._hover_idx = -1
            self._render()

    def _on_click(self, e):
        idx = self._index_at(e.x)
        if 0 <= idx < len(self._values):
            self.set(self._values[idx])
            if callable(self._command):
                self._command(self._value)

    # ---- 与 Combobox 兼容的接口 ----
    def get(self) -> str:
        return self._value

    def set(self, value):
        v = str(value)
        if v != self._value:
            self._value = v
            self._render()
        return None

    def configure(self, **kw):  # type: ignore[override]
        changed = False
        for k, v in list(kw.items()):
            if k == "values":
                self._values = [str(x) for x in (v or [])]
                kw.pop(k)
                changed = True
            elif k == "command":
                self._command = v
                kw.pop(k)
            elif k == "labels":
                self._labels = v or {}
                kw.pop(k)
                changed = True
        if kw:
            super().configure(**kw)
        if changed:
            super().configure(width=self._calc_w())
            self._render()
        return None

    config = configure

    def cget(self, key):  # type: ignore[override]
        if key == "values":
            return tuple(self._values)
        return super().cget(key)


class Switch(tk.Canvas):
    """圆角滑块开关（自绘，带短动画）。可绑定 ``tk.BooleanVar``，接口：``get()`` / ``set(bool)`` / ``invoke()``。"""

    def __init__(self, parent, *, variable=None, command=None, bg=None, width=44, height=24, **kw):
        self._var = variable
        self._command = command
        self._on = bool(variable.get()) if variable is not None else False
        self._t = 1.0 if self._on else 0.0
        self._surround = bg or widget_bg(parent)
        self._anim = None
        self._photo = None
        super().__init__(parent, width=width, height=height, bg=self._surround,
                         highlightthickness=0, bd=0, cursor="hand2", **kw)
        self.bind("<Button-1>", lambda e: self.invoke())
        self.bind("<Destroy>", self._on_destroy, add="+")
        if self._var is not None:
            try:
                self._trace = self._var.trace_add("write", lambda *_: self._sync_from_var())
            except Exception:
                self._trace = None
        else:
            self._trace = None
        self._draw(self._t)

    def _on_destroy(self, e=None):
        if e is not None and e.widget is not self:
            return
        if self._var is not None and self._trace:
            try:
                self._var.trace_remove("write", self._trace)
            except Exception:
                pass
            self._trace = None

    def _sync_from_var(self):
        target = bool(self._var.get())
        if target != self._on:
            self._on = target
            self._animate(target)

    def _animate(self, target: bool):
        if self._anim is not None:
            try:
                self.after_cancel(self._anim)
            except Exception:
                pass
            self._anim = None
        start = self._t
        end = 1.0 if target else 0.0
        steps = 6

        def tick(i=1):
            self._anim = None
            self._draw(start + (end - start) * (i / steps))
            if i < steps and self.winfo_exists():
                self._anim = self.after(16, lambda: tick(i + 1))

        tick(1)

    def _draw(self, t: float):
        self._t = t
        w, h = int(self["width"]), int(self["height"])
        r = h / 2
        col = images.mix("#DCD3C2", C["accent"], t)
        track = images.rounded_image(w, h, r, fill=col, outline=images.mix("#CFC5B1", C["accent"], t))
        d = images.ImageDraw.Draw(track)
        kr = (h - 6) / 2
        cx = 3 + kr + (w - 6 - 2 * kr) * t
        cy = h / 2
        d.ellipse([cx - kr + 0.6, cy - kr + 0.8, cx + kr + 0.6, cy + kr + 0.8], fill=(0, 0, 0, 36))
        d.ellipse([cx - kr, cy - kr, cx + kr, cy + kr], fill=(255, 253, 248, 255))
        self._photo = images.photo(track)
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._photo)

    def get(self) -> bool:
        return bool(self._on)

    def set(self, value):
        v = bool(value)
        self._on = v
        if self._var is not None and bool(self._var.get()) != v:
            self._var.set(v)
        self._draw(1.0 if v else 0.0)
        return None

    def invoke(self):
        self.set(not self._on)
        if callable(self._command):
            self._command(self._on)


# ---------------------------------------------------------------------------
# 卡片
# ---------------------------------------------------------------------------


class Card(tk.Frame):
    """圆角卡片：Pillow 绘制表面与柔和投影，子控件直接 pack/grid 到 Card 上。

    子控件请使用与 ``surface`` 相同的背景色（默认 C["panel"]），并留出 ≥ 圆角半径的内边距，
    这样圆角不会被方形子控件盖住。
    """

    def __init__(self, parent, *, bg=None, border=None, surface=None, radius=16, shadow=True,
                 border_w=1, shadow_alpha=18, **kw):
        surround = bg if bg else widget_bg(parent)
        surf = surface or C["panel"]
        kw.setdefault("bd", 0)
        kw.setdefault("highlightthickness", 0)
        super().__init__(parent, bg=surround, **kw)
        self._surround = surround
        self._surface = surf
        self._border = border if border is not None else (
            C["border"] if surf == C["panel"] else images.mix(surf, "#000000", 0.10))
        self._radius = radius
        self._shadow = shadow
        self._border_w = border_w
        self._shadow_alpha = shadow_alpha
        self._canvas = tk.Canvas(self, bg=surround, highlightthickness=0, bd=0)
        self._canvas.place(x=0, y=0, relwidth=1, relheight=1)
        try:
            # Canvas.lower 是 tag_lower，这里用 Tk 的窗口 lower 让背景画布沉到最底层
            self.tk.call("lower", self._canvas._w)
        except Exception:
            pass
        self._photo = None
        self._size = (0, 0)
        self._job = None
        self.bind("<Configure>", self._on_configure)
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, e=None):
        if e is not None and e.widget is not self:
            return
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def _on_configure(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 6 or h < 6 or (w, h) == self._size:
            return
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
        self._job = self.after(16, self._render)

    def _render(self):
        self._job = None
        try:
            w, h = self.winfo_width(), self.winfo_height()
        except Exception:
            return
        if w < 6 or h < 6 or (w, h) == self._size:
            return
        self._size = (w, h)
        img = images.surface_image(w, h, self._radius, fill=self._surface, border=self._border,
                                   border_w=self._border_w, bg=self._surround, shadow=self._shadow,
                                   shadow_alpha=self._shadow_alpha)
        self._photo = images.photo(img)
        self._canvas.delete("all")
        self._canvas.create_image(0, 0, anchor="nw", image=self._photo)

    def set_border(self, color: str | None = None, width: int | None = None):
        color = color or self._border
        changed = (color != self._border) or (width is not None and width != self._border_w)
        if color:
            self._border = color
        if width is not None:
            self._border_w = width
        if changed:
            try:
                w, h = self.winfo_width(), self.winfo_height()
                if w >= 6 and h >= 6:
                    img = images.surface_image(w, h, self._radius, fill=self._surface, border=self._border,
                                               border_w=self._border_w, bg=self._surround,
                                               shadow=self._shadow, shadow_alpha=self._shadow_alpha)
                    self._photo = images.photo(img)
                    self._canvas.delete("all")
                    self._canvas.create_image(0, 0, anchor="nw", image=self._photo)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# 胶囊标签
# ---------------------------------------------------------------------------


class Pill(tk.Canvas):
    """圆角小标签（可带前置圆点）。用法：Pill(parent, "已启用", fg=..., bg=...)，之后 .set(...)。"""

    def __init__(self, parent, text="", *, fg=None, bg=None, font_key="tiny_bold", height=22,
                 padx=9, dot: str | None = None, **kw):
        self._text = str(text or "")
        self._fg = fg or C["muted"]
        self._bg = bg or C["panel_alt"]
        self._font_key = font_key
        self._height = height
        self._padx = padx
        self._dot = dot
        self._surround = widget_bg(parent)
        self._photo = None
        w = self._calc_w()
        super().__init__(parent, width=w, height=height, bg=self._surround, highlightthickness=0, bd=0,
                         **kw)
        self._render()

    def _font(self):
        return theme.f(self._font_key)

    def _calc_w(self) -> int:
        try:
            tw = self._font().measure(self._text)
        except Exception:
            tw = 8 * len(self._text)
        dot_w = 10 if self._dot else 0
        return int(tw + self._padx * 2 + dot_w)

    def _render(self):
        w = self.winfo_reqwidth() if self.winfo_width() <= 1 else self.winfo_width()
        w = max(w, self._calc_w())
        h = self._height
        key = ("pill", w, h, self._bg, self._surround)
        self._photo = images.cached(key, lambda: images.surface_image(
            w, h, h / 2, fill=self._bg, border=None, bg=self._surround, shadow=False))
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._photo)
        x = self._padx
        cy = h / 2
        if self._dot:
            self.create_oval(x - 2, cy - 3, x + 4, cy + 3, fill=self._dot, outline="")
            x += 10
        self.create_text(x, cy, text=self._text, fill=self._fg, font=self._font(), anchor="w")

    def set(self, text: str | None = None, fg: str | None = None, bg: str | None = None,
            dot: str | None = None, dot_set: bool = False):
        changed = False
        if text is not None and str(text) != self._text:
            self._text = str(text)
            changed = True
        if fg is not None and fg != self._fg:
            self._fg = fg
            changed = True
        if bg is not None and bg != self._bg:
            self._bg = bg
            changed = True
        if dot_set:
            self._dot = dot
            changed = True
        new_w = self._calc_w()
        try:
            super().configure(width=new_w)
        except Exception:
            pass
        if changed or True:
            self._render()

    configure = set

    def cget(self, key):  # type: ignore[override]
        if key == "text":
            return self._text
        return super().cget(key)


# ---------------------------------------------------------------------------
# 其他基础控件
# ---------------------------------------------------------------------------


class Divider(tk.Frame):
    def __init__(self, parent, *, bg=None, **kw):
        super().__init__(parent, bg=bg or C["border"], height=1, bd=0, highlightthickness=0, **kw)
        self.pack_propagate(False)


class ProgressBar(tk.Canvas):
    """圆角渐变进度条。"""

    def __init__(self, parent, *, height=8, bg=None, track=None, fill=None, gradient=None, width=200,
                 **kw):
        surround = bg or widget_bg(parent)
        super().__init__(parent, height=height, width=width, bg=surround, highlightthickness=0, bd=0,
                         **kw)
        self._value = 0.0
        self._track = track or C["track"]
        self._fill = fill or C["accent"]
        self._gradient = gradient
        self._height = height
        self._photo = None
        self._bg = surround
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def set(self, value, color: str | None = None, track: str | None = None, gradient=None):
        try:
            v = float(value or 0)
        except Exception:
            v = 0.0
        self._value = max(0.0, min(1.0, v))
        if color:
            self._fill = color
            self._gradient = None
        if gradient:
            self._gradient = gradient
        if track:
            self._track = track
        self._draw()

    def _draw(self):
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 2 or h <= 2:
            w, h = int(self["width"]), self._height
        if w <= 2 or h <= 2:
            return
        r = h / 2
        img = images.surface_image(w, h, r, fill=self._track, bg=self._bg, shadow=False).copy()
        if self._value > 0:
            fw = int(round(max(h, w * self._value)))
            fw = max(h, min(w, fw))
            if self._gradient:
                grad = self._gradient
            elif self._fill == C["accent"]:
                grad = (C["accent"], C["accent_2"])
            else:
                grad = (self._fill, images.mix(self._fill, "#FFFFFF", 0.30))
            fill_img = images.rounded_image(fw, h, r, gradient=grad, direction="h")
            img.paste(fill_img, (0, 0), fill_img)
        self._photo = images.photo(img)
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._photo)


class ScrollableFrame(tk.Frame):
    """带垂直滚动条的容器，子控件放到 ``.inner`` 里。"""

    def __init__(self, parent, *, bg=None, scrollbar_style="Panel.Vertical.TScrollbar",
                 max_height: int = 0, **kw):
        """max_height > 0 时：内容高度不超过它；超过就封顶为 max_height 并出现滚动条。"""
        bg = bg or C["bg"]
        super().__init__(parent, bg=bg, **kw)
        self._max_height = int(max_height or 0)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, yscrollincrement=28)
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview,
                                  style=scrollbar_style)
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vbar.grid(row=0, column=1, sticky="ns", padx=(0, 0))
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        # 全局滚轮分发：按指针位置判断是否落在本容器内，避免 tkinter Enter/Leave 在子控件间丢失
        try:
            self.bind_all("<MouseWheel>", self._global_wheel, add="+")
        except Exception:
            pass
        self.canvas.bind("<Button-4>", lambda e: self._wheel(-3))
        self.canvas.bind("<Button-5>", lambda e: self._wheel(3))

    def _on_inner_configure(self, _e=None):
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
            if self._max_height:
                h = min(max(1, self.inner.winfo_reqheight()), self._max_height)
                if int(self.canvas.cget("height")) != h:
                    self.canvas.configure(height=h)
        except Exception:
            pass

    def _global_wheel(self, e):
        try:
            if not self.winfo_exists() or not self.winfo_ismapped():
                return
            x, y = e.x_root, e.y_root
            rx, ry = self.winfo_rootx(), self.winfo_rooty()
            if rx <= x < rx + self.winfo_width() and ry <= y < ry + self.winfo_height():
                delta = getattr(e, "delta", 0)
                if delta:
                    self._wheel(-int(delta / 40))
        except Exception:
            pass

    def _on_scroll(self, first, last):
        try:
            if float(first) <= 0.0 and float(last) >= 1.0:
                self.vbar.grid_remove()
            else:
                self.vbar.grid()
        except Exception:
            pass
        self.vbar.set(first, last)

    def _on_wheel(self, e):
        delta = getattr(e, "delta", 0)
        if delta:
            self._wheel(-int(delta / 40))

    def _wheel(self, units):
        try:
            if self.inner.winfo_height() > self.canvas.winfo_height():
                self.canvas.yview_scroll(units, "units")
        except Exception:
            pass

    def scroll_to_top(self):
        try:
            self.canvas.yview_moveto(0.0)
        except Exception:
            pass


class PlaceholderEntry(tk.Entry):
    """带占位提示文字的输入框。"""

    def __init__(self, parent, placeholder="", **kw):
        kw.setdefault("relief", "flat")
        kw.setdefault("bd", 0)
        kw.setdefault("bg", C["panel"])
        kw.setdefault("fg", C["text"])
        kw.setdefault("font", theme.f("body"))
        kw.setdefault("insertbackground", C["text"])
        kw.setdefault("highlightthickness", 0)
        kw.setdefault("selectbackground", C["accent_soft_2"])
        kw.setdefault("selectforeground", C["accent"])
        super().__init__(parent, **kw)
        self._ph = placeholder
        self._ph_on = False
        self.bind("<FocusIn>", self._focus_in, add="+")
        self.bind("<FocusOut>", self._focus_out, add="+")
        self._show_ph()

    def _show_ph(self):
        if not self.get():
            self._ph_on = True
            self.insert(0, self._ph)
            self.configure(fg=C["muted"])

    def _focus_in(self, _e=None):
        if self._ph_on:
            self._ph_on = False
            self.delete(0, "end")
            self.configure(fg=C["text"])

    def _focus_out(self, _e=None):
        if not self.get().strip():
            self.delete(0, "end")
            self._show_ph()

    def value(self) -> str:
        return "" if self._ph_on else self.get().strip()

    def set_value(self, text: str):
        self._ph_on = False
        self.delete(0, "end")
        if text:
            self.configure(fg=C["text"])
            self.insert(0, str(text))
        else:
            self.configure(fg=C["text"])
            self._show_ph()


class CoverCanvas(tk.Canvas):
    """书籍封面：无图时画渐变占位封面（含首字），有图时显示裁切好的圆角封面。"""

    PALETTES = images.COVER_PALETTES

    def __init__(self, parent, width=120, height=168, *, bg=None, radius=6, **kw):
        self._bg = bg or widget_bg(parent)
        super().__init__(parent, width=width, height=height, bg=self._bg, highlightthickness=0, bd=0,
                         **kw)
        self.w = width
        self.h = height
        self.radius = radius
        self._photo = None
        self._font_cache: dict[int, tkfont.Font] = {}
        self.show_placeholder("书")

    def _font(self, size: int) -> tkfont.Font:
        f = self._font_cache.get(size)
        if f is None:
            f = tkfont.Font(root=self, family=theme.FONT_FAMILY, size=size, weight="bold")
            self._font_cache[size] = f
        return f

    def _compose(self, rgba_img) -> None:
        base = images.Image.new("RGB", (self.w, self.h), images.rgb(self._bg))
        base.paste(rgba_img, (0, 0), rgba_img)
        self._photo = images.photo(base)
        self.delete("all")
        self.create_image(self.w / 2, self.h / 2, image=self._photo)

    def show_placeholder(self, ch: str = "书", title: str = ""):
        txt = (title or ch or "书").strip()
        img = images.cover_placeholder(self.w, self.h, txt[:1] or "书", self.radius, title=txt)
        self._compose(img)

    def show_image(self, pil_image):
        if pil_image is None:
            return
        try:
            img = images.cover_from_pil(pil_image, self.w, self.h, self.radius)
            self._compose(img)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 小工具函数
# ---------------------------------------------------------------------------


def human_size(n) -> str:
    try:
        n = float(n or 0)
    except Exception:
        return "-"
    if n < 1024:
        return f"{int(n)} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.2f} MB"


def truncate(text: str, n: int) -> str:
    s = str(text or "").replace("\n", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def bind_all_children(widget, callback, cursor: str = "hand2") -> None:
    """给控件及其所有子控件绑定左键点击（用于整行/整卡可点）。"""
    try:
        widget.bind("<Button-1>", callback, add="+")
    except Exception:
        pass
    for c in widget.winfo_children():
        bind_all_children(c, callback)


def add_row_hover(row, normal_bg: str, hover_bg: str, widgets=None) -> None:
    """给一行普通 Frame 添加悬停变色（widgets 默认取 row 的全部子孙控件）。"""
    targets = widgets if widgets is not None else [row] + list(_all_desc(row))

    def apply(bg):
        for w in targets:
            try:
                w.configure(bg=bg)
            except Exception:
                pass

    row.bind("<Enter>", lambda e: apply(hover_bg), add="+")
    row.bind("<Leave>", lambda e: apply(normal_bg), add="+")
    for w in targets:
        try:
            w.bind("<Enter>", lambda e: apply(hover_bg), add="+")
            w.bind("<Leave>", lambda e: apply(normal_bg), add="+")
        except Exception:
            pass


def mini_cover(ch: str, w: int = 38, h: int = 52, radius: int = 5, title: str = ""):
    """列表行用的小封面占位图（RGBA，透明圆角）。"""
    ch = (ch or "书").strip()[:1] or "书"
    key_t = (title or ch)[:4]
    return images.cached(("mini_cover", ch, key_t, w, h, radius),
                         lambda: images.cover_placeholder(w, h, ch, radius, title=key_t))


def _all_desc(w):
    for c in w.winfo_children():
        yield c
        yield from _all_desc(c)