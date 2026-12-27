"""内置「番茄小说·手机版」：走番茄 App（手机版）接口找书与一键下载。

与内置「番茄小说」（fanqie-builtin，网页公开 JSON 搜索）并存：
  * 书源标识 ``id = fanqie-mobile``，``engine = "fanqie"``（正文仍由 App 网关签名解密引擎负责），
    ``searchMode = "app"`` 让 ``engine.search_source`` 把搜索分发到本模块的 App 手机版搜索；
  * App 搜索额外提供 分类、字数、在读人数、评分、完整简介，并自动过滤有声书（book_type != 0）；
  * 支持纯书籍 ID、网页书籍链接（…/page/<bookId>）、App 分享短链（跟随跳转取 book_id）直接找书；
  * 一键下载：后台拉详情 + 目录，未登录时自动跳过付费章节（needPay），已登录番茄账号则全部带上交给账号权限尝试。

设备池与密钥缓存沿用 ``core/fanqie.py`` 的 ``_get_pool()``（数据目录 fanqie/ 下，跨次复用）。
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import threading

from . import engine, fanqie, fanqie_account, paths
from . import fanqie_client as F
from .errors import AppError, FetchError, ParseError

SOURCE_ID = "fanqie-mobile"
SOURCE_NAME = "番茄小说·手机版"
APP_SEARCH_PATH = "/reading/bookapi/search/page/v/"
_BOOK_ID_QS_RE = re.compile(r"[?&]bookId=(\d{6,25})")


# --------------------------------------------------------------------------- 书源配置与种子


def source_spec() -> dict:
    """读取随包书源配置 examples/fanqie_mobile.json。"""
    p = paths.examples_dir() / "fanqie_mobile.json"
    spec = json.loads(p.read_text(encoding="utf-8"))
    spec["engine"] = "fanqie"
    spec["searchMode"] = "app"
    return spec


def seed_source(db) -> bool:
    """首次启动/升级时把内置手机版书源写进书源库（已存在则保留用户设置，不覆盖）。"""
    if db.get_source(SOURCE_ID) is None:
        db.upsert_source(source_spec(), enabled=True)
        return True
    return False


def is_mobile_source(source: dict | None) -> bool:
    return str((source or {}).get("searchMode") or "").strip().lower() == "app"


# --------------------------------------------------------------------------- App 搜索


def _ensure_profile() -> dict:
    """确保设备池至少有一台设备，返回可用于签名的设备 profile。"""
    fanqie._configure_client()
    pool = fanqie._get_pool()
    try:
        if not any(not d.retired for d in pool.devices):
            with contextlib.redirect_stdout(io.StringIO()):
                pool.ensure(1)
    except Exception:
        pass
    try:
        return F.load_profile()
    except Exception:
        dev = pool.acquire() if hasattr(pool, "acquire") else None
        if dev is None:
            with contextlib.redirect_stdout(io.StringIO()):
                pool.ensure(1)
            dev = pool.acquire()
        if dev is None:
            raise FetchError("番茄手机版暂无可用设备，请稍后重试", kind="network", retryable=True)
        return dev.profile


def _send_signed(path: str, extra_pairs: list[tuple[str, str]]):
    """给请求附手机设备参数并签名发送（独立成函数便于测试打桩）。"""
    prof = _ensure_profile()
    pairs = F.device_pairs(prof) + list(extra_pairs)
    return F._send(path, pairs, prof)


def format_word_count(wc) -> str:
    try:
        n = int(float(str(wc or "0")))
    except Exception:
        return ""
    if n <= 0:
        return ""
    if n >= 10000:
        return f"{n / 10000:.1f}万字"
    return f"{n}字"


def format_read_count(rc) -> str:
    try:
        n = int(float(str(rc or "0")))
    except Exception:
        return ""
    if n <= 0:
        return ""
    if n >= 10000:
        return f"{n / 10000:.1f}万人在读"
    return f"{n}人在读"


def parse_search_payload(payload: dict, *, limit: int = 10) -> list[dict]:
    """解析 App 搜索 JSON：过滤有声书（book_type != 0），按 book_id 去重。"""
    out: list[dict] = []
    seen: set[str] = set()
    data = payload.get("data") or []
    if isinstance(data, dict):
        # 部分 App 版本把结果包在 data.cells / data.book_list 里
        data = data.get("cells") or data.get("book_list") or []
    for cell in data or []:
        if not isinstance(cell, dict):
            continue
        books = cell.get("book_data") or cell.get("books") or []
        if isinstance(books, dict):
            books = [books]
        for b in books or []:
            if not isinstance(b, dict):
                continue
            bid = str(b.get("book_id") or "").strip()
            name = str(b.get("book_name") or "").strip()
            if not bid or not name or bid in seen:
                continue
            # book_type: 0 = 文字书，1 = 有声书；缺失时按文字书处理
            bt = b.get("book_type", 0)
            if str(bt) not in ("0", ""):
                continue
            seen.add(bid)
            status = "连载中" if str(b.get("creation_status")) == "1" else "已完结"
            thumb = str(b.get("thumb_uri") or "").strip()
            cover = f"https://p6-novel.byteimg.com/origin/{thumb}" if thumb else str(b.get("thumb_url") or "")
            intro = re.sub(r"\s+", " ", str(b.get("abstract") or "").strip())
            wc = str(b.get("word_number") or "")
            rc = str(b.get("read_count") or "")
            rct = str(b.get("read_cnt_text") or "").strip() or format_read_count(rc)
            score = str(b.get("score") or "").strip()
            out.append({
                "book_id": bid,
                "name": name,
                "author": str(b.get("author") or "未知作者").strip() or "未知作者",
                "intro": intro,
                "cover_url": cover,
                "status": status,
                "word_count": wc if wc.isdigit() else "",
                "word_count_text": format_word_count(wc),
                "chapter_count": int(b.get("serial_count") or 0) if str(b.get("serial_count") or "0").isdigit() else 0,
                "read_count": rc,
                "read_count_text": rct if rct != "0" else "",
                "score": score if score not in ("0", "0.0") else "",
                "category": str(b.get("category") or "").strip(),
                "latest": str(b.get("last_chapter_title") or "").strip(),
                "book_url": f"https://fanqienovel.com/page/{bid}",
            })
            if len(out) >= max(1, int(limit or 10)):
                return out
    return out


def search_mobile(keyword: str, *, limit: int = 10, cancel: threading.Event | None = None) -> list[dict]:
    """调用番茄 App 手机版搜索（每次服务端固定返回约 10 条，自动过滤有声书）。"""
    kw = str(keyword or "").strip()
    if not kw:
        return []
    if cancel is not None and cancel.is_set():
        raise FetchError("已取消", kind="cancelled")
    limit = max(1, min(int(limit or 10), 10))
    try:
        _status, raw = _send_signed(APP_SEARCH_PATH, [("query", kw), ("offset", "0"), ("count", str(limit))])
    except FetchError:
        raise
    except Exception as e:
        raise FetchError(f"番茄手机版搜索网络异常：{type(e).__name__}: {e}", kind="network", retryable=True) from e
    if cancel is not None and cancel.is_set():
        raise FetchError("已取消", kind="cancelled")
    if not raw:
        raise FetchError("番茄手机版搜索返回空包（可能限流，请稍后重试）", kind="network", retryable=True)
    try:
        j = json.loads(raw)
    except Exception as e:
        raise ParseError(f"番茄手机版搜索响应解析失败：{e}") from e
    code = j.get("code")
    if code not in (0, "0", None):
        msg = j.get("message") or j.get("err_desc") or code
        raise FetchError(f"番茄手机版搜索失败：{msg}", kind="network", retryable=True)
    return parse_search_payload(j, limit=limit)


def book_to_offer(source: dict, book: dict) -> engine.Offer:
    """手机版书籍字典 → 通用 Offer（带 bookId 供详情/目录模板使用）。"""
    extra = {
        "bookId": book["book_id"],
        "chapterCount": str(book.get("chapter_count") or ""),
        "readCountText": book.get("read_count_text") or "",
        "score": book.get("score") or "",
        "category": book.get("category") or "",
        "wordCountText": book.get("word_count_text") or "",
        "status": book.get("status") or "",
        "key": book.get("name") or "",
    }
    return engine.Offer(
        source_id=source.get("id", SOURCE_ID), source_name=source.get("name", SOURCE_NAME),
        source_group=source.get("group", "内置书源"), name=book.get("name", ""),
        author=book.get("author", ""), book_url=book.get("book_url") or f"https://fanqienovel.com/page/{book['book_id']}",
        cover_url=book.get("cover_url", ""), intro=book.get("intro", ""),
        latest=book.get("latest", ""), extra=extra,
    )


def offer_to_book(offer: engine.Offer) -> dict:
    """Offer → 手机版书籍字典（用于结果展示或一键下载）。"""
    ex = offer.extra or {}
    wc = ex.get("wordCount") or ""
    return {
        "book_id": ex.get("bookId") or extract_book_id_from_url(offer.book_url) or "",
        "name": offer.name, "author": offer.author, "intro": offer.intro or "",
        "cover_url": offer.cover_url or "",
        "status": ex.get("status") or "",
        "word_count": wc, "word_count_text": ex.get("wordCountText") or format_word_count(wc),
        "chapter_count": int(ex.get("chapterCount") or 0) if str(ex.get("chapterCount") or "").isdigit() else 0,
        "read_count_text": ex.get("readCountText") or "",
        "score": ex.get("score") or "", "category": ex.get("category") or "",
        "latest": offer.latest or "", "book_url": offer.book_url,
    }


def search_offers(source: dict, keyword: str, *, limit: int = 50,
                  cancel: threading.Event | None = None) -> list[engine.Offer]:
    """供 engine.search_source 调用：App 手机版搜索转通用 Offer。"""
    books = search_mobile(keyword, limit=min(max(1, int(limit or 10)), 10), cancel=cancel)
    return [book_to_offer(source, b) for b in books[:max(1, int(limit or 50))]]


# --------------------------------------------------------------------------- 链接 / ID 找书


def extract_book_id_from_url(text: str) -> str:
    m = _BOOK_ID_QS_RE.search(str(text or ""))
    if m:
        return m.group(1)
    m2 = re.search(r"/page/(\d{6,25})", str(text or ""))
    return m2.group(1) if m2 else ""


def extract_book_id(text: str) -> str:
    """从纯数字 ID、书籍链接、App 分享短链中提取 book_id；提取不到返回空串。"""
    s = str(text or "").strip()
    if not s:
        return ""
    bid = extract_book_id_from_url(s)
    if bid:
        return bid
    try:
        return str(F.extract_book_id(s) or "").strip()
    except Exception:
        return ""


def lookup_by_id_or_link(text: str, source: dict | None = None,
                         cancel: threading.Event | None = None) -> list[dict]:
    """按书籍 ID / 链接 / 分享短链找书，返回 0 或 1 本书的字典。找不到 ID 返回空列表。"""
    bid = extract_book_id(text)
    if not bid:
        return []
    src = source or source_spec()
    offer = engine.Offer(source_id=src.get("id", SOURCE_ID), source_name=src.get("name", SOURCE_NAME),
                         book_url=f"https://fanqienovel.com/page/{bid}", extra={"bookId": bid})
    try:
        detail, _doc, _url = engine.fetch_detail_only(src, offer, cancel=cancel)
    except Exception:
        name = ""
        try:
            name = F.book_name_from_id(bid)
        except Exception:
            name = ""
        return [{
            "book_id": bid, "name": name or f"书籍{bid}", "author": "未知作者", "intro": "",
            "cover_url": "", "status": "", "word_count": "", "word_count_text": "",
            "chapter_count": 0, "read_count_text": "", "score": "", "category": "", "latest": "",
            "book_url": f"https://fanqienovel.com/page/{bid}",
        }]
    book = {
        "book_id": bid,
        "name": detail.name or f"书籍{bid}", "author": detail.author or "未知作者",
        "intro": detail.intro or "", "cover_url": detail.cover_url or "",
        "status": detail.status or "", "word_count": detail.word_count or "",
        "word_count_text": format_word_count(detail.word_count), "chapter_count": 0,
        "read_count_text": "", "score": "", "category": "",
        "latest": detail.last_chapter or "", "book_url": f"https://fanqienovel.com/page/{bid}",
    }
    return [book]


# --------------------------------------------------------------------------- 一键下载


def get_directory(book_id: str):
    """拉目录与付费锁集合（独立包装便于测试打桩）：返回 (all_ids, titles, locked_ids)。"""
    return F.get_directory(book_id)


def is_logged_in() -> bool:
    try:
        return bool(fanqie_account.cookie_header())
    except Exception:
        return False


def prepare_download(source: dict, book_or_offer, *, fmt: str = "epub",
                     include_locked: bool | None = None,
                     cancel: threading.Event | None = None):
    """拉详情 + 目录并组装整本章节列表。返回 (detail, chapters, skipped_locked)。

    未登录默认跳过 needPay 付费章；已登录番茄账号（或显式 include_locked=True）保留全部章节。
    """
    offer = book_or_offer if isinstance(book_or_offer, engine.Offer) else book_to_offer(source, book_or_offer)
    book_id = str((offer.extra or {}).get("bookId") or extract_book_id_from_url(offer.book_url) or "")
    if not book_id:
        raise AppError("缺少番茄书籍 ID，无法下载")

    detail, _doc, _url = engine.fetch_detail_only(source, offer, cancel=cancel)
    if cancel is not None and cancel.is_set():
        raise AppError("已取消")

    all_chapters: list[engine.Chapter] = []
    locked_ids: set[str] = set()
    try:
        all_ids, titles, locked_ids = get_directory(book_id)
        locked_ids = {str(x) for x in (locked_ids or set())}
        for i, cid in enumerate(all_ids or []):
            cid_s = str(cid)
            title = titles.get(cid_s) or titles.get(cid) or f"第{i + 1}章"
            url = f"https://fanqienovel.com/reader/{cid_s}?bookId={book_id}"
            all_chapters.append(engine.Chapter(i, title, url))
    except Exception:
        all_chapters = []

    if not all_chapters:
        # 兜底走声明式目录规则（不带 needPay 信息）
        all_chapters = engine.fetch_toc(source, detail, offer, _doc, _url, cancel=cancel)

    if include_locked is None:
        include_locked = is_logged_in()
    if include_locked:
        selected = all_chapters
        skipped = 0
    else:
        def _is_locked(ch: engine.Chapter) -> bool:
            m = re.search(r"/reader/([^/?]+)", ch.url)
            return bool(m and m.group(1) in locked_ids)

        selected = [c for c in all_chapters if not _is_locked(c)]
        skipped = len(all_chapters) - len(selected)

    if not selected:
        raise AppError("这本书暂时没有可下载的章节" + ("（全为付费章节，可登录番茄账号后重试）" if skipped else ""))

    for i, c in enumerate(selected):
        c.idx = i
    detail.chapters = selected
    detail.source_id = source.get("id", SOURCE_ID)
    detail.source_name = source.get("name", SOURCE_NAME)
    return detail, selected, skipped


def submit_one_click(manager, source: dict, book_or_offer, *, fmt: str = "epub",
                     include_locked: bool | None = None) -> tuple[str, int, int]:
    """拉取目录并直接创建下载任务，返回 (task_id, 章节数, 跳过的付费章节数)。"""
    detail, chapters, skipped = prepare_download(source, book_or_offer, fmt=fmt,
                                                 include_locked=include_locked)
    tid = manager.create_task(detail, source, chapters, fmt)
    return tid, len(chapters), skipped
