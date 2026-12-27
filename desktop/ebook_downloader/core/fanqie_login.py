"""可浏览番茄账号登录：本机 Edge / Chrome 的独立窗口 + DevTools 协议自动检测登录。

流程：
  1. 用独立配置目录（数据目录/fanqie/browser-profile）启动 Edge 的 ``--app`` 窗口，打开番茄登录页
     https://fanqienovel.com/main/writer/login （窗口可以正常浏览、扫码、手机号验证码登录）；
  2. 后台每 ~1 秒通过 DevTools 协议（CDP）读一次 fanqienovel.com 的 Cookie（含 HttpOnly 的
     sessionid），出现 sessionid 后调用 fanqie_account.verify_cookies 向番茄服务器确认账号有效；
  3. 用户关闭窗口 → 状态变为 closed；调用方 ``close()`` 即关闭整个登录浏览器进程。

CDP 的 WebSocket 握手 / 文本帧收发用标准库 socket 实现，不依赖第三方库。
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from . import fanqie_account, paths

CONNECT_TIMEOUT = 30.0       # 启动后多久还连不上调试端口就报错
POLL_INTERVAL = 1.0          # 界面建议的轮询间隔（秒）
PORT_FILE = ".shuwu-login-port"


class BrowserNotFound(RuntimeError):
    """本机找不到可用的 Chromium 系浏览器（Edge / Chrome）。"""


# ---------------------------------------------------------------------------
# 浏览器定位
# ---------------------------------------------------------------------------

def _win_app_path(exe: str) -> str:
    try:
        import winreg
    except ImportError:
        return ""
    sub = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, sub) as k:
                val, _ = winreg.QueryValueEx(k, None)
                val = str(val).strip().strip('"')
                if val and os.path.isfile(val):
                    return val
        except OSError:
            continue
    return ""


def _candidate_paths():
    env = (os.environ.get("SHUWU_BROWSER") or os.environ.get("LOOMY_BROWSER") or "").strip().strip('"')
    if env:
        yield env
    if sys.platform.startswith("win"):
        for exe in ("msedge.exe", "chrome.exe"):
            p = _win_app_path(exe)
            if p:
                yield p
        roots = []
        for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            v = os.environ.get(var)
            if v:
                roots.append(v)
        rels = (r"Microsoft\Edge\Application\msedge.exe",
                r"Google\Chrome\Application\chrome.exe")
        for root in roots:
            for rel in rels:
                yield os.path.join(root, rel)
    else:
        for name in ("microsoft-edge", "google-chrome", "google-chrome-stable",
                     "chromium", "chromium-browser"):
            p = shutil.which(name)
            if p:
                yield p


def find_browser() -> str:
    """找本机可用的浏览器（Edge 优先）。找不到返回空串。"""
    seen = set()
    for p in _candidate_paths():
        if p and p not in seen and os.path.isfile(p):
            return p
        seen.add(p)
    return ""


# ---------------------------------------------------------------------------
# 最小 WebSocket 客户端（文本帧 + ping/pong/close，够 CDP 用）
# ---------------------------------------------------------------------------

class _WS:
    def __init__(self, url: str, timeout: float = 8.0):
        rest = url.split("://", 1)[1]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host or "127.0.0.1", int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
               f"Origin: http://{hostport}\r\n\r\n")
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("DevTools WebSocket 握手失败（连接被关闭）")
            buf += chunk
            if len(buf) > 65536:
                raise ConnectionError("DevTools WebSocket 握手响应过大")
        head, _, rest = buf.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b"101" not in status:
            self.sock.close()
            raise ConnectionError(f"DevTools WebSocket 握手被拒绝：{status!r}")
        self._buf = bytearray(rest)
        self._frag = bytearray()
        self._closed = False

    def close(self) -> None:
        self._closed = True
        try:
            self.sock.close()
        except Exception:
            pass

    # ---- 发送 ----
    def _send_frame(self, opcode: int, data: bytes) -> None:
        n = len(data)
        head = bytearray([0x80 | opcode])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        self.sock.sendall(bytes(head) + masked)

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    # ---- 接收 ----
    def _try_parse(self):
        """从缓冲区里取一帧（不够一帧时返回 None，不动缓冲区）。"""
        buf = self._buf
        if len(buf) < 2:
            return None
        b1, b2 = buf[0], buf[1]
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        ln = b2 & 0x7F
        pos = 2
        if ln == 126:
            if len(buf) < 4:
                return None
            ln = struct.unpack(">H", bytes(buf[2:4]))[0]
            pos = 4
        elif ln == 127:
            if len(buf) < 10:
                return None
            ln = struct.unpack(">Q", bytes(buf[2:10]))[0]
            pos = 10
        mask = None
        if masked:
            if len(buf) < pos + 4:
                return None
            mask = bytes(buf[pos:pos + 4])
            pos += 4
        if len(buf) < pos + ln:
            return None
        payload = bytes(buf[pos:pos + ln])
        del buf[:pos + ln]
        if mask:
            payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        return fin, opcode, payload

    def recv_json(self, timeout: float = 8.0):
        """读一条 JSON 文本消息；超时抛 TimeoutError（缓冲区状态保持，可继续读）。"""
        deadline = time.monotonic() + timeout
        while True:
            frame = self._try_parse()
            if frame is not None:
                fin, opcode, payload = frame
                if opcode == 0x9:                      # ping → pong
                    try:
                        self._send_frame(0xA, payload)
                    except Exception:
                        pass
                    continue
                if opcode == 0x8:                      # close
                    raise ConnectionError("DevTools 连接已关闭")
                if opcode in (0x1, 0x2, 0x0):
                    self._frag.extend(payload)
                    if not fin:
                        continue
                    data = bytes(self._frag)
                    self._frag.clear()
                    try:
                        return json.loads(data.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                continue
            remain = deadline - time.monotonic()
            if remain <= 0:
                raise TimeoutError("等待 DevTools 响应超时")
            try:
                self.sock.settimeout(remain)
                chunk = self.sock.recv(65536)
            except socket.timeout:
                raise TimeoutError("等待 DevTools 响应超时") from None
            if not chunk:
                raise ConnectionError("DevTools 连接已断开")
            self._buf.extend(chunk)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _http_json(url: str, timeout: float = 3.0):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 可浏览登录会话
# ---------------------------------------------------------------------------

class BrowserLoginSession:
    """打开一个可浏览的番茄登录窗口，并轮询登录状态。

    典型用法（放在后台线程里跑）::

        s = BrowserLoginSession()
        s.start()                       # 打开窗口（可能抛 BrowserNotFound）
        while True:
            r = s.poll()                # 约 1 秒一次
            if r["state"] in ("logged_in", "closed", "error"):
                break
            time.sleep(POLL_INTERVAL)
        s.close()                       # 关闭登录窗口

    ``poll()`` 的返回值：
      - ``{"state": "starting"}``：正在启动浏览器 / 连接调试端口；
      - ``{"state": "waiting", "note": str, "title": str}``：窗口已打开，等待登录；
      - ``{"state": "logged_in", "cookies": {...}, "user": {...}, "expires": {...}}``：检测到有效登录；
      - ``{"state": "closed", "message": str}``：窗口被手动关闭（还没检测到登录）；
      - ``{"state": "error", "message": str}``：启动 / 连接失败。
    """

    def __init__(self, *, headless: bool = False, url: str | None = None,
                 profile_dir: str | os.PathLike | None = None, browser: str | None = None):
        self.url = url or fanqie_account.LOGIN_URL
        self.headless = bool(headless)
        self._browser = browser
        self._profile = Path(profile_dir) if profile_dir else paths.fanqie_browser_profile_dir()
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self._ws: _WS | None = None
        self._cdp_id = 0
        self._t0 = 0.0
        self._result: dict | None = None
        self._last_sess = ""
        self._last_verify = 0.0
        self._note = ""
        self._reused = False

    # ---- 端口 / 上次遗留窗口 ----
    def _port_file(self) -> Path:
        return self._profile / PORT_FILE

    def _read_port(self) -> int:
        try:
            return int(self._port_file().read_text(encoding="utf-8").strip())
        except Exception:
            return 0

    @staticmethod
    def _probe_port(port: int) -> bool:
        try:
            j = _http_json(f"http://127.0.0.1:{int(port)}/json/version", 2.0)
            return bool(j.get("webSocketDebuggerUrl"))
        except Exception:
            return False

    def start(self) -> None:
        """打开登录窗口（若上次遗留的登录窗口还开着，直接复用它）。"""
        self._profile.mkdir(parents=True, exist_ok=True)
        old = self._read_port()
        if old and self._probe_port(old):
            # 上一次的登录窗口还开着（例如上次没关窗口就退了应用）：直接接着用
            self.port = old
            self._reused = True
            self._t0 = time.monotonic()
            return
        browser = self._browser or find_browser()
        if not browser:
            raise BrowserNotFound(
                "没有找到 Microsoft Edge 或 Chrome 浏览器。\n"
                "可安装 Edge，或用环境变量 SHUWU_BROWSER（兼容 LOOMY_BROWSER）指定浏览器 exe 的完整路径后重试。")
        self.port = _free_port()
        args = [browser]
        if self.headless:
            args.append("--headless=new")
        args += [
            f"--user-data-dir={self._profile}",
            f"--remote-debugging-port={self.port}",
            "--remote-allow-origins=*",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-sync",
            "--disable-features=msEdgeFirstRunExperience",
            "--window-size=1160,880",
        ]
        args.append(self.url if self.headless else f"--app={self.url}")
        flags = 0
        if sys.platform.startswith("win"):
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=flags)
        self._t0 = time.monotonic()
        try:
            self._port_file().write_text(str(self.port), encoding="utf-8")
        except OSError:
            pass

    # ---- CDP ----
    def _connect(self) -> None:
        j = _http_json(f"http://127.0.0.1:{self.port}/json/version", 3.0)
        ws_url = j.get("webSocketDebuggerUrl") or ""
        if not ws_url:
            raise RuntimeError("DevTools 没有返回 webSocketDebuggerUrl")
        self._drop_ws()
        self._ws = _WS(ws_url, timeout=8.0)
        self._cdp_id = 0

    def _drop_ws(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            ws.close()

    def _cdp(self, method: str, params: dict | None = None, timeout: float = 8.0) -> dict:
        if self._ws is None:
            raise ConnectionError("尚未连接 DevTools")
        self._cdp_id += 1
        mid = self._cdp_id
        self._ws.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.monotonic() + timeout
        while True:
            remain = deadline - time.monotonic()
            if remain <= 0:
                raise TimeoutError(method)
            msg = self._ws.recv_json(remain)
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(str((msg.get("error") or {}).get("message") or msg["error"]))
                return msg.get("result") or {}

    # ---- 轮询 ----
    def _finish(self, state: str, **kw) -> dict:
        r = {"state": state}
        r.update(kw)
        self._result = r
        return r

    def _page_title(self) -> str:
        try:
            lst = _http_json(f"http://127.0.0.1:{self.port}/json/list", 1.5)
        except Exception:
            return ""
        if isinstance(lst, list):
            for t in lst:
                if isinstance(t, dict) and t.get("type") == "page" \
                        and fanqie_account.COOKIE_DOMAIN in (t.get("url") or ""):
                    return str(t.get("title") or "")
        return ""

    def _dead(self) -> bool:
        """登录窗口是否已经关掉 / 退出了。"""
        if self.proc is not None:
            return self.proc.poll() is not None
        return False

    def poll(self) -> dict:
        """查一次状态（会做本地 HTTP + 偶尔一次外网校验，请在后台线程里调用）。"""
        if self._result is not None:
            return self._result
        if self._ws is None:
            try:
                self._connect()
            except Exception:
                if self._dead():
                    return self._finish("closed", message="登录窗口未能启动或已被关闭")
                if time.monotonic() - self._t0 > CONNECT_TIMEOUT:
                    return self._finish("error", message="连接浏览器调试端口超时，请重试")
                return {"state": "starting"}
        try:
            res = self._cdp("Storage.getCookies", timeout=6.0)
            cookies_all = res.get("cookies") or []
        except TimeoutError:
            self._drop_ws()
            return {"state": "waiting", "note": "登录窗口暂时没有响应…", "title": ""}
        except Exception:
            self._drop_ws()
            if self._dead() or self._reused:
                return self._finish("closed", message="登录窗口已关闭（未检测到登录）")
            return {"state": "waiting", "note": "", "title": ""}

        fq = fanqie_account.cookies_from_cdp(cookies_all)
        sess = fq.get("sessionid") or ""
        now = time.monotonic()
        if sess and (sess != self._last_sess or now - self._last_verify >= 4.0):
            self._last_sess = sess
            self._last_verify = now
            ok, user, err = fanqie_account.verify_cookies(fq)
            if ok:
                return self._finish("logged_in", cookies=fq, user=user,
                                    expires=fanqie_account.expires_from_cdp(cookies_all))
            self._note = "已检测到登录 Cookie，正在确认账号…" + (f"（{err}）" if err else "")

        if self._dead():
            if self._reused:
                return self._finish("closed", message="登录窗口已关闭（未检测到登录）")
            return self._finish("closed", message="登录窗口已关闭（未检测到登录）")
        return {"state": "waiting", "note": self._note, "title": self._page_title(),
                "cookie_seen": bool(sess)}

    # ---- 关闭 ----
    def close(self) -> None:
        """关闭登录窗口（整个登录浏览器进程），并清掉端口记录。"""
        if self._ws is not None:
            try:
                self._cdp("Browser.close", timeout=1.5)
            except Exception:
                pass
            self._drop_ws()
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        try:
            self._port_file().unlink(missing_ok=True)
        except Exception:
            pass