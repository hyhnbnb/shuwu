"""内置「番茄小说·手机版」（fanqie_mobile）离线测试：书源、App 搜索解析、链接找书、一键下载组装。

全部打桩，不访问外网，也不写真实数据目录。
"""

import json

import pytest

from conftest import ROOT  # noqa: F401 - 确保项目根目录在 sys.path
from ebook_downloader.core import engine
from ebook_downloader.core import fanqie_mobile as FM
from ebook_downloader.core import source as S
from ebook_downloader.core.db import Database
from ebook_downloader.core.errors import AppError, FetchError


SAMPLE_PAYLOAD = {
    "code": 0,
    "data": [
        {"book_data": [
            {"book_id": "7143038691944959011", "book_name": "十日终焉", "author": "杀虫队队员",
             "abstract": "24年番茄年度巅峰榜TOP1\n当我以为这只是寻常的一天时", "thumb_uri": "novel-pic/abc",
             "creation_status": "0", "word_number": "3201288", "serial_count": "1496",
             "book_type": 0, "category": "悬疑脑洞", "score": "9.8", "read_count": "1642074",
             "read_cnt_text": "164.2万人在读", "last_chapter_title": "终章"},
            {"book_id": "7281195245084691518", "book_name": "十日终焉有声版", "author": "主播",
             "creation_status": "0", "book_type": 1, "serial_count": "1497"},
            {"book_id": "7498676681457011737", "book_name": "番外同人", "author": "朝日山",
             "creation_status": "1", "word_number": "431994", "serial_count": "216", "book_type": 0},
            {"book_id": "7143038691944959011", "book_name": "十日终焉（重复）", "author": "杀虫队队员",
             "book_type": 0},
        ]}
    ],
}


def test_mobile_source_spec_validates_and_seeds(tmp_path):
    spec = FM.source_spec()
    assert spec["id"] == FM.SOURCE_ID
    assert spec["name"] == "番茄小说·手机版"
    assert spec["engine"] == "fanqie"
    assert spec["searchMode"] == "app"
    assert FM.is_mobile_source(spec)
    assert S.validate_source(spec) == []

    db = Database(str(tmp_path / "lib.db"))
    try:
        assert FM.seed_source(db) is True
        assert FM.seed_source(db) is False
        row = db.get_source(FM.SOURCE_ID)
        assert row is not None and row["spec"]["searchMode"] == "app"
        assert row["enabled"] is True
    finally:
        db.close()


def test_parse_search_payload_filters_audio_and_maps_fields():
    books = FM.parse_search_payload(SAMPLE_PAYLOAD)
    assert len(books) == 2  # 有声书与重复 book_id 被过滤
    b = books[0]
    assert b["name"] == "十日终焉"
    assert b["status"] == "已完结"  # App creation_status 0 = 已完结
    assert b["cover_url"] == "https://p6-novel.byteimg.com/origin/novel-pic/abc"
    assert b["intro"] == "24年番茄年度巅峰榜TOP1 当我以为这只是寻常的一天时"
    assert b["word_count_text"] == "320.1万字"
    assert b["chapter_count"] == 1496
    assert b["read_count_text"] == "164.2万人在读"
    assert books[1]["status"] == "连载中"  # 1 = 连载中
    assert books[1]["word_count_text"] == "431994字" or books[1]["word_count_text"] == "43.2万字"


def test_engine_search_source_dispatches_to_app_search(monkeypatch):
    spec = FM.source_spec()

    def fake_send(path, pairs):
        assert path == FM.APP_SEARCH_PATH
        assert ("query", "剑来") in pairs
        return 200, json.dumps(SAMPLE_PAYLOAD, ensure_ascii=False).encode("utf-8")

    monkeypatch.setattr(FM, "_send_signed", fake_send)
    offers = engine.search_source(spec, "剑来", limit=10)
    assert len(offers) == 2
    assert all(o.source_id == FM.SOURCE_ID for o in offers)
    assert offers[0].extra["bookId"] == "7143038691944959011"
    assert offers[0].extra["status"] == "已完结"
    assert offers[0].book_url == "https://fanqienovel.com/page/7143038691944959011"


def test_search_mobile_api_error_mapped_to_fetch_error(monkeypatch):
    monkeypatch.setattr(FM, "_send_signed",
                        lambda path, pairs: (200, b'{"code": 1001, "message": "rate limit"}'))
    with pytest.raises(FetchError):
        FM.search_mobile("剑来")


def test_lookup_by_id_link_and_share_url(monkeypatch):
    spec = FM.source_spec()
    seen_ids = []

    def fake_detail(source, offer, **kw):
        bid = offer.extra["bookId"]
        seen_ids.append(bid)
        return engine.BookDetail(source_id=source["id"], book_url=offer.book_url, name="直达书籍",
                                 author="作者甲", intro="简介", status="已完结", word_count="123456",
                                 cover_url="https://example.com/c.jpg"), None, offer.book_url

    monkeypatch.setattr(engine, "fetch_detail_only", fake_detail)
    monkeypatch.setattr(FM.F, "resolve_share_link", lambda u: "7343038691944959011")

    assert len(FM.lookup_by_id_or_link("7143038691944959011", source=spec)) == 1
    assert len(FM.lookup_by_id_or_link("https://fanqienovel.com/page/7143038691944959011?enter=1", source=spec)) == 1
    books = FM.lookup_by_id_or_link("https://changdunovel.com/t/AbCdEf/", source=spec)
    assert len(books) == 1 and books[0]["book_id"] == "7343038691944959011"
    assert seen_ids == ["7143038691944959011", "7143038691944959011", "7343038691944959011"]
    assert books[0]["word_count_text"] == "12.3万字"
    assert FM.lookup_by_id_or_link("普通关键词 十日终焉", source=spec) == []


class _FakeManager:
    def __init__(self):
        self.calls = []

    def create_task(self, detail, source, chapters, fmt):
        self.calls.append((detail, source, chapters, fmt))
        return "task123"


def _patch_prepare(monkeypatch, logged_in):
    detail = engine.BookDetail(source_id=FM.SOURCE_ID, book_url="https://fanqienovel.com/page/123",
                               name="测试书", author="甲", word_count="1000")
    monkeypatch.setattr(engine, "fetch_detail_only",
                        lambda s, o, **kw: (detail, object(), "https://fanqienovel.com/page/123"))
    monkeypatch.setattr(FM, "get_directory", lambda bid: (
        ["i1", "i2", "i3", "i4"],
        {"i1": "第一章", "i2": "第二章（付费）", "i3": "第三章", "i4": "第四章（付费）"},
        {"i2", "i4"},
    ))
    monkeypatch.setattr(FM, "is_logged_in", lambda: logged_in)


def test_one_click_skips_paid_when_anonymous(monkeypatch):
    _patch_prepare(monkeypatch, logged_in=False)
    mgr = _FakeManager()
    book = {"book_id": "7143038691944959011", "name": "测试书", "author": "甲",
            "book_url": "https://fanqienovel.com/page/7143038691944959011"}
    tid, total, skipped = FM.submit_one_click(mgr, FM.source_spec(), book, fmt="epub")
    assert (tid, total, skipped) == ("task123", 2, 2)
    _detail, src, chapters, fmt = mgr.calls[0]
    assert fmt == "epub"
    assert [c.title for c in chapters] == ["第一章", "第三章"]
    assert [c.idx for c in chapters] == [0, 1]  # 章节索引连续重排
    assert chapters[1].url.endswith("?bookId=7143038691944959011")


def test_one_click_includes_paid_when_logged_in(monkeypatch):
    _patch_prepare(monkeypatch, logged_in=True)
    mgr = _FakeManager()
    book = {"book_id": "7143038691944959011", "name": "测试书", "book_url": "https://fanqienovel.com/page/7143038691944959011"}
    _tid, total, skipped = FM.submit_one_click(mgr, FM.source_spec(), book, fmt="txt")
    assert (total, skipped) == (4, 0)


def test_one_click_all_locked_raises(monkeypatch):
    _patch_prepare(monkeypatch, logged_in=False)
    monkeypatch.setattr(FM, "get_directory",
                        lambda bid: (["i1"], {"i1": "付费章"}, {"i1"}))
    mgr = _FakeManager()
    with pytest.raises(AppError):
        FM.submit_one_click(mgr, FM.source_spec(),
                            {"book_id": "7143038691944959011", "name": "全付费"}, fmt="epub")
    assert mgr.calls == []
