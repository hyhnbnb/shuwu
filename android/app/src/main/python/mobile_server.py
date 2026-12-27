"""书屋手机版：内嵌在 APK 里的本地后端（纯 Python 标准库 + fanqie_client.py）。

运行方式：
  * Android：MainActivity 调用 ``start_server(filesDir)``，返回 127.0.0.1 端口号，WebView 加载它；
  * 电脑测试：``python mobile_server.py [端口]``，数据目录可用环境变量 SHUWU_MOBILE_HOME 指定。

不依赖 httpx / lxml / Pillow 等任何第三方包（Chaquopy 构建无需 pip 拉包）。
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import fanqie_client as F
import fanqie_library as FL
import web_assets

APP_VERSION = "1.1.0"
APP_SEARCH_PATH = "/reading/bookapi/search/page/v/"
WEB_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")
MOBILE_UA = ("Mozilla/5.0 (Linux; Android 14; 23127PN0CC) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")

HOME = ""
BOOKS_DIR = ""
COVERS_DIR = ""
EXPORTS_DIR = ""
SETTINGS_FILE = ""
PROGRESS_FILE = ""

_init_lock = threading.RLock()
_pool = None
_pace = None
_fetch_lock = threading.Lock()
_next_at = 0.0
_wake = threading.Condition()
_worker_started = False

_mlock = threading.RLock()


class NonRetryable(Exception):
    pass


# --------------------------------------------------------------------------- 初始化与路径


def start_server(home_dir: str, port: int | None = None) -> int:
    """初始化数据目录与番茄客户端路径，启动后台下载线程与本地 HTTP 服务，返回端口。"""
    global HOME, BOOKS_DIR, COVERS_DIR, EXPORTS_DIR, SETTINGS_FILE, PROGRESS_FILE, _worker_started
    with _init_lock:
        HOME = os.path.abspath(str(home_dir))
        BOOKS_DIR = os.path.join(HOME, "books")
        COVERS_DIR = os.path.join(HOME, "covers")
        EXPORTS_DIR = os.path.join(HOME, "exports")
        SETTINGS_FILE = os.path.join(HOME, "settings.json")
        PROGRESS_FILE = os.path.join(HOME, "progress.json")
        for d in (HOME, BOOKS_DIR, COVERS_DIR, EXPORTS_DIR):
            os.makedirs(d, exist_ok=True)

        fq_dir = os.path.join(HOME, "fanqie")
        os.makedirs(os.path.join(fq_dir, "store"), exist_ok=True)
        F.QUIET = True
        F.MAX_FETCH_ATTEMPTS = 6
        F.WORK_DIR = fq_dir
        F.STORE_DIR = os.path.join(fq_dir, "store")
        F.POOL_PATH = os.path.join(fq_dir, "devices.json")
        F.PROFILE = os.path.join(fq_dir, "profile.json")
        F.SETTINGS_PATH = os.path.join(fq_dir, "settings.json")
        F.log = lambda *_a, **_k: None
        # 禁用 urllib 读取系统代理（手机上直连，避免异常代理配置干扰本机接口）
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                urllib.request.HTTPSHandler(context=F.CTX))
            F._opener = opener
        except Exception:
            pass

        if not _worker_started:
            t = threading.Thread(target=_worker_loop, name="shuwu-mobile-dl", daemon=True)
            t.start()
            _worker_started = True

        server = None
        candidates = [int(port)] if port is not None else list(range(18765, 18800)) + [0]
        for p in candidates:
            try:
                server = _Server(("127.0.0.1", p), _Handler)
                break
            except OSError:
                continue
        if server is None:
            raise RuntimeError("无法启动本地端口")
        server.daemon_threads = True
        srv_port = server.server_address[1]
        th = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.3},
                              name="shuwu-http", daemon=True)
        th.start()
        return srv_port


class _Server(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


# --------------------------------------------------------------------------- 小工具


def _now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _read_json(path: str, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _load_settings() -> dict:
    d = _read_json(SETTINGS_FILE, {}) or {}
    d.setdefault("fmt", "epub")
    d.setdefault("cookie", "")
    return d


def _save_settings(d: dict) -> None:
    _write_json(SETTINGS_FILE, d)


_account_cache = {"ts": 0.0, "cookie": "", "user": None}


def _normalize_cookie_text(raw: str) -> str:
    s = str(raw or "").strip()
    if s.startswith("{"):
        try:
            d = json.loads(s)
            if isinstance(d, dict):
                s = "; ".join(f"{k}={v}" for k, v in d.items() if v is not None)
        except Exception:
            pass
    if s.lower().startswith("cookie:"):
        s = s[7:].strip()
    return re.sub(r"[\r\n]+", " ", s)


def login_with_cookie(cookie_str: str) -> dict:
    ck = _normalize_cookie_text(cookie_str)
    user = FL.verify_cookie(ck)  # 验证失败抛 FanqieAuthError，不覆盖原有 Cookie
    s = _load_settings()
    s["cookie"] = ck
    _save_settings(s)
    try:
        F.ACCOUNT_COOKIE = ck
    except Exception:
        pass
    _account_cache["ts"] = time.time()
    _account_cache["cookie"] = ck
    _account_cache["user"] = user
    return {"ok": True, "user": user}


def login_with_cookie_json(cookie_str: str) -> str:
    try:
        return json.dumps(login_with_cookie(cookie_str), ensure_ascii=False)
    except Exception as e:
        return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)


def account_status(refresh: bool = False) -> dict:
    ck = str(_load_settings().get("cookie") or "").strip()
    if not ck:
        return {"logged_in": False, "cookie_set": False, "user": None}
    now = time.time()
    if not refresh and _account_cache.get("user") and _account_cache.get("cookie") == ck and now - _account_cache.get("ts", 0) < 120:
        return {"logged_in": True, "cookie_set": True, "user": _account_cache["user"]}
    if "sessionid" not in ck:
        return {"logged_in": False, "cookie_set": True, "user": None, "error": "Cookie 中缺少 sessionid"}
    try:
        user = FL.verify_cookie(ck)
        _account_cache["ts"] = now
        _account_cache["cookie"] = ck
        _account_cache["user"] = user
        return {"logged_in": True, "cookie_set": True, "user": user}
    except Exception as e:
        return {"logged_in": False, "cookie_set": True, "user": None, "error": str(e)}


def logout_account() -> None:
    s = _load_settings()
    s["cookie"] = ""
    _save_settings(s)
    try:
        F.ACCOUNT_COOKIE = ""
    except Exception:
        pass
    _account_cache.update({"ts": 0.0, "cookie": "", "user": None})


def enqueue_book_download(book: dict, fmt: str = "", retry_all: bool = False) -> dict:
    book = dict(book or {})
    meta = ensure_book_meta(book)
    fmt = str(fmt or meta.get("fmt") or "epub")
    meta["fmt"] = "epub" if fmt == "epub" else "txt"
    pub = public_meta(meta)
    if pub["failed_count"] == 0 and pub["done_count"] >= pub["target_total"] and pub["target_total"] > 0:
        meta["state"] = "done"
        _save_meta(meta)
        return {"ok": True, "already": True, "msg": f"《{meta.get('name') or ''}》已全部下载过"}
    meta["state"] = "queued"
    meta["failed"] = {} if retry_all else (meta.get("failed") or {})
    if not meta.get("done"):
        meta["failed"] = {}
    _save_meta(meta)
    with _wake:
        _wake.notify_all()
    return {"ok": True, "state": "queued",
            "msg": f"已加入下载队列（{pub['target_total']} 章"
                   + (f"，自动跳过 {pub['skipped_locked']} 个付费章" if pub["skipped_locked"] else "") + "）"}


def _batch_enqueue_worker(books: list[dict], fmt: str) -> None:
    for b in books:
        try:
            enqueue_book_download(b, fmt=fmt)
        except Exception as e:
            print(f"[batch-enqueue] 跳过《{b.get('name')}》：{e}", flush=True)
        time.sleep(0.5)


def _meta_path(bid: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z_-]", "", str(bid))
    return os.path.join(BOOKS_DIR, safe, "meta.json")


def _load_meta(bid: str):
    p = _meta_path(bid)
    if not os.path.exists(p):
        return None
    return _read_json(p, None)


def _save_meta(meta: dict) -> None:
    with _mlock:
        meta["updated_at"] = _now_str()
        p = _meta_path(meta["book_id"])
        os.makedirs(os.path.dirname(p), exist_ok=True)
        _write_json(p, meta)


def _ch_path(bid: str, item_id: str) -> str:
    safe_bid = re.sub(r"[^0-9A-Za-z_-]", "", str(bid))
    safe_iid = re.sub(r"[^0-9A-Za-z_-]", "", str(item_id))
    return os.path.join(BOOKS_DIR, safe_bid, "ch", safe_iid + ".txt")


def _book_dir(bid: str) -> str:
    return os.path.join(BOOKS_DIR, re.sub(r"[^0-9A-Za-z_-]", "", str(bid)))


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


def extract_book_id(text: str) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    m = re.search(r"[?&]book_?id=(\d{6,25})", s)
    if m:
        return m.group(1)
    m = re.search(r"/(?:page|reader)/(\d{6,25})", s)
    if m:
        return m.group(1)
    if s.isdigit() and len(s) >= 6:
        return s
    m = re.search(r"(\d{15,25})", s)
    if m:
        return m.group(1)
    if s.startswith("http"):
        try:
            req = urllib.request.Request(s, headers={"User-Agent": MOBILE_UA})
            with urllib.request.urlopen(req, timeout=15, context=F.CTX) as r:
                final = r.geturl()
            m = re.search(r"[?&]book_?id=(\d{6,25})", final)
            if m:
                return m.group(1)
        except Exception:
            pass
    return ""


# --------------------------------------------------------------------------- 设备池与搜索/正文


def _get_pool():
    global _pool, _pace
    if _pool is None:
        with _init_lock:
            if _pool is None:
                _pool = F.DevicePool(F.POOL_PATH)
                _pace = F.Pace()
    return _pool


def _ensure_profile() -> dict:
    pool = _get_pool()
    try:
        if not any(not d.retired for d in pool.devices):
            with contextlib.redirect_stdout(io.StringIO()):
                pool.ensure(1)
    except Exception:
        pass
    try:
        return F.load_profile()
    except Exception:
        dev = pool.acquire()
        if dev is None:
            with contextlib.redirect_stdout(io.StringIO()):
                pool.ensure(1)
            dev = pool.acquire()
        if dev is None:
            raise RuntimeError("暂无可用手机设备，请稍后再试")
        return dev.profile


def _send_signed(path: str, extra_pairs: list):
    prof = _ensure_profile()
    pairs = F.device_pairs(prof) + list(extra_pairs)
    return F._send(path, pairs, prof)


def parse_search_payload(payload: dict, limit: int = 10) -> list[dict]:
    out, seen = [], set()
    data = payload.get("data") or []
    if isinstance(data, dict):
        data = data.get("cells") or data.get("book_list") or []
    for cell in data or []:
        if not isinstance(cell, dict):
            continue
        for b in (cell.get("book_data") or cell.get("books") or []):
            if not isinstance(b, dict):
                continue
            bid = str(b.get("book_id") or "").strip()
            name = str(b.get("book_name") or "").strip()
            if not bid or not name or bid in seen:
                continue
            if str(b.get("book_type", 0)) not in ("0", ""):
                continue  # 过滤有声书
            seen.add(bid)
            status = "连载中" if str(b.get("creation_status")) == "1" else "已完结"
            thumb = str(b.get("thumb_uri") or "").strip()
            cover = f"https://p6-novel.byteimg.com/origin/{thumb}" if thumb else str(b.get("thumb_url") or "")
            wc = str(b.get("word_number") or "")
            rc = str(b.get("read_count") or "")
            rct = str(b.get("read_cnt_text") or "").strip() or format_read_count(rc)
            score = str(b.get("score") or "").strip()
            out.append({
                "book_id": bid, "name": name,
                "author": str(b.get("author") or "未知作者").strip() or "未知作者",
                "intro": re.sub(r"\s+", " ", str(b.get("abstract") or "").strip()),
                "cover_url": cover, "status": status,
                "word_count": wc if wc.isdigit() else "", "word_count_text": format_word_count(wc),
                "chapter_count": int(b.get("serial_count") or 0) if str(b.get("serial_count") or "0").isdigit() else 0,
                "read_count_text": rct if rct != "0" else "",
                "score": score if score not in ("0", "0.0") else "",
                "category": str(b.get("category") or "").strip(),
                "latest": str(b.get("last_chapter_title") or "").strip(),
                "book_url": f"https://fanqienovel.com/page/{bid}",
            })
            if len(out) >= max(1, limit):
                return out
    return out


def search_mobile(keyword: str, limit: int = 10) -> list[dict]:
    kw = str(keyword or "").strip()
    if not kw:
        return []
    try:
        _status, raw = _send_signed(APP_SEARCH_PATH, [("query", kw), ("offset", "0"), ("count", str(max(1, min(limit, 10))))])
    except Exception as e:
        raise RuntimeError(f"手机版搜索网络异常：{type(e).__name__}: {e}")
    if not raw:
        raise RuntimeError("搜索返回空包（可能限流，请稍后重试）")
    j = json.loads(raw)
    if j.get("code") not in (0, "0", None):
        raise RuntimeError(f"搜索失败：{j.get('message') or j.get('code')}")
    return parse_search_payload(j, limit=limit)


def _http_json(url: str, referer: str = "") -> dict:
    hdrs = {"User-Agent": WEB_UA, "Accept": "application/json, text/plain, */*"}
    if referer:
        hdrs["Referer"] = referer
    req = urllib.request.Request(url, headers=hdrs)
    # 直连（不走系统代理）
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=20) as r:
            raw = r.read()
    except Exception:
        with urllib.request.urlopen(req, timeout=20, context=F.CTX) as r:
            raw = r.read()
    return json.loads(raw.decode("utf-8", "replace"))


def lookup_by_id(bid: str) -> dict | None:
    src = f"https://fanqienovel.com/page/{bid}"
    try:
        j = _http_json(f"https://fanqienovel.com/api/book/info?bookId={bid}", referer=src)
        d = j.get("data") or {}
        thumb = str(d.get("sourceUri") or "").strip()
        return {
            "book_id": bid, "name": str(d.get("bookName") or f"书籍{bid}"),
            "author": str(d.get("author") or "未知作者"),
            "intro": re.sub(r"\s+", " ", str(d.get("abstract") or "").strip()),
            "cover_url": f"https://p6-novel.byteimg.com/origin/{thumb}" if thumb else "",
            "status": "连载中" if str(d.get("creationStatus")) == "1" else "已完结",
            "word_count_text": format_word_count(d.get("wordNumber")),
            "chapter_count": 0, "read_count_text": "", "score": "", "category": "",
            "latest": str(d.get("lastChapterTitle") or ""), "book_url": src,
        }
    except Exception:
        return {
            "book_id": bid, "name": f"书籍{bid}", "author": "未知作者", "intro": "",
            "cover_url": "", "status": "", "word_count_text": "", "chapter_count": 0,
            "read_count_text": "", "score": "", "category": "", "latest": "", "book_url": src,
        }


def search_or_lookup(q: str) -> list[dict]:
    bid = extract_book_id(q)
    if bid:
        b = lookup_by_id(bid)
        return [b] if b else []
    return search_mobile(q, limit=10)


# --------------------------------------------------------------------------- 目录与元数据


def ensure_book_meta(book: dict, force_toc: bool = False) -> dict:
    """根据书卡信息（或 book_id）确保本地已有 meta.json（含目录 ids/titles）。不自动加入下载。"""
    bid = str(book.get("book_id") or extract_book_id(book.get("book_url", "")) or "")
    if not bid:
        raise RuntimeError("缺少书籍 ID")
    book = dict(book or {}, book_id=bid)
    meta = _load_meta(bid)
    if meta is None or (force_toc and not meta.get("ids")):
        detail = None
        try:
            detail = lookup_by_id(bid)
        except Exception:
            detail = None
        base = dict(detail or {})
        # 搜索卡片里的分类/在读/评分等更丰富的字段优先保留
        for k in ("category", "read_count_text", "score", "word_count_text", "intro", "cover_url", "chapter_count"):
            if book.get(k):
                base[k] = book[k]
        for k in ("name", "author"):
            if book.get(k):
                base[k] = book[k]
        base["book_id"] = bid
        base["book_url"] = book.get("book_url") or f"https://fanqienovel.com/page/{bid}"

        all_ids, titles_map, locked = [], {}, set()
        try:
            all_ids, titles_map, locked = F.get_directory(bid)
            all_ids = [str(x) for x in (all_ids or [])]
        except Exception as e:
            raise RuntimeError(f"获取目录失败：{e}")
        if not all_ids:
            raise RuntimeError("这本书暂时没有获取到目录")

        ids = all_ids
        titles = [titles_map.get(str(x), f"第{i+1}章") for i, x in enumerate(all_ids)]
        locked_set = {str(x) for x in (locked or set())}
        has_cookie = bool(_load_settings().get("cookie", "").strip())
        skip_locked = set() if has_cookie else locked_set

        if meta is None:
            meta = dict(base, ids=ids, titles=titles, locked_ids=sorted(skip_locked),
                        done={}, failed={}, perm_failed={}, state="idle",
                        fmt=_load_settings().get("fmt", "epub"), added_at=_now_str())
        else:
            done = meta.get("done") or {}
            meta.update(base)
            meta["ids"] = ids
            meta["titles"] = titles
            meta["locked_ids"] = sorted(skip_locked)
            # 清理目录里已经不在的新 done 无意义？保留已有的 done 即可（断点续传）
        _save_meta(meta)
    return meta


def public_meta(meta: dict) -> dict:
    ids = meta.get("ids") or []
    done = meta.get("done") or {}
    failed = meta.get("failed") or {}
    perm = meta.get("perm_failed") or {}
    locked_ids = set(meta.get("locked_ids") or [])
    has_cookie = bool(_load_settings().get("cookie", "").strip())
    skipped_locked = 0 if has_cookie else len(locked_ids)
    target_total = max(0, len(ids) - skipped_locked)
    done_in_target = sum(1 for x in ids if str(x) in done)
    failed_count = sum(1 for x in ids if (str(x) in failed or str(x) in perm) and str(x) not in done)
    d = {k: v for k, v in meta.items() if k not in ("ids", "titles")}
    d.update({
        "total": len(ids),
        "target_total": target_total,
        "done_count": done_in_target,
        "failed_count": failed_count,
        "skipped_locked": skipped_locked,
        "progress": round(done_in_target / target_total, 4) if target_total else 0.0,
        "read_progress": _read_progress_map().get(meta["book_id"], {}).get("idx", 0),
        "has_local_files": done_in_target > 0,
    })
    return d


def list_library() -> list[dict]:
    out = []
    if os.path.isdir(BOOKS_DIR):
        for name in os.listdir(BOOKS_DIR):
            m = _load_meta(name)
            if m and m.get("ids"):
                out.append(public_meta(m))
    out.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return out


def _read_progress_map() -> dict:
    return _read_json(PROGRESS_FILE, {}) or {}


# --------------------------------------------------------------------------- 下载队列（单工作线程串行取章节，自适应限速）


def _fetch_chapter_live(bid: str, item_id: str, default_title: str = "") -> tuple[str, str]:
    global _next_at
    with _fetch_lock:
        cookie = _load_settings().get("cookie", "").strip()
        F.ACCOUNT_COOKIE = cookie
        pool = _get_pool()
        # 自适应间隔（可被打断的小步 sleep）
        while True:
            remain = _next_at - time.monotonic()
            if remain <= 0:
                break
            time.sleep(min(0.1, remain))
        try:
            title, text, dev = F.fetch_one(pool, bid, item_id, pace=_pace)
            try:
                pool.mark_ok(dev)
            except Exception:
                pass
        except F.FatalError as e:
            _next_at = time.monotonic() + max(0.5, _pace.gap)
            raise NonRetryable(str(e))
        except Exception as e:
            _next_at = time.monotonic() + max(0.6, _pace.gap)
            raise RuntimeError(f"{type(e).__name__}: {e}")
        _next_at = time.monotonic() + max(0.3, _pace.gap)
    title = title or default_title
    text = (text or "").strip()
    if not text:
        raise NonRetryable("正文为空")
    p = _ch_path(bid, item_id)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, p)
    return title, text


def _worker_loop():
    global _worker_started
    while True:
        bid = None
        with _wake:
            if os.path.isdir(BOOKS_DIR):
                candidates = []
                for name in os.listdir(BOOKS_DIR):
                    m = _load_meta(name)
                    if m and m.get("state") == "queued" and m.get("ids"):
                        candidates.append((m.get("added_at") or "", m["book_id"]))
                if candidates:
                    candidates.sort()
                    bid = candidates[0][1]
            if bid is None:
                _wake.wait(timeout=4.0)
                continue

        try:
            _run_book_download(bid)
        except Exception:
            meta = _load_meta(bid)
            if meta is not None and meta.get("state") == "downloading":
                meta["state"] = "partial" if (meta.get("done")) else "paused"
                _save_meta(meta)


def _run_book_download(bid: str):
    meta = _load_meta(bid)
    if not meta:
        return
    meta["state"] = "downloading"
    _save_meta(meta)

    locked_ids = set(meta.get("locked_ids") or [])
    ids = list(meta.get("ids") or [])
    titles = meta.get("titles") or []

    for pass_no in range(3):
        transient_retry = []
        # 1) 正常按顺序下载未完成的章节
        for i, item_id in enumerate(ids):
            iid = str(item_id)
            m_now = _load_meta(bid)
            if m_now is None or m_now.get("state") != "downloading":
                return  # 暂停 / 删除
            done = m_now.get("done") or {}
            perm = m_now.get("perm_failed") or {}
            has_cookie = bool(_load_settings().get("cookie", "").strip())
            if iid in done or iid in perm:
                continue
            if (not has_cookie) and iid in locked_ids:
                continue
            default_title = titles[i] if i < len(titles) else f"第{i+1}章"
            try:
                title, _text = _fetch_chapter_live(bid, iid, default_title)
                with _mlock:
                    m2 = _load_meta(bid)
                    if m2 is None:
                        return
                    m2.setdefault("done", {})[iid] = title
                    m2.get("failed", {}).pop(iid, None) if m2.get("failed") else None
                    if m2.get("failed"):
                        m2["failed"].pop(iid, None)
                    if m2.get("perm_failed"):
                        m2["perm_failed"].pop(iid, None)
                    _save_meta(m2)
            except NonRetryable as e:
                with _mlock:
                    m2 = _load_meta(bid)
                    if m2 is None:
                        return
                    m2.setdefault("perm_failed", {})[iid] = str(e)[:120]
                    m2.get("failed", {}).pop(iid, None) if m2.get("failed") else None
                    _save_meta(m2)
            except Exception as e:
                transient_retry.append((iid, default_title, str(e)[:120]))
            time.sleep(0.05)

        if not transient_retry:
            break
        # 当前轮剩余未完成里，还有需要重试的临时失败章节才进入下一轮
        m_end = _load_meta(bid)
        if m_end is None or m_end.get("state") != "downloading":
            return
        for iid, t, err in transient_retry:
            m_end.setdefault("failed", {})[iid] = err
        _save_meta(m_end)
        time.sleep(min(12.0, 3.0 * (pass_no + 1)))

    m_fin = _load_meta(bid)
    if m_fin is None or m_fin.get("state") != "downloading":
        return
    # 汇总最终失败集合（perm_failed 或仍不在 done 中的非跳过章节）
    done = m_fin.get("done") or {}
    failed = {}
    failed.update(m_fin.get("perm_failed") or {})
    has_cookie = bool(_load_settings().get("cookie", "").strip())
    for i, iid in enumerate(ids):
        sid = str(iid)
        if sid in done:
            continue
        if (not has_cookie) and sid in locked_ids:
            continue
        if sid not in failed:
            failed[sid] = m_fin.get("failed", {}).get(sid, "下载未完成（可点重试失败章节继续）")
    m_fin["failed"] = failed
    if failed:
        m_fin["state"] = "partial"
    else:
        m_fin["state"] = "done"
    _save_meta(m_fin)


# --------------------------------------------------------------------------- 章节读取与 EPUB/TXT 导出


def get_chapter(bid: str, idx: int) -> dict:
    meta = _load_meta(bid)
    if meta is None:
        meta = ensure_book_meta({"book_id": bid})
    ids = meta.get("ids") or []
    titles = meta.get("titles") or []
    if idx < 0 or idx >= len(ids):
        raise RuntimeError("章节序号超出范围")
    iid = str(ids[idx])
    p = _ch_path(bid, iid)
    title = (meta.get("done") or {}).get(iid) or (titles[idx] if idx < len(titles) else f"第{idx+1}章")
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return {"idx": idx, "total": len(ids), "title": title, "text": f.read(), "cached": True}
    t2, text = _fetch_chapter_live(bid, iid, title)
    title = t2 or title
    with _mlock:
        m2 = _load_meta(bid) or meta
        m2.setdefault("done", {})[iid] = title
        if m2.get("failed"):
            m2["failed"].pop(iid, None)
        _save_meta(m2)
    return {"idx": idx, "total": len(ids), "title": title, "text": text, "cached": False}


def _xml_escape(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_book_file(meta: dict, fmt: str) -> str:
    """流式把已下载章节打包成 EPUB / TXT 到 exports 目录（不一次性把所有章节读进内存）。"""
    bid = meta["book_id"]
    fmt = "epub" if str(fmt).lower() == "epub" else "txt"
    out_dir = EXPORTS_DIR
    os.makedirs(out_dir, exist_ok=True)
    safe_title = re.sub(r'[\\/:*?"<>|\r\n]+', "_", meta.get("name") or bid).strip()[:40] or bid
    out_path = os.path.join(out_dir, f"{safe_title} - {meta.get('author') or '佚名'}.{fmt}")

    ids = meta.get("ids") or []
    titles = meta.get("titles") or []
    done = meta.get("done") or {}
    items = []
    for i, iid in enumerate(ids):
        sid = str(iid)
        p = _ch_path(bid, sid)
        if sid in done and os.path.exists(p):
            items.append((sid, (done.get(sid) or (titles[i] if i < len(titles) else f"第{i+1}章")), p))
    if not items:
        raise RuntimeError("还没有已下载完成的章节，先点「一键下载」")

    if fmt == "txt":
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(f"{meta.get('name')}\n作者：{meta.get('author') or '未知'}\n\n")
            for _sid, title, p in items:
                f.write("\n\n" + title + "\n\n")
                with open(p, "r", encoding="utf-8") as cf:
                    shutil.copyfileobj(cf, f)
                f.write("\n")
        return out_path

    # EPUB 3（逐章写入 zip，内存占用恒定）
    container = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                 '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 '<rootfiles><rootfile full-path="OEBPS/content.opf" '
                 'media-type="application/oebps-package+xml"/></rootfiles></container>\n')
    css = ("body{font-family:serif;line-height:1.8;margin:1em}h1{font-size:1.2em;text-align:center;margin:1.2em 0}"
           "p{text-indent:2em;margin:0.5em 0}\n")
    tmp_zip = out_path + ".tmp"
    manifest, spine, nav = [], [], []
    with zipfile.ZipFile(tmp_zip, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/style.css", css)
        for n, (_sid, title, p) in enumerate(items, 1):
            href = f"chap_{n:04d}.xhtml"
            manifest.append(f'    <item id="c{n}" href="{href}" media-type="application/xhtml+xml"/>')
            spine.append(f'    <itemref idref="c{n}"/>')
            nav.append(f'      <li><a href="{href}">{_xml_escape(title)}</a></li>')
            with open(p, "r", encoding="utf-8") as cf:
                paras = [ln.strip() for ln in cf if ln.strip()]
            body = "\n".join(f"<p>{_xml_escape(x)}</p>" for x in paras) or "<p>（空）</p>"
            xhtml = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n'
                     '<html xmlns="http://www.w3.org/1999/xhtml" lang="zh-CN"><head><meta charset="utf-8"/>'
                     f'<title>{_xml_escape(title)}</title><link rel="stylesheet" type="text/css" href="style.css"/></head>'
                     f"<body><h1>{_xml_escape(title)}</h1>\n{body}\n</body></html>\n")
            z.writestr(f"OEBPS/{href}", xhtml)
        opf = ('<?xml version="1.0" encoding="UTF-8"?>\n'
               '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               f'<dc:identifier id="bookid">urn:fanqie:{bid}</dc:identifier>'
               f'<dc:title>{_xml_escape(meta.get("name") or bid)}</dc:title>'
               f'<dc:creator>{_xml_escape(meta.get("author") or "未知")}</dc:creator>'
               '<dc:language>zh-CN</dc:language><dc:publisher>书屋</dc:publisher></metadata>'
               '<manifest>\n    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>\n'
               '    <item id="css" href="style.css" media-type="text/css"/>\n'
               + "\n".join(manifest) + "\n  </manifest>\n  <spine>\n" + "\n".join(spine) + "\n  </spine>\n</package>\n")
        z.writestr("OEBPS/content.opf", opf)
        nav_doc = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n'
                   '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="zh-CN">'
                   '<head><meta charset="utf-8"/><title>目录</title></head><body><nav epub:type="toc" id="toc">'
                   '<h1>目录</h1><ol>\n' + "\n".join(nav) + "\n</ol></nav></body></html>\n")
        z.writestr("OEBPS/nav.xhtml", nav_doc)
    os.replace(tmp_zip, out_path)
    return out_path


# --------------------------------------------------------------------------- HTTP 服务


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass  # 静默

    def _send_json(self, data, status: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _send_html(self, html: str):
        body = html.encode("utf-8")
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8", "replace")) or {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        q1 = lambda k, d="": (qs.get(k) or [d])[0]
        try:
            if path in ("/", "/index.html"):
                self._send_html(web_assets.INDEX_HTML)
            elif path == "/api/health":
                self._send_json({"ok": True, "version": APP_VERSION})
            elif path == "/api/library":
                self._send_json({"books": list_library()})
            elif path == "/api/book":
                m = _load_meta(q1("book_id"))
                if not m:
                    m = ensure_book_meta({"book_id": q1("book_id")})
                chapters = []
                ids = m.get("ids") or []
                titles = m.get("titles") or []
                done = m.get("done") or {}
                failed = m.get("failed") or {}
                perm = m.get("perm_failed") or {}
                locked = set(m.get("locked_ids") or [])
                has_cookie = bool(_load_settings().get("cookie", "").strip())
                for i, iid in enumerate(ids):
                    sid = str(iid)
                    chapters.append({
                        "i": i, "title": titles[i] if i < len(titles) else f"第{i+1}章",
                        "done": sid in done,
                        "failed": (sid in failed or sid in perm) and sid not in done,
                        "locked": (not has_cookie) and sid in locked,
                    })
                prog = _read_progress_map().get(m["book_id"], {})
                self._send_json({"meta": public_meta(m), "chapters": chapters, "read": prog})
            elif path == "/api/chapter":
                bid = q1("book_id")
                idx = int(q1("idx", "0") or 0)
                try:
                    self._send_json(get_chapter(bid, idx))
                except NonRetryable as e:
                    self._send_json({"error": f"本章无法获取：{e}（付费章节可在「我的」里配置番茄 Cookie）"})
                except Exception as e:
                    self._send_json({"error": f"本章加载失败：{e}"})
            elif path == "/api/settings":
                s = _load_settings()
                self._send_json({"fmt": s.get("fmt", "epub"), "cookie": s.get("cookie", ""),
                                 "has_cookie": bool(s.get("cookie", "").strip()),
                                 "font_size": s.get("font_size", 18), "theme": s.get("theme", "paper")})
            elif path == "/api/stats":
                pool = _get_pool()
                self._send_json({
                    "pool": pool.stats(), "cookie_set": bool(_load_settings().get("cookie", "").strip()),
                    "version": APP_VERSION,
                    "export_hint": "手机系统「下载 (Download)」目录下的「书屋」文件夹",
                })
            elif path == "/api/account/status":
                self._send_json(account_status())
            elif path == "/api/fq/categories":
                try:
                    self._send_json(FL.fetch_categories())
                except Exception as e:
                    self._send_json({"error": str(e)})
            elif path == "/api/fq/library":
                try:
                    r = FL.fetch_library_page(
                        category_id=int(q1("category_id", "-1") or -1),
                        gender=int(q1("gender", "-1") or -1),
                        creation_status=int(q1("creation_status", "-1") or -1),
                        word_count=int(q1("word_count", "-1") or -1),
                        sort=int(q1("sort", "0") or 0),
                        page=int(q1("page", "1") or 1),
                        page_size=18)
                    self._send_json(r)
                except Exception as e:
                    self._send_json({"error": str(e)})
            elif path == "/api/fq/bookshelf":
                try:
                    ck = str(_load_settings().get("cookie") or "")
                    r = FL.fetch_account_shelf(ck)
                    self._send_json({"ok": True, "books": r["books"], "user": r.get("user"),
                                     "total_in_shelf": r.get("total_in_shelf", 0)})
                except FL.FanqieAuthError as e:
                    self._send_json({"auth_error": True, "error": str(e)})
                except Exception as e:
                    self._send_json({"error": str(e)})
            elif path == "/api/cover":
                self._serve_cover(q1("u"))
            elif path == "/api/export":
                bid = q1("book_id")
                fmt = q1("fmt", "") or (_load_meta(bid) or {}).get("fmt", "epub")
                m = _load_meta(bid)
                if not m:
                    self._send_json({"error": "没有找到这本书，请先下载"}, 404)
                    return
                p = build_book_file(m, fmt)
                self._send_file_download(p)
            else:
                self._send_json({"error": "not found"}, 404)
        except BrokenPipeError:
            pass
        except Exception as e:
            self._send_json({"error": f"{type(e).__name__}: {e}"}, 200)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self._read_body()
            if path == "/api/search":
                q = str(body.get("q") or "").strip()
                if not q:
                    self._send_json({"error": "请输入书名、作者或书籍链接"})
                    return
                try:
                    books = search_or_lookup(q)
                    self._send_json({"books": books})
                except Exception as e:
                    self._send_json({"error": str(e)})
            elif path == "/api/book/download":
                book = body.get("book") or {"book_id": body.get("book_id", "")}
                self._send_json(enqueue_book_download(book, body.get("fmt") or "", bool(body.get("retry_all"))))
            elif path == "/api/book/download_batch":
                raw_books = body.get("books") or []
                books = [b for b in raw_books if isinstance(b, dict) and b.get("book_id")][:200]
                if not books:
                    self._send_json({"error": "没有可下载的书籍"})
                    return
                fmt = str(body.get("fmt") or _load_settings().get("fmt") or "epub")
                th = threading.Thread(target=_batch_enqueue_worker, args=(books, fmt),
                                      name="shuwu-batch-enqueue", daemon=True)
                th.start()
                self._send_json({"ok": True, "count": len(books),
                                 "msg": f"已开始把 {len(books)} 本书依次加入下载队列，可在「下载」页查看进度"})
            elif path == "/api/account/login_cookie":
                try:
                    self._send_json(login_with_cookie(str(body.get("cookie") or "")))
                except FL.FanqieAuthError as e:
                    self._send_json({"error": str(e), "auth_error": True})
            elif path == "/api/account/logout":
                logout_account()
                self._send_json({"ok": True})
            elif path == "/api/book/action":
                bid = str(body.get("book_id") or "")
                act = str(body.get("action") or "")
                m = _load_meta(bid)
                if act == "delete":
                    if m:
                        m["state"] = "deleted"
                        _save_meta(m)
                    time.sleep(0.05)
                    shutil.rmtree(_book_dir(bid), ignore_errors=True)
                    self._send_json({"ok": True})
                    return
                if m is None:
                    self._send_json({"error": "书籍不存在"})
                    return
                if act == "pause":
                    m["state"] = "paused"
                    _save_meta(m)
                elif act in ("resume", "retry_failed"):
                    if act == "retry_failed":
                        m["failed"] = {}
                        m["perm_failed"] = {} if body.get("include_perm", True) else (m.get("perm_failed") or {})
                    m["state"] = "queued"
                    _save_meta(m)
                    with _wake:
                        _wake.notify_all()
                elif act == "set_fmt":
                    m["fmt"] = "epub" if str(body.get("fmt")) == "epub" else "txt"
                    _save_meta(m)
                self._send_json({"ok": True})
            elif path == "/api/progress":
                bid = str(body.get("book_id") or "")
                mp = _read_progress_map()
                mp[bid] = {"idx": int(body.get("idx") or 0), "offset": int(body.get("offset") or 0),
                           "updated_at": _now_str()}
                _write_json(PROGRESS_FILE, mp)
                self._send_json({"ok": True})
            elif path == "/api/settings":
                s = _load_settings()
                if "fmt" in body:
                    s["fmt"] = "epub" if str(body["fmt"]) == "epub" else "txt"
                if "cookie" in body:
                    ck = str(body["cookie"] or "").strip()
                    s["cookie"] = ck
                for k in ("font_size", "theme"):
                    if k in body:
                        s[k] = body[k]
                _save_settings(s)
                self._send_json({"ok": True})
            else:
                self._send_json({"error": "not found"}, 404)
        except Exception as e:
            self._send_json({"error": f"{type(e).__name__}: {e}"})

    def _serve_cover(self, url: str):
        if not url or not url.lower().startswith(("http://", "https://")):
            self._send_json({"error": "bad url"}, 400)
            return
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
        cache_p = os.path.join(COVERS_DIR, key)
        try:
            if not os.path.exists(cache_p):
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                req = urllib.request.Request(url, headers={"User-Agent": WEB_UA})
                with opener.open(req, timeout=12) as r:
                    raw = r.read(4 * 1024 * 1024)
                tmp = cache_p + ".tmp"
                with open(tmp, "wb") as f:
                    f.write(raw)
                os.replace(tmp, cache_p)
            with open(cache_p, "rb") as f:
                raw = f.read()
            ct = "image/png" if raw[:4] == b"\x89PNG" else ("image/webp" if raw[:4] == b"RIFF" else "image/jpeg")
            self.send_response(200)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(raw)
        except Exception:
            self._send_json({"error": "cover fetch failed"}, 404)

    def _send_file_download(self, path: str):
        size = os.path.getsize(path)
        fname = os.path.basename(path)
        ctype = "application/epub+zip" if fname.lower().endswith(".epub") else "text/plain; charset=utf-8"
        ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", fname)
        cd = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(fname)}"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Disposition", cd)
        self.send_header("Content-Length", str(size))
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile, length=65536)


def main():
    home = os.environ.get("SHUWU_MOBILE_HOME") or os.path.join(os.getcwd(), "mobile_data")
    port = int(os.sys.argv[1]) if len(os.sys.argv) > 1 and os.sys.argv[1].isdigit() else 0
    p = start_server(home, port or None)
    print(f"[书屋手机版] 本地服务已启动：http://127.0.0.1:{p}/ （数据目录 {home}）", flush=True)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
