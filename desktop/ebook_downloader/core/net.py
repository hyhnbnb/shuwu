"""网络层：统一的 HTTP 抓取、编码识别、重试退避、按书源限速、错误分类。"""

from __future__ import annotations

import random
import re
import ssl
import threading
import time

import httpx

from .errors import FetchError

DEFAULT_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 ShuWu/1.0"
_UA_FALLBACK = DEFAULT_UA

_tls = threading.local()
_limiters: dict[str, "RateLimiter"] = {}
_limiters_lock = threading.Lock()


# ---------------------------------------------------------------------------
# 按书源限速
# ---------------------------------------------------------------------------

class RateLimiter:
    """简单的“上一次请求时间 + 间隔”限速器（线程安全）。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._next_at = 0.0

    def wait(self, delay: float, cancel: threading.Event | None = None) -> bool:
        if delay and delay > 0:
            with self._lock:
                now = time.monotonic()
                start_at = max(now, self._next_at + delay)
                self._next_at = start_at
            wait = start_at - now
            if wait > 0:
                return sleep_cancel(wait, cancel)
        return False


def limiter_for(key: str) -> RateLimiter:
    with _limiters_lock:
        lim = _limiters.get(key)
        if lim is None:
            lim = RateLimiter()
            _limiters[key] = lim
        return lim


def sleep_cancel(seconds: float, cancel: threading.Event | None = None) -> bool:
    """可被 cancel 打断的 sleep；被打断返回 True。"""
    end = time.monotonic() + max(0.0, seconds)
    while True:
        if cancel is not None and cancel.is_set():
            return True
        remain = end - time.monotonic()
        if remain <= 0:
            return False
        time.sleep(min(0.08, remain))


# ---------------------------------------------------------------------------
# httpx 客户端（每个线程按代理配置缓存）
# ---------------------------------------------------------------------------

def _client(proxy: str = "", verify: bool = True) -> httpx.Client:
    clients = getattr(_tls, "clients", None)
    if clients is None:
        clients = {}
        _tls.clients = clients
    key = f"{proxy}|{verify}"
    c = clients.get(key)
    if c is None or c.is_closed:
        kwargs = dict(
            follow_redirects=True,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            headers={"User-Agent": DEFAULT_UA},
        )
        if proxy:
            kwargs["proxy"] = proxy
        if not verify:
            kwargs["verify"] = False
        try:
            c = httpx.Client(**kwargs)
        except Exception as e:
            raise FetchError(f"初始化网络客户端失败：{e}", kind="network", retryable=False)
        clients[key] = c
    return c


def _timeout_obj(seconds: float) -> httpx.Timeout:
    seconds = max(1.0, float(seconds or 15))
    return httpx.Timeout(seconds, connect=min(6.0, seconds))


# ---------------------------------------------------------------------------
# 编码识别
# ---------------------------------------------------------------------------

def decode_body(data: bytes, content_type: str = "", forced: str = "auto") -> str:
    if not data:
        return ""
    if forced and forced.lower() not in ("auto", ""):
        try:
            return data.decode(forced)
        except Exception:
            return data.decode(forced, "replace")
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", "replace")
    m = re.search(r"charset\s*=\s*[\"']?([\w\-]+)", content_type or "", re.I)
    cands: list[str] = []
    if m:
        cands.append(m.group(1))
    cands += ["utf-8", "gb18030"]
    for enc in cands:
        try:
            return data.decode(enc)
        except Exception:
            continue
    try:
        from charset_normalizer import from_bytes  # type: ignore

        best = from_bytes(data).best()
        if best is not None:
            return str(best)
    except Exception:
        pass
    return data.decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# 错误归类
# ---------------------------------------------------------------------------

def _http_message(status: int) -> str:
    if status == 400:
        return "请求无效（HTTP 400）"
    if status == 401:
        return "需要登录授权（HTTP 401）"
    if status == 403:
        return "访问被拒绝（HTTP 403，可能被站点风控或需要登录）"
    if status == 404:
        return "页面不存在（HTTP 404，书源规则可能已失效）"
    if status == 408:
        return "服务器等待请求超时（HTTP 408）"
    if status == 429:
        return "请求过于频繁（HTTP 429，被限流）"
    if 500 <= status < 600:
        return f"服务器异常（HTTP {status}）"
    return f"HTTP 错误（{status}）"


def _connect_message(exc: Exception) -> str:
    s = str(exc).lower()
    if "getaddrinfo" in s or "name or service not known" in s or "nodename" in s:
        return "域名解析失败（无法解析主机名）"
    if "refused" in s or "10061" in s or "actively refused" in s:
        return "连接被拒绝（目标服务器未响应）"
    if "proxy" in s or "tunnel" in s:
        return "代理连接失败（请检查代理设置）"
    if "certificate" in s or "ssl" in s:
        return "SSL/TLS 握手失败（证书或协议不兼容）"
    if "network is unreachable" in s or "unreachable" in s:
        return "网络不可达（请检查网络连接）"
    return "无法连接服务器"


def _host(url: str) -> str:
    m = re.match(r"https?://([^/]+)", url or "")
    return m.group(1) if m else (url or "")


# ---------------------------------------------------------------------------
# 抓取
# ---------------------------------------------------------------------------

class FetchResult:
    __slots__ = ("text", "url", "status", "elapsed", "content_type", "headers", "bytes_len")

    def __init__(self, text, url, status, elapsed, content_type, headers, bytes_len):
        self.text = text
        self.url = url
        self.status = status
        self.elapsed = elapsed
        self.content_type = content_type
        self.headers = headers
        self.bytes_len = bytes_len


def fetch_text(
    url: str,
    *,
    method: str = "GET",
    body: str | bytes | None = None,
    headers: dict | None = None,
    timeout: float = 15.0,
    retries: int = 0,
    retry_backoff: float = 0.8,
    encoding: str = "auto",
    source_id: str | None = None,
    delay: float = 0.0,
    cancel: threading.Event | None = None,
    proxy: str = "",
) -> FetchResult:
    """抓取文本。失败抛 FetchError（带 kind / retryable / status）。"""
    method = (method or "GET").upper()
    hdrs = {"User-Agent": DEFAULT_UA}
    if headers:
        hdrs.update({str(k): str(v) for k, v in headers.items()})
    retries = max(0, int(retries or 0))
    last_err: FetchError | None = None

    for attempt in range(retries + 1):
        if cancel is not None and cancel.is_set():
            raise FetchError("已取消", kind="cancelled")
        if source_id and delay and delay > 0:
            if limiter_for(source_id).wait(delay, cancel):
                raise FetchError("已取消", kind="cancelled")
        t0 = time.monotonic()
        try:
            client = _client(proxy or "")
            data = body.encode("utf-8") if isinstance(body, str) else body
            resp = client.request(method, url, content=data, headers=hdrs, timeout=_timeout_obj(timeout))
            elapsed = time.monotonic() - t0
            if resp.status_code >= 400:
                msg = _http_message(resp.status_code)
                retryable = resp.status_code in (408, 425, 429) or resp.status_code >= 500
                raise FetchError(f"{msg}", kind="http", retryable=retryable,
                                 status=resp.status_code, url=str(resp.url))
            ctype = resp.headers.get("content-type", "")
            text = decode_body(resp.content, ctype, encoding)
            return FetchResult(text, str(resp.url), resp.status_code, elapsed, ctype,
                               dict(resp.headers), len(resp.content))
        except FetchError as e:
            last_err = e
        except httpx.TimeoutException as e:
            last_err = FetchError(f"请求超时（{timeout:g} 秒内未收到响应）", kind="timeout",
                                  retryable=True, url=url, detail=type(e).__name__)
        except httpx.ConnectError as e:
            last_err = FetchError(f"{_connect_message(e)}：{_host(url)}", kind="network",
                                  retryable=True, url=url, detail=str(e) or type(e).__name__)
        except httpx.ProxyError as e:
            last_err = FetchError(f"代理连接失败：{e}", kind="network", retryable=True, url=url)
        except httpx.RemoteProtocolError as e:
            last_err = FetchError("服务器中断了连接", kind="network", retryable=True, url=url, detail=str(e))
        except httpx.TooManyRedirects as e:
            last_err = FetchError("重定向次数过多（可能需要登录或 Cookie）", kind="network",
                                  retryable=False, url=url, detail=str(e))
        except httpx.DecodingError as e:
            last_err = FetchError("响应内容解码失败", kind="network", retryable=True, url=url, detail=str(e))
        except httpx.InvalidURL as e:
            last_err = FetchError(f"请求地址无效：{url}", kind="network", retryable=False, url=url, detail=str(e))
        except ssl.SSLError as e:
            last_err = FetchError(f"SSL/TLS 握手失败：{e}", kind="network", retryable=False, url=url)
        except (httpx.HTTPError, OSError) as e:
            last_err = FetchError(f"网络请求失败：{e}", kind="network", retryable=True, url=url, detail=str(e))
        except Exception as e:  # 兜底，避免线程被未知异常直接打死
            last_err = FetchError(f"请求出错：{type(e).__name__}: {e}", kind="network",
                                  retryable=False, url=url)
        if last_err is None:
            break
        if attempt >= retries or not last_err.retryable:
            raise last_err
        wait = min(8.0, retry_backoff * (2 ** attempt)) + random.uniform(0.0, 0.12)
        if sleep_cancel(wait, cancel):
            raise FetchError("已取消", kind="cancelled")
    raise last_err or FetchError("请求失败", kind="network", url=url)


def fetch_bytes(url: str, *, timeout: float = 8.0, headers: dict | None = None,
                proxy: str = "", cancel: threading.Event | None = None) -> bytes:
    """抓取二进制内容（封面图片等），失败抛 FetchError。"""
    if not url:
        raise FetchError("地址为空", kind="network")
    hdrs = {"User-Agent": DEFAULT_UA}
    if headers:
        hdrs.update({str(k): str(v) for k, v in headers.items()})
    try:
        client = _client(proxy or "")
        resp = client.get(url, headers=hdrs, timeout=_timeout_obj(timeout))
        if resp.status_code >= 400:
            raise FetchError(_http_message(resp.status_code), kind="http", retryable=False,
                             status=resp.status_code, url=url)
        return resp.content
    except FetchError:
        raise
    except httpx.TimeoutException:
        raise FetchError(f"请求超时（{timeout:g} 秒内未收到响应）", kind="timeout", retryable=True, url=url)
    except httpx.ConnectError as e:
        raise FetchError(f"{_connect_message(e)}：{_host(url)}", kind="network", retryable=True, url=url)
    except Exception as e:
        raise FetchError(f"下载失败：{type(e).__name__}: {e}", kind="network", retryable=False, url=url)