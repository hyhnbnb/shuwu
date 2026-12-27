"""内置「番茄小说」书源（书源字段 engine = "fanqie"）的正文引擎。

搜索 / 详情 / 目录由 examples/fanqie.json 里的声明式规则走网页公开 JSON 接口完成；
正文必须走番茄 App 网关：匿名设备注册 → 协商内容密钥 → 带签名请求密文 → 本地 AES 解密。
签名与解密实现原样内置在 fanqie_client.py（来源 fanqnovel-downloader，Apache-2.0）。

对外接口：
  is_native(source) -> bool                    书源是否交给本引擎取正文
  fetch_chapter_text(chapter_url, ctx, cancel) 取一章正文并解密成纯文本
  stats() -> str                               设备池概况（调试/说明用）

设备池（devices.json）与内容密钥缓存在数据目录的 fanqie/ 下，跨次启动复用。
"""

from __future__ import annotations

import re
import threading
import time

from . import fanqie_account
from . import fanqie_client as F
from . import paths
from .errors import ContentEmptyError, FetchError

ENGINE_NAME = "fanqie"

_ITEM_RE = re.compile(r"/reader/(\d+)")
_BOOK_QS_RE = re.compile(r"[?&]bookId=(\d+)")
_BOOK_PATH_RE = re.compile(r"/page/(\d+)")

# 单章内部最多换几台设备重试。上游默认 40 次会把一次请求拖得很久；
# 这里压到 6 次，剩余的重试交给下载队列（「章节失败重试次数」+ 退避）。
_MAX_INTERNAL_ATTEMPTS = 6

_lock = threading.RLock()
_pool = None
_pace = None
_next_at = 0.0


def is_native(source: dict | None) -> bool:
    """该书源是否由本内置引擎接管正文抓取。"""
    return str((source or {}).get("engine") or "").strip().lower() == ENGINE_NAME


def _configure_client() -> None:
    """让内置客户端的落盘文件进应用数据目录，而不是包目录或临时目录。"""
    d = paths.fanqie_dir()
    F.QUIET = True
    F.MAX_FETCH_ATTEMPTS = _MAX_INTERNAL_ATTEMPTS
    F.WORK_DIR = str(d)
    F.STORE_DIR = str(d / "store")
    F.POOL_PATH = str(d / "devices.json")
    F.PROFILE = str(d / "profile.json")
    F.log = lambda *_a, **_k: None  # 上游的进度打印改为静默（下载队列有自己的日志）


def _get_pool():
    global _pool, _pace
    if _pool is None:
        _configure_client()
        _pool = F.DevicePool(str(paths.fanqie_dir() / "devices.json"))
        _pace = F.Pace()
    return _pool


def _parse_ids(chapter_url: str, ctx: dict | None) -> tuple[str, str]:
    """从章节地址解析 (book_id, item_id)。章节地址形如 /reader/<itemId>?bookId=<bookId>。"""
    url = str(chapter_url or "")
    m = _ITEM_RE.search(url)
    item_id = m.group(1) if m else ""
    book_id = ""
    m2 = _BOOK_QS_RE.search(url)
    if m2:
        book_id = m2.group(1)
    if not book_id and ctx:
        m3 = _BOOK_PATH_RE.search(str(ctx.get("bookUrl") or ""))
        if m3:
            book_id = m3.group(1)
    if not item_id:
        raise ContentEmptyError(f"番茄正文：无法从章节地址解析出章节 ID（{url[:120]}）")
    if not book_id:
        raise ContentEmptyError(f"番茄正文：无法从章节地址解析出书籍 ID（{url[:120]}）")
    return book_id, item_id


def _wait_turn(cancel: threading.Event | None) -> None:
    """两次正文请求之间按自适应节奏留间隔（可被取消打断）。"""
    while True:
        if cancel is not None and cancel.is_set():
            raise FetchError("已取消", kind="cancelled")
        remain = _next_at - time.monotonic()
        if remain <= 0:
            return
        time.sleep(min(0.1, remain))


def fetch_chapter_text(chapter_url: str, *, ctx: dict | None = None,
                       cancel: threading.Event | None = None) -> str:
    """抓取并解密一章正文，返回按行分段的纯文本。"""
    book_id, item_id = _parse_ids(chapter_url, ctx)
    global _next_at
    with _lock:
        if cancel is not None and cancel.is_set():
            raise FetchError("已取消", kind="cancelled")
        # 已登录番茄账号时，把账号 Cookie 带进 App 网关请求（未登录为空串 → 仍是匿名设备）
        try:
            F.ACCOUNT_COOKIE = fanqie_account.cookie_header()
        except Exception:
            F.ACCOUNT_COOKIE = ""
        pool = _get_pool()
        _wait_turn(cancel)
        try:
            _title, text, dev = F.fetch_one(pool, book_id, item_id, pace=_pace)
            try:
                pool.mark_ok(dev)
            except Exception:
                pass
        except F.FatalError as e:
            _next_at = time.monotonic() + max(0.3, _pace.gap)
            hint = ""
            if "无权限" in str(e) and not F.ACCOUNT_COOKIE:
                hint = "（部分章节需要登录番茄账号：在「番茄账号」里登录后再试）"
            raise ContentEmptyError(f"番茄正文拿不到：{e}{hint}") from e
        except F.ApiError as e:
            _next_at = time.monotonic() + max(0.3, _pace.gap)
            raise FetchError(f"番茄正文接口暂时取不到：{e}", kind="network", retryable=True) from e
        except Exception as e:  # noqa: BLE001 - 未预期的异常统一转成可重试的网络/解析错误
            _next_at = time.monotonic() + max(0.5, _pace.gap)
            raise FetchError(f"番茄正文获取失败：{type(e).__name__}: {e}", kind="network",
                             retryable=True) from e
        _next_at = time.monotonic() + max(0.3, _pace.gap)
    text = (text or "").strip()
    if not text:
        raise ContentEmptyError("番茄正文为空（服务端没有返回正文）")
    return text


def stats() -> str:
    """设备池概况（如「池=2 可用=2 弃用=0」）。未初始化时返回空串。"""
    if _pool is None:
        return ""
    try:
        return _pool.stats()
    except Exception:
        return ""