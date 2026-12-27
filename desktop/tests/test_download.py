"""下载队列测试：TXT/EPUB 生成、入书架、自动重试、永久失败→重试→跳过完成、暂停/继续/取消。"""

import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import make_demo_sources
from ebook_downloader.core import ebook, engine
from ebook_downloader.core import settings as st
from ebook_downloader.core.db import Database
from ebook_downloader.core.downloader import DownloadManager
from ebook_downloader.core.errors import FetchError
from ebook_downloader.core.settings import Settings


@pytest.fixture()
def rt(tmp_path):
    db = Database(str(tmp_path / "lib.db"))
    settings = Settings(db)
    st.set_value(settings, "download_dir", str(tmp_path / "books"))
    st.set_value(settings, "max_retries", 2)
    st.set_value(settings, "retry_backoff", 0.1)
    st.set_value(settings, "max_parallel_tasks", 1)
    st.set_value(settings, "chapter_workers", 1)   # 原有顺序下载用例保持单线程；多线程用例在用例内单独设置
    events = []
    lock = threading.Lock()

    def put(ev):
        with lock:
            events.append(ev)

    mgr = DownloadManager(db, settings, put)
    try:
        yield SimpleNamespace(db=db, settings=settings, mgr=mgr, events=events, put=put,
                              books_dir=tmp_path / "books", tmp=tmp_path)
    finally:
        mgr.shutdown()
        db.close()


def wait_state(db, tid, states, timeout=30.0):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        t = db.get_task(tid)
        last = t["state"] if t else None
        if last in states:
            return t
        time.sleep(0.04)
    raise AssertionError(f"任务 {tid} 状态停留在 {last}，期望 {states}")


def start_book(sources, source_id, keyword, fmt, rt, chapters=None):
    s = [x for x in sources if x["id"] == source_id][0]
    offers = engine.search_source(s, keyword, opts={})
    assert len(offers) == 1
    d = engine.fetch_book_detail(s, offers[0], opts={})
    chosen = chapters if chapters is not None else d.chapters
    tid = rt.mgr.create_task(d, s, chosen, fmt)
    return tid, d


def test_txt_download_and_shelf(sources, rt):
    tid, d = start_book(sources, "demo-json", "星海", "txt", rt)
    assert d.name == "星海拾遗" and len(d.chapters) == 6
    t = wait_state(rt.db, tid, ("done", "failed"))
    assert t["state"] == "done", t.get("error")
    assert t["done"] == 6 and t["total"] == 6 and t["failed"] == 0
    path = Path(t["output_path"])
    assert path.exists() and path.suffix == ".txt"
    text = path.read_text(encoding="utf-8-sig")
    assert "星海拾遗" in text and "第一章 潮声" in text and "第六章 归港" in text
    assert text.count("潮声") >= 2
    assert "作者：林见鹿" in text
    # 完成后清理章节缓存
    for ch in rt.db.list_chapters(tid, with_content=True):
        assert ch["content"] is None and ch["state"] == "ok"
    shelf = rt.db.list_shelf()
    assert len(shelf) == 1
    e = shelf[0]
    assert e["title"] == "星海拾遗" and e["file_format"] == "txt" and e["chapter_count"] == 6
    assert Path(e["file_path"]) == path and e["file_size"] == t["file_size"] > 0
    assert any(ev.get("type") == "task_done" for ev in rt.events)


def test_epub_download_valid(sources, rt):
    tid, _ = start_book(sources, "demo-html", "星海", "epub", rt)
    t = wait_state(rt.db, tid, ("done", "failed"))
    assert t["state"] == "done", t.get("error")
    path = Path(t["output_path"])
    assert path.suffix == ".epub" and path.exists()
    assert ebook.validate_epub(path) is True
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        assert names[0] == "mimetype"
        assert "OEBPS/content.opf" in names and "OEBPS/nav.xhtml" in names and "OEBPS/toc.ncx" in names
        for i in range(1, 7):
            assert f"OEBPS/text/ch{i:04d}.xhtml" in names
        assert "OEBPS/images/cover.png" in names and "OEBPS/text/cover.xhtml" in names
        opf = zf.read("OEBPS/content.opf").decode("utf-8")
        assert "星海拾遗" in opf and "林见鹿" in opf
        ch1 = zf.read("OEBPS/text/ch0001.xhtml").decode("utf-8")
        assert "第一章 潮声" in ch1 and "<p>" in ch1
    # 损坏的 epub 能被校验发现
    bad = rt.tmp / "bad.epub"
    bad.write_bytes(path.read_bytes()[:200])
    with pytest.raises(RuntimeError):
        ebook.validate_epub(bad)


def test_retry_then_permanent_failure_then_skip(demo, rt):
    sources = make_demo_sources(demo)
    tid, d = start_book(sources, "demo-json", "山城", "txt", rt)
    assert len(d.chapters) == 8
    t = wait_state(rt.db, tid, ("done", "failed"), timeout=40)
    assert t["state"] == "failed"
    assert t["failed"] == 1 and t["done"] == 7 and t["total"] == 8
    assert "1 个章节下载失败" in (t["error"] or "")
    assert not t.get("output_path")
    assert rt.db.list_shelf() == []

    chs = {c["idx"]: c for c in rt.db.list_chapters(tid)}
    assert chs[4]["state"] == "ok" and chs[4]["tries"] == 3      # 前两次 500，第 3 次成功
    assert chs[7]["state"] == "failed" and chs[7]["tries"] == 3  # 始终 503
    assert "503" in (chs[7]["error"] or "")
    logs = "\n".join(rt.mgr.get_logs(tid))
    assert "重试成功" in logs and "下载失败" in logs and "503" in logs

    # 重试失败章节：仍然失败（章节永久坏掉）
    n = rt.mgr.retry_failed(tid)
    assert n == 1
    t = wait_state(rt.db, tid, ("done", "failed"), timeout=40)
    assert t["state"] == "failed" and t["failed"] == 1 and t["done"] == 7

    # 跳过失败章节并完成：生成 7 章的文件并入书架
    n = rt.mgr.skip_failed(tid)
    assert n == 1
    t = wait_state(rt.db, tid, ("done", "failed"), timeout=40)
    assert t["state"] == "done", t.get("error")
    assert t["done"] == 7 and t["skipped"] == 1 and t["failed"] == 0
    path = Path(t["output_path"])
    text = path.read_text(encoding="utf-8-sig")
    assert "第一章 石阶" in text and "第七章 远行" in text and "第八章 重逢" not in text
    shelf = rt.db.list_shelf()
    assert len(shelf) == 1 and shelf[0]["chapter_count"] == 7


def test_pause_resume_and_cancel_resume(demo, rt, monkeypatch):
    sources = make_demo_sources(demo)
    orig = engine.fetch_chapter_content

    def slow(*a, **k):
        time.sleep(0.22)
        return orig(*a, **k)

    monkeypatch.setattr(engine, "fetch_chapter_content", slow)

    # --- 暂停 / 继续 ---
    tid, _ = start_book(sources, "demo-json", "量子", "txt", rt)   # 5 章
    end = time.monotonic() + 10
    while rt.db.get_task(tid)["done"] < 2 and time.monotonic() < end:
        time.sleep(0.03)
    assert rt.mgr.pause(tid) is True
    t = wait_state(rt.db, tid, ("paused", "done", "failed"))
    assert t["state"] == "paused", t["state"]
    done_paused = t["done"]
    assert 1 <= done_paused < 5
    assert t["failed"] == 0
    assert rt.mgr.resume(tid) is True
    t = wait_state(rt.db, tid, ("done", "failed"))
    assert t["state"] == "done" and t["done"] == 5
    assert Path(t["output_path"]).exists()

    # --- 取消 / 继续 ---
    tid2, _ = start_book(sources, "demo-html", "旧书店", "txt", rt)   # 4 章
    end = time.monotonic() + 10
    while rt.db.get_task(tid2)["done"] < 1 and time.monotonic() < end:
        time.sleep(0.03)
    assert rt.mgr.cancel(tid2) is True
    t = wait_state(rt.db, tid2, ("cancelled", "done", "failed"))
    assert t["state"] == "cancelled"
    assert t["done"] < 4
    pending = rt.db.list_chapters(tid2, states=("pending",))
    assert len(pending) >= 1
    assert rt.mgr.resume(tid2) is True
    t = wait_state(rt.db, tid2, ("done", "failed"))
    assert t["state"] == "done" and t["done"] == 4

    # --- 仅下载选中的章节 ---
    s = sources[0]
    offers = engine.search_source(s, "星海", opts={})
    detail = engine.fetch_book_detail(s, offers[0], opts={})
    tid5 = rt.mgr.create_task(detail, s, [detail.chapters[2], detail.chapters[3]], "txt")
    t = wait_state(rt.db, tid5, ("done", "failed"))
    assert t["state"] == "done" and t["total"] == 2 and t["done"] == 2
    text = Path(t["output_path"]).read_text(encoding="utf-8-sig")
    assert "第三章 漂流瓶" in text and "第四章 星图" in text and "第一章 潮声" not in text


def test_remove_task_keeps_shelf_and_selected_chapters(sources, rt):
    tid, _ = start_book(sources, "demo-json", "星海", "txt", rt)
    t = wait_state(rt.db, tid, ("done", "failed"))
    assert t["state"] == "done"
    assert rt.mgr.remove(tid) is True
    assert rt.db.get_task(tid) is None
    assert len(rt.db.list_shelf()) == 1     # 移除队列记录不影响书架


def test_stale_running_task_recovered_on_startup(sources, rt):
    tid, _ = start_book(sources, "demo-json", "星海", "txt", rt)
    wait_state(rt.db, tid, ("done",))
    # 人为把任务改成 running（模拟上次退出时中断），recover_tasks 应改为 paused 并给出提示
    rt.db.update_task(tid, state="running", done=2)
    rt.db.recover_tasks()
    t = rt.db.get_task(tid)
    assert t["state"] == "paused" and "中断" in t["error"]


# ---------------------------------------------------------------------------
# 多线程下载（chapter_workers > 1）
# ---------------------------------------------------------------------------

def _slow_fetch(monkeypatch, delay: float, tracker: dict | None = None):
    orig = engine.fetch_chapter_content

    def slow(*a, **k):
        if tracker is not None:
            with tracker["lock"]:
                tracker["now"] += 1
                tracker["calls"] += 1
                tracker["max"] = max(tracker["max"], tracker["now"])
        try:
            time.sleep(delay)
            if tracker is not None and tracker.get("fail"):
                from ebook_downloader.core.errors import FetchError
                raise FetchError("模拟断网", kind="network", retryable=True)
            return orig(*a, **k)
        finally:
            if tracker is not None:
                with tracker["lock"]:
                    tracker["now"] -= 1

    monkeypatch.setattr(engine, "fetch_chapter_content", slow)


def test_multithread_chapter_download(sources, rt, monkeypatch):
    st.set_value(rt.settings, "chapter_workers", 4)
    tracker = {"lock": threading.Lock(), "now": 0, "max": 0, "calls": 0}
    _slow_fetch(monkeypatch, 0.15, tracker)

    tid, d = start_book(sources, "demo-json", "星海", "txt", rt)   # 6 章
    assert len(d.chapters) == 6
    t = wait_state(rt.db, tid, ("done", "failed"))
    assert t["state"] == "done", t.get("error")
    assert t["done"] == 6 and t["total"] == 6 and t["failed"] == 0
    # 真正并发：同时至少 2 个线程在抓章节，且不超过设定的 4 个
    assert 2 <= tracker["max"] <= 4, tracker
    assert tracker["calls"] == 6
    # 章节顺序在最终文件里保持不变（按 idx 组装，而不是按完成先后）
    text = Path(t["output_path"]).read_text(encoding="utf-8-sig")
    titles = ["第一章 潮声", "第二章", "第三章", "第四章", "第五章", "第六章 归港"]
    pos = [text.find(x) for x in titles]
    assert all(p >= 0 for p in pos), pos
    assert pos == sorted(pos), pos
    logs = "\n".join(rt.mgr.get_logs(tid))
    assert "多线程下载已启用" in logs and "4 个线程" in logs


def test_multithread_retry_keeps_counters(sources, rt, monkeypatch):
    """多线程下的自动重试：失败一次后重试成功，最终计数/文件正确，日志有重试记录。"""
    st.set_value(rt.settings, "chapter_workers", 3)
    st.set_value(rt.settings, "retry_backoff", 0.05)

    calls = {}
    lock = threading.Lock()
    orig = engine.fetch_chapter_content

    def flaky(source, url, **k):
        with lock:
            calls[url] = calls.get(url, 0) + 1
            n = calls[url]
        if n == 1:
            raise FetchError("模拟超时", kind="timeout", retryable=True)
        return orig(source, url, **k)

    monkeypatch.setattr(engine, "fetch_chapter_content", flaky)
    tid, _ = start_book(sources, "demo-json", "星海", "txt", rt)
    t = wait_state(rt.db, tid, ("done", "failed"))
    assert t["state"] == "done", t.get("error")
    assert t["done"] == 6 and t["failed"] == 0
    chs = {c["idx"]: c for c in rt.db.list_chapters(tid)}
    for i in range(6):
        assert chs[i]["state"] == "ok" and chs[i]["tries"] == 2, chs[i]
    logs = "\n".join(rt.mgr.get_logs(tid))
    assert logs.count("重试成功") == 6


def test_multithread_pause_resume_and_cancel(sources, rt, monkeypatch):
    st.set_value(rt.settings, "chapter_workers", 2)
    _slow_fetch(monkeypatch, 0.3)

    # --- 暂停 / 继续 ---
    tid, d = start_book(sources, "demo-json", "星海", "txt", rt)   # 6 章
    end = time.monotonic() + 10
    while rt.db.get_task(tid)["done"] < 1 and time.monotonic() < end:
        time.sleep(0.02)
    assert rt.mgr.pause(tid) is True
    t = wait_state(rt.db, tid, ("paused", "done", "failed"))
    assert t["state"] == "paused", t["state"]
    assert 1 <= t["done"] < 6 and t["failed"] == 0
    # 中断的章节保持 pending，可继续
    pending = rt.db.list_chapters(tid, states=("pending",))
    assert len(pending) == 6 - t["done"]
    assert rt.mgr.resume(tid) is True
    t = wait_state(rt.db, tid, ("done", "failed"))
    assert t["state"] == "done" and t["done"] == 6
    assert Path(t["output_path"]).exists()

    # --- 取消 / 继续 ---
    tid2, _ = start_book(sources, "demo-json", "星海", "txt", rt)
    end = time.monotonic() + 10
    while rt.db.get_task(tid2)["done"] < 1 and time.monotonic() < end:
        time.sleep(0.02)
    assert rt.mgr.cancel(tid2) is True
    t = wait_state(rt.db, tid2, ("cancelled", "done", "failed"))
    assert t["state"] == "cancelled"
    assert t["done"] < 6
    pending = rt.db.list_chapters(tid2, states=("pending",))
    assert len(pending) >= 1
    assert rt.mgr.resume(tid2) is True
    t = wait_state(rt.db, tid2, ("done", "failed"))
    assert t["state"] == "done" and t["done"] == 6


def test_multithread_consecutive_failures_abort(sources, rt, monkeypatch):
    """多线程下连续 5 章网络级失败仍会中止任务并给出提示。"""
    st.set_value(rt.settings, "chapter_workers", 4)
    st.set_value(rt.settings, "max_retries", 0)
    tracker = {"lock": threading.Lock(), "now": 0, "max": 0, "calls": 0, "fail": True}
    _slow_fetch(monkeypatch, 0.02, tracker)

    tid, _ = start_book(sources, "demo-json", "星海", "txt", rt)   # 6 章
    t = wait_state(rt.db, tid, ("done", "failed"))
    assert t["state"] == "failed"
    assert "连续" in (t["error"] or "") and "失败" in (t["error"] or "")
    assert t["failed"] >= 5 and not t.get("output_path")
    assert rt.db.list_shelf() == []