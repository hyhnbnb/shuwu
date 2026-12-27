"""阅读核心测试：TXT/EPUB 解析为章节、书籍键、阅读进度存取。"""

import sqlite3

import pytest

from ebook_downloader.core import ebook, reader as R
from ebook_downloader.core.db import Database
from ebook_downloader.core.downloader import shelf_id_for


@pytest.fixture()
def db(tmp_path):
    d = Database(str(tmp_path / "lib.db"))
    try:
        yield d
    finally:
        d.close()


CHAPTERS = [
    ("第一章 潮声", "夜色落下来的时候，潮水漫过了石阶。\n远处有灯塔的光，一下一下扫过海面。"),
    ("第二章 归途", "他沿着旧铁轨一直走。\n风从山谷里吹来，带着松脂的味道。\n\n天亮之前，他回到了镇上。"),
    ("第三章 星图（完）", "那本书摊开在膝头，纸页已经泛黄。"),
]


def test_build_txt_and_parse_roundtrip(tmp_path):
    p = tmp_path / "星海拾遗.txt"
    ebook.build_txt({"title": "星海拾遗", "author": "林见鹿", "source_name": "demo",
                     "intro": "一本关于海与星的书。"}, CHAPTERS, p)
    chapters = R.load_local_book(str(p), "txt")
    assert [t for t, _ in chapters] == [t for t, _ in CHAPTERS]
    for (_, got), (_, want) in zip(chapters, CHAPTERS):
        assert got == want


def test_build_epub_and_parse_roundtrip(tmp_path):
    p = tmp_path / "星海拾遗.epub"
    ebook.build_epub({"title": "星海拾遗", "author": "林见鹿", "source_name": "demo",
                      "intro": "一本关于海与星的书。"}, CHAPTERS, p)
    chapters = R.load_local_book(str(p), "epub")
    assert [t for t, _ in chapters] == [t for t, _ in CHAPTERS]
    for (_, got), (_, want) in zip(chapters, CHAPTERS):
        # EPUB 里空行段落会被压缩掉，只比较非空行内容
        got_lines = [x.strip() for x in got.split("\n") if x.strip()]
        want_lines = [x.strip() for x in want.split("\n") if x.strip()]
        assert got_lines == want_lines


def test_parse_txt_fallback_headings():
    text = ("作品简介：随便写的\n\n"
            "第一章 开端\n他推开门。\n门后是漫长的走廊。\n\n"
            "第二章 相遇\n走廊尽头站着一个人。\n\n"
            "尾声\n一切都结束了。\n")
    chapters = R.parse_txt(text)
    # 第一个章节标题之前的内容保留为「前言」
    assert [t for t, _ in chapters] == ["前言", "第一章 开端", "第二章 相遇", "尾声"]
    assert "作品简介" in chapters[0][1]
    assert "走廊" in chapters[1][1] and "尽头" in chapters[2][1]


def test_parse_txt_without_headings_is_single_chapter():
    chapters = R.parse_txt("从前有座山，\n山里有座庙。")
    assert len(chapters) == 1 and chapters[0][1].strip().startswith("从前有座山")


def test_decode_gb18030_txt(tmp_path):
    p = tmp_path / "gbk.txt"
    p.write_bytes("第一章 旧事\n这是 GBK 编码的正文。".encode("gb18030"))
    chapters = R.load_local_book(str(p), "txt")
    assert chapters[0][0] == "第一章 旧事" and "GBK" in chapters[0][1]


def test_load_local_book_missing(tmp_path):
    with pytest.raises(FileNotFoundError):
        R.load_local_book(str(tmp_path / "nope.txt"), "txt")


def test_book_key_matches_shelf_id():
    assert R.book_key("demo-json", "http://x/book/1") == shelf_id_for("demo-json", "http://x/book/1")
    assert R.book_key("a", "b", shelf_id="1234567890abcdef") == "1234567890abcdef"
    assert R.book_key(title="仅有书名").startswith("t")


def test_progress_save_and_get(db):
    key = shelf_id_for("demo-json", "http://x/book/1")
    assert R.get_progress(db, key) == {"chapter": 0, "frac": 0.0, "updated_at": ""}
    R.save_progress(db, key, 3, 0.42)
    prog = R.get_progress(db, key)
    assert prog["chapter"] == 3 and abs(prog["frac"] - 0.42) < 1e-6 and prog["updated_at"]
    # 越界值被收敛
    R.save_progress(db, key, -5, 9.9)
    prog = R.get_progress(db, key)
    assert prog["chapter"] == 0 and prog["frac"] == 1.0
