"""番茄小说：分类书库浏览 + 个人云端书架拉取（纯标准库，桌面与手机 APK 共用）。

接口来源（番茄官网前端公开接口）：
- 分类列表：GET https://fanqienovel.com/api/author/book/category_list/v0/
- 书库列表：GET https://fanqienovel.com/api/library/book_list
    参数 category_id / offset / limit / gender(-1全部,0女,1男) / creation_status(-1全部,0完结,1连载) / word_count / sort(0最热,1最新,2字数)
  注意：该接口返回的 book_name / abstract / read_count 做了网页字体反爬混淆（含私有区字符），
        因此必须逐本通过 /api/book/info 还原干净的书名与简介。
- 书籍详情：GET https://fanqienovel.com/api/book/info?bookId=...  （书名、简介、分类均干净无混淆）
- 我的书架：GET https://fanqienovel.com/reading/bookapi/bookshelf/info/v0/?aid=1967&app_id=2503  （需 Cookie）
- 阅读进度：GET https://fanqienovel.com/api/reader/book/progress  （需 Cookie）
- 用户信息：GET https://fanqienovel.com/api/user/info  （需 Cookie）
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

WEB_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

CATEGORY_URL = "https://fanqienovel.com/api/author/book/category_list/v0/"
LIBRARY_URL = "https://fanqienovel.com/api/author/library/book_list/v0/"
BOOK_INFO_URL = "https://fanqienovel.com/api/book/info?bookId="
SHELF_INFO_URL = "https://fanqienovel.com/reading/bookapi/bookshelf/info/v0/?aid=1967&app_id=2503"
PROGRESS_URL = "https://fanqienovel.com/api/reader/book/progress"
USER_INFO_URL = "https://fanqienovel.com/api/user/info"

# 书库筛选枚举（与番茄官网前端一致）
GENDERS = [{"value": -1, "label": "全部"}, {"value": 1, "label": "男生"}, {"value": 0, "label": "女生"}]
STATUSES = [{"value": -1, "label": "全部"}, {"value": 1, "label": "连载中"}, {"value": 0, "label": "已完结"}]
SORTS = [{"value": 0, "label": "最热"}, {"value": 1, "label": "最新"}, {"value": 2, "label": "字数"}]
WORD_COUNTS = [
    {"value": -1, "label": "全部字数"},
    {"value": 0, "label": "30万字以下"},
    {"value": 1, "label": "30-50万"},
    {"value": 2, "label": "50-100万"},
    {"value": 3, "label": "100-200万"},
]

_PUA_RE = re.compile(r"[\ue000-\uf8ff]")
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_LOCK = threading.Lock()
_CAT_CACHE: dict = {"ts": 0.0, "data": None}
_INFO_CACHE: dict = {}          # book_id -> (ts, book_dict)
_INFO_CACHE_ORDER: list = []


class FanqieAuthError(RuntimeError):
    """番茄账号未登录或登录已失效。"""


def _get_json(url: str, cookie: str = "", timeout: float = 12.0, method: str = "GET"):
    headers = {
        "User-Agent": WEB_UA,
        "Referer": "https://fanqienovel.com/library",
        "Accept": "application/json, text/plain, */*",
    }
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, headers=headers, method=method)
    with _OPENER.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    return json.loads(raw)


def format_word_count(wc) -> str:
    try:
        n = int(float(str(wc or "0")))
    except Exception:
        return ""
    if n <= 0:
        return ""
    return f"{n / 10000:.1f}万字" if n >= 10000 else f"{n}字"


def format_read_count(rc) -> str:
    try:
        n = int(float(str(rc or "0")))
    except Exception:
        return ""
    if n <= 0:
        return ""
    return f"{n / 10000:.1f}万人在读" if n >= 10000 else f"{n}人在读"


def _clean_cover(d: dict) -> str:
    for k in ("thumbUri", "thumbUrl", "thumb_url", "cover_url"):
        u = str(d.get(k) or "").strip()
        if not u:
            continue
        m = re.search(r"(novel-pic/[A-Za-z0-9]+|novel-static/[A-Za-z0-9_-]+)", u)
        if m:
            return "https://p6-novel.byteimg.com/origin/" + m.group(1)
        if u.startswith("http") and "byteimg" in u:
            return u
    return ""


def _clean_text(s: str) -> str:
    """剔除可能混入的字体混淆私有区字符。"""
    return _PUA_RE.sub("", s or "").strip()


def fetch_categories(force: bool = False) -> dict:
    """返回 {'main': [{'id','name'}...], 'theme': [...]}。带 30 分钟内存缓存。"""
    now = time.time()
    with _LOCK:
        if not force and _CAT_CACHE["data"] and now - _CAT_CACHE["ts"] < 1800:
            return _CAT_CACHE["data"]
    j = _get_json(CATEGORY_URL, timeout=12)
    if j.get("code") != 0 or not isinstance(j.get("data"), list):
        raise RuntimeError(f"获取分类失败：{j.get('message') or j.get('code')}")
    main, theme = [], []
    seen = set()
    for c in j["data"]:
        cid = c.get("category_id")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        label = c.get("label") or ""
        item = {"id": int(cid), "name": str(c.get("name") or "")}
        if label == "主分类":
            main.append(item)
        elif label == "主题":
            theme.append(item)
    data = {"main": main, "theme": theme,
            "genders": GENDERS, "statuses": STATUSES, "sorts": SORTS, "word_counts": WORD_COUNTS}
    with _LOCK:
        _CAT_CACHE["ts"] = now
        _CAT_CACHE["data"] = data
    return data


def _normalize_from_info(bid: str, d: dict, hint: dict | None = None) -> dict:
    hint = hint or {}
    cat = ""
    cat_v2 = d.get("categoryV2")
    if isinstance(cat_v2, str) and cat_v2.strip().startswith("["):
        try:
            cat_v2 = json.loads(cat_v2)
        except Exception:
            pass
    if isinstance(cat_v2, list) and cat_v2 and isinstance(cat_v2[0], dict):
        # 优先取 Dim==10 的主分类名
        dim10 = next((x for x in cat_v2 if isinstance(x, dict) and x.get("Dim") == 10), cat_v2[0])
        if isinstance(dim10, dict):
            cat = str(dim10.get("Name") or "")
    if not cat:
        cat = str(d.get("category") or hint.get("category") or "")

    wc = d.get("wordNumber")
    try:
        wc = int(wc or 0)
    except Exception:
        wc = 0
    rc = d.get("readCount")
    try:
        rc = int(rc or 0)
    except Exception:
        rc = 0

    cs = str(d.get("creationStatus"))
    if cs == "0":
        status = "已完结"
    elif cs == "1":
        status = "连载中"
    else:
        raw_st = hint.get("creation_status")
        status = "已完结" if str(raw_st) == "0" else ("连载中" if str(raw_st) == "1" else "")

    name = str(d.get("bookName") or "").strip() or _clean_text(str(hint.get("book_name") or ""))
    if not name:
        name = f"书籍 {bid}"
    intro = str(d.get("abstract") or d.get("description") or "").strip() or _clean_text(str(hint.get("abstract") or ""))
    author = str(d.get("author") or hint.get("author") or "未知作者").strip() or "未知作者"
    cover = _clean_cover(d) or _clean_cover(hint)
    latest = str(d.get("lastChapterTitle") or hint.get("last_chapter_title") or "")

    return {
        "book_id": str(bid),
        "name": name,
        "author": author,
        "intro": intro,
        "cover_url": cover,
        "category": cat,
        "word_count": wc,
        "word_count_text": format_word_count(wc) or str(hint.get("word_count_text") or ""),
        "chapter_count": 0,
        "read_count": rc,
        "read_count_text": format_read_count(rc),
        "score": str(hint.get("score") or ""),
        "status": status,
        "latest": latest,
        "book_url": f"https://fanqienovel.com/page/{bid}",
    }


def fetch_book_info(bid: str, hint: dict | None = None) -> dict | None:
    bid = str(bid or "").strip()
    if not bid or not bid.isdigit():
        return None
    now = time.time()
    with _LOCK:
        hit = _INFO_CACHE.get(bid)
        if hit and now - hit[0] < 1800:
            return dict(hit[1])
    try:
        j = _get_json(BOOK_INFO_URL + urllib.parse.quote(bid), timeout=10)
        d = j.get("data") if isinstance(j, dict) else None
        if isinstance(d, dict) and (d.get("bookName") or d.get("bookId")):
            b = _normalize_from_info(bid, d, hint)
            with _LOCK:
                if len(_INFO_CACHE_ORDER) > 2000:
                    old = _INFO_CACHE_ORDER.pop(0)
                    _INFO_CACHE.pop(old, None)
                _INFO_CACHE[bid] = (now, b)
                _INFO_CACHE_ORDER.append(bid)
            return dict(b)
    except Exception:
        return None
    return None


def _hydrate_many(raw_books: list[dict]) -> list[dict]:
    """并发用 /api/book/info 补全干净书名/简介/封面；失败的项丢弃而不返回乱码书。"""
    raws = [b for b in raw_books if str(b.get("book_id") or "").strip()]
    if not raws:
        return []
    results: list[dict | None] = [None] * len(raws)
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fetch_book_info, str(r["book_id"]), r): i for i, r in enumerate(raws)}
        for f, i in futs.items():
            try:
                results[i] = f.result()
            except Exception:
                results[i] = None
    return [b for b in results if b is not None]


def fetch_library_page(category_id: int = -1, gender: int = -1, creation_status: int = -1,
                       word_count: int = -1, sort: int = 0, page: int = 1,
                       page_size: int = 18) -> dict:
    """拉取番茄分类书库的一页（书名简介已还原干净）。"""
    page = max(1, int(page))
    page_size = max(6, min(30, int(page_size)))
    offset = (page - 1) * page_size
    params = {
        "page_count": page_size,
        "page_index": page - 1,
        "category_id": int(category_id),
        "gender": int(gender),
        "creation_status": int(creation_status),
        "word_count": int(word_count),
        "book_type": -1,
        "sort": int(sort),
    }
    url = LIBRARY_URL + "?" + urllib.parse.urlencode(params)
    j = _get_json(url, timeout=15)
    if j.get("code") != 0:
        raise RuntimeError(f"获取书库失败：{j.get('message') or j.get('code')}")
    data = j.get("data") or {}
    raw = data.get("book_list") or []
    total = int(data.get("total_count") or 0)
    books = _hydrate_many(raw)
    # 书库接口 total_count 上限 10000
    effective_total = min(total, 10000) if total else 0
    has_more = len(raw) >= page_size and (offset + len(raw) < effective_total if effective_total else True)
    return {
        "books": books,
        "page": page,
        "page_size": page_size,
        "total": effective_total,
        "has_more": has_more,
    }


def verify_cookie(cookie_header: str) -> dict:
    """用 Cookie 验证番茄登录并返回用户信息；未登录/过期抛 FanqieAuthError。"""
    cookie_header = (cookie_header or "").strip()
    if not cookie_header or "sessionid" not in cookie_header:
        raise FanqieAuthError("Cookie 中缺少 sessionid，请先完成登录")
    j = _get_json(USER_INFO_URL, cookie=cookie_header, timeout=12)
    data = j.get("data") or {}
    uid = data.get("id") or data.get("user_id") or data.get("uid")
    name = (data.get("name") or data.get("nickname") or data.get("user_name") or "").strip()
    avatar = (data.get("avatar") or data.get("avatar_uri") or data.get("avatar_url") or "")
    if isinstance(avatar, dict):
        avatar = avatar.get("url") or ""
    if not uid:
        raise FanqieAuthError(j.get("message") or "番茄登录已失效，请重新登录")
    return {"id": str(uid), "name": name or f"用户{uid}", "avatar": str(avatar)}


def fetch_account_shelf(cookie_header: str) -> dict:
    """拉取登录账号的云端书架书籍与阅读进度。未登录抛 FanqieAuthError。"""
    cookie_header = (cookie_header or "").strip()
    user = verify_cookie(cookie_header)

    j = _get_json(SHELF_INFO_URL, cookie=cookie_header, timeout=15)
    code = j.get("code")
    if code != 0:
        msg = str(j.get("message") or "")
        if code in (-1, 401, 403) or "login" in msg.lower() or "登录" in msg:
            raise FanqieAuthError("番茄登录已失效，请重新登录后再同步书架")
        raise RuntimeError(f"拉取云端书架失败：{msg or code}")
    raw_shelf = ((j.get("data") or {}).get("book_shelf_info")) or []
    seen, bids = set(), []
    for it in raw_shelf:
        if not isinstance(it, dict):
            continue
        bid = str(it.get("book_id") or it.get("bookId") or "").strip()
        if bid and bid.isdigit() and bid not in seen:
            seen.add(bid)
            bids.append(bid)

    # 云端阅读进度（失败不影响书架列表本身）
    progress_map: dict[str, dict] = {}
    try:
        pj = _get_json(PROGRESS_URL, cookie=cookie_header, timeout=10)
        pdata = pj.get("data") if pj.get("code") == 0 else None
        items = []
        if isinstance(pdata, list):
            items = pdata
        elif isinstance(pdata, dict):
            for k, v in pdata.items():
                if isinstance(v, dict):
                    v.setdefault("book_id", k)
                    items.append(v)
        for p in items:
            if not isinstance(p, dict):
                continue
            pbid = str(p.get("book_id") or p.get("bookId") or "").strip()
            if not pbid:
                continue
            ts = 0.0
            try:
                ts = float(p.get("read_timestamp") or p.get("timestamp") or 0)
                if ts > 1e12:
                    ts /= 1000.0
            except Exception:
                pass
            title = str(p.get("title") or p.get("item_title") or p.get("chapter_name") or p.get("chapter_title") or "").strip()
            prog = p.get("progress")
            parts = []
            if title and not _PUA_RE.search(title):
                parts.append(f"读到《{title}》")
            if isinstance(prog, (int, float)) and 0 < prog <= 1:
                parts.append(f"约 {prog * 100:.0f}%")
            if ts > 0:
                parts.append(time.strftime("%m-%d %H:%M", time.localtime(ts)))
            progress_map[pbid] = {
                "item_id": str(p.get("item_id") or ""),
                "ts": ts,
                "text": " · ".join(parts) if parts else ("有云端阅读记录" if p.get("item_id") else ""),
            }
    except Exception:
        pass

    # 按云端最近阅读时间排序（无进度的保持书架原顺序排在后面）
    def _sort_key(bid_ts):
        _i, bid = bid_ts
        pm = progress_map.get(bid)
        return (0, -(pm["ts"] if pm else 0)) if pm and pm.get("ts") else (1, _i)

    ordered = [bid for _, bid in sorted(enumerate(bids), key=_sort_key)]
    books = _hydrate_many([{"book_id": bid} for bid in ordered])
    for b in books:
        pm = progress_map.get(b["book_id"])
        if pm:
            b["cloud_progress_text"] = pm["text"]
            b["cloud_item_id"] = pm["item_id"]
    return {
        "user": user,
        "books": books,
        "count": len(books),
        "total_in_shelf": len(raw_shelf),
    }
