#!/usr/bin/env python
"""生成应用图标 assets/app.ico（用 Pillow 绘制，不依赖外部素材）。

图形：靛蓝渐变圆角方块 + 一本摊开的白色书 + 琥珀色书签 + 一点星光。
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "app.ico"
S = 1024  # 超采样画布，最后缩到 256


def _lerp(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _gradient_tile() -> Image.Image:
    top, bottom = (74, 99, 232), (124, 92, 214)  # #4A63E8 -> #7C5CD6
    tile = Image.new("RGB", (S, S))
    px = tile.load()
    for y in range(S):
        row = _lerp(top, bottom, (y / (S - 1)) ** 1.05)
        for x in range(S):
            px[x, y] = row
    # 左上柔光
    glow = Image.new("L", (S, S), 0)
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-260, -320, 620, 480), fill=70)
    glow = glow.filter(ImageFilter.GaussianBlur(120))
    white = Image.new("RGB", (S, S), (255, 255, 255))
    tile = Image.composite(white, tile, glow)
    return tile


def _rounded_mask(radius: int) -> Image.Image:
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle((26, 26, S - 26, S - 26), radius=radius, fill=255)
    # 抗锯齿级别的柔边
    return m.filter(ImageFilter.GaussianBlur(1.2))


def draw_icon() -> Image.Image:
    tile = _gradient_tile().convert("RGBA")
    tile.putalpha(_rounded_mask(215))
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    # ---- 书的投影 ----
    shadow = Image.new("L", (S, S), 0)
    sd = ImageDraw.Draw(shadow)
    sd.polygon([(196, 436), (512, 376), (828, 436), (828, 766), (512, 726), (196, 766)], fill=150)
    shadow = shadow.filter(ImageFilter.GaussianBlur(26))
    shadow_img = Image.new("RGBA", (S, S), (22, 18, 60, 0))
    shadow_img.putalpha(shadow)
    layer.alpha_composite(shadow_img)

    # ---- 书页（外沿 / 封面边）----
    page_l = [(512, 368), (212, 430), (212, 728), (512, 686)]
    page_r = [(512, 368), (812, 430), (812, 728), (512, 686)]
    d.polygon([(512, 392), (206, 454), (206, 752), (512, 708)], fill=(226, 231, 252, 255))   # 底页
    d.polygon([(512, 392), (818, 454), (818, 752), (512, 708)], fill=(226, 231, 252, 255))
    d.polygon(page_l, fill=(255, 255, 255, 255))
    d.polygon(page_r, fill=(252, 253, 255, 255))

    # 书脊侧阴影（让摊开的书有立体感）
    for i in range(46):
        alpha = int(58 * (1 - i / 46))
        d.line([(512 - i, 372 + i * 0.12), (512 - i, 688 + i * 0.32)], fill=(94, 108, 190, alpha))
        d.line([(512 + i, 372 + i * 0.12), (512 + i, 688 + i * 0.32)], fill=(94, 108, 190, alpha))

    # 中缝
    d.line([(512, 368), (512, 688)], fill=(96, 110, 196, 235), width=10)
    # 封面底边描边
    d.line([(212, 728), (512, 686), (812, 728)], fill=(58, 70, 148, 210), width=12, joint="curve")

    # ---- 页面上的文字线条 ----
    ink = (164, 176, 228, 220)
    for k, off in enumerate((0, 44, 88, 132)):
        y0_l = 470 + off
        y1_l = 470 + off + 9
        d.line([(268, y0_l + 26), (430, y0_l - 4)], fill=ink, width=15)
        d.line([(456, y0_l - 8), (462, y0_l - 9)], fill=ink, width=15)
        if k < 3:
            y0_r = 470 + off
            d.line([(556, y0_r - 8), (762, y0_r + 28)], fill=ink, width=15)

    # ---- 琥珀色书签 ----
    bx0, bx1 = 668, 724
    d.polygon([(bx0, 396), (bx1, 408), (bx1, 592), ((bx0 + bx1) / 2, 566), (bx0, 592)],
              fill=(255, 180, 84, 255))
    d.line([(bx0 + 6, 404), (bx1 - 4, 415)], fill=(255, 214, 150, 170), width=8)

    # ---- 右上角星光 ----
    def spark(cx, cy, r, color):
        pts = []
        for i in range(8):
            import math
            ang = math.pi / 4 * i - math.pi / 2
            rr = r if i % 2 == 0 else r * 0.30
            pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
        d.polygon(pts, fill=color)

    spark(812, 232, 58, (255, 255, 255, 235))
    spark(884, 300, 26, (255, 255, 255, 170))
    spark(196, 262, 22, (255, 214, 150, 190))

    tile.alpha_composite(layer)
    return tile


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    big = draw_icon()
    big.resize((512, 512), Image.LANCZOS).save(OUT.with_suffix(".png"))
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    big256 = big.resize((256, 256), Image.LANCZOS)
    big256.save(OUT, format="ICO", sizes=sizes)
    print("icon written:", OUT, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    sys.exit(main())