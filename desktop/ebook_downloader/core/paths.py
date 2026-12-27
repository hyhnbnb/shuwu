"""应用目录解析：数据目录、缓存目录、默认下载目录。"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_DIR_NAME = "ShuWuBooks"
LEGACY_DIR_NAME = "LoomyBooks"
DOWNLOAD_DIR_NAME = "书屋"
LEGACY_DOWNLOAD_DIR_NAME = "Loomy书屋"


def is_frozen() -> bool:
    """是否为 PyInstaller 打包后的 exe 运行环境。"""
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """项目根目录（包含 examples/、tools/ 的目录）。

    打包成 exe 后，数据文件会解包到 sys._MEIPASS 临时目录，这里统一指向它。
    """
    if is_frozen():
        mei = getattr(sys, "_MEIPASS", None)
        if mei:
            return Path(mei)
    return Path(__file__).resolve().parents[2]


def _legacy_data_dir() -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / LEGACY_DIR_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / LEGACY_DIR_NAME
    return Path.home() / ".loomybooks"


def data_dir() -> Path:
    """应用数据目录。可用环境变量 SHUWU_BOOKS_HOME（或兼容旧变量）覆盖。

    旧版默认数据目录存在而新版目录不存在时，自动整体改名迁移（书库、缓存、登录态原样保留）。
    """
    env = os.environ.get("SHUWU_BOOKS_HOME") or os.environ.get("LOOMY_BOOKS_HOME")
    if env:
        p = Path(env)
    elif sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home())
        p = Path(base) / APP_DIR_NAME
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    else:
        p = Path.home() / ".shuwubooks"
    if not env and not p.exists():
        old = _legacy_data_dir()
        try:
            if old.exists() and old.resolve() != p.resolve():
                try:
                    old.rename(p)
                except OSError:
                    shutil.move(str(old), str(p))
        except Exception:
            pass
    p.mkdir(parents=True, exist_ok=True)
    return p


def cache_dir() -> Path:
    d = data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def covers_dir() -> Path:
    d = cache_dir() / "covers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "library.db"


def default_download_dir() -> Path:
    docs = Path.home() / "Documents"
    base = docs if docs.exists() else data_dir()
    return base / DOWNLOAD_DIR_NAME


def legacy_download_dir() -> Path:
    """旧版默认下载目录（仅用于首次启动时的自动迁移）。"""
    docs = Path.home() / "Documents"
    base = docs if docs.exists() else data_dir()
    return base / LEGACY_DOWNLOAD_DIR_NAME


def examples_dir() -> Path:
    return app_root() / "examples"


def repo_pack_path() -> Path:
    """随包附带的 Yiove 书源仓库第 1 页书源包（examples/yiove_page1.json）。"""
    return examples_dir() / "yiove_page1.json"


def yuancang_pack_path() -> Path:
    """随包附带的源仓 yuancang.cc 书源包（examples/yuancang_sources.json）。"""
    return examples_dir() / "yuancang_sources.json"


def fanqie_dir() -> Path:
    """内置「番茄小说」正文引擎的数据目录（匿名设备池 devices.json）。"""
    d = data_dir() / "fanqie"
    d.mkdir(parents=True, exist_ok=True)
    return d


def fanqie_browser_profile_dir() -> Path:
    """番茄账号「可浏览登录」窗口用的独立浏览器配置目录（不影响日常浏览器，可跨次保留登录）。"""
    d = fanqie_dir() / "browser-profile"
    d.mkdir(parents=True, exist_ok=True)
    return d


def demo_server_script() -> Path:
    return app_root() / "tools" / "demo_server.py"


def icon_path() -> Path:
    return app_root() / "assets" / "app.ico"