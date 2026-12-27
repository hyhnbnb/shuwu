"""SQLite 存储：书源、书架、下载任务与章节、键值设置。每个线程使用独立连接（WAL 模式）。"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
  id TEXT PRIMARY KEY,
  name TEXT,
  enabled INTEGER DEFAULT 1,
  version TEXT,
  group_name TEXT,
  spec TEXT NOT NULL,
  created_at TEXT,
  updated_at TEXT,
  last_test_at TEXT,
  last_test_ok INTEGER,
  last_test_msg TEXT,
  last_test_ms INTEGER
);
CREATE TABLE IF NOT EXISTS shelf (
  id TEXT PRIMARY KEY,
  source_id TEXT,
  source_name TEXT,
  book_url TEXT,
  title TEXT,
  author TEXT,
  cover_url TEXT,
  intro TEXT,
  file_path TEXT,
  file_format TEXT,
  file_size INTEGER DEFAULT 0,
  chapter_count INTEGER DEFAULT 0,
  word_count INTEGER DEFAULT 0,
  added_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  source_id TEXT,
  source_name TEXT,
  book_url TEXT,
  title TEXT,
  author TEXT,
  cover_url TEXT,
  intro TEXT,
  fmt TEXT DEFAULT 'txt',
  state TEXT DEFAULT 'queued',
  total INTEGER DEFAULT 0,
  done INTEGER DEFAULT 0,
  failed INTEGER DEFAULT 0,
  skipped INTEGER DEFAULT 0,
  error TEXT,
  output_path TEXT,
  file_size INTEGER DEFAULT 0,
  created_at TEXT,
  updated_at TEXT,
  started_at TEXT,
  options TEXT
);
CREATE TABLE IF NOT EXISTS task_chapters (
  task_id TEXT,
  idx INTEGER,
  title TEXT,
  url TEXT,
  state TEXT DEFAULT 'pending',
  error TEXT,
  tries INTEGER DEFAULT 0,
  content TEXT,
  PRIMARY KEY (task_id, idx)
);
CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state);
CREATE INDEX IF NOT EXISTS idx_chapters_task ON task_chapters(task_id, state);
"""

_TASK_FIELDS = {"state", "done", "failed", "skipped", "error", "output_path", "file_size",
                "updated_at", "started_at", "total"}
_CHAPTER_FIELDS = {"state", "error", "tries", "content"}
_SHELF_FIELDS = {"source_id", "source_name", "book_url", "title", "author", "cover_url", "intro",
                 "file_path", "file_format", "file_size", "chapter_count", "word_count",
                 "added_at", "updated_at"}


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Database:
    def __init__(self, path: str):
        self.path = str(path)
        self._local = threading.local()
        self._init_schema()

    # ---- 连接 ----
    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=20)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=10000")
            c.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = c
        return c

    def _init_schema(self) -> None:
        c = self._conn()
        c.executescript(SCHEMA)
        c.commit()

    def _exec(self, sql: str, params=()) -> sqlite3.Cursor:
        c = self._conn()
        cur = c.execute(sql, params)
        c.commit()
        return cur

    def _q(self, sql: str, params=()) -> list[dict]:
        rows = self._conn().execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def _q1(self, sql: str, params=()):
        row = self._conn().execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def relocate_paths(self, old_dir: str, new_dir: str) -> int:
        """把书架 / 任务中指向 old_dir 下的文件路径前缀替换为 new_dir（返回更新条数）。"""
        import os as _os

        old_n = _os.path.normcase(_os.path.normpath(str(old_dir)))
        prefix = old_n + _os.sep
        updated = 0
        with self._conn() as c:
            for table, col in (("shelf", "file_path"), ("tasks", "output_path")):
                rows = c.execute(f"SELECT id, {col} FROM {table}").fetchall()
                for r in rows:
                    p = r[1] or ""
                    pn = _os.path.normcase(_os.path.normpath(p))
                    if p and (pn == old_n or pn.startswith(prefix)):
                        rel = _os.path.relpath(p, old_dir)
                        np = _os.path.join(str(new_dir), rel)
                        c.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (np, r[0]))
                        updated += 1
        return updated

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            try:
                c.close()
            except Exception:
                pass
            self._local.conn = None

    # ---- 键值 ----
    def kv_get(self, key: str, default=None):
        row = self._q1("SELECT value FROM kv WHERE key=?", (key,))
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default

    def kv_set(self, key: str, value) -> None:
        self._exec("INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, json.dumps(value, ensure_ascii=False)))

    # ---- 书源 ----
    def _source_row(self, row: dict | None) -> dict | None:
        if not row:
            return None
        try:
            row["spec"] = json.loads(row["spec"])
        except Exception:
            row["spec"] = {}
        row["enabled"] = bool(row.get("enabled"))
        row["group"] = row.get("group_name") or ""
        if row.get("last_test_ok") is not None:
            row["last_test_ok"] = bool(row["last_test_ok"])
        return row

    def list_sources(self) -> list[dict]:
        rows = self._q("SELECT * FROM sources ORDER BY rowid ASC")
        return [self._source_row(r) for r in rows]

    def list_sources_brief(self) -> list[dict]:
        """书源列表的轻量版本（不解析 spec JSON）：id / 名称 / 启用 / 版本 / 分组 / 测试状态 / baseUrl。

        书源上千个时（如导入了书源仓库合集），完整 list_sources() 逐个 json.loads 会很慢；
        列表展示、筛选、批量操作只需要这些列。
        """
        rows = self._q(
            "SELECT id, name, enabled, version, group_name, last_test_at, last_test_ok, last_test_msg,"
            " last_test_ms, CASE WHEN json_valid(spec) THEN json_extract(spec, '$.baseUrl') END AS base_url"
            " FROM sources ORDER BY rowid ASC")
        for r in rows:
            r["enabled"] = bool(r.get("enabled"))
            r["group"] = r.get("group_name") or ""
            if r.get("last_test_ok") is not None:
                r["last_test_ok"] = bool(r["last_test_ok"])
        return rows

    def list_enabled_specs(self) -> list[dict]:
        """只取已启用书源的 spec（搜索时用，避免加载全部书源）。"""
        out: list[dict] = []
        for r in self._q("SELECT spec FROM sources WHERE enabled=1 ORDER BY rowid ASC"):
            try:
                out.append(json.loads(r["spec"]))
            except Exception:
                pass
        return out

    def count_sources(self) -> tuple[int, int]:
        """(书源总数, 已启用数)。"""
        row = self._q1("SELECT COUNT(*) AS n, COALESCE(SUM(enabled), 0) AS en FROM sources") or {}
        return int(row.get("n") or 0), int(row.get("en") or 0)

    def get_source(self, sid: str) -> dict | None:
        return self._source_row(self._q1("SELECT * FROM sources WHERE id=?", (sid,)))

    def upsert_source(self, spec: dict, *, enabled: bool | None = None, keep_test: bool = True) -> None:
        sid = spec["id"]
        en = bool(spec.get("enabled", True)) if enabled is None else bool(enabled)
        spec = dict(spec)
        spec["enabled"] = en
        now = now_str()
        old = self._q1("SELECT id, created_at, last_test_at, last_test_ok, last_test_msg, last_test_ms FROM sources WHERE id=?", (sid,))
        if old:
            if keep_test:
                self._exec(
                    "UPDATE sources SET name=?, enabled=?, version=?, group_name=?, spec=?, updated_at=? WHERE id=?",
                    (spec.get("name", ""), int(en), spec.get("version", ""), spec.get("group", ""),
                     json.dumps(spec, ensure_ascii=False), now, sid))
            else:
                self._exec(
                    "UPDATE sources SET name=?, enabled=?, version=?, group_name=?, spec=?, updated_at=?,"
                    " last_test_at=NULL, last_test_ok=NULL, last_test_msg=NULL, last_test_ms=NULL WHERE id=?",
                    (spec.get("name", ""), int(en), spec.get("version", ""), spec.get("group", ""),
                     json.dumps(spec, ensure_ascii=False), now, sid))
        else:
            self._exec(
                "INSERT INTO sources(id, name, enabled, version, group_name, spec, created_at, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (sid, spec.get("name", ""), int(en), spec.get("version", ""), spec.get("group", ""),
                 json.dumps(spec, ensure_ascii=False), now, now))

    def set_source_enabled(self, sid: str, enabled: bool) -> None:
        row = self.get_source(sid)
        if not row:
            return
        spec = row["spec"]
        spec["enabled"] = bool(enabled)
        self._exec("UPDATE sources SET enabled=?, spec=?, updated_at=? WHERE id=?",
                   (int(bool(enabled)), json.dumps(spec, ensure_ascii=False), now_str(), sid))

    def seed_source_pack(self, specs: list[dict], enabled_urls: set[str] | None = None) -> tuple[int, int]:
        """批量导入书源包（已存在同 id 的跳过）。

        enabled_urls: 需要默认启用的书源 baseUrl 集合（小写、去尾斜杠）。
        返回 (新增数量, 其中启用数量)。
        """
        con = self._conn()
        cur = con.cursor()
        now = now_str()
        added = enabled_n = 0
        want = {str(u).lower().rstrip("/") for u in (enabled_urls or [])}
        for spec in specs or []:
            sid = str(spec.get("id") or "")
            if not sid:
                continue
            if cur.execute("SELECT 1 FROM sources WHERE id=?", (sid,)).fetchone():
                continue
            base = str(spec.get("baseUrl") or "").lower().rstrip("/")
            en = bool(want) and base in want
            sp = dict(spec)
            sp["enabled"] = en
            cur.execute(
                "INSERT INTO sources(id, name, enabled, version, group_name, spec, created_at, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (sid, sp.get("name", ""), int(en), sp.get("version", "") or "", sp.get("group", "") or "",
                 json.dumps(sp, ensure_ascii=False), now, now))
            added += 1
            enabled_n += int(en)
        con.commit()
        return added, enabled_n

    def set_sources_enabled(self, sids: list[str], enabled: bool) -> int:
        """批量启用 / 停用书源（单事务）。返回实际更新的数量。"""
        sids = [s for s in (sids or []) if s]
        if not sids:
            return 0
        con = self._conn()
        cur = con.cursor()
        now = now_str()
        n = 0
        for sid in sids:
            row = cur.execute("SELECT spec FROM sources WHERE id=?", (sid,)).fetchone()
            if row is None:
                continue
            try:
                spec = json.loads(row[0] or "{}")
            except Exception:
                spec = {}
            spec["enabled"] = bool(enabled)
            cur.execute("UPDATE sources SET enabled=?, spec=?, updated_at=? WHERE id=?",
                        (int(bool(enabled)), json.dumps(spec, ensure_ascii=False), now, sid))
            n += 1
        con.commit()
        return n

    def delete_sources(self, sids: list[str]) -> int:
        sids = [s for s in (sids or []) if s]
        if not sids:
            return 0
        con = self._conn()
        cur = con.cursor()
        cur.executemany("DELETE FROM sources WHERE id=?", [(s,) for s in sids])
        con.commit()
        return cur.rowcount

    def delete_source(self, sid: str) -> None:
        self._exec("DELETE FROM sources WHERE id=?", (sid,))

    def record_source_test(self, sid: str, ok: bool, msg: str, ms: int) -> None:
        self._exec("UPDATE sources SET last_test_at=?, last_test_ok=?, last_test_msg=?, last_test_ms=? WHERE id=?",
                   (now_str(), int(bool(ok)), (msg or "")[:400], int(ms), sid))

    # ---- 书架 ----
    def list_shelf(self) -> list[dict]:
        return self._q("SELECT * FROM shelf ORDER BY updated_at DESC, rowid DESC")

    def get_shelf(self, item_id: str) -> dict | None:
        return self._q1("SELECT * FROM shelf WHERE id=?", (item_id,))

    def upsert_shelf(self, entry: dict) -> None:
        e = {k: entry.get(k) for k in _SHELF_FIELDS}
        e["id"] = entry["id"]
        cols = ["id"] + list(_SHELF_FIELDS)
        vals = [e["id"]] + [e[k] for k in _SHELF_FIELDS]
        updates = ", ".join(f"{k}=excluded.{k}" for k in _SHELF_FIELDS)
        self._exec(f"INSERT INTO shelf({', '.join(cols)}) VALUES({', '.join('?' for _ in cols)})"
                   f" ON CONFLICT(id) DO UPDATE SET {updates}", vals)

    def delete_shelf(self, item_id: str) -> None:
        self._exec("DELETE FROM shelf WHERE id=?", (item_id,))

    # ---- 任务 ----
    def create_task(self, task: dict, chapters: list[dict]) -> None:
        now = now_str()
        t = {
            "id": task["id"], "source_id": task.get("source_id", ""), "source_name": task.get("source_name", ""),
            "book_url": task.get("book_url", ""), "title": task.get("title", ""), "author": task.get("author", ""),
            "cover_url": task.get("cover_url", ""), "intro": task.get("intro", ""), "fmt": task.get("fmt", "txt"),
            "state": "queued", "total": len(chapters), "done": 0, "failed": 0, "skipped": 0, "error": None,
            "output_path": None, "file_size": 0, "created_at": now, "updated_at": now, "started_at": None,
            "options": json.dumps(task.get("options") or {}, ensure_ascii=False),
        }
        c = self._conn()
        try:
            c.execute(
                "INSERT INTO tasks(id, source_id, source_name, book_url, title, author, cover_url, intro, fmt, state,"
                " total, done, failed, skipped, error, output_path, file_size, created_at, updated_at, started_at, options)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (t["id"], t["source_id"], t["source_name"], t["book_url"], t["title"], t["author"], t["cover_url"],
                 t["intro"], t["fmt"], t["state"], t["total"], t["done"], t["failed"], t["skipped"], t["error"],
                 t["output_path"], t["file_size"], t["created_at"], t["updated_at"], t["started_at"], t["options"]))
            c.executemany(
                "INSERT INTO task_chapters(task_id, idx, title, url, state, error, tries, content) VALUES(?,?,?,?,?,?,?,?)",
                [(task["id"], ch.get("idx", i), ch.get("title", ""), ch.get("url", ""), "pending", None, 0, None)
                 for i, ch in enumerate(chapters)])
            c.commit()
        except Exception:
            c.rollback()
            raise

    def _task_row(self, row: dict | None) -> dict | None:
        if not row:
            return None
        try:
            row["options"] = json.loads(row.get("options") or "{}")
        except Exception:
            row["options"] = {}
        return row

    def list_tasks(self) -> list[dict]:
        return [self._task_row(r) for r in self._q("SELECT * FROM tasks ORDER BY created_at DESC, rowid DESC")]

    def get_task(self, tid: str) -> dict | None:
        return self._task_row(self._q1("SELECT * FROM tasks WHERE id=?", (tid,)))

    def update_task(self, tid: str, **fields) -> None:
        if "updated_at" not in fields:
            fields["updated_at"] = now_str()
        sets, vals = [], []
        for k, v in fields.items():
            if k not in _TASK_FIELDS:
                continue
            sets.append(f"{k}=?")
            vals.append(v)
        if not sets:
            return
        vals.append(tid)
        self._exec(f"UPDATE tasks SET {', '.join(sets)} WHERE id=?", vals)

    def delete_task(self, tid: str) -> None:
        c = self._conn()
        try:
            c.execute("DELETE FROM task_chapters WHERE task_id=?", (tid,))
            c.execute("DELETE FROM tasks WHERE id=?", (tid,))
            c.commit()
        except Exception:
            c.rollback()
            raise

    def list_chapters(self, tid: str, states: tuple | None = None, with_content: bool = False) -> list[dict]:
        cols = "task_id, idx, title, url, state, error, tries" + (", content" if with_content else "")
        sql = f"SELECT {cols} FROM task_chapters WHERE task_id=?"
        params: list = [tid]
        if states:
            sql += f" AND state IN ({','.join('?' for _ in states)})"
            params += list(states)
        sql += " ORDER BY idx ASC"
        return self._q(sql, params)

    def get_chapter(self, tid: str, idx: int, with_content: bool = False) -> dict | None:
        cols = "task_id, idx, title, url, state, error, tries" + (", content" if with_content else "")
        return self._q1(f"SELECT {cols} FROM task_chapters WHERE task_id=? AND idx=?", (tid, idx))

    def update_chapter(self, tid: str, idx: int, **fields) -> None:
        sets, vals = [], []
        for k, v in fields.items():
            if k not in _CHAPTER_FIELDS:
                continue
            sets.append(f"{k}=?")
            vals.append(v)
        if not sets:
            return
        vals += [tid, idx]
        self._exec(f"UPDATE task_chapters SET {', '.join(sets)} WHERE task_id=? AND idx=?", vals)

    def set_chapters_state(self, tid: str, from_states: tuple, to_state: str, *, clear_error: bool = False,
                           clear_tries: bool = False) -> int:
        sql = "UPDATE task_chapters SET state=?"
        params: list = [to_state]
        if clear_error:
            sql += ", error=NULL"
        if clear_tries:
            sql += ", tries=0"
        sql += f" WHERE task_id=? AND state IN ({','.join('?' for _ in from_states)})"
        params += [tid, *from_states]
        cur = self._exec(sql, params)
        return cur.rowcount

    def clear_task_contents(self, tid: str) -> None:
        self._exec("UPDATE task_chapters SET content=NULL WHERE task_id=?", (tid,))

    def chapter_counts(self, tid: str) -> dict:
        rows = self._q("SELECT state, COUNT(*) AS n FROM task_chapters WHERE task_id=? GROUP BY state", (tid,))
        return {r["state"]: r["n"] for r in rows}

    def recover_tasks(self) -> None:
        """应用重启后修正中断的任务状态。"""
        self._exec("UPDATE tasks SET state='paused', error='应用上次退出时任务被中断，可点击「继续」恢复下载' WHERE state IN ('running','pausing')")
        self._exec("UPDATE tasks SET state='cancelled' WHERE state='cancelling'")