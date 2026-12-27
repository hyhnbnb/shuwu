"""下载队列：后台调度、章节抓取与重试、暂停/继续/取消、失败重试/跳过、组装 TXT/EPUB 并入书架。"""

from __future__ import annotations

import hashlib
import os
import threading
import time
import uuid
from collections import defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from . import ebook, engine, net
from . import settings as settings_mod
from .db import now_str
from .errors import AppError, friendly_error

ACTIVE_STATES = ("queued", "running", "pausing", "cancelling")
BUSY_STATES = ("running", "pausing", "cancelling")
SETTLED_STATES = ("paused", "failed", "cancelled", "done")


def shelf_id_for(source_id: str, book_url: str) -> str:
    return hashlib.sha1(f"{source_id}|{book_url}".encode("utf-8")).hexdigest()[:16]


class TaskControl:
    __slots__ = ("pause", "cancel")

    def __init__(self):
        self.pause = threading.Event()
        self.cancel = threading.Event()


class _AnyEvent:
    """把多个停止信号合成一个 cancel 事件（只要任意一个被 set 就算已取消），供网络层复用。"""

    __slots__ = ("_events",)

    def __init__(self, *events):
        self._events = events

    def is_set(self) -> bool:
        return any(e.is_set() for e in self._events)


class DownloadManager:
    def __init__(self, db, settings, events_put=None):
        self.db = db
        self.settings = settings
        self.events_put = events_put or (lambda ev: None)
        self._cond = threading.Condition(threading.RLock())
        self._queue: deque[str] = deque()
        self._active: dict[str, TaskControl] = {}
        self._logs: dict[str, deque] = defaultdict(lambda: deque(maxlen=500))
        self._log_lock = threading.Lock()
        self._shutdown = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="shuwu-dl-scheduler", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------ 事件与日志
    def _emit(self, **ev):
        try:
            self.events_put(ev)
        except Exception:
            pass

    def log(self, tid: str, msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        with self._log_lock:
            self._logs[tid].append(line)
        self._emit(type="task_log", task_id=tid, line=line)

    def get_logs(self, tid: str) -> list[str]:
        with self._log_lock:
            return list(self._logs.get(tid, []))

    # ------------------------------------------------------------------ 创建任务
    def create_task(self, detail: engine.BookDetail, source: dict, chapters: list[engine.Chapter],
                    fmt: str = "txt") -> str:
        if not chapters:
            raise AppError("没有选择任何章节")
        fmt = "epub" if str(fmt).lower() == "epub" else "txt"
        tid = uuid.uuid4().hex[:12]
        rows = [{"idx": i, "title": c.title, "url": c.url} for i, c in enumerate(chapters)]
        task = {
            "id": tid, "source_id": detail.source_id, "source_name": detail.source_name or source.get("name", ""),
            "book_url": detail.book_url, "title": detail.name, "author": detail.author,
            "cover_url": detail.cover_url, "intro": detail.intro, "fmt": fmt,
            "options": {"single": bool(detail.single), "source": source},
        }
        self.db.create_task(task, rows)
        self.log(tid, f"已加入下载队列：《{detail.name}》，共 {len(rows)} 章 · {fmt.upper()}")
        self._emit(type="task_update", task_id=tid, created=True)
        self.enqueue(tid)
        return tid

    # ------------------------------------------------------------------ 队列控制
    def _max_parallel(self) -> int:
        try:
            return max(1, int(settings_mod.get(self.settings, "max_parallel_tasks")))
        except Exception:
            return 1

    def _chapter_workers(self) -> int:
        """单个任务同时下载的章节线程数（设置项 chapter_workers）。"""
        try:
            return max(1, int(settings_mod.get(self.settings, "chapter_workers")))
        except Exception:
            return 4

    def enqueue(self, tid: str) -> None:
        with self._cond:
            if tid in self._active or tid in self._queue:
                return
            t = self.db.get_task(tid)
            if not t or t["state"] != "queued":
                return
            self._queue.append(tid)
            self._cond.notify_all()

    def _loop(self) -> None:
        while not self._shutdown.is_set():
            with self._cond:
                while not self._shutdown.is_set():
                    if self._queue and len(self._active) < self._max_parallel():
                        break
                    self._cond.wait(0.4)
                if self._shutdown.is_set():
                    break
                tid = self._queue.popleft()
                if tid in self._active:
                    continue
                t = self.db.get_task(tid)
                if not t or t["state"] != "queued":
                    continue
                ctl = TaskControl()
                self._active[tid] = ctl
                try:
                    self.db.update_task(tid, state="running", error=None,
                                        started_at=t.get("started_at") or now_str())
                except Exception:
                    self._active.pop(tid, None)
                    continue
            threading.Thread(target=self._run, args=(tid, ctl), name=f"shuwu-dl-{tid}", daemon=True).start()

    def pause(self, tid: str) -> bool:
        t = self.db.get_task(tid)
        if not t:
            return False
        with self._cond:
            ctl = self._active.get(tid)
        if ctl is not None:
            ctl.pause.set()
            self.db.update_task(tid, state="pausing")
            self.log(tid, "正在暂停（等待当前章节完成）…")
            self._emit(type="task_update", task_id=tid)
            return True
        if t["state"] == "queued":
            with self._cond:
                try:
                    self._queue.remove(tid)
                except ValueError:
                    pass
            self.db.update_task(tid, state="paused")
            self._emit(type="task_update", task_id=tid)
            return True
        return False

    def cancel(self, tid: str) -> bool:
        t = self.db.get_task(tid)
        if not t:
            return False
        with self._cond:
            ctl = self._active.get(tid)
        if ctl is not None:
            ctl.cancel.set()
            self.db.update_task(tid, state="cancelling")
            self.log(tid, "正在取消（等待当前请求结束）…")
            self._emit(type="task_update", task_id=tid)
            return True
        if t["state"] in ("queued", "paused", "failed"):
            with self._cond:
                try:
                    self._queue.remove(tid)
                except ValueError:
                    pass
            self.db.update_task(tid, state="cancelled", error=None)
            self._emit(type="task_update", task_id=tid)
            return True
        return False

    def resume(self, tid: str) -> bool:
        t = self.db.get_task(tid)
        if not t:
            return False
        with self._cond:
            if tid in self._active:
                return False
        if t["state"] not in ("paused", "cancelled", "failed"):
            return False
        self.db.update_task(tid, state="queued", error=None)
        self._emit(type="task_update", task_id=tid)
        self.enqueue(tid)
        return True

    def retry_failed(self, tid: str) -> int:
        t = self.db.get_task(tid)
        if not t:
            return 0
        with self._cond:
            if tid in self._active:
                return 0
        if t["state"] in ("running", "pausing", "cancelling", "queued"):
            return 0
        n = self.db.set_chapters_state(tid, ("failed",), "pending", clear_error=True, clear_tries=True)
        counts = self.db.chapter_counts(tid)
        self.db.update_task(tid, state="queued", error=None, failed=0, done=counts.get("ok", 0),
                            skipped=counts.get("skipped", 0))
        self.log(tid, f"已把 {n} 个失败章节重新加入队列，开始重试")
        self._emit(type="task_update", task_id=tid)
        self.enqueue(tid)
        return n

    def skip_failed(self, tid: str) -> int:
        t = self.db.get_task(tid)
        if not t:
            return 0
        with self._cond:
            if tid in self._active:
                return 0
        if t["state"] in ("running", "pausing", "cancelling", "queued", "done"):
            return 0
        n = self.db.set_chapters_state(tid, ("failed",), "skipped")
        counts = self.db.chapter_counts(tid)
        self.db.update_task(tid, state="queued", error=None, failed=0, done=counts.get("ok", 0),
                            skipped=counts.get("skipped", 0))
        self.log(tid, f"已跳过 {n} 个失败章节，继续生成电子书")
        self._emit(type="task_update", task_id=tid)
        self.enqueue(tid)
        return n

    def remove(self, tid: str) -> bool:
        with self._cond:
            if tid in self._active:
                return False
            try:
                self._queue.remove(tid)
            except ValueError:
                pass
        self.db.delete_task(tid)
        with self._log_lock:
            self._logs.pop(tid, None)
        self._emit(type="task_removed", task_id=tid)
        return True

    def is_active(self, tid: str) -> bool:
        with self._cond:
            return tid in self._active

    def active_count(self) -> int:
        with self._cond:
            return len(self._active)

    def queued_count(self) -> int:
        with self._cond:
            return len(self._queue)

    def startup_recover(self) -> None:
        self.db.recover_tasks()
        try:
            auto = bool(settings_mod.get(self.settings, "auto_resume"))
        except Exception:
            auto = True
        if auto:
            for t in self.db.list_tasks():
                if t["state"] == "queued":
                    self.enqueue(t["id"])

    def shutdown(self) -> None:
        self._shutdown.set()
        with self._cond:
            for ctl in self._active.values():
                ctl.pause.set()
            self._cond.notify_all()
        self._thread.join(timeout=1.0)

    # ------------------------------------------------------------------ 任务执行
    @staticmethod
    def _sleep_cancel(secs: float, ctl: TaskControl, stop: threading.Event | None = None) -> bool:
        end = time.monotonic() + max(0.0, secs)
        while time.monotonic() < end:
            if ctl.cancel.is_set() or ctl.pause.is_set() or (stop is not None and stop.is_set()):
                return True
            time.sleep(0.05)
        return ctl.cancel.is_set() or ctl.pause.is_set() or (stop is not None and stop.is_set())

    # ------------------------------------------------------------------ 单章抓取（可在线程池中并发执行）
    def _fetch_one(self, tid: str, ch: dict, source: dict, detail: engine.BookDetail,
                   offer: engine.Offer, opts: dict, max_retries: int, ctl: TaskControl,
                   stop: threading.Event) -> tuple:
        """下载单个章节（含失败重试 / 指数退避）。

        返回 (status, payload, tries, attempts_here, kind)：
          - "ok"          payload=正文
          - "failed"      payload=错误提示；kind 为错误分类（timeout/network/http/empty…）
          - "interrupted" 被暂停 / 取消 / 中止打断，章节保持 pending 供下次继续
        只读写本线程独立的 SQLite 连接；计数器与任务状态的更新由调度线程统一处理。
        """
        if stop is None:
            stop = threading.Event()
        net_cancel = _AnyEvent(ctl.cancel, stop)   # 取消或中止时立刻打断在途请求（暂停只等当前请求结束）
        idx = ch["idx"]
        title = ch["title"] or ""
        tries = int(ch.get("tries") or 0)
        attempts_here = 0
        while True:
            if ctl.cancel.is_set() or ctl.pause.is_set() or stop.is_set():
                return ("interrupted", None, tries, attempts_here, "")
            tries += 1
            attempts_here += 1
            try:
                cctx = engine._chapter_ctx(detail, offer, engine.Chapter(idx, title, ch["url"]))
                content = engine.fetch_chapter_content(source, ch["url"], opts=opts,
                                                       cancel=net_cancel, ctx=cctx)
                last_exc = None
            except Exception as e:
                content = None
                last_exc = e
                msg = friendly_error(e)
                kind = str(getattr(e, "kind", "") or "")
                if kind == "cancelled":
                    return ("interrupted", None, tries, attempts_here, kind)
                self.db.update_chapter(tid, idx, tries=tries, error=msg)
                if ctl.cancel.is_set() or ctl.pause.is_set() or stop.is_set():
                    return ("interrupted", None, tries, attempts_here, kind)
                if tries >= 1 + max_retries:
                    return ("failed", msg, tries, attempts_here, kind or "empty")
                wait = min(8.0, opts["retry_backoff"] * (2 ** (tries - 1)))
                self.log(tid, f"第 {idx + 1} 章请求失败（第 {tries} 次）：{msg}；{wait:.1f} 秒后重试")
                if self._sleep_cancel(wait, ctl, stop):
                    return ("interrupted", None, tries, attempts_here, kind or "empty")
                continue
            if content is not None and content.strip():
                return ("ok", content, tries, attempts_here, "")
            # 理论上正文为空会抛 ContentEmptyError；这里兜底按「空正文」失败处理
            msg = friendly_error(last_exc) if last_exc is not None else "正文为空"
            kind = str(getattr(last_exc, "kind", "") or "empty") if last_exc is not None else "empty"
            self.db.update_chapter(tid, idx, tries=tries, error=msg)
            if ctl.cancel.is_set() or ctl.pause.is_set() or stop.is_set():
                return ("interrupted", None, tries, attempts_here, kind)
            if tries >= 1 + max_retries:
                return ("failed", msg, tries, attempts_here, kind)
            wait = min(8.0, opts["retry_backoff"] * (2 ** (tries - 1)))
            self.log(tid, f"第 {idx + 1} 章请求失败（第 {tries} 次）：{msg}；{wait:.1f} 秒后重试")
            if self._sleep_cancel(wait, ctl, stop):
                return ("interrupted", None, tries, attempts_here, kind)

    def _accept_result(self, tid: str, ch: dict, result: tuple, ok_n: int, failed_n: int,
                       consec: int) -> tuple[int, int, int, str]:
        """把单章抓取结果写入数据库、更新计数并记日志。返回 (ok_n, failed_n, consec, abort_msg)。"""
        st, payload, tries, attempts_here, kind = result
        abort_msg = ""
        idx = ch["idx"]
        if st == "ok":
            self.db.update_chapter(tid, idx, state="ok", content=payload, error=None, tries=tries)
            ok_n += 1
            consec = 0
            if attempts_here > 1:
                self.log(tid, f"第 {idx + 1} 章重试成功（第 {attempts_here} 次尝试）")
        elif st == "failed":
            self.db.update_chapter(tid, idx, state="failed", content=None, error=payload,
                                   tries=max(1, tries))
            failed_n += 1
            self.log(tid, f"第 {idx + 1} 章《{ch['title']}》下载失败：{payload}（已尝试 {max(1, tries)} 次）")
            if kind in ("timeout", "network", "http", "protocol"):
                consec += 1
            elif kind != "empty":
                consec = 0
            if consec >= 5:
                abort_msg = (f"连续 {consec} 个章节请求失败（最近错误：{payload}），已停止下载；"
                             "请检查网络或书源状态后点击「重试失败章节」")
        # interrupted：保持 pending，不计数
        return ok_n, failed_n, consec, abort_msg

    def _run_pool(self, tid: str, pending: list[dict], source: dict, detail: engine.BookDetail,
                  offer: engine.Offer, opts: dict, max_retries: int, ctl: TaskControl,
                  workers: int, ok_n: int, failed_n: int) -> tuple[int, int, int, str]:
        """多线程下载：最多 workers 个线程同时抓取章节，进度与连续失败判断在调度线程统一汇总。"""
        stop = threading.Event()
        consec = 0
        abort_msg = ""
        it = iter(pending)
        in_flight: dict = {}

        def submit_next() -> bool:
            try:
                ch = next(it)
            except StopIteration:
                return False
            fut = ex.submit(self._fetch_one, tid, ch, source, detail, offer, opts,
                            max_retries, ctl, stop)
            in_flight[fut] = ch
            return True

        def halted() -> bool:
            return ctl.cancel.is_set() or ctl.pause.is_set() or stop.is_set()

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"shuwu-ch-{tid}") as ex:
            for _ in range(workers):
                if not submit_next():
                    break
            while in_flight:
                done, _ = wait(list(in_flight.keys()), return_when=FIRST_COMPLETED)
                for fut in done:
                    ch = in_flight.pop(fut)
                    try:
                        result = fut.result()
                    except Exception as e:   # 兜底：worker 内部已捕获所有异常，正常不会走到这里
                        result = ("failed", friendly_error(e), int(ch.get("tries") or 0) + 1, 1,
                                  str(getattr(e, "kind", "") or "empty"))
                    ok_n, failed_n, consec, msg = self._accept_result(tid, ch, result, ok_n, failed_n, consec)
                    if msg:
                        # 连续失败达到阈值：中止整个任务（停止派发 + 打断在途请求），未开始的章节保持 pending
                        abort_msg = abort_msg or msg
                        stop.set()
                    self.db.update_task(tid, done=ok_n, failed=failed_n)
                    self._emit(type="task_update", task_id=tid)
                if not halted():
                    while len(in_flight) < workers:
                        if not submit_next():
                            break
        return ok_n, failed_n, consec, abort_msg

    def _run(self, tid: str, ctl: TaskControl) -> None:
        final = None
        task = self.db.get_task(tid)
        try:
            if not task:
                return
            source_row = self.db.get_source(task["source_id"])
            source = source_row["spec"] if source_row else None
            if source is None:
                source = (task.get("options") or {}).get("source") or None
            if not isinstance(source, dict):
                source = None
            if source is None:
                raise AppError("书源已被删除，无法继续下载；请重新搜索并下载", kind="config")
            opts = {"proxy": settings_mod.get(self.settings, "proxy") or "",
                    "retry_backoff": float(settings_mod.get(self.settings, "retry_backoff"))}
            max_retries = int(settings_mod.get(self.settings, "max_retries"))
            pending = self.db.list_chapters(tid, states=("pending",))
            counts = self.db.chapter_counts(tid)
            ok_n = counts.get("ok", 0)
            failed_n = counts.get("failed", 0)
            self.log(tid, f"开始下载《{task['title']}》，共 {task['total']} 章（本次待处理 {len(pending)} 章）")
            offer = engine.Offer(source_id=task["source_id"], source_name=task["source_name"] or "",
                                 name=task["title"], author=task["author"] or "",
                                 book_url=task["book_url"], cover_url=task["cover_url"] or "",
                                 intro=task["intro"] or "", extra={"key": ""})
            detail = engine.BookDetail(source_id=task["source_id"], source_name=task["source_name"] or "",
                                       book_url=task["book_url"], name=task["title"],
                                       author=task["author"] or "", cover_url=task["cover_url"] or "",
                                       intro=task["intro"] or "")
            consec = 0
            abort_msg = ""
            if pending:
                workers = min(max(1, self._chapter_workers()), len(pending))
                if workers > 1:
                    self.log(tid, f"多线程下载已启用：本次用 {workers} 个线程并发抓取章节")
                    ok_n, failed_n, consec, abort_msg = self._run_pool(
                        tid, pending, source, detail, offer, opts, max_retries, ctl, workers,
                        ok_n, failed_n)
                else:
                    # 单线程顺序下载（chapter_workers = 1）
                    for ch in pending:
                        if ctl.cancel.is_set() or ctl.pause.is_set():
                            break
                        result = self._fetch_one(tid, ch, source, detail, offer, opts,
                                                 max_retries, ctl, None)
                        if result[0] == "interrupted":
                            break
                        ok_n, failed_n, consec, msg = self._accept_result(
                            tid, ch, result, ok_n, failed_n, consec)
                        if msg:
                            abort_msg = msg
                            break
                        self.db.update_task(tid, done=ok_n, failed=failed_n)
                        self._emit(type="task_update", task_id=tid)

            if ctl.cancel.is_set():
                final = {"state": "cancelled", "done": ok_n, "failed": failed_n}
            elif ctl.pause.is_set():
                final = {"state": "paused", "done": ok_n, "failed": failed_n}
            elif abort_msg:
                final = {"state": "failed", "error": abort_msg, "done": ok_n, "failed": failed_n}
            else:
                counts = self.db.chapter_counts(tid)
                failed_n = counts.get("failed", 0)
                ok_n = counts.get("ok", 0)
                skipped_n = counts.get("skipped", 0)
                if failed_n > 0:
                    final = {"state": "failed", "done": ok_n, "failed": failed_n, "skipped": skipped_n,
                             "error": f"{failed_n} 个章节下载失败，可点击「重试失败章节」或「跳过失败章节完成」"}
                elif ok_n == 0:
                    final = {"state": "failed", "done": 0, "failed": 0,
                             "error": "没有可写入的章节内容，请检查书源规则"}
                else:
                    if skipped_n:
                        self.log(tid, f"已跳过 {skipped_n} 个失败章节，继续生成电子书")
                    self._assemble(tid, source, task, ctl)
                    final = None
        except Exception as e:
            final = {"state": "failed", "error": f"任务异常终止：{friendly_error(e)}"}
            self.log(tid, final["error"])
        finally:
            with self._cond:
                self._active.pop(tid, None)
                self._cond.notify_all()
        if final is not None:
            try:
                self.db.update_task(tid, **final)
                st = final.get("state")
                if st == "paused":
                    self.log(tid, "任务已暂停；点击「继续」可从中断处恢复")
                elif st == "cancelled":
                    self.log(tid, "任务已取消；点击「继续」可从断点恢复")
                elif st == "failed":
                    self.log(tid, final.get("error") or "任务失败")
                self._emit(type="task_update", task_id=tid)
            except Exception:
                pass

    def _assemble(self, tid: str, source: dict, task: dict, ctl: TaskControl) -> None:
        rows = self.db.list_chapters(tid, states=("ok",), with_content=True)
        entries = [((r["title"] or "").strip() or f"第{r['idx'] + 1}章", r["content"] or "")
                   for r in rows if (r["content"] or "").strip()]
        if not entries:
            raise AppError("没有成功下载的章节内容，无法生成电子书")
        fmt = (task.get("fmt") or "txt").lower()
        if fmt not in ("txt", "epub"):
            fmt = "txt"
        meta = {
            "title": task["title"] or "未命名", "author": task.get("author") or "",
            "source_name": task.get("source_name") or "", "intro": task.get("intro") or "",
            "lang": source.get("lang", "zh"), "book_url": task.get("book_url") or "",
            "source_id": task.get("source_id") or "",
        }
        dl_dir = Path(settings_mod.download_dir(self.settings))
        dl_dir.mkdir(parents=True, exist_ok=True)
        sid = shelf_id_for(task["source_id"] or "", task["book_url"] or "")
        existing = self.db.get_shelf(sid)
        path: Path | None = None
        if (existing and existing.get("file_path") and (existing.get("file_format") or "") == fmt):
            old = Path(existing["file_path"])
            if old.parent.exists():
                path = old
        if path is None:
            stem = ebook.sanitize_filename(
                f"{task['title']} - {task['author']}" if task.get("author") else task["title"])
            path = ebook.unique_path(dl_dir, stem, fmt)
        tmp = path.with_name(path.name + ".part")
        try:
            if fmt == "txt":
                stats = ebook.build_txt(meta, entries, tmp)
            else:
                cover_bytes = None
                if task.get("cover_url"):
                    try:
                        cover_bytes = net.fetch_bytes(
                            task["cover_url"], timeout=8.0,
                            proxy=settings_mod.get(self.settings, "proxy") or "", cancel=ctl.cancel)
                    except Exception as e:
                        self.log(tid, f"封面获取失败，将自动生成封面：{friendly_error(e)}")
                stats = ebook.build_epub(meta, entries, tmp, cover_bytes=cover_bytes)
            if not tmp.exists() or tmp.stat().st_size <= 0:
                raise AppError("生成的文件为空")
            os.replace(tmp, path)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
            raise
        # 清理旧路径（例如格式变化或换了下载目录）
        old_path = (existing or {}).get("file_path")
        if old_path and Path(old_path) != path:
            try:
                Path(old_path).unlink(missing_ok=True)
            except Exception:
                pass
        now = now_str()
        self.db.upsert_shelf({
            "id": sid, "source_id": task.get("source_id") or "", "source_name": task.get("source_name") or "",
            "book_url": task.get("book_url") or "", "title": task["title"] or "", "author": task.get("author") or "",
            "cover_url": task.get("cover_url") or "", "intro": task.get("intro") or "", "file_path": str(path),
            "file_format": fmt, "file_size": stats["size"], "chapter_count": stats["chapters"],
            "word_count": stats["word_count"],
            "added_at": (existing or {}).get("added_at") or now, "updated_at": now,
        })
        counts = self.db.chapter_counts(tid)
        self.db.update_task(tid, state="done", output_path=str(path), file_size=stats["size"],
                            done=counts.get("ok", 0), failed=0, skipped=counts.get("skipped", 0), error=None)
        self.db.clear_task_contents(tid)
        kb = stats["size"] / 1024.0
        self.log(tid, f"下载完成：《{task['title']}》已生成 {fmt.upper()}（{stats['chapters']} 章，{kb:.1f} KB）→ {path}")
        self._emit(type="task_update", task_id=tid)
        self._emit(type="task_done", task_id=tid, shelf_id=sid, output_path=str(path))