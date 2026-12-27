"""番茄账号登录态：Cookie 保存、用户信息探测、退出登录。

登录本身由 ``fanqie_login.BrowserLoginSession`` 完成（可浏览登录窗口）：在本机 Edge / Chrome
的独立窗口里打开番茄登录页 https://fanqienovel.com/main/writer/login，用户扫码或手机号登录后，
通过 DevTools 协议读出 fanqienovel.com 的 Cookie（含 HttpOnly 的 sessionid）交到这里保存。

- 账号文件：数据目录/fanqie/account.json（只存本机，不随书源 / 书包导出）；
- 登录有效性：用 Cookie 请求 https://fanqienovel.com/api/user/info，返回 data.id 即已登录；
- 内置「番茄小说」书源（engine=fanqie）取正文时，``cookie_header()`` 会带进 App 网关的 Cookie 头；
- 也支持手动粘贴浏览器里复制的 Cookie 字符串（``parse_cookie_string``）。
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import httpx

from . import paths

COOKIE_DOMAIN = "fanqienovel.com"
LOGIN_URL = "https://fanqienovel.com/main/writer/login"
HOME_URL = "https://fanqienovel.com/"
USER_INFO_URL = "https://fanqienovel.com/api/user/info"

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")

# 真正代表登录身份的 Cookie（写 Cookie 头时排在最前面）；其余 fanqienovel.com 域下的 Cookie 也会保存
_IMPORTANT = ("sessionid", "sessionid_ss", "sid_tt", "sid_guard", "uid_tt", "uid_tt_ss",
              "odin_tt", "ttwid", "passport_csrf_token", "passport_csrf_token_default",
              "sid_ucp_v1", "ssid_ucp_v1")

_lock = threading.RLock()
_cache: dict = {"key": None, "data": None}


# ---------------------------------------------------------------------------
# 存取
# ---------------------------------------------------------------------------

def account_path() -> Path:
    return paths.fanqie_dir() / "account.json"


def load() -> dict | None:
    """读取已保存的账号（按文件 mtime 缓存，文件没变不重复读盘）。"""
    p = account_path()
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    with _lock:
        if _cache["key"] == key:
            return _cache["data"]
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            data = None
        _cache["key"] = key
        _cache["data"] = data if isinstance(data, dict) else None
        return _cache["data"]


def _reset_cache() -> None:
    with _lock:
        _cache["key"] = None
        _cache["data"] = None


def save_account(cookies: dict, user: dict | None = None, *, via: str = "browser",
                 expires: dict | None = None) -> dict:
    """保存登录 Cookie（必须有 sessionid）。user 为空时先用 Cookie 问一次用户信息。"""
    ck = {str(k).strip(): str(v) for k, v in (cookies or {}).items()
          if str(k).strip() and v not in (None, "")}
    if not ck.get("sessionid"):
        raise ValueError("Cookie 里缺少 sessionid，不能保存为番茄账号")
    if not user:
        user = fetch_user_info(_header_from(ck))
    info = {
        "id": str(user.get("id") or ""),
        "name": str(user.get("name") or ""),
        "avatar": str(user.get("avatar") or ""),
    }
    exp = {}
    for k, v in (expires or {}).items():
        try:
            f = float(v)
        except Exception:
            continue
        if k in ck and f > 0:
            exp[k] = int(f)
    data = {
        "version": 1,
        "saved_at": int(time.time()),
        "via": via,
        "user": info,
        "cookies": ck,
        "expires": exp,
    }
    p = account_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    _reset_cache()
    return data


def logout() -> None:
    """退出登录：删除本机保存的账号 Cookie。"""
    try:
        account_path().unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass
    _reset_cache()


# ---------------------------------------------------------------------------
# 状态 / Cookie 头
# ---------------------------------------------------------------------------

def _expired(data: dict | None) -> bool:
    """sessionid 的过期时间已经过了吗？（不知道过期时间时返回 False，交给服务端判定）"""
    exp = (data or {}).get("expires") or {}
    try:
        e = float(exp.get("sessionid") or 0)
    except Exception:
        e = 0.0
    return bool(e and e < time.time())


def user(data: dict | None = None) -> dict:
    d = data if data is not None else load()
    u = (d or {}).get("user") or {}
    return {"id": str(u.get("id") or ""), "name": str(u.get("name") or ""),
            "avatar": str(u.get("avatar") or "")}


def is_logged_in() -> bool:
    d = load()
    return bool(d and (d.get("cookies") or {}).get("sessionid") and not _expired(d))


def status() -> tuple[str, str]:
    """返回 (state, 文本)：state ∈ logged_in / expired / none。"""
    d = load()
    if not d or not (d.get("cookies") or {}).get("sessionid"):
        return "none", "未登录"
    u = user(d)
    who = u["name"] or (f"UID {u['id']}" if u["id"] else "")
    if _expired(d):
        return "expired", (f"登录已过期（{who}），请重新登录" if who else "登录已过期，请重新登录")
    return "logged_in", (f"已登录：{who}" if who else "已登录")


def _header_from(ck: dict) -> str:
    names = [n for n in _IMPORTANT if ck.get(n)]
    names += [n for n in ck if n not in names and ck.get(n)]
    return "; ".join(f"{n}={ck[n]}" for n in names)


def cookie_header() -> str:
    """给内置番茄正文引擎用的 Cookie 头；未登录（或已过期）时返回空串。"""
    d = load()
    if not d or _expired(d):
        return ""
    ck = d.get("cookies") or {}
    if not ck.get("sessionid"):
        return ""
    return _header_from(ck)


# ---------------------------------------------------------------------------
# Cookie 解析 / 过滤
# ---------------------------------------------------------------------------

def cookies_from_cdp(cookie_list) -> dict[str, str]:
    """把 CDP 返回的 Cookie 数组（Storage.getCookies / Network.getAllCookies）过滤成 名称→值。

    只保留 fanqienovel.com 域（含子域）下、值非空的 Cookie。
    """
    out: dict[str, str] = {}
    for c in cookie_list or []:
        if not isinstance(c, dict):
            continue
        dom = str(c.get("domain") or "").strip().lstrip(".").lower()
        if dom != COOKIE_DOMAIN and not dom.endswith("." + COOKIE_DOMAIN):
            continue
        name = str(c.get("name") or "").strip()
        val = c.get("value")
        if not name or val in (None, ""):
            continue
        out[name] = str(val)
    return out


def expires_from_cdp(cookie_list) -> dict[str, int]:
    """取 fanqienovel.com 域下 Cookie 的过期时间（Unix 秒，>0 才保留）。"""
    out: dict[str, int] = {}
    for c in cookie_list or []:
        if not isinstance(c, dict):
            continue
        dom = str(c.get("domain") or "").strip().lstrip(".").lower()
        if dom != COOKIE_DOMAIN and not dom.endswith("." + COOKIE_DOMAIN):
            continue
        name = str(c.get("name") or "").strip()
        try:
            e = float(c.get("expires") or 0)
        except Exception:
            continue
        if name and e > 0:
            out[name] = int(e)
    return out


def parse_cookie_string(text: str) -> dict[str, str]:
    """解析「手动粘贴」的 Cookie 字符串：``k1=v1; k2=v2``（也接受换行分隔、开头的 ``Cookie:`` 前缀）。"""
    s = (text or "").strip()
    if s.lower().startswith("cookie:"):
        s = s[7:]
    s = s.replace("\r", ";").replace("\n", ";")
    out: dict[str, str] = {}
    for part in s.split(";"):
        if "=" not in part:
            continue
        k, _, v = part.partition("=")
        k = k.strip()
        v = v.strip().strip('"')
        if k:
            out[k] = v
    return out


# ---------------------------------------------------------------------------
# 向番茄服务器确认登录态
# ---------------------------------------------------------------------------

def _pick_user(data: dict) -> dict:
    """从 /api/user/info 的 data 里挑出 uid / 昵称 / 头像（不同版本字段名略有差异）。"""
    if not isinstance(data, dict):
        return {}
    uid = str(data.get("id") or data.get("user_id") or data.get("uid") or "").strip()
    if not uid or uid == "0":
        return {}
    name = str(data.get("name") or data.get("nickname") or data.get("user_name") or "").strip()
    avatar = str(data.get("avatar") or data.get("avatar_url") or data.get("avatarUrl")
                 or data.get("avatar_uri") or "").strip()
    return {"id": uid, "name": name, "avatar": avatar}


def fetch_user_info(cookie_header: str, timeout: float = 10.0) -> dict:
    """用 Cookie 问一次 https://fanqienovel.com/api/user/info。

    已登录返回 {"id", "name", "avatar"}；服务端说「未登录」返回 {}；网络异常向上抛。
    """
    if not cookie_header:
        return {}
    r = httpx.get(
        USER_INFO_URL,
        headers={"User-Agent": _UA, "Referer": HOME_URL,
                 "Accept": "application/json, text/plain, */*", "Cookie": cookie_header},
        timeout=timeout,
        follow_redirects=True,
    )
    j = r.json()
    if not isinstance(j, dict):
        return {}
    return _pick_user(j.get("data") or {})


def _short_err(e: Exception) -> str:
    s = str(e)
    if not s:
        s = type(e).__name__
    return s[:160]


def verify_cookies(cookies: dict) -> tuple[bool, dict, str]:
    """向番茄服务器确认这组 Cookie 是不是有效登录态。返回 (ok, user, 错误说明)。"""
    ck = {str(k): str(v) for k, v in (cookies or {}).items() if k and v not in (None, "")}
    if not ck.get("sessionid"):
        return False, {}, "Cookie 里缺少 sessionid（不是番茄的登录 Cookie）"
    try:
        info = fetch_user_info(_header_from(ck))
    except Exception as e:  # noqa: BLE001 - 网络 / 解析异常都转成可显示的说明
        return False, {}, f"无法连接番茄服务器确认登录状态：{_short_err(e)}"
    if info:
        return True, info, ""
    return False, {}, "番茄服务器返回「请先登录」：Cookie 无效或已失效，请重新登录"


def probe() -> tuple[bool, dict, str]:
    """用已保存的 Cookie 向服务器复验一次（「刷新状态」用）。

    有效时顺便用最新用户信息更新本地记录；失效时返回 (False, {}, 原因)，不删除记录
    （界面会根据状态显示「登录已过期」）。
    """
    d = load()
    if not d or not (d.get("cookies") or {}).get("sessionid"):
        return False, {}, "还没有登录番茄账号"
    ck = dict(d.get("cookies") or {})
    ok, info, err = verify_cookies(ck)
    if ok:
        try:
            d2 = dict(d)
            d2["user"] = {"id": info.get("id", ""), "name": info.get("name", ""),
                          "avatar": info.get("avatar", "")}
            d2["checked_at"] = int(time.time())
            p = account_path()
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(d2, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, p)
            _reset_cache()
        except Exception:
            pass
    return ok, info, err