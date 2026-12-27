"""番茄账号（可浏览登录）的离线测试：Cookie 解析 / 保存 / 状态、用户信息探测、引擎接入。

全部用构造数据 / 打桩函数，不访问外网；涉及浏览器会话的用例在找不到 Edge/Chrome 时跳过。
"""

import json
import sys

import pytest

from ebook_downloader.core import fanqie_account as A
from ebook_downloader.core import fanqie_login as L
from ebook_downloader.core import fanqie_client as F
from ebook_downloader.core import fanqie


@pytest.fixture()
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("LOOMY_BOOKS_HOME", str(tmp_path))
    A._reset_cache()
    yield tmp_path
    A._reset_cache()


# --------------------------------------------------------------------------- Cookie 解析

def test_parse_cookie_string_variants():
    ck = A.parse_cookie_string("sessionid=abc; sid_tt=abc; uid_tt=u1")
    assert ck == {"sessionid": "abc", "sid_tt": "abc", "uid_tt": "u1"}
    # 带前缀 / 换行 / 多余空格 / 引号
    ck2 = A.parse_cookie_string('Cookie: sessionid="abc";  sid_tt = abc\nuid_tt=u1;')
    assert ck2["sessionid"] == "abc" and ck2["sid_tt"] == "abc" and ck2["uid_tt"] == "u1"
    assert A.parse_cookie_string("") == {}


def test_cookies_from_cdp_filters_domain_and_empties():
    cdp = [
        {"name": "sessionid", "value": "s1", "domain": ".fanqienovel.com"},
        {"name": "ttwid", "value": "t1", "domain": "fanqienovel.com"},
        {"name": "empty", "value": "", "domain": ".fanqienovel.com"},
        {"name": "_EDGE_S", "value": "x", "domain": ".bing.com"},
        {"name": "evil", "value": "x", "domain": "notfanqienovel.com"},
    ]
    ck = A.cookies_from_cdp(cdp)
    assert ck == {"sessionid": "s1", "ttwid": "t1"}
    exp = A.expires_from_cdp([
        {"name": "sessionid", "value": "s1", "domain": ".fanqienovel.com", "expires": 1893456000.5},
        {"name": "x", "value": "1", "domain": "fanqienovel.com", "expires": -1},
        {"name": "y", "value": "1", "domain": ".bing.com", "expires": 1893456000},
    ])
    assert exp == {"sessionid": 1893456000}


# --------------------------------------------------------------------------- 存取 / 状态

def test_save_load_status_header_logout(home):
    assert A.load() is None
    assert A.status()[0] == "none"
    assert not A.is_logged_in() and A.cookie_header() == ""

    data = A.save_account({"sessionid": "sess-1", "sid_tt": "sess-1", "uid_tt": "u1", "ttwid": "t1"},
                          {"id": "2386407691389018", "name": "用户23864076"}, via="browser",
                          expires={"sessionid": 4102444800})
    assert data["user"]["id"] == "2386407691389018"
    p = A.account_path()
    assert p.exists() and p.parent.name == "fanqie"

    assert A.is_logged_in()
    st, text = A.status()
    assert st == "logged_in" and "用户23864076" in text
    hdr = A.cookie_header()
    assert hdr.startswith("sessionid=sess-1;") and "uid_tt=u1" in hdr and "ttwid=t1" in hdr
    assert A.user()["name"] == "用户23864076"

    A.logout()
    assert A.load() is None and not A.is_logged_in() and A.cookie_header() == ""


def test_save_requires_sessionid(home):
    with pytest.raises(ValueError):
        A.save_account({"sid_tt": "x"}, {"id": "1"}, via="cookie")


def test_expired_account_is_not_used(home):
    A.save_account({"sessionid": "s", "sid_tt": "s"}, {"id": "1", "name": "n"}, via="browser",
                   expires={"sessionid": 1})  # 早已过期
    st, text = A.status()
    assert st == "expired" and "过期" in text
    assert not A.is_logged_in()
    assert A.cookie_header() == ""      # 过期后不再带给正文引擎


# --------------------------------------------------------------------------- 用户信息探测

class _Resp:
    def __init__(self, payload):
        self._p = payload

    def json(self):
        return self._p


def test_fetch_user_info_reads_login_state(home, monkeypatch):
    seen = {}

    def fake_get(url, headers=None, timeout=None, follow_redirects=None):
        seen["url"] = url
        seen["cookie"] = (headers or {}).get("Cookie", "")
        if "sessionid=good" in seen["cookie"]:
            return _Resp({"code": 0, "data": {"id": "2386407691389018", "name": "用户23864076"}})
        return _Resp({"code": -1, "message": "请先登录", "data": {}})

    monkeypatch.setattr(A.httpx, "get", fake_get)
    assert A.fetch_user_info("sessionid=good; ttwid=t") == {
        "id": "2386407691389018", "name": "用户23864076", "avatar": ""}
    assert A.fetch_user_info("sessionid=bad") == {}
    assert A.fetch_user_info("") == {}
    assert seen["url"] == A.USER_INFO_URL


def test_verify_cookies_ok_and_fail(home, monkeypatch):
    ok, user, err = A.verify_cookies({"sid_tt": "x"})
    assert not ok and "sessionid" in err and user == {}

    monkeypatch.setattr(A, "fetch_user_info", lambda h, timeout=10.0: {"id": "1001", "name": "番茄用户"})
    ok, user, err = A.verify_cookies({"sessionid": "s"})
    assert ok and user["id"] == "1001" and err == ""

    monkeypatch.setattr(A, "fetch_user_info", lambda h, timeout=10.0: {})
    ok, user, err = A.verify_cookies({"sessionid": "s"})
    assert not ok and "请先登录" in err

    def boom(h, timeout=10.0):
        raise OSError("network down")

    monkeypatch.setattr(A, "fetch_user_info", boom)
    ok, user, err = A.verify_cookies({"sessionid": "s"})
    assert not ok and "无法连接" in err


def test_probe_updates_user(home, monkeypatch):
    A.save_account({"sessionid": "s", "sid_tt": "s"}, {"id": "1", "name": "旧名字"}, via="cookie")
    monkeypatch.setattr(A, "fetch_user_info", lambda h, timeout=10.0: {"id": "2", "name": "新名字"})
    ok, user, err = A.probe()
    assert ok and user["name"] == "新名字"
    assert A.user()["name"] == "新名字"          # 已写回本地记录
    monkeypatch.setattr(A, "fetch_user_info", lambda h, timeout=10.0: {})
    ok, user, err = A.probe()
    assert not ok and "请先登录" in err
    # 失效时不清除本地记录（界面显示“登录已过期”）
    assert A.load() is not None


# --------------------------------------------------------------------------- 接入内置番茄正文引擎

def test_fanqie_client_cookie_header_carries_account_cookie(monkeypatch):
    prof = {"install_id": "iid1", "device_id": "did1"}
    monkeypatch.setattr(F, "ACCOUNT_COOKIE", "")
    base = F._cookie(prof)
    assert "install_id=iid1" in base and "sessionid" not in base
    monkeypatch.setattr(F, "ACCOUNT_COOKIE", "sessionid=s1; sid_tt=s1")
    with_acc = F._cookie(prof)
    assert with_acc.startswith(base) and "sessionid=s1" in with_acc and "sid_tt=s1" in with_acc


class _FakePool:
    def __init__(self):
        self.ok = 0

    def mark_ok(self, dev):
        self.ok += 1

    def stats(self):
        return "池=1"


def _adapter_setup(monkeypatch, home, fn):
    from conftest import ROOT
    items, errs = __import__("ebook_downloader.core.source", fromlist=["x"]).parse_import_text(
        (ROOT / "examples" / "fanqie.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(fanqie, "_pool", _FakePool())
    monkeypatch.setattr(fanqie, "_pace", fanqie.F.Pace())
    monkeypatch.setattr(fanqie, "_next_at", 0.0)
    monkeypatch.setattr(fanqie.F, "fetch_one", fn)
    monkeypatch.setattr(fanqie.F, "ACCOUNT_COOKIE", "")


def test_fanqie_adapter_sets_account_cookie(monkeypatch, home):
    A.save_account({"sessionid": "sess-xyz", "sid_tt": "sess-xyz"}, {"id": "7", "name": "n"}, via="cookie")
    seen = {}

    def fake_fetch_one(pool, book_id, item_id, pace=None):
        seen["cookie"] = fanqie.F.ACCOUNT_COOKIE
        return "第1章", "正文" * 50, object()

    _adapter_setup(monkeypatch, home, fake_fetch_one)
    txt = fanqie.fetch_chapter_text(
        "https://fanqienovel.com/reader/7173216089122439711?bookId=7143038691944959011")
    assert txt.startswith("正文")
    assert "sessionid=sess-xyz" in seen["cookie"]

    # 退出登录后：不再带账号 Cookie
    A.logout()
    fanqie.fetch_chapter_text(
        "https://fanqienovel.com/reader/7173216089122439711?bookId=7143038691944959011")
    assert seen["cookie"] == ""


def test_fanqie_adapter_hints_login_on_no_permission(monkeypatch, home):
    def boom(*a, **k):
        raise F.FatalError("无权限（101009 付费章节）")

    _adapter_setup(monkeypatch, home, boom)
    url = "https://fanqienovel.com/reader/7173216089122439711?bookId=7143038691944959011"
    with pytest.raises(Exception) as ei:
        fanqie.fetch_chapter_text(url)
    assert "番茄账号" in str(ei.value)

    # 已登录时不再提示去登录
    A.save_account({"sessionid": "sess-xyz", "sid_tt": "sess-xyz"}, {"id": "7"}, via="cookie")
    with pytest.raises(Exception) as ei2:
        fanqie.fetch_chapter_text(url)
    assert "番茄账号" not in str(ei2.value)


# --------------------------------------------------------------------------- 可浏览登录（浏览器会话）

def test_find_browser_prefers_env(monkeypatch, tmp_path):
    fake = tmp_path / "mybrowser.exe"
    fake.write_text("x")
    monkeypatch.setenv("LOOMY_BROWSER", str(fake))
    assert L.find_browser() == str(fake)


def test_browser_not_found_message(monkeypatch, tmp_path):
    monkeypatch.setenv("LOOMY_BOOKS_HOME", str(tmp_path))
    monkeypatch.setattr(L, "find_browser", lambda: "")
    s = L.BrowserLoginSession()
    with pytest.raises(L.BrowserNotFound) as ei:
        s.start()
    assert "Edge" in str(ei.value) and "LOOMY_BROWSER" in str(ei.value)


def test_ws_frame_parse_and_timeout(tmp_path):
    """_WS 的帧解析：不完整帧返回 None（缓冲区不动），超时抛 TimeoutError 后可继续解析。"""
    ws = object.__new__(L._WS)
    ws._buf = bytearray(b"\x81\x05hello\x81")
    ws._frag = bytearray()
    assert ws._try_parse() == (True, 1, b"hello")
    assert ws._try_parse() is None          # 只剩 1 个字节，不够一帧
    assert bytes(ws._buf) == b"\x81"        # 缓冲区没被破坏
    ws._buf = bytearray(b"\x81\x05hel")
    assert ws._try_parse() is None
    ws._buf.extend(b"lo")
    assert ws._try_parse() == (True, 1, b"hello")


_EDGE = L.find_browser()


@pytest.mark.skipif(not _EDGE, reason="本机没有 Edge / Chrome，跳过真实浏览器会话用例")
def test_browser_session_headless_detects_fake_cookie(monkeypatch, home):
    """真实（无头）Edge：启动 → 等待 → 注入假 sessionid → 检测并判无效 → 关闭。"""
    monkeypatch.setattr(A, "verify_cookies", lambda ck: (False, {}, "假 Cookie"))
    sess = L.BrowserLoginSession(headless=True)
    try:
        sess.start()
        st = None
        for _ in range(40):
            r = sess.poll()
            st = r["state"]
            if st == "waiting":
                break
            import time
            time.sleep(0.3)
        assert st == "waiting", r
        import time
        for _ in range(30):                       # 等页面标题加载出来（登录页）
            r = sess.poll()
            if "番茄" in (r.get("title") or ""):
                break
            time.sleep(0.3)
        assert "番茄" in (r.get("title") or "")
        sess._cdp("Storage.setCookies", {"cookies": [
            {"name": "sessionid", "value": "fake-1", "domain": ".fanqienovel.com", "path": "/"}]})
        r2 = sess.poll()
        assert r2["state"] == "waiting" and "登录 Cookie" in r2.get("note", "")
        assert r2.get("cookie_seen") is True
    finally:
        sess.close()
    assert not (sess._profile / L.PORT_FILE).exists()