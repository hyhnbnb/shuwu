"""内置「番茄小说」书源（engine=fanqie）的离线测试：规则解析、引擎分发、适配层。

全部用构造的样例 JSON / 打桩函数，不访问外网，也不动真实数据目录。
"""

import json

import pytest

from conftest import ROOT
from ebook_downloader.core import engine
from ebook_downloader.core import fanqie
from ebook_downloader.core import source as S
from ebook_downloader.core import selectors as sel
from ebook_downloader.core.errors import ContentEmptyError, FetchError

FANQIE_JSON = ROOT / "examples" / "fanqie.json"


def _load_spec():
    items, errs = S.parse_import_text(FANQIE_JSON.read_text(encoding="utf-8"))
    assert not errs and len(items) == 1 and items[0].spec
    return items[0].spec


# --------------------------------------------------------------------------- 书源配置与规则

def test_fanqie_source_validates_and_keeps_engine():
    spec = _load_spec()
    assert spec["id"] == "fanqie-builtin"
    assert spec["engine"] == "fanqie"
    assert fanqie.is_native(spec)
    assert S.validate_source(spec) == []

    bad = dict(spec, engine="unknown-engine")
    errs = S.validate_source(bad)
    assert any("内置引擎" in e for e in errs)


def test_fanqie_search_rules_parse_web_json():
    spec = _load_spec()
    sample = {"code": 0, "data": {"search_book_data_list": [
        {"book_name": "十日终焉", "author": "杀虫队队员", "book_id": "7143038691944959011",
         "book_abstract": "终焉之地。", "thumb_uri": "novel-pic/abc",
         "last_chapter_title": "陈俊南（终）", "creation_status": 0, "word_count": 3201288},
        {"book_name": "十日终焉余烬", "author": "黑夜悬鸦", "book_id": "7571109714612735038",
         "book_abstract": "", "thumb_uri": "novel-pic/def",
         "last_chapter_title": "第30章 哭声", "creation_status": 1},
    ]}}
    doc = sel.Doc(json.dumps(sample, ensure_ascii=False), "https://fanqienovel.com/api/x", "application/json")
    items = sel.select_list(doc, spec["search"]["list"])
    assert len(items) == 2
    f = spec["search"]["fields"]
    ctx = {"key": "十日终焉", "page": 1, "baseUrl": spec["baseUrl"]}
    first = {k: sel.extract_scalar(items[0], rule, doc=doc, ctx=ctx) for k, rule in f.items() if rule}
    assert first["name"] == "十日终焉"
    assert first["author"] == "杀虫队队员"
    assert first["bookId"] == "7143038691944959011"
    assert first["bookUrl"] == "https://fanqienovel.com/page/7143038691944959011"
    assert first["coverUrl"] == "https://p6-novel.byteimg.com/origin/novel-pic/abc"
    assert first["intro"] == "终焉之地。"
    assert first["latest"] == "陈俊南（终）"
    assert first["status"] == "已完结"
    second = {k: sel.extract_scalar(items[1], rule, doc=doc, ctx=ctx) for k, rule in f.items() if rule}
    assert second["status"] == "连载中"
    assert second["wordCount"] == ""


def test_fanqie_detail_rules_parse_book_info():
    spec = _load_spec()
    sample = {"data": {
        "bookName": "十日终焉", "author": "杀虫队队员", "abstract": "终焉之地。",
        "sourceUri": "novel-pic/4900f950", "creationStatus": "0",
        "wordNumber": "3201288", "lastChapterTitle": "陈俊南（终）",
    }}
    doc = sel.Doc(json.dumps(sample, ensure_ascii=False), "https://fanqienovel.com/api/book/info?bookId=7143038691944959011",
                  "application/json")
    f = spec["detail"]["fields"]
    got = {k: sel.extract_scalar(doc, rule, doc=doc) for k, rule in f.items() if rule}
    assert got["name"] == "十日终焉"
    assert got["author"] == "杀虫队队员"
    assert got["coverUrl"] == "https://p6-novel.byteimg.com/origin/novel-pic/4900f950"
    assert got["intro"] == "终焉之地。"
    assert got["status"] == "已完结"
    assert got["wordCount"] == "3201288"
    assert got["lastChapter"] == "陈俊南（终）"


def test_fanqie_toc_rules_flatten_volumes():
    spec = _load_spec()
    sample = {"data": {"chapterListWithVolume": [
        [{"itemId": "7173216089122439711", "title": "第1章 空屋"},
         {"itemId": "7173216089122439712", "title": "第2章 抉择"}],
        [{"itemId": "7173216089122439713", "title": "第3章 入局"}],
    ]}}
    doc = sel.Doc(json.dumps(sample, ensure_ascii=False), "https://fanqienovel.com/api/reader/directory/detail?bookId=7143038691944959011",
                  "application/json")
    items = sel.select_list(doc, spec["toc"]["list"])
    assert len(items) == 3
    ctx = {"bookId": "7143038691944959011"}
    got = [(sel.extract_scalar(it, spec["toc"]["fields"]["title"], doc=doc, ctx=ctx),
            sel.extract_scalar(it, spec["toc"]["fields"]["url"], doc=doc, ctx=ctx)) for it in items]
    assert got[0] == ("第1章 空屋", "https://fanqienovel.com/reader/7173216089122439711?bookId=7143038691944959011")
    assert got[2][0] == "第3章 入局"


# --------------------------------------------------------------------------- 引擎分发 / 适配层

def test_engine_dispatches_to_native_fanqie_content(monkeypatch):
    spec = S.normalize_source(_load_spec())
    calls = []

    def fake_fetch(chapter_url, *, ctx=None, cancel=None):
        calls.append((chapter_url, ctx, cancel))
        return "第一段\n第二段"

    monkeypatch.setattr(fanqie, "fetch_chapter_text", fake_fetch)
    url = "https://fanqienovel.com/reader/7173216089122439711?bookId=7143038691944959011"
    out = engine.fetch_chapter_content(spec, url, ctx={"bookUrl": "https://fanqienovel.com/page/7143038691944959011"})
    assert out == "第一段\n第二段"
    assert len(calls) == 1 and calls[0][0] == url and calls[0][1]["chapterUrl"] == url
    assert not fanqie.is_native({"engine": ""})
    assert not fanqie.is_native({})


class _FakePool:
    def __init__(self):
        self.marked = 0

    def mark_ok(self, dev):
        self.marked += 1

    def stats(self):
        return "池=1 可用=1 弃用=0"


def _use_fake_fetch_one(monkeypatch, tmp_path, fn):
    monkeypatch.setenv("LOOMY_BOOKS_HOME", str(tmp_path))
    monkeypatch.setattr(fanqie, "_pool", _FakePool())
    monkeypatch.setattr(fanqie, "_pace", fanqie.F.Pace())
    monkeypatch.setattr(fanqie, "_next_at", 0.0)
    monkeypatch.setattr(fanqie.F, "fetch_one", fn)


def test_fanqie_adapter_parses_ids_and_returns_text(monkeypatch, tmp_path):
    seen = []

    def fake_fetch_one(pool, book_id, item_id, pace=None):
        seen.append((book_id, item_id))
        return "第1章 空屋", "  第一段\n第二段  ", object()

    _use_fake_fetch_one(monkeypatch, tmp_path, fake_fetch_one)
    txt = fanqie.fetch_chapter_text(
        "https://fanqienovel.com/reader/7173216089122439711?bookId=7143038691944959011")
    assert txt == "第一段\n第二段"
    assert seen == [("7143038691944959011", "7173216089122439711")]

    # 章节地址没带 bookId 时，回退到 ctx 里的 bookUrl（下载队列 / 书源测试传的上下文）
    txt = fanqie.fetch_chapter_text("https://fanqienovel.com/reader/7173216089122439712",
                                    ctx={"bookUrl": "https://fanqienovel.com/page/7143038691944959011"})
    assert txt.startswith("第一段")
    assert seen[-1] == ("7143038691944959011", "7173216089122439712")


def test_fanqie_adapter_rejects_unparseable_url(monkeypatch, tmp_path):
    _use_fake_fetch_one(monkeypatch, tmp_path, lambda *a, **k: ("", "x", object()))
    with pytest.raises(ContentEmptyError):
        fanqie.fetch_chapter_text("https://fanqienovel.com/page/7143038691944959011")
    with pytest.raises(ContentEmptyError):
        fanqie.fetch_chapter_text("https://fanqienovel.com/reader/7173216089122439711")


def test_fanqie_adapter_maps_errors(monkeypatch, tmp_path):
    url = "https://fanqienovel.com/reader/7173216089122439711?bookId=7143038691944959011"

    def boom(exc):
        def f(*a, **k):
            raise exc
        return f

    _use_fake_fetch_one(monkeypatch, tmp_path, boom(fanqie.F.FatalError("无权限（付费章节）")))
    with pytest.raises(ContentEmptyError) as ei:
        fanqie.fetch_chapter_text(url)
    assert "无权限" in str(ei.value)
    assert getattr(ei.value, "kind", "") == "empty"

    _use_fake_fetch_one(monkeypatch, tmp_path, boom(fanqie.F.ApiError("empty", "空包/限流")))
    with pytest.raises(FetchError) as ei2:
        fanqie.fetch_chapter_text(url)
    assert "番茄正文接口暂时取不到" in str(ei2.value)
    assert ei2.value.retryable is True

    _use_fake_fetch_one(monkeypatch, tmp_path, lambda *a, **k: ("", "   ", object()))
    with pytest.raises(ContentEmptyError):
        fanqie.fetch_chapter_text(url)


def test_fanqie_data_dir_follows_books_home(monkeypatch, tmp_path):
    monkeypatch.setenv("LOOMY_BOOKS_HOME", str(tmp_path))
    from ebook_downloader.core import paths
    d = paths.fanqie_dir()
    assert d == tmp_path / "fanqie" and d.exists()