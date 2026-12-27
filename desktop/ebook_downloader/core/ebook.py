"""电子书文件生成：TXT 与 EPUB 3（纯 Python 标准库 + Pillow 生成封面）。"""

from __future__ import annotations

import io
import posixpath
import re
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from lxml import etree

_WIN_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

COVER_PALETTES = [
    ((24, 46, 78), (58, 112, 148)),
    ((68, 34, 40), (132, 72, 66)),
    ((22, 62, 58), (60, 124, 100)),
    ((58, 40, 82), (118, 84, 138)),
    ((72, 54, 24), (142, 108, 58)),
]


# ---------------------------------------------------------------------------
# 文件命名
# ---------------------------------------------------------------------------

def sanitize_filename(name: str, maxlen: int = 110) -> str:
    s = _WIN_BAD.sub("_", str(name or "")).strip().strip(". ")
    s = re.sub(r"\s+", " ", s)
    if len(s) > maxlen:
        s = s[:maxlen].rstrip()
    return s or "未命名"


def unique_path(folder: Path, stem: str, ext: str) -> Path:
    ext = ext.lstrip(".").lower()
    p = Path(folder) / f"{stem}.{ext}"
    i = 2
    while p.exists():
        p = Path(folder) / f"{stem} ({i}).{ext}"
        i += 1
    return p


def count_words(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _xe(s) -> str:
    s = _XML_INVALID.sub("", str(s if s is not None else ""))
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


# ---------------------------------------------------------------------------
# TXT
# ---------------------------------------------------------------------------

def build_txt(meta: dict, chapters: list[tuple[str, str]], path: str | Path) -> dict:
    """生成 UTF-8（带 BOM）TXT。chapters: [(标题, 正文)]"""
    title = meta.get("title") or "未命名"
    author = meta.get("author") or ""
    parts: list[str] = []
    parts.append(title)
    if author:
        parts.append(f"作者：{author}")
    if meta.get("source_name"):
        parts.append(f"来源：{meta['source_name']}")
    parts.append(f"下载时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    parts.append("=" * 36)
    intro = (meta.get("intro") or "").strip()
    if intro:
        parts.append("【简介】")
        parts.append(intro)
        parts.append("=" * 36)
    parts.append("")
    words = 0
    for ch_title, content in chapters:
        words += count_words(content)
        parts.append("")
        parts.append(ch_title.strip() or "（无标题）")
        parts.append("")
        parts.append((content or "").strip())
        parts.append("")
    text = "\n".join(parts).replace("\r\n", "\n").replace("\r", "\n")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8-sig", newline="\n")
    return {"chapters": len(chapters), "word_count": words, "size": p.stat().st_size}


# ---------------------------------------------------------------------------
# 封面生成（Pillow）
# ---------------------------------------------------------------------------

def _load_font(size: int):
    try:
        from PIL import ImageFont
    except Exception:
        return None
    for name in ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "simsun.ttc", "PingFang.ttc", "arialbd.ttf"):
        for folder in (r"C:\Windows\Fonts", "/usr/share/fonts", "/usr/share/fonts/truetype",
                       "/System/Library/Fonts"):
            import os
            fp = os.path.join(folder, name)
            if os.path.exists(fp):
                try:
                    return ImageFont.truetype(fp, size)
                except Exception:
                    pass
    try:
        return ImageFont.load_default()
    except Exception:
        return None


def _wrap_text(draw, text: str, font, max_w: int) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        try:
            w = draw.textlength(cur + ch, font=font)
        except Exception:
            w = len(cur + ch) * 20
        if w > max_w and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def make_cover_png(title: str, author: str = "", size: tuple[int, int] = (600, 840)) -> bytes:
    """生成一张简洁的渐变封面 PNG（无外部依赖，Pillow 不可用时抛出异常由调用方处理）。"""
    from PIL import Image, ImageDraw

    w, h = size
    idx = (sum(ord(c) for c in (title or "")) + len(title or "")) % len(COVER_PALETTES)
    c1, c2 = COVER_PALETTES[idx]
    img = Image.new("RGB", (w, h), c1)
    px = img.load()
    for y in range(h):
        t = y / (h - 1)
        row = (int(c1[0] + (c2[0] - c1[0]) * t), int(c1[1] + (c2[1] - c1[1]) * t),
               int(c1[2] + (c2[2] - c1[2]) * t))
        for x in range(w):
            px[x, y] = row
    draw = ImageDraw.Draw(img)
    draw.rectangle([36, 36, w - 37, h - 37], outline=(255, 255, 255), width=2)
    title_font = _load_font(52)
    author_font = _load_font(26)
    small_font = _load_font(18)
    lines = _wrap_text(draw, title or "未命名", title_font, w - 140)[:4]
    ty = 170
    for ln in lines:
        try:
            tw = draw.textlength(ln, font=title_font)
        except Exception:
            tw = len(ln) * 40
        draw.text(((w - tw) / 2, ty), ln, font=title_font, fill=(255, 255, 255))
        ty += 72
    draw.line([(150, ty + 26), (w - 150, ty + 26)], fill=(255, 255, 255), width=2)
    if author:
        a = f"{author} 著"
        try:
            aw = draw.textlength(a, font=author_font)
        except Exception:
            aw = len(a) * 20
        draw.text(((w - aw) / 2, ty + 54), a, font=author_font, fill=(240, 240, 240))
    foot = "SHUWU"
    try:
        fw = draw.textlength(foot, font=small_font)
    except Exception:
        fw = 120
    draw.text(((w - fw) / 2, h - 84), foot, font=small_font, fill=(215, 215, 215))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _detect_image(data: bytes):
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.verify()
        fmt = (im.format or "").upper()
        return {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"),
                "GIF": ("gif", "image/gif"), "WEBP": ("webp", "image/webp")}.get(fmt)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# EPUB 3
# ---------------------------------------------------------------------------

_CSS = """\
html, body { margin: 0; padding: 0; }
body { font-family: "Noto Serif CJK SC", "Source Han Serif SC", "Songti SC", "SimSun", serif;
       line-height: 1.8; color: #1f2430; padding: 0 6%; text-align: justify; }
h2.chapter-title { font-size: 1.35em; font-weight: bold; text-align: center; margin: 1.6em 0 1.2em; }
p { text-indent: 2em; margin: 0.5em 0; }
body.cover { padding: 0; text-align: center; }
body.cover img { max-width: 100%; height: auto; }
nav ol { list-style: none; padding-left: 0; }
nav li { margin: 0.45em 0; }
hr { border: none; border-top: 1px solid #ccc; margin: 1.2em 0; }
"""


def _chapter_xhtml(title: str, content: str, lang: str) -> str:
    paras = [ln.strip() for ln in (content or "").replace("\r\n", "\n").replace("\r", "\n").split("\n") if ln.strip()]
    body = "\n".join(f"<p>{_xe(p)}</p>" for p in paras) or "<p>（本章暂无内容）</p>"
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{lang}" lang="{lang}">\n'
        "<head><meta charset=\"utf-8\"/>"
        f"<title>{_xe(title)}</title>"
        '<link rel="stylesheet" type="text/css" href="../style.css"/></head>\n'
        "<body>\n"
        f'<h2 class="chapter-title">{_xe(title)}</h2>\n'
        '<div class="content">\n'
        f"{body}\n"
        "</div>\n"
        "</body>\n</html>\n"
    )


def _cover_xhtml(title: str, lang: str, ext: str = "png") -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{lang}" lang="{lang}">\n'
        "<head><meta charset=\"utf-8\"/>"
        f"<title>{_xe(title)}</title>"
        '<link rel="stylesheet" type="text/css" href="../style.css"/></head>\n'
        '<body class="cover">\n'
        f'<div><img src="../images/cover.{ext}" alt="封面"/></div>\n'
        "</body>\n</html>\n"
    )


def build_epub(meta: dict, chapters: list[tuple[str, str]], path: str | Path,
               cover_bytes: bytes | None = None) -> dict:
    """生成 EPUB 3 文件并做基础校验，返回统计信息。"""
    if not chapters:
        raise ValueError("没有可写入的章节")
    title = (meta.get("title") or "未命名").strip() or "未命名"
    author = (meta.get("author") or "").strip()
    lang_raw = (meta.get("lang") or "zh").strip() or "zh"
    lang = "zh-CN" if lang_raw.lower().startswith("zh") else lang_raw
    source_name = meta.get("source_name") or ""
    intro = (meta.get("intro") or "").strip()
    book_url = meta.get("book_url") or ""
    uid_src = f"shuwu:{meta.get('source_id','')}:{book_url}:{title}"
    uid = "urn:uuid:" + str(uuid.uuid5(uuid.NAMESPACE_URL, uid_src))
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 封面：优先使用抓取到的封面图，否则生成一张
    cover_info = None
    if cover_bytes:
        cover_info = _detect_image(cover_bytes)
    if cover_info is None:
        try:
            cover_bytes = make_cover_png(title, author)
            cover_info = ("png", "image/png")
        except Exception:
            cover_bytes = None
            cover_info = None
    cover_ext, cover_mime = cover_info if cover_info else ("png", "image/png")

    manifest: list[str] = []
    spine: list[str] = []
    nav_items: list[str] = []
    nav_points: list[str] = []
    files: list[tuple[str, str]] = []   # (zip 内路径, 文本)
    words = 0

    for i, (ch_title, content) in enumerate(chapters, 1):
        ch_title = (ch_title or "").strip() or f"第{i}章"
        words += count_words(content)
        fname = f"ch{i:04d}.xhtml"
        files.append((f"OEBPS/text/{fname}", _chapter_xhtml(ch_title, content, lang)))
        manifest.append(f'<item id="ch{i:04d}" href="text/{fname}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="ch{i:04d}"/>')
        nav_items.append(f'<li><a href="text/{fname}">{_xe(ch_title)}</a></li>')
        nav_points.append(
            f'<navPoint id="np{i}" playOrder="{i}"><navLabel><text>{_xe(ch_title)}</text></navLabel>'
            f'<content src="text/{fname}"/></navPoint>')

    has_cover = bool(cover_bytes and cover_info)
    if has_cover:
        files.append((f"OEBPS/images/cover.{cover_ext}", ""))  # 占位，稍后写二进制
        manifest.append(f'<item id="cover-image" href="images/cover.{cover_ext}" media-type="{cover_mime}" properties="cover-image"/>')
        files.append(("OEBPS/text/cover.xhtml", _cover_xhtml(title, lang, cover_ext)))
        manifest.append('<item id="cover-page" href="text/cover.xhtml" media-type="application/xhtml+xml"/>')
        spine.insert(0, '<itemref idref="cover-page"/>')

    manifest.append('<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>')
    manifest.append('<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>')
    manifest.append('<item id="css" href="style.css" media-type="text/css"/>')
    files.append(("OEBPS/style.css", _CSS))

    desc = _xe(intro[:600]) if intro else ""
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" '
        f'xml:lang="{lang}">\n'
        ' <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'  <dc:identifier id="bookid">{uid}</dc:identifier>\n'
        f"  <dc:title>{_xe(title)}</dc:title>\n"
        + (f"  <dc:creator>{_xe(author)}</dc:creator>\n" if author else "")
        + f"  <dc:language>{lang}</dc:language>\n"
        + f"  <dc:publisher>书屋</dc:publisher>\n"
        + (f"  <dc:source>{_xe(book_url)}</dc:source>\n" if book_url else "")
        + (f"  <dc:description>{desc}</dc:description>\n" if desc else "")
        + f'  <meta property="dcterms:modified">{modified}</meta>\n'
        + (f'  <meta name="cover" content="cover-image"/>\n' if has_cover else "")
        + " </metadata>\n <manifest>\n  " + "\n  ".join(manifest) + "\n </manifest>\n"
        ' <spine toc="ncx">\n  ' + "\n  ".join(spine) + "\n </spine>\n</package>\n"
    )
    files.append(("OEBPS/content.opf", opf))

    nav = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        f'xml:lang="{lang}" lang="{lang}">\n'
        "<head><meta charset=\"utf-8\"/>"
        f"<title>目录</title>"
        '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
        '<body>\n<nav epub:type="toc" id="toc">\n<h1>目录</h1>\n<ol>\n'
        + "\n".join(nav_items) + "\n</ol>\n</nav>\n</body>\n</html>\n"
    )
    files.append(("OEBPS/nav.xhtml", nav))

    ncx = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" '
        f'xml:lang="{lang}">\n'
        f' <head><meta name="dtb:uid" content="{uid}"/><meta name="dtb:depth" content="1"/></head>\n'
        f" <docTitle><text>{_xe(title)}</text></docTitle>\n"
        " <navMap>\n  " + "\n  ".join(nav_points) + "\n </navMap>\n</ncx>\n"
    )
    files.append(("OEBPS/toc.ncx", ncx))

    container = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        " <rootfiles>\n"
        '  <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
        " </rootfiles>\n</container>\n"
    )
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zi = zipfile.ZipInfo("mimetype")
        zi.compress_type = zipfile.ZIP_STORED
        zf.writestr(zi, "application/epub+zip")
        zf.writestr("META-INF/container.xml", container)
        for arc, text in files:
            if arc.startswith("OEBPS/images/cover."):
                continue
            zf.writestr(arc, text)
        if has_cover and cover_bytes:
            zf.writestr(f"OEBPS/images/cover.{cover_ext}", cover_bytes)

    validate_epub(p)
    return {"chapters": len(chapters), "word_count": words, "size": p.stat().st_size,
            "cover": has_cover}


def validate_epub(path: str | Path) -> bool:
    """基础结构校验：zip 完整性、mimetype、manifest 文件齐全、XHTML/XML 可解析。"""
    try:
        with zipfile.ZipFile(path) as zf:
            if zf.testzip() is not None:
                raise RuntimeError("ZIP 校验失败（存在损坏条目）")
            names = zf.namelist()
            if not names or names[0] != "mimetype":
                raise RuntimeError("EPUB 缺少首个 mimetype 条目")
            info = zf.getinfo("mimetype")
            if info.compress_type != zipfile.ZIP_STORED:
                raise RuntimeError("mimetype 条目必须不压缩")
            if zf.read("mimetype") != b"application/epub+zip":
                raise RuntimeError("mimetype 内容不正确")
            container = etree.fromstring(zf.read("META-INF/container.xml"))
            opf_path = container.xpath('string(//*[local-name()="rootfile"]/@full-path)')
            if not opf_path or opf_path not in names:
                raise RuntimeError("container.xml 指向的 OPF 不存在")
            opf = etree.fromstring(zf.read(opf_path))
            base = posixpath.dirname(opf_path)
            for it in opf.xpath('//*[local-name()="manifest"]/*[local-name()="item"]'):
                href = it.get("href") or ""
                full = posixpath.normpath(posixpath.join(base, href))
                if full not in names:
                    raise RuntimeError(f"manifest 中缺少文件：{full}")
                if (it.get("media-type") or "").endswith("xhtml+xml") or full.endswith(".ncx") or full.endswith(".opf"):
                    etree.fromstring(zf.read(full))
            spine = opf.xpath('//*[local-name()="spine"]/*[local-name()="itemref"]')
            if not spine:
                raise RuntimeError("spine 为空")
            nav = opf.xpath('//*[local-name()="item"][@properties="nav"]')
            if not nav:
                raise RuntimeError("缺少 EPUB3 nav 导航文件")
            return True
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(f"EPUB 校验失败：{e}")