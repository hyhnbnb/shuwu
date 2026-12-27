"""阅读核心：把本地 TXT / EPUB 解析成章节、生成书籍阅读键、读写阅读进度。

本地书与在线书共用同一套「书籍键」（与书架的 shelf_id 一致：sha1(source_id|book_url)[:16]），
因此同一本书无论是下载后离线读，还是在详情页直接在线阅读，进度都是打通的。
"""

from __future__ import annotations

import hashlib
import posixpath
import re
import time
import zipfile
from pathlib import Path

from lxml import etree

SEP = "=" * 36

_NUM = r"[0-9０-９零〇一二三四五六七八九十百千万两]{1,10}"
_SUB = r"(?:[\s:：·、\-—]+[^\n。！？；，,]{0,30})?"      # 章号后可跟短标题（如「第一章 潮声」）

# 常见章节标题（用于任意 TXT 的回退分章）
_HEADING_RE = re.compile(
    r"^\s*(?:正文\s*)?("
    rf"第\s*{_NUM}\s*[章节回卷集部篇话节]{_SUB}"
    rf"|序章{_SUB}"
    r"|序言|楔子|引子|前言|后记|尾声|终章|结尾"
    r"|番外[^\n。！？；，]{0,20}"
    r"|Chapter\s+\d+[^\n。！？]{0,50}"
    r")\s*$",
    re.I,
)


# ---------------------------------------------------------------------------
# 书籍键 / 阅读进度
# ---------------------------------------------------------------------------

def book_key(source_id: str = "", book_url: str = "", shelf_id: str = "", title: str = "") -> str:
    """阅读进度键：优先用书架 id，其次由 书源+书籍地址 计算，最后退化为书名哈希。"""
    if shelf_id:
        return str(shelf_id)
    if source_id or book_url:
        return hashlib.sha1(f"{source_id or ''}|{book_url or ''}".encode("utf-8")).hexdigest()[:16]
    return "t" + hashlib.sha1(str(title or "").encode("utf-8")).hexdigest()[:15]


def get_progress(db, key: str) -> dict:
    """读取阅读进度：{"chapter": 章序号(0 起), "frac": 章内滚动比例, "updated_at": 时间}。"""
    v = None
    try:
        v = db.kv_get("read:" + str(key), None)
    except Exception:
        v = None
    if not isinstance(v, dict):
        return {"chapter": 0, "frac": 0.0, "updated_at": ""}
    try:
        return {
            "chapter": max(0, int(v.get("chapter") or 0)),
            "frac": max(0.0, min(1.0, float(v.get("frac") or 0.0))),
            "updated_at": str(v.get("updated_at") or ""),
        }
    except Exception:
        return {"chapter": 0, "frac": 0.0, "updated_at": ""}


def save_progress(db, key: str, chapter: int, frac: float) -> None:
    """保存阅读进度（整体覆盖写入 kv 表）。"""
    try:
        db.kv_set("read:" + str(key), {
            "chapter": max(0, int(chapter)),
            "frac": round(max(0.0, min(1.0, float(frac))), 4),
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
    except Exception:
        pass


# ---------------------------------------------------------------------------
# TXT 解析
# ---------------------------------------------------------------------------

def _split_by_headings(text: str, lines: list[str] | None = None) -> list[tuple[str, str]]:
    """按常见章节标题分章（任意 TXT 的回退方案）；识别不到标题时整本作为一章。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if lines is None else lines
    chapters: list[tuple[str, list[str]]] = []
    cur_title: str | None = None
    cur_lines: list[str] = []
    preface: list[str] = []
    for ln in lines:
        s = ln.strip()
        if s and len(s) <= 60 and _HEADING_RE.match(s):
            if cur_title is not None:
                chapters.append((cur_title, cur_lines))
            elif any(x.strip() for x in preface):
                chapters.append(("前言", preface))
            cur_title = s
            cur_lines = []
        else:
            (preface if cur_title is None else cur_lines).append(ln)
    if cur_title is not None:
        chapters.append((cur_title, cur_lines))
    out: list[tuple[str, str]] = []
    for t, body in chapters:
        content = "\n".join(x.rstrip() for x in body).strip("\n\u3000 ")
        out.append((t, content))
    if not out:
        body = "\n".join(x.rstrip() for x in lines).strip("\n\u3000 ")
        return [("全文", body)] if body else []
    return out


def parse_txt(text: str) -> list[tuple[str, str]]:
    """把 TXT 全文解析为 [(章节标题, 正文)]。

    先尝试识别本应用生成的 TXT（书名/作者/来源/时间元信息 + 36 个 '=' 分隔线 + 「标题/正文」成对块），
    识别失败再按常见章节标题正则分章，最后兜底整本一章。
    """
    text = (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    sep_idxs = [i for i, ln in enumerate(lines) if ln.strip() == SEP]
    if sep_idxs:
        rest = "\n".join(lines[sep_idxs[-1] + 1:])
        blocks = [b.strip("\n") for b in re.split(r"\n[ \t]*\n+", rest)]
        blocks = [b for b in blocks if b.strip()]
        # 生成格式里每章恰好两块：标题（单行）+ 正文；正文里带空行时配对会失败，退回标题正则
        if len(blocks) >= 2 and len(blocks) % 2 == 0 and all("\n" not in b for b in blocks[0::2]):
            chapters: list[tuple[str, str]] = []
            ok = True
            for i in range(0, len(blocks), 2):
                title = blocks[i].strip()
                content = blocks[i + 1].strip("\n\u3000 ")
                if len(title) > 100 or not content.strip():
                    ok = False
                    break
                chapters.append((title or f"第{i // 2 + 1}章", content))
            if ok and chapters:
                return chapters
        return _split_by_headings(rest, rest.split("\n"))
    return _split_by_headings(text, lines)


def decode_text_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# EPUB 解析
# ---------------------------------------------------------------------------

def _local(tag: str) -> str:
    return f'*[local-name()="{tag}"]'


def parse_epub(path: str | Path) -> list[tuple[str, str]]:
    """读取 EPUB（EPUB2/3 均可）的正文，按 spine 阅读顺序返回 [(章节标题, 正文)]。"""
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        opf_path = ""
        if "META-INF/container.xml" in names:
            try:
                c = etree.fromstring(zf.read("META-INF/container.xml"))
                opf_path = c.xpath('string(//*[local-name()="rootfile"]/@full-path)')
            except Exception:
                opf_path = ""
        if not opf_path or opf_path not in names:
            opf_path = next((n for n in zf.namelist() if n.lower().endswith(".opf")), "")
        if not opf_path:
            raise ValueError("不是有效的 EPUB：缺少 OPF 文件")
        base = posixpath.dirname(opf_path)
        opf = etree.fromstring(zf.read(opf_path))
        manifest: dict[str, str] = {}
        for it in opf.xpath(f'//{_local("manifest")}/{_local("item")}'):
            href = it.get("href") or ""
            if not href:
                continue
            manifest[it.get("id") or ""] = posixpath.normpath(posixpath.join(base, href))
        order: list[str] = []
        for ref in opf.xpath(f'//{_local("spine")}/{_local("itemref")}'):
            full = manifest.get(ref.get("idref") or "")
            if full and full in names:
                order.append(full)
        if not order:
            order = sorted(n for n in names if n.lower().endswith((".xhtml", ".html", ".htm")))
        if not order:
            raise ValueError("EPUB 中没有可读取的页面")

        chapters: list[tuple[str, str]] = []
        for full in order:
            try:
                data = zf.read(full)
            except Exception:
                continue
            try:
                root = etree.fromstring(data)
            except Exception:
                try:
                    root = etree.fromstring(data, etree.XMLParser(recover=True, huge_tree=True))
                except Exception:
                    continue
            if root is None:
                continue
            if etree.QName(root).localname.lower() == "html" and not root.xpath(f"//{_local('body')}"):
                continue
            bodies = root.xpath(f"//{_local('body')}")
            b = bodies[0] if bodies else root
            cls = (b.get("class") or "").lower()
            if "cover" in cls or full.lower().endswith(("nav.xhtml", "toc.xhtml")):
                continue
            if b.xpath(f".//{_local('nav')}"):
                continue
            title = ""
            for tag in ("h1", "h2", "h3", "h4"):
                els = b.xpath(f".//{_local(tag)}")
                if els:
                    t = re.sub(r"\s+", " ", "".join(els[0].itertext())).strip()
                    if t:
                        title = t
                        break
            paras: list[str] = []
            for p in b.xpath(f".//{_local('p')}"):
                t = "".join(p.itertext()).strip()
                if t:
                    paras.append(t)
            if not paras:
                raw = "\n".join(x.strip() for x in b.itertext() if x.strip())
                if raw:
                    paras = [raw]
            content = "\n".join(paras).strip()
            if not content:
                continue
            chapters.append((title or f"第{len(chapters) + 1}章", content))
    if not chapters:
        raise ValueError("EPUB 中没有可读取的章节正文")
    return chapters


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------

def load_local_book(path: str, fmt: str = "") -> list[tuple[str, str]]:
    """加载本地电子书文件，返回 [(章节标题, 正文)]。失败抛异常（中文信息可直接展示）。"""
    p = Path(str(path or ""))
    if not path or not p.exists() or not p.is_file():
        raise FileNotFoundError("电子书文件不存在（可能已被移动或删除）")
    f = (fmt or p.suffix.lstrip(".")).lower()
    if f == "epub" or p.suffix.lower() == ".epub":
        return parse_epub(p)
    text = decode_text_bytes(p.read_bytes())
    chapters = parse_txt(text)
    if not chapters:
        raise ValueError("TXT 文件中没有可读取的内容")
    return chapters
