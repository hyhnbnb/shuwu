"""界面图像绘制：圆角表面（带柔和投影）、渐变、矢量感线性图标、封面占位。

所有图像用 Pillow 超采样绘制后再交给 Tk（Canvas 支持 RGBA 的 alpha 混合），
小尺寸图像走缓存，大尺寸（卡片背景）由控件实例自己持有最新一帧。
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Iterable

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk

from .theme import C

# ---------------------------------------------------------------------------
# 颜色工具
# ---------------------------------------------------------------------------


def rgb(color) -> tuple[int, int, int]:
    if isinstance(color, (tuple, list)):
        return tuple(int(v) for v in color[:3])  # type: ignore[return-value]
    h = color.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def hexc(c) -> str:
    r, g, b = rgb(c)
    return f"#{r:02x}{g:02x}{b:02x}"


def mix(c1, c2, t: float) -> str:
    """在两色之间线性插值，返回 hex。"""
    a, b = rgb(c1), rgb(c2)
    return hexc(tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)))


def lighten(c, t: float) -> str:
    return mix(c, "#FFFFFF", t)


def darken(c, t: float) -> str:
    return mix(c, "#000000", t)


def rgba(c, a: int = 255) -> tuple[int, int, int, int]:
    """转为 RGBA 四元组。输入可以是 hex、RGB 三元组或 RGBA 四元组（四元组的 alpha 优先，除非显式传入 a）。"""
    if isinstance(c, (tuple, list)) and len(c) >= 4:
        r, g, b = (int(v) for v in c[:3])
        return r, g, b, max(0, min(255, int(a if a != 255 else c[3])))
    r, g, b = rgb(c)
    return r, g, b, max(0, min(255, int(a)))


# ---------------------------------------------------------------------------
# 渐变
# ---------------------------------------------------------------------------


def _stops_colors(stops: list[tuple[float, str]], t: float) -> str:
    if t <= stops[0][0]:
        return stops[0][1]
    for i in range(len(stops) - 1):
        p0, c0 = stops[i]
        p1, c1 = stops[i + 1]
        if t <= p1:
            k = 0.0 if p1 == p0 else (t - p0) / (p1 - p0)
            return mix(c0, c1, k)
    return stops[-1][1]


def _normalize_stops(stops) -> list[tuple[float, str]]:
    if isinstance(stops, str):
        return [(0.0, stops), (1.0, stops)]
    stops = list(stops)
    if all(isinstance(s, str) for s in stops):
        n = len(stops)
        if n == 1:
            return [(0.0, stops[0]), (1.0, stops[0])]
        return [(i / (n - 1), s) for i, s in enumerate(stops)]
    return [(float(p), c) for p, c in stops]


def linear_gradient(w: int, h: int, stops, direction: str = "h") -> Image.Image:
    """生成线性渐变 RGB 图。stops: ['#a', '#b'] 或 [(0..1, '#hex'), ...]；direction: h / v / d。"""
    w = max(1, int(w))
    h = max(1, int(h))
    stops = _normalize_stops(stops)
    if direction in ("h", "v"):
        n = 256
        line = Image.new("RGB", (n, 1))
        px = line.load()
        for i in range(n):
            px[i, 0] = rgb(_stops_colors(stops, i / (n - 1)))
        if direction == "h":
            line = line.resize((w, h), Image.BILINEAR)
        else:
            line = line.transpose(Image.ROTATE_90).resize((w, h), Image.BILINEAR)
        return line
    # 对角
    cw = 64
    cell = Image.new("RGB", (cw, cw))
    px = cell.load()
    for y in range(cw):
        for x in range(cw):
            t = (x / (cw - 1) + y / (cw - 1)) / 2
            px[x, y] = rgb(_stops_colors(stops, t))
    return cell.resize((w, h), Image.BILINEAR)


def rounded_mask(w: int, h: int, radius: float, s: int = 3) -> Image.Image:
    """返回 L 模式的圆角矩形蒙版（超采样后缩放，边缘抗锯齿）。"""
    W, H = max(1, w * s), max(1, h * s)
    m = Image.new("L", (W, H), 0)
    r = max(0.0, min(radius, w / 2, h / 2) * s)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, W - 1, H - 1], r, fill=255)
    return m.resize((max(1, w), max(1, h)), Image.LANCZOS)


def rounded_image(w: int, h: int, radius: float, *, fill=None, gradient=None,
                  outline=None, outline_w: int = 1, direction: str = "h") -> Image.Image:
    """生成 RGBA 圆角图（透明底）。fill 或 gradient 二选一。"""
    w, h = max(1, int(w)), max(1, int(h))
    s = 3
    W, H = w * s, h * s
    r = max(0.0, min(radius, w / 2, h / 2) * s)
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, H - 1], r, fill=255)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if gradient:
        g = linear_gradient(W, H, gradient, direction).convert("RGBA")
        layer.paste(g, (0, 0), mask)
    else:
        layer.paste(Image.new("RGBA", (W, H), rgba(fill or "#FFFFFF")), (0, 0), mask)
    if outline:
        ImageDraw.Draw(layer).rounded_rectangle(
            [0, 0, W - 1, H - 1], r, outline=rgba(outline), width=max(1, int(outline_w * s)))
    return layer.resize((w, h), Image.LANCZOS)


_SURFACE_CACHE: dict = {}
_SURFACE_CACHE_MAX = 600


def surface_image(w: int, h: int, radius: float = 16, *, fill="#FCFBF7", border=None,
                  border_w: int = 1, bg="#F2EDE3", shadow: bool = True,
                  shadow_alpha: int = 22, gradient=None, shadow_color="#3A2D1E") -> Image.Image:
    """圆角卡片表面：绘制在给定背景色上，可带底部柔和投影与描边。返回 RGB。

    结果按参数缓存（同尺寸同配色的卡片 / 按钮只绘制一次）——Pillow 超采样 + 模糊 + 缩放在
    界面启动、切页、窗口缩放时会反复调用，是之前卡顿的大头。注意：调用方不要原地修改返回的图像
    （需要改的先 .copy()），例如 ProgressBar 会先复制再画进度填充。
    """
    w, h = max(1, int(w)), max(1, int(h))
    if w < 3 or h < 3:
        return Image.new("RGB", (w, h), rgb(bg))
    key = (w, h, round(float(radius), 2), str(fill), str(border), int(border_w), str(bg), bool(shadow),
           int(shadow_alpha), str(gradient), str(shadow_color))
    hit = _SURFACE_CACHE.get(key)
    if hit is not None:
        return hit
    s = 2
    W, H = w * s, h * s
    out = Image.new("RGB", (W, H), rgb(bg))
    r = max(0.0, min(radius, w / 2 - 0.5, h / 2 - 0.5))
    sb = 4 if (shadow and h > 26) else 0

    if sb:
        # 阴影在 1x 画布上画并模糊，再放大到 2x（柔和阴影对精度不敏感，模糊耗时降到 1/4）
        sh_small = Image.new("L", (w, h), 0)
        ImageDraw.Draw(sh_small).rounded_rectangle([2, 4, w - 2, h - 1], r, fill=shadow_alpha)
        sh_small = sh_small.filter(ImageFilter.GaussianBlur(2.6))
        sh = sh_small.resize((W, H), Image.BILINEAR)
        out = Image.composite(Image.new("RGB", (W, H), rgb(shadow_color)), out, sh)

    shh = (h - sb) * s
    mask = Image.new("L", (W, shh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, shh - 1], r * s, fill=255)
    layer = Image.new("RGBA", (W, shh), (0, 0, 0, 0))
    if gradient:
        g = linear_gradient(W, shh, gradient, "h").convert("RGBA")
        layer.paste(g, (0, 0), mask)
    else:
        layer.paste(Image.new("RGBA", (W, shh), rgba(fill)), (0, 0), mask)
    if border:
        ImageDraw.Draw(layer).rounded_rectangle(
            [0, 0, W - 1, shh - 1], r * s, outline=rgba(border), width=max(1, int(border_w * s)))
    out.paste(layer, (0, 0), layer)
    # 恰好 2 倍下采样用 BOX（等价于 2x2 平均抗锯齿），比 LANCZOS 快 3 倍多、观感几乎一样
    out = out.resize((w, h), Image.BOX)
    if len(_SURFACE_CACHE) >= _SURFACE_CACHE_MAX:
        _SURFACE_CACHE.clear()
    _SURFACE_CACHE[key] = out
    return out


BUTTON_SHADOW_MARGIN = 5


def button_image(w: int, h: int, radius: float, *, fill=None, gradient=None, border=None,
                 bg="#F2EDE3", shadow_alpha: int = 0, sheen: bool = False,
                 shadow_color: str | None = None) -> Image.Image:
    """按钮专用表面：柔和外投影（仅底部留边）+ 渐变/纯色圆角面 + 可选顶部高光细线。

    有投影时按钮实体占顶部 ``h - BUTTON_SHADOW_MARGIN`` 像素，文字应画在 ``(h - MARGIN) / 2``。
    """
    w, h = max(1, int(w)), max(1, int(h))
    if w < 3 or h < 3:
        return Image.new("RGB", (w, h), rgb(bg))
    sb = BUTTON_SHADOW_MARGIN if (shadow_alpha and h > 26) else 0
    fh = h - sb
    if shadow_color is None:
        if isinstance(gradient, (tuple, list)) and gradient:
            shadow_color = gradient[0]
        elif fill:
            shadow_color = fill if isinstance(fill, str) else str(fill[0])
        else:
            shadow_color = "#8C2A1B"
    key = ("btn", w, h, round(float(radius), 2), str(fill), str(gradient), str(border),
           str(bg), int(shadow_alpha), bool(sheen), str(shadow_color))
    hit = _SURFACE_CACHE.get(key)
    if hit is not None:
        return hit
    s = 2
    W, H = w * s, h * s
    out = Image.new("RGB", (W, H), rgb(bg))
    r = max(0.0, min(radius, w / 2 - 0.5, fh / 2 - 0.5))
    if sb:
        sh_small = Image.new("L", (w, h), 0)
        ImageDraw.Draw(sh_small).rounded_rectangle([3, 3, w - 4, fh - 1], r, fill=int(shadow_alpha))
        sh_small = sh_small.filter(ImageFilter.GaussianBlur(3.6))
        sh = sh_small.resize((W, H), Image.BILINEAR)
        out = Image.composite(Image.new("RGB", (W, H), rgb(shadow_color)), out, sh)
    mask = Image.new("L", (W, fh * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, fh * s - 1], r * s, fill=255)
    layer = Image.new("RGBA", (W, fh * s), (0, 0, 0, 0))
    if gradient:
        g = linear_gradient(W, fh * s, gradient, "h").convert("RGBA")
        layer.paste(g, (0, 0), mask)
    else:
        layer.paste(Image.new("RGBA", (W, fh * s), rgba(fill or "#FFFFFF")), (0, 0), mask)
    if sheen and gradient:
        # 顶面柔和渐亮（上半部分轻微提亮，避免画边框线产生白圈）
        top = linear_gradient(W, max(1, fh * s // 2), [(0.0, "#FFFFFF"), (1.0, "#FFFFFF")], "v").convert("RGBA")
        alpha = Image.new("L", top.size, 0)
        px_a = alpha.load()
        aw, ah = alpha.size
        for yy in range(ah):
            v = int(22 * (1.0 - yy / max(1, ah)))
            for xx in range(aw):
                px_a[xx, yy] = v
        top.putalpha(alpha)
        layer.alpha_composite(top, (0, 0))
    if border:
        ImageDraw.Draw(layer).rounded_rectangle(
            [0, 0, W - 1, fh * s - 1], r * s, outline=rgba(border), width=max(1, int(s)))
    out.paste(layer, (0, 0), layer)
    out = out.resize((w, h), Image.BOX)
    if len(_SURFACE_CACHE) >= _SURFACE_CACHE_MAX:
        _SURFACE_CACHE.clear()
    _SURFACE_CACHE[key] = out
    return out


def banner_background(w: int, h: int, radius: float = 20, bg: str = "#F2EDE3") -> Image.Image:
    """搜索页顶部横幅：暖墨墨色渐变 + 朱砂/暖金灯火柔光 + 描金书页插画，返回 RGB。"""
    w, h = max(1, int(w)), max(1, int(h))
    s = 2
    W, H = w * s, h * s
    base = linear_gradient(W, H, [(0.0, "#1E1914"), (0.52, "#332920"), (1.0, "#4B3524")], "h").convert("RGBA")
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    # 右下暖金灯火光晕
    gd.ellipse([W * 0.64, -H * 0.3, W * 1.12, H * 1.25], fill=(216, 138, 52, 74))
    # 左上朱砂微光
    gd.ellipse([-W * 0.06, H * 0.2, W * 0.34, H * 1.7], fill=(196, 59, 40, 46))
    glow = glow.filter(ImageFilter.GaussianBlur(max(10, int(w * 0.045))))
    base.alpha_composite(glow)
    # 右侧描金书页与圆月细环
    cx, cy = W * 0.875, H * 0.50
    d = ImageDraw.Draw(base)
    gold = (224, 182, 112)
    ring_r = H * 0.36
    d.ellipse([cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r],
              outline=(gold[0], gold[1], gold[2], 64), width=max(2, int(1.2 * s)))
    ring_r2 = H * 0.28
    d.ellipse([cx - ring_r2, cy - ring_r2, cx + ring_r2, cy + ring_r2],
              outline=(gold[0], gold[1], gold[2], 36), width=max(1, int(0.8 * s)))
    bw = H * 0.21
    bh = H * 0.27
    top_y, bot_y = cy - bh * 0.55, cy + bh * 0.85
    left_pts = [(cx - bw, top_y - bh * 0.12), (cx - bw * 0.22, top_y + bh * 0.02),
                (cx, top_y + bh * 0.16), (cx, bot_y), (cx - bw * 0.22, bot_y - bh * 0.14),
                (cx - bw, bot_y - bh * 0.28)]
    right_pts = [(cx, top_y + bh * 0.16), (cx + bw * 0.22, top_y + bh * 0.02),
                 (cx + bw, top_y - bh * 0.12), (cx + bw, bot_y - bh * 0.28),
                 (cx + bw * 0.22, bot_y - bh * 0.14), (cx, bot_y)]
    stroke_w = max(2, int(1.5 * s))
    d.polygon(left_pts, fill=(gold[0], gold[1], gold[2], 26))
    d.polygon(right_pts, fill=(gold[0], gold[1], gold[2], 40))
    d.line(left_pts + [left_pts[0]], fill=(gold[0], gold[1], gold[2], 200), width=stroke_w, joint="curve")
    d.line(right_pts + [right_pts[0]], fill=(gold[0], gold[1], gold[2], 225), width=stroke_w, joint="curve")
    for frac in (0.36, 0.54):
        yy = top_y + bh * frac
        d.line([cx - bw * 0.76, yy - bh * 0.08, cx - bw * 0.22, yy + bh * 0.01],
               fill=(gold[0], gold[1], gold[2], 125), width=max(2, int(1.0 * s)))
        d.line([cx + bw * 0.22, yy + bh * 0.01, cx + bw * 0.76, yy - bh * 0.08],
               fill=(gold[0], gold[1], gold[2], 125), width=max(2, int(1.0 * s)))
    # 小印章点缀在圆环右上（红底白字「书」）
    seal_s = H * 0.125
    sx, sy = cx + ring_r * 0.62, cy - ring_r * 0.84
    d.rounded_rectangle([sx, sy, sx + seal_s, sy + seal_s], radius=2 * s,
                        fill=(196, 59, 40, 235))
    try:
        sf = kai_font(int(seal_s * 0.72))
        _draw_centered_char(d, sx + seal_s / 2, sy + seal_s * 0.54, "书", sf, (255, 246, 232, 250))
    except Exception:
        pass
    # 圆角裁切后贴到画布背景色上
    base = base.resize((w, h), Image.LANCZOS)
    out = Image.new("RGB", (w, h), rgb(bg))
    m = rounded_mask(w, h, radius)
    out.paste(base.convert("RGB"), (0, 0), m)
    return out


def sidebar_background(w: int, h: int) -> Image.Image:
    """侧栏背景：暖墨深褐纵向渐变 + 朱砂/暖金柔光（书房灯火感）。"""
    w, h = max(1, int(w)), max(1, int(h))
    base = linear_gradient(w, h, [(0.0, C["sidebar_top"]), (0.55, "#221C16"), (1.0, C["sidebar_bottom"])],
                           "v").convert("RGBA")
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    # 左上朱砂灯火光晕
    g1 = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d1 = ImageDraw.Draw(g1)
    d1.ellipse([-w * 0.55, -h * 0.10, w * 0.95, h * 0.26], fill=(196, 59, 40, 76))
    g1 = g1.filter(ImageFilter.GaussianBlur(max(8, w * 0.20)))
    overlay = Image.alpha_composite(overlay, g1)
    # 下部暖金余晖
    g2 = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(g2)
    d2.ellipse([-w * 0.50, h * 0.72, w * 1.15, h * 1.15], fill=(196, 138, 52, 36))
    g2 = g2.filter(ImageFilter.GaussianBlur(max(8, w * 0.20)))
    overlay = Image.alpha_composite(overlay, g2)
    base.alpha_composite(overlay)
    return base.convert("RGB")


# ---------------------------------------------------------------------------
# PhotoImage 工具
# ---------------------------------------------------------------------------

_CACHE: dict = {}
_cache_count = 0


def photo(img: Image.Image) -> ImageTk.PhotoImage:
    return ImageTk.PhotoImage(img)


def cached(key, builder) -> ImageTk.PhotoImage:
    """小图缓存（按钮、图标、胶囊标签、侧栏导航等）。由缓存持有引用，不主动清理。"""
    ph = _CACHE.get(key)
    if ph is None:
        ph = ImageTk.PhotoImage(builder())
        _CACHE[key] = ph
    return ph


# ---------------------------------------------------------------------------
# 图标（24x24 逻辑网格，4 倍超采样）
# ---------------------------------------------------------------------------

_ICON_SIZE_DEFAULT = 20


def _cap_line(d: ImageDraw.ImageDraw, pts, width: float, fill, k: float):
    p = [(x * k, y * k) for x, y in pts]
    w = max(1, int(round(width * k)))
    d.line(p, fill=fill, width=w, joint="curve")
    r = w / 2.0
    for x, y in (p[0], p[-1]):
        d.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def _circle_stroke(d, cx, cy, r, width, fill, k):
    d.ellipse([(cx - r) * k, (cy - r) * k, (cx + r) * k, (cy + r) * k],
              outline=fill, width=max(1, int(round(width * k))))


def _disc(d, cx, cy, r, fill, k):
    d.ellipse([(cx - r) * k, (cy - r) * k, (cx + r) * k, (cy + r) * k], fill=fill)


def _poly(d, pts, fill, k):
    d.polygon([(x * k, y * k) for x, y in pts], fill=fill)


def _draw_icon(name: str, d: ImageDraw.ImageDraw, fill, k: float) -> None:
    W = 2.1  # 常规线宽
    if name == "search":
        _circle_stroke(d, 10.6, 10.6, 6.4, W, fill, k)
        _cap_line(d, [(15.4, 15.4), (20.0, 20.0)], W + 0.5, fill, k)
    elif name == "shelf":
        d.rounded_rectangle([3.6 * k, 7.0 * k, 8.6 * k, 19.6 * k], 1.6 * k, fill=fill)
        d.rounded_rectangle([10.4 * k, 3.6 * k, 15.4 * k, 19.6 * k], 1.6 * k, fill=fill)
        _cap_line(d, [(17.6, 5.6), (20.4, 18.4)], 3.0, fill, k)
    elif name == "download":
        _cap_line(d, [(12, 3.4), (12, 15.0)], W, fill, k)
        _cap_line(d, [(7.6, 10.6), (12, 15.0), (16.4, 10.6)], W, fill, k)
        _cap_line(d, [(4.2, 15.6), (4.2, 19.6), (19.8, 19.6), (19.8, 15.6)], W, fill, k)
    elif name == "sources":
        _cap_line(d, [(12, 3.0), (19.8, 7.1), (12, 11.2), (4.2, 7.1), (12, 3.0)], W, fill, k)
        _cap_line(d, [(4.2, 11.0), (12, 15.1), (19.8, 11.0)], W, fill, k)
        _cap_line(d, [(4.2, 14.9), (12, 19.0), (19.8, 14.9)], W, fill, k)
    elif name == "settings":
        for y in (6.2, 12.0, 17.8):
            _cap_line(d, [(3.6, y), (20.4, y)], 1.9, fill, k)
        _disc(d, 8.8, 6.2, 2.5, fill, k)
        _disc(d, 15.4, 12.0, 2.5, fill, k)
        _disc(d, 7.8, 17.8, 2.5, fill, k)
    elif name == "book":
        d.rounded_rectangle([1.6 * k, 0.6 * k, 14.9 * k, 18.6 * k], 2.2 * k, outline=fill,
                            width=max(1, int(round(W * k))))
        _cap_line(d, [(5.6, 0.8), (5.6, 18.4)], 0.01, fill, k)
    elif name == "open_book":
        _cap_line(d, [(12, 6.4), (4.4, 4.6), (4.4, 17.6), (12, 19.6), (19.6, 17.6), (19.6, 4.6),
                      (12, 6.4)], W, fill, k)
        _cap_line(d, [(12, 6.4), (12, 19.6)], W, fill, k)
        _cap_line(d, [(6.8, 8.8), (9.4, 9.6)], 1.6, fill, k)
        _cap_line(d, [(14.6, 9.6), (17.2, 8.8)], 1.6, fill, k)
    elif name == "check":
        _cap_line(d, [(4.6, 12.6), (9.8, 17.8), (19.4, 7.0)], W + 0.5, fill, k)
    elif name == "cross":
        _cap_line(d, [(6.4, 6.4), (17.6, 17.6)], W + 0.3, fill, k)
        _cap_line(d, [(17.6, 6.4), (6.4, 17.6)], W + 0.3, fill, k)
    elif name == "pause":
        d.rounded_rectangle([6.4 * k, 5.0 * k, 10.4 * k, 19.0 * k], 1.4 * k, fill=fill)
        d.rounded_rectangle([13.6 * k, 5.0 * k, 17.6 * k, 19.0 * k], 1.4 * k, fill=fill)
    elif name == "play":
        _poly(d, [(8.2, 5.0), (19.2, 12.0), (8.2, 19.0)], fill, k)
    elif name == "clock":
        _circle_stroke(d, 12, 12, 8.4, W, fill, k)
        _cap_line(d, [(12, 7.2), (12, 12.2), (15.8, 14.4)], W - 0.2, fill, k)
    elif name == "folder":
        _cap_line(d, [(3.6, 6.6), (3.6, 18.6), (20.4, 18.6), (20.4, 8.4), (11.8, 8.4), (10.0, 5.8),
                      (3.6, 6.6)], W, fill, k)
    elif name == "spark":
        _poly(d, [(12, 2.6), (13.9, 10.1), (21.4, 12), (13.9, 13.9), (12, 21.4), (10.1, 13.9),
                  (2.6, 12), (10.1, 10.1)], fill, k)
    elif name == "chevron":
        _cap_line(d, [(9.2, 5.4), (15.8, 12), (9.2, 18.6)], W + 0.2, fill, k)
    elif name == "alert":
        _cap_line(d, [(12, 3.8), (21.2, 19.8), (2.8, 19.8), (12, 3.8)], W, fill, k)
        _cap_line(d, [(12, 9.4), (12, 14.6)], W, fill, k)
        _disc(d, 12, 17.0, 1.25, fill, k)
    elif name == "info":
        _circle_stroke(d, 12, 12, 8.8, W, fill, k)
        _cap_line(d, [(12, 11.0), (12, 16.6)], W, fill, k)
        _disc(d, 12, 7.6, 1.3, fill, k)
    elif name == "globe":
        _circle_stroke(d, 12, 12, 8.6, W, fill, k)
        d.ellipse([7.2 * k, 3.4 * k, 16.8 * k, 20.6 * k], outline=fill, width=max(1, int(round(W * k))))
        _cap_line(d, [(3.6, 12), (20.4, 12)], W - 0.4, fill, k)
    elif name == "database":
        d.ellipse([4.2 * k, 4.0 * k, 19.8 * k, 9.6 * k], outline=fill, width=max(1, int(round(W * k))))
        _cap_line(d, [(4.4, 6.8), (4.4, 17.0)], W, fill, k)
        _cap_line(d, [(19.6, 6.8), (19.6, 17.0)], W, fill, k)
        d.arc([4.2 * k, 13.2 * k, 19.8 * k, 21.4 * k], 0, 180, fill=fill, width=max(1, int(round(W * k))))
    elif name == "trash":
        _cap_line(d, [(4.4, 6.8), (19.6, 6.8)], W, fill, k)
        _cap_line(d, [(9.4, 6.4), (9.6, 3.8), (14.4, 3.8), (14.6, 6.4)], W, fill, k)
        _cap_line(d, [(6.6, 6.8), (7.6, 20.0), (16.4, 20.0), (17.4, 6.8)], W, fill, k)
        _cap_line(d, [(10.2, 10.2), (10.6, 16.6)], 1.6, fill, k)
        _cap_line(d, [(13.8, 10.2), (13.4, 16.6)], 1.6, fill, k)
    elif name == "refresh":
        d.arc([4.2 * k, 4.2 * k, 19.8 * k, 19.8 * k], 40, 330, fill=fill, width=max(1, int(round(W * k))))
        _cap_line(d, [(15.6, 4.6), (19.6, 8.6), (14.6, 9.4)], W, fill, k)
    elif name == "plus":
        _cap_line(d, [(12, 4.8), (12, 19.2)], W, fill, k)
        _cap_line(d, [(4.8, 12), (19.2, 12)], W, fill, k)
    elif name == "shield":
        _cap_line(d, [(12, 3.0), (19.6, 6.0), (19.6, 12.0), (12, 21.0), (4.4, 12.0), (4.4, 6.0),
                      (12, 3.0)], W, fill, k)
        _cap_line(d, [(8.4, 11.8), (11.2, 14.6), (15.8, 8.8)], W, fill, k)
    elif name == "bolt":
        _poly(d, [(13.4, 2.6), (5.2, 13.4), (11.2, 13.4), (10.4, 21.4), (18.8, 10.6), (12.8, 10.6)],
              fill, k)
    elif name == "moon":
        d.arc([4, 3, 21, 21], 60, 300, fill=fill, width=max(1, int(round(W * k))))
    elif name == "user":
        _circle_stroke(d, 12, 8.0, 3.9, W, fill, k)
        d.arc([5.0 * k, 12.4 * k, 19.0 * k, 24.6 * k], 180, 360, fill=fill,
              width=max(1, int(round(W * k))))
    elif name == "dots":
        for x in (5.4, 12, 18.6):
            _disc(d, x, 12, 1.6, fill, k)
    else:
        _circle_stroke(d, 12, 12, 8.2, W, fill, k)


def icon_photo(name: str, color: str, size: int = 20) -> ImageTk.PhotoImage:
    """缓存版图标 PhotoImage（RGBA，可用于 Canvas.create_image 与 Label）。"""
    key = ("icon", name, color, size)

    def build():
        s = 4
        px = size * s
        img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        k = px / 24.0
        _draw_icon(name, ImageDraw.Draw(img), rgba(color), k)
        return img.resize((size, size), Image.LANCZOS)

    return cached(key, build)


def badge_photo(icon_name: str, fg: str, bg: str, size: int = 40, icon_size: int = 20):
    """圆形底色 + 线性图标，用于状态徽章。"""
    def build():
        img = rounded_image(size, size, size / 2, fill=bg)
        k = (icon_size * 4) / 24.0
        ic = Image.new("RGBA", (icon_size * 4, icon_size * 4), (0, 0, 0, 0))
        _draw_icon(icon_name, ImageDraw.Draw(ic), rgba(fg), k)
        ic = ic.resize((icon_size, icon_size), Image.LANCZOS)
        img.alpha_composite(ic, ((size - icon_size) // 2, (size - icon_size) // 2))
        return img

    return cached(("badge", icon_name, fg, bg, size, icon_size), build)


def logo_photo(size: int = 44) -> ImageTk.PhotoImage:
    """品牌标志：朱砂印章（方形红印 + 白框内边 + 楷体白字「书」）。"""
    key = ("logo_seal_v1", size)

    def build():
        s = 4
        px = size * s
        img = rounded_image(px, px, max(4, int(size * 0.18)) * s,
                            gradient=("#D3442E", "#B52C1B"), direction="d")
        d = ImageDraw.Draw(img)
        inset = int(px * 0.085)
        rad = max(3, int(px * 0.10))
        d.rounded_rectangle([inset, inset, px - 1 - inset, px - 1 - inset], rad,
                            outline=(255, 246, 232, 190), width=max(2, int(px * 0.018)))
        f = kai_font(int(px * 0.60))
        box = d.textbbox((0, 0), "书", font=f)
        tw, th = box[2] - box[0], box[3] - box[1]
        d.text(((px - tw) / 2 - box[0], (px - th) / 2 - box[1] - px * 0.015), "书",
               font=f, fill=(255, 249, 238, 248))
        return img.resize((size, size), Image.LANCZOS)

    return cached(key, build)


# ---------------------------------------------------------------------------
# 字体（封面占位字）
# ---------------------------------------------------------------------------


def pil_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    size = max(8, int(size))
    for name in (("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "arialbd.ttf") if bold else
                 ("msyh.ttc", "simhei.ttf", "arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


@lru_cache(maxsize=64)
def kai_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """楷体字库（书名 / 印章 / 题签用），找不到时回退黑体。"""
    size = max(7, int(size))
    for name in ("simkai.ttf", "simfang.ttf", "msyhbd.ttc" if bold else "msyh.ttc"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return pil_font(size, bold=bold)


COVER_PALETTES = [
    ("#3B5A6B", "#2A4350"),   # 黛蓝
    ("#4A6B57", "#385343"),   # 松绿
    ("#A34334", "#852E22"),   # 绛红
    ("#8C6242", "#6F4B31"),   # 赭石 / 檀褐
    ("#C0923A", "#9F7528"),   # 秋香 / 藤黄
    ("#46567E", "#334062"),   # 花青
    ("#785B72", "#5C4356"),   # 藕荷 / 紫檀
    ("#66705A", "#4E5643"),   # 茶青
]


def _draw_centered_char(d: ImageDraw.ImageDraw, cx: float, cy: float, ch: str, font, fill) -> None:
    box = d.textbbox((0, 0), ch, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    d.text((cx - tw / 2 - box[0], cy - th / 2 - box[1]), ch, font=font, fill=fill)


def _draw_seal(d: ImageDraw.ImageDraw, x: float, y: float, size: float, char: str = "印") -> None:
    """画一枚方形朱红小印章（白字）。"""
    s = size
    d.rounded_rectangle([x, y, x + s, y + s], radius=max(1, s * 0.14), fill=(190, 52, 34, 238))
    if s >= 22:
        m = s * 0.11
        d.rounded_rectangle([x + m, y + m, x + s - m, y + s - m], radius=max(1, s * 0.08),
                            outline=(255, 244, 230, 165), width=1)
    if s >= 12:
        f = kai_font(int(s * 0.68))
        _draw_centered_char(d, x + s / 2, y + s * 0.53, char, f, (255, 247, 234, 245))


def cover_placeholder(w: int, h: int, ch: str, radius: int = 8, title: str = "") -> Image.Image:
    """传统线装书风封面占位：布面纹 + 书脊线 + 右侧宣纸题签（楷体竖排墨字）+ 朱红印章。

    ``ch`` 为首字（兼容旧调用）；传入 ``title`` 时按书名竖排最多 4 字。
    """
    text = "".join((title or ch or "书").split())[:4] or "书"
    idx = (sum(ord(c) for c in text) * 7 + sum(ord(c) for c in text[0])) % len(COVER_PALETTES)
    c1, c2 = COVER_PALETTES[idx]
    s = 2
    W, H = w * s, h * s
    grad = linear_gradient(W, H, [(0.0, c1), (1.0, c2)], "d").convert("RGBA")
    d2 = ImageDraw.Draw(grad)
    # 布面经纬细纹理
    step = max(4, int(3 * s))
    for yy in range(0, H, step):
        d2.line([(0, yy), (W, yy)], fill=(255, 255, 255, 6), width=1)
    for xx in range(0, W, step):
        d2.line([(xx, 0), (xx, H)], fill=(0, 0, 0, 7), width=1)
    # 左侧书脊暗带 + 折光线
    spine_w = max(2, int(W * 0.065))
    d2.rectangle([0, 0, spine_w, H], fill=(0, 0, 0, 40))
    d2.line([spine_w, 0, spine_w, H], fill=(245, 232, 206, 50), width=max(1, s))

    big = (w >= 64 and h >= 96)
    paper = (245, 237, 220, 246)
    ink = (36, 29, 22, 248)
    if big:
        # 双线内框
        ix, iy = w * 0.065, h * 0.055
        d2.rectangle([int(ix * s), int(iy * s), int((w - ix) * s), int((h - iy) * s)],
                     outline=(245, 237, 220, 46), width=max(1, s))

    img = grad.resize((w, h), Image.LANCZOS)
    d = ImageDraw.Draw(img)
    if big:
        # 右侧上方宣纸题签
        strip_w = max(18, int(w * 0.24))
        strip_h = int(h * 0.58)
        sx = int(w * 0.60)
        sy = int(h * 0.11)
        # 题签轻微投影
        d.rectangle([sx + 1, sy + 2, sx + strip_w + 1, sy + strip_h + 2], fill=(0, 0, 0, 32))
        d.rectangle([sx, sy, sx + strip_w, sy + strip_h], fill=paper,
                    outline=(210, 196, 166, 235), width=1)
        m_in = max(2, int(strip_w * 0.12))
        if strip_w >= 18:
            d.rectangle([sx + m_in, sy + m_in, sx + strip_w - m_in, sy + strip_h - m_in],
                        outline=(180, 160, 126, 95), width=1)
        n = max(1, len(text))
        fs = int(min(strip_w * 0.68, (strip_h * 0.88) / (n * 1.22)))
        f = kai_font(fs)
        total_h = fs * n + (fs * 0.24) * (n - 1)
        cy0 = sy + (strip_h - total_h) / 2 + fs * 0.52
        for i, ch_i in enumerate(text[:n]):
            _draw_centered_char(d, sx + strip_w / 2, cy0 + i * fs * 1.24, ch_i, f, ink)
        # 左下方一枚朱红印章
        seal_s = max(13, int(w * 0.135))
        _draw_seal(d, int(w * 0.17), int(h * 0.76), seal_s, "印")
    else:
        # 小缩略图：小宣纸题签 + 单字
        strip_w = max(12, int(w * 0.38))
        strip_h = int(h * 0.62)
        sx = int(w * 0.54 - strip_w / 2)
        sy = int(h * 0.18)
        d.rectangle([sx, sy, sx + strip_w, sy + strip_h], fill=paper)
        f = kai_font(max(8, int(strip_w * 0.74)))
        _draw_centered_char(d, sx + strip_w / 2, sy + strip_h / 2, text[0], f, ink)
    img.putalpha(rounded_mask(w, h, radius))
    return img


def cover_from_pil(pil_image: Image.Image, w: int, h: int, radius: int = 8) -> Image.Image:
    """把实际封面图裁成 w×h 圆角封面（cover 适配）。"""
    img = pil_image.convert("RGB")
    iw, ih = img.size
    if iw <= 0 or ih <= 0:
        return cover_placeholder(w, h, "书", radius, title="书")
    scale = max(w / iw, h / ih)
    nw, nh = max(1, int(math.ceil(iw * scale))), max(1, int(math.ceil(ih * scale)))
    img = img.resize((nw, nh), Image.LANCZOS)
    left = (nw - w) // 2
    top = (nh - h) // 2
    img = img.crop((left, top, left + w, top + h)).convert("RGBA")
    img.putalpha(rounded_mask(w, h, radius))
    return img


def text_icon_photo(glyph: str, size: int, color: str, font_size: int | None = None) -> ImageTk.PhotoImage:
    """用 PIL 把字符渲染成图标（用于状态小圆点内的符号等）。"""
    fs = font_size or int(size * 0.62)
    key = ("glyph", glyph, size, color, fs)

    def build():
        s = 4
        px = size * s
        img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        f = pil_font(int(fs * s * 0.9), bold=True)
        d = ImageDraw.Draw(img)
        box = d.textbbox((0, 0), glyph, font=f)
        tw, th = box[2] - box[0], box[3] - box[1]
        d.text(((px - tw) / 2 - box[0], (px - th) / 2 - box[1]), glyph, font=f, fill=rgba(color))
        return img.resize((size, size), Image.LANCZOS)

    return cached(key, build)


def pill_photo(text_w: int, height: int, fg: str, bg: str, pad_x: int = 10, bold: bool = True):
    """小胶囊标签底图工厂（返回 builder；调用方用 cached 包装）。"""
    w = text_w + pad_x * 2
    return w, lambda: rounded_image(w, height, height / 2, fill=bg)