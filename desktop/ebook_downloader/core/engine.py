"""书源引擎：单源搜索 / 详情 / 目录 / 正文、书源测试、聚合搜索与去重、书源健康度。"""

from __future__ import annotations

import re
import threading
import time
import unicodedata
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from dataclasses import dataclass, field

from . import fanqie, net
from .errors import (AppError, ContentEmptyError, FetchError, ParseError, SourceConfigError,
                     friendly_error)
from .selectors import (Doc, SelectorError, absolutize, extract_content, extract_scalar,
                        json_query, render_template, select_list)
from .source import validate_source

URL_FIELDS = {"bookUrl", "coverUrl", "contentUrl", "tocUrl", "url"}


@dataclass
class Offer:
    source_id: str
    source_name: str = ""
    source_group: str = ""
    name: str = ""
    author: str = ""
    book_url: str = ""
    cover_url: str = ""
    intro: str = ""
    latest: str = ""
    extra: dict = field(default_factory=dict)


@dataclass
class Chapter:
    idx: int
    title: str
    url: str


@dataclass
class BookDetail:
    source_id: str = ""
    source_name: str = ""
    book_url: str = ""
    name: str = ""
    author: str = ""
    cover_url: str = ""
    intro: str = ""
    status: str = ""
    word_count: str = ""
    last_chapter: str = ""
    toc_url: str = ""
    content_url: str = ""
    keyword: str = ""
    chapters: list = field(default_factory=list)   # list[Chapter]
    single: bool = False


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _collapse(s: str) -> str:
    return re.sub(r"[\s\u00a0\u3000]+", " ", s or "").strip()


def clean_title(s: str) -> str:
    t = _collapse(s)
    if len(t) >= 2 and t[0] == "《" and t[-1] == "》":
        t = t[1:-1].strip()
    return t


def clean_author(s: str) -> str:
    a = _collapse(s)
    a = re.sub(r"^作\s*者\s*[:：]\s*", "", a)
    return a.strip()


def _same_url(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return a.split("#")[0].rstrip("/") == b.split("#")[0].rstrip("/")


def _opts(opts: dict | None) -> dict:
    return opts or {}


def _request(source: dict, url: str, *, method: str = "GET", body: str | None = None,
             opts: dict | None = None, cancel: threading.Event | None = None,
             retries: int | None = None, timeout: float | None = None) -> net.FetchResult:
    o = _opts(opts)
    req = source.get("request") or {}
    return net.fetch_text(
        url,
        method=method or "GET",
        body=body,
        headers=req.get("headers") or {},
        timeout=timeout if timeout is not None else float(req.get("timeout", 15) or 15),
        retries=req.get("retries", 2) if retries is None else retries,
        retry_backoff=float(o.get("retry_backoff", 0.8)),
        encoding=str(req.get("encoding") or "auto"),
        source_id=source.get("id"),
        delay=float(req.get("delay", 0) or 0),
        cancel=cancel,
        proxy=str(o.get("proxy", "") or ""),
    )


def _safe_extract(node, rule: str, doc: Doc, ctx: dict, label: str) -> str:
    if not rule:
        return ""
    try:
        return extract_scalar(node, rule, doc=doc, ctx=ctx)
    except SelectorError as e:
        raise ParseError(f"{label} 解析失败：{e}")


# ---------------------------------------------------------------------------
# 搜索
# ---------------------------------------------------------------------------

def search_source(source: dict, keyword: str, page: int = 1, *, opts: dict | None = None,
                  cancel: threading.Event | None = None, limit: int = 50) -> list[Offer]:
    """在单个书源中搜索，返回 Offer 列表。"""
    from . import fanqie_mobile
    if fanqie_mobile.is_mobile_source(source):
        return fanqie_mobile.search_offers(source, keyword, limit=limit, cancel=cancel)
    sr = source.get("search") or {}
    base = source.get("baseUrl") or ""
    ctx = {"key": keyword, "page": page, "baseUrl": base}
    url_tpl = str(sr.get("url") or "").strip()
    if not url_tpl:
        raise SourceConfigError("书源缺少 search.url")
    try:
        url = absolutize(render_template(url_tpl, ctx, url_mode=True), base + "/")
    except SelectorError as e:
        raise SourceConfigError(f"搜索地址模板错误：{e}")
    if not url:
        raise SourceConfigError("搜索地址为空")
    method = str(sr.get("method") or "GET").upper()
    body = render_template(sr.get("body") or "", ctx, url_mode=True) if sr.get("body") else None
    res = _request(source, url, method=method, body=body, opts=opts, cancel=cancel)
    doc = Doc(res.text, res.url, res.content_type)
    list_rule = str(sr.get("list") or "").strip()
    if not list_rule:
        raise SourceConfigError("书源缺少搜索列表规则 search.list")
    try:
        items = select_list(doc, list_rule)
    except SelectorError as e:
        raise ParseError(f"搜索结果列表解析失败：{e}")
    fields = sr.get("fields") or {}
    offers: list[Offer] = []
    max_n = max(1, int(limit or 50))
    for item in items:
        if len(offers) >= max_n:
            break
        vals: dict[str, str] = {}
        for fname, rule in fields.items():
            if not str(rule or "").strip():
                continue
            vals[fname] = _safe_extract(item, rule, doc, ctx, f"搜索字段 {fname}")
        name = clean_title(vals.get("name", ""))
        book_raw = (vals.get("bookUrl") or "").strip()
        if not name or not book_raw:
            continue
        book_url = absolutize(book_raw, doc.url or url)
        if not book_url:
            continue
        offers.append(Offer(
            source_id=source.get("id", ""),
            source_name=source.get("name", ""),
            source_group=source.get("group", ""),
            name=name,
            author=clean_author(vals.get("author", "")),
            book_url=book_url,
            cover_url=absolutize(vals.get("coverUrl", ""), doc.url or url),
            intro=_collapse(vals.get("intro", "")),
            latest=_collapse(vals.get("latest", "")),
            extra={**vals, "key": keyword},
        ))
    if items and not offers:
        raise ParseError("搜索结果解析失败：列表规则匹配到了条目，但未提取到有效的书名/书籍地址（书源规则可能已失效）")
    return offers


# ---------------------------------------------------------------------------
# 详情 / 目录 / 正文
# ---------------------------------------------------------------------------

_DETAIL_ATTRS = {
    "name": "name", "author": "author", "coverUrl": "cover_url", "intro": "intro",
    "status": "status", "wordCount": "word_count", "lastChapter": "last_chapter",
    "tocUrl": "toc_url", "contentUrl": "content_url",
}


def _book_ctx(source: dict, offer: Offer, detail: BookDetail | None = None) -> dict:
    ctx = dict(offer.extra or {})
    ctx.update({
        "name": detail.name if detail else offer.name,
        "author": detail.author if detail else offer.author,
        "bookUrl": offer.book_url,
        "coverUrl": (detail.cover_url if detail else offer.cover_url),
        "intro": (detail.intro if detail else offer.intro),
        "baseUrl": source.get("baseUrl", ""),
    })
    if detail is not None:
        ctx.update({"tocUrl": detail.toc_url or offer.book_url,
                    "contentUrl": detail.content_url or ""})
    return ctx


def fetch_detail_only(source: dict, offer: Offer, *, opts: dict | None = None,
                      cancel: threading.Event | None = None) -> tuple[BookDetail, Doc | None, str]:
    """抓取并解析详情页（不含目录）。返回 (BookDetail, 详情文档或 None, 详情页地址)。"""
    cfg = source.get("detail") or {}
    fields = cfg.get("fields") or {}
    base = source.get("baseUrl") or ""
    detail = BookDetail(
        source_id=source.get("id", ""), source_name=offer.source_name or source.get("name", ""),
        book_url=offer.book_url, name=offer.name, author=offer.author, cover_url=offer.cover_url,
        intro=offer.intro, last_chapter=offer.latest, keyword=offer.extra.get("key", "") if offer.extra else "",
    )
    ctx = _book_ctx(source, offer, detail)
    url_tpl = str(cfg.get("url") or "").strip()
    has_fields = any(str(v or "").strip() for v in fields.values())
    if not url_tpl and not has_fields:
        detail.toc_url = offer.book_url
        return detail, None, offer.book_url
    detail_url = offer.book_url
    if url_tpl:
        try:
            detail_url = absolutize(render_template(url_tpl, ctx, url_mode=False), base + "/") or offer.book_url
        except SelectorError as e:
            raise SourceConfigError(f"详情地址模板错误：{e}")
    res = _request(source, detail_url, opts=opts, cancel=cancel)
    doc = Doc(res.text, res.url, res.content_type)
    detail_url = res.url
    for fkey, attr in _DETAIL_ATTRS.items():
        rule = fields.get(fkey)
        val = _safe_extract(doc, rule, doc, ctx, f"详情字段 {fkey}") if rule else ""
        if not val:
            continue
        if fkey == "name":
            detail.name = clean_title(val) or detail.name
        elif fkey == "author":
            detail.author = clean_author(val) or detail.author
        elif fkey in ("coverUrl", "tocUrl", "contentUrl"):
            setattr(detail, attr, absolutize(val, detail_url))
        else:
            setattr(detail, attr, val if fkey in ("intro", "status", "word_count") else _collapse(val))
        ctx.update({
            "name": detail.name, "author": detail.author, "coverUrl": detail.cover_url, "intro": detail.intro,
            "tocUrl": detail.toc_url or offer.book_url, "contentUrl": detail.content_url,
        })
    if not detail.toc_url:
        detail.toc_url = offer.book_url
    return detail, doc, detail_url


def fetch_toc(source: dict, detail: BookDetail, offer: Offer, detail_doc: Doc | None,
              detail_url: str, *, opts: dict | None = None,
              cancel: threading.Event | None = None) -> list[Chapter]:
    """抓取并解析目录；未配置目录规则时退化为“整本单章”。"""
    cfg = source.get("toc") or {}
    list_rule = str(cfg.get("list") or "").strip()
    base = source.get("baseUrl") or ""
    if not list_rule:
        cu = detail.content_url or detail_url or offer.book_url
        detail.single = True
        detail.chapters = [Chapter(0, "全文", cu)]
        return detail.chapters
    ctx = _book_ctx(source, offer, detail)
    url_tpl = str(cfg.get("url") or "").strip()
    if url_tpl:
        try:
            toc_url = absolutize(render_template(url_tpl, ctx, url_mode=False), base + "/")
        except SelectorError as e:
            raise SourceConfigError(f"目录地址模板错误：{e}")
        toc_url = toc_url or detail.toc_url or offer.book_url
    else:
        toc_url = detail.toc_url or offer.book_url
    if detail_doc is not None and _same_url(toc_url, detail_url):
        doc = detail_doc
    else:
        res = _request(source, toc_url, opts=opts, cancel=cancel)
        doc = Doc(res.text, res.url, res.content_type)
    try:
        items = select_list(doc, list_rule)
    except SelectorError as e:
        raise ParseError(f"目录列表解析失败：{e}")
    fields = cfg.get("fields") or {}
    chapters: list[Chapter] = []
    for i, item in enumerate(items):
        title = _safe_extract(item, fields.get("title") or "", doc, ctx, "目录字段 title") if fields.get("title") else ""
        raw_url = _safe_extract(item, fields.get("url") or "", doc, ctx, "目录字段 url") if fields.get("url") else ""
        url = absolutize(raw_url, doc.url or toc_url)
        if not url:
            continue
        title = _collapse(title) or f"第{i + 1}章"
        chapters.append(Chapter(len(chapters), title, url))
    if items and not chapters:
        raise ParseError("目录解析失败：匹配到目录项但未提取到章节链接（toc.fields.url 规则可能已失效）")
    if not chapters:
        cu = detail.content_url or detail_url or offer.book_url
        detail.single = True
        chapters = [Chapter(0, "全文", cu)]
    detail.chapters = chapters
    return chapters


def fetch_book_detail(source: dict, offer: Offer, *, opts: dict | None = None,
                      cancel: threading.Event | None = None) -> BookDetail:
    detail, doc, detail_url = fetch_detail_only(source, offer, opts=opts, cancel=cancel)
    fetch_toc(source, detail, offer, doc, detail_url, opts=opts, cancel=cancel)
    return detail


def _chapter_ctx(detail: BookDetail, offer: Offer, ch: Chapter) -> dict:
    ctx = dict(offer.extra or {})
    ctx.update({
        "name": detail.name, "author": detail.author, "bookUrl": offer.book_url,
        "chapterUrl": ch.url, "title": ch.title, "index": ch.idx,
    })
    return ctx


def fetch_chapter_content(source: dict, chapter_url: str, *, opts: dict | None = None,
                          cancel: threading.Event | None = None, ctx: dict | None = None) -> str:
    """抓取单个章节正文，返回按行分段的纯文本。"""
    cfg = source.get("content") or {}
    base = source.get("baseUrl") or ""
    cctx = {"chapterUrl": chapter_url, "baseUrl": base}
    if ctx:
        cctx.update(ctx)
    cctx["chapterUrl"] = chapter_url
    if str(source.get("engine") or "").strip().lower() == "fanqie":
        # 内置引擎：番茄小说的正文在 App 网关签名接口里，声明式选择器取不到，
        # 交给 core/fanqie.py（设备池 + 签名 + AES 解密）。
        return fanqie.fetch_chapter_text(chapter_url, ctx=cctx, cancel=cancel)
    url_tpl = str(cfg.get("url") or "").strip()
    if url_tpl:
        try:
            url = absolutize(render_template(url_tpl, cctx, url_mode=False), base + "/")
        except SelectorError as e:
            raise SourceConfigError(f"正文地址模板错误：{e}")
    else:
        url = chapter_url
    if not url:
        raise SourceConfigError("章节地址为空")
    # 章节抓取的重试由下载队列统一控制（设置里的“章节失败重试次数” + 指数退避 + 日志），
    # 这里不再叠加请求层重试，避免同一章节被重复请求过多。
    res = _request(source, url, opts=opts, cancel=cancel, retries=0)
    doc = Doc(res.text, res.url, res.content_type)
    rule = str(cfg.get("content") or "").strip()
    if not rule:
        raise SourceConfigError("书源缺少正文规则 content.content")
    try:
        text = extract_content(doc, rule, ctx=cctx)
    except SelectorError as e:
        raise ParseError(f"正文解析失败：{e}")
    if not (text or "").strip():
        raise ContentEmptyError("正文解析失败：未提取到内容（正文规则可能已失效、章节需要登录或被站点拦截）")
    return text


# ---------------------------------------------------------------------------
# 书源测试
# ---------------------------------------------------------------------------

def test_source(source: dict, keyword: str = "", *, opts: dict | None = None,
                on_step=None) -> dict:
    """端到端测试一个书源：配置校验 → 搜索 → 详情 → 目录 → 正文。返回报告 dict。"""
    kw = (keyword or source.get("testKeyword") or "书").strip()
    steps: list[dict] = []

    def add(name: str, ok: bool, ms: float, detail: str = ""):
        st = {"name": name, "ok": bool(ok), "ms": int(round(ms * 1000)), "detail": detail}
        steps.append(st)
        if on_step:
            try:
                on_step(st)
            except Exception:
                pass

    def report(err: str = "") -> dict:
        ok = bool(steps) and all(s["ok"] for s in steps)
        return {"ok": ok, "steps": steps, "keyword": kw,
                "error": "" if ok else (err or next((s["detail"] for s in steps if not s["ok"]), ""))}

    t0 = time.monotonic()
    errs = validate_source(source)
    add("配置校验", not errs, time.monotonic() - t0, "通过" if not errs else f"{len(errs)} 项问题：{errs[0]}")
    if errs:
        return report(errs[0])

    def run_step(name: str, fn):
        ts = time.monotonic()
        try:
            detail = fn() or ""
            add(name, True, time.monotonic() - ts, detail)
            return True
        except Exception as e:
            add(name, False, time.monotonic() - ts, friendly_error(e))
            return False

    box: dict = {}

    def step_search():
        offers = search_source(source, kw, opts=opts, limit=5)
        if not offers:
            raise ParseError(f"搜索无结果：关键词「{kw}」没有匹配到书籍（可在书源里设置 testKeyword 换一个更常见的关键词）")
        box["offers"] = offers
        o = offers[0]
        return f"返回 {len(offers)} 条结果；首条《{o.name}》{(' · ' + o.author) if o.author else ''}"

    if not run_step("搜索", step_search):
        return report()
    offer: Offer = box["offers"][0]

    def step_detail():
        detail, doc, url = fetch_detail_only(source, offer, opts=opts)
        box.update(detail=detail, doc=doc, url=url)
        d: BookDetail = detail
        extra = []
        if d.status:
            extra.append(f"状态 {d.status}")
        if d.word_count:
            extra.append(f"字数 {d.word_count}")
        return f"《{d.name}》 作者：{d.author or '未知'}" + (" · " + " · ".join(extra) if extra else "")

    if not run_step("详情", step_detail):
        return report()
    detail: BookDetail = box["detail"]

    def step_toc():
        chs = fetch_toc(source, detail, offer, box.get("doc"), box.get("url"), opts=opts)
        if detail.single:
            return "未配置目录规则（或目录为空），按整本单章处理"
        return f"{len(chs)} 章；首章「{chs[0].title}」"

    if not run_step("目录", step_toc):
        return report()

    def step_content():
        ch = detail.chapters[0]
        text = fetch_chapter_content(source, ch.url, opts=opts,
                                     ctx=_chapter_ctx(detail, offer, ch))
        if len(text) < 10:
            raise ContentEmptyError(f"正文内容过短（仅 {len(text)} 字），可能解析异常或被站点拦截")
        snippet = text.replace("\n", " ")[:26]
        return f"{len(text)} 字；开头：「{snippet}…」"

    run_step("正文", step_content)
    return report()


# ---------------------------------------------------------------------------
# 书源健康度 / 冷却
# ---------------------------------------------------------------------------

class SourceHealth:
    """记录书源连续失败次数；达到阈值后进入冷却期，搜索时自动跳过。"""

    def __init__(self, fail_threshold: int = 3, cooldown: float = 90.0):
        self.threshold = max(1, int(fail_threshold or 3))
        self.cooldown = max(1.0, float(cooldown or 90))
        self._lock = threading.Lock()
        self._data: dict[str, dict] = {}

    def record_ok(self, sid: str) -> None:
        with self._lock:
            self._data[sid] = {"failures": 0, "last_error": "", "last_time": time.time(), "cooling_until": 0.0}

    def record_fail(self, sid: str, error: str) -> None:
        with self._lock:
            d = self._data.setdefault(sid, {"failures": 0, "last_error": "", "last_time": 0.0, "cooling_until": 0.0})
            d["failures"] += 1
            d["last_error"] = error
            d["last_time"] = time.time()
            if d["failures"] >= self.threshold:
                d["cooling_until"] = time.time() + self.cooldown

    def state(self, sid: str) -> dict:
        with self._lock:
            d = self._data.get(sid)
            if not d:
                return {"failures": 0, "cooling": False, "cooling_left": 0.0, "last_error": "", "degraded": False}
            left = max(0.0, d.get("cooling_until", 0.0) - time.time())
            if left <= 0 and d.get("cooling_until"):
                d["cooling_until"] = 0.0
            return {"failures": d["failures"], "cooling": left > 0, "cooling_left": left,
                    "last_error": d.get("last_error", ""), "degraded": d["failures"] > 0}

    def cooling_count(self) -> int:
        """当前处于冷却期的书源数量（不需要逐个查状态）。"""
        now = time.time()
        with self._lock:
            return sum(1 for d in self._data.values() if d.get("cooling_until", 0.0) > now)

    def reset(self, sid: str) -> None:
        with self._lock:
            self._data.pop(sid, None)

    def reset_all(self) -> None:
        with self._lock:
            self._data.clear()


# ---------------------------------------------------------------------------
# 去重与聚合搜索
# ---------------------------------------------------------------------------

_NORM_PUNCT = re.compile(r"[\s\u3000·・•\-—–_,，。:：;；!！?？'\"“”‘’《》〈〉<>\[\]【】（）()~～/\\|]+")


def norm_title(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    return _NORM_PUNCT.sub("", s)


def norm_author(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower().strip()
    s = re.sub(r"^(作\s*者|author)\s*[:：]?\s*", "", s)
    return _NORM_PUNCT.sub("", s)


def dedupe_offers(offers: list[Offer], keyword: str = "") -> list[dict]:
    """把多个书源的搜索结果按“规范化书名 + 作者”去重合并。

    作者缺失时与同名书合并；返回分组列表（按相关度、来源数排序）。
    """
    groups: list[dict] = []
    by_key: dict[tuple, dict] = {}
    by_title: dict[str, dict] = {}
    for o in offers:
        nt = norm_title(o.name)
        na = norm_author(o.author)
        if not nt:
            continue
        g = by_key.get((nt, na))
        if g is None:
            same_title = by_title.get(nt)
            if same_title is not None and (not same_title["_na"] or not na):
                g = same_title
                if not g["_na"] and na:
                    g["_na"] = na
                    g["author"] = o.author
                    by_key[(nt, na)] = g
            else:
                g = {"key": f"{nt}|{na}", "_nt": nt, "_na": na, "title": o.name, "author": o.author,
                     "cover_url": "", "intro": "", "latest": "", "offers": [], "sources": set(), "score": 0}
                groups.append(g)
                by_key[(nt, na)] = g
                by_title.setdefault(nt, g)
        g["offers"].append(o)
        g["sources"].add(o.source_id)
        if not g["cover_url"] and o.cover_url:
            g["cover_url"] = o.cover_url
        if not g["intro"] and o.intro:
            g["intro"] = o.intro
        if not g["latest"] and o.latest:
            g["latest"] = o.latest
        if not g["author"] and o.author:
            g["author"] = o.author
    nk, na_k = norm_title(keyword), norm_author(keyword)
    for g in groups:
        sc = 0
        if nk:
            if g["_nt"] == nk:
                sc += 100
            elif g["_nt"].startswith(nk):
                sc += 60
            elif nk in g["_nt"]:
                sc += 40
            if na_k and na_k == g["_na"]:
                sc += 20
        sc += len(g["offers"]) * 10
        g["score"] = sc
    groups.sort(key=lambda g: (-g["score"], -len(g["offers"]), g["title"]))
    return groups


class SearchSession:
    """一次聚合搜索：并发查询所有已启用书源，事件通过 events(dict) 回调抛出。"""

    def __init__(self, keyword: str, sources: list[dict], *, opts: dict | None = None,
                 health: SourceHealth | None = None, max_workers: int = 6, limit: int = 30,
                 events=None, session_id: str = "", deadline: float | None = None):
        self.keyword = keyword
        self.sources = list(sources or [])
        self.opts = opts or {}
        self.health = health or SourceHealth()
        self.max_workers = max(1, int(max_workers or 6))
        self.limit = max(1, int(limit or 30))
        self.deadline = float(deadline or 0) or None   # 搜索时限（秒）；None/0 表示不限
        self.events = events
        self.session_id = session_id
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def _emit(self, **payload):
        payload.setdefault("type", "search_event")
        payload.setdefault("session_id", self.session_id)
        if self.events:
            try:
                self.events(payload)
            except Exception:
                pass

    def run(self) -> list[Offer]:
        t0 = time.monotonic()
        active: list[dict] = []
        skipped = 0
        for s in self.sources:
            st = self.health.state(s.get("id", ""))
            if st["cooling"]:
                skipped += 1
                self._emit(kind="source_done", source_id=s.get("id", ""), source_name=s.get("name", ""),
                           ok=False, count=0, elapsed=0.0, offers=[], skipped=True,
                           error=f"书源冷却中（连续失败 {st['failures']} 次，约 {int(st['cooling_left'] + 0.999)} 秒后恢复）")
            else:
                active.append(s)
        self._emit(kind="started", total=len(self.sources), active=len(active), skipped=skipped)

        def work(src: dict):
            ts = time.monotonic()
            if self._cancel.is_set():
                return src, [], "已停止", ts
            try:
                offers = search_source(src, self.keyword, opts=self.opts, cancel=self._cancel,
                                       limit=self.limit)
                return src, offers, "", ts
            except Exception as e:
                return src, [], friendly_error(e), ts

        all_offers: list[Offer] = []
        stats = {"ok": 0, "failed": 0, "skipped": skipped, "timed_out": 0}
        if active:
            ex = ThreadPoolExecutor(max_workers=min(self.max_workers, len(active)),
                                    thread_name_prefix="shuwu-search")
            futs = {ex.submit(work, s): s for s in active}
            pending = set(futs)
            end_at = (t0 + self.deadline) if self.deadline else None
            try:
                while pending:
                    timeout = 0.4
                    if end_at is not None:
                        timeout = end_at - time.monotonic()
                        if timeout <= 0:
                            break
                    done_set, pending = wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
                    for fut in done_set:
                        try:
                            src, offers, err, ts = fut.result()
                        except Exception:
                            continue
                        elapsed = max(0.0, time.monotonic() - ts)
                        sid = src.get("id", "")
                        if err:
                            if err != "已停止":
                                stats["failed"] += 1
                                self.health.record_fail(sid, err)
                            else:
                                stats["skipped"] += 1
                            self._emit(kind="source_done", source_id=sid, source_name=src.get("name", ""),
                                       ok=False, count=0, elapsed=elapsed, offers=[], error=err,
                                       skipped=(err == "已停止"))
                        else:
                            stats["ok"] += 1
                            if not self._cancel.is_set():
                                self.health.record_ok(sid)
                            all_offers.extend(offers)
                            self._emit(kind="source_done", source_id=sid, source_name=src.get("name", ""),
                                       ok=True, count=len(offers), elapsed=elapsed, offers=offers, error="")
            finally:
                # 到时限时不再等待慢书源：剩余任务留在后台自行结束，结果不再采用
                ex.shutdown(wait=False, cancel_futures=True)
            if pending:
                stats["timed_out"] = len(pending)
                msg = f"超过搜索时限（{int(self.deadline)} 秒），已先返回其他书源的结果"
                for fut in pending:
                    src = futs.get(fut) or {}
                    self._emit(kind="source_done", source_id=src.get("id", ""),
                               source_name=src.get("name", ""), ok=False, count=0, elapsed=0.0,
                               offers=[], skipped=True, error=msg)
        self._emit(kind="done", offers=all_offers, stats=stats, elapsed=time.monotonic() - t0,
                   cancelled=self._cancel.is_set())
        return all_offers