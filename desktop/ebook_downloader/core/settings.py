"""应用设置（持久化在 SQLite kv 表）。"""

from __future__ import annotations

import copy

from . import paths

DEFAULTS = {
    "download_dir": "",            # 空表示使用默认目录
    "max_parallel_tasks": 1,       # 同时下载的任务数
    "chapter_workers": 4,          # 单个任务同时下载的章节线程数（多线程下载）
    "max_retries": 2,              # 单个章节失败后的重试次数
    "retry_backoff": 0.8,          # 重试退避基数（秒），指数增长
    "search_workers": 12,          # 聚合搜索并发书源数
    "search_limit": 30,            # 每个书源最多取多少条搜索结果
    "search_deadline": 25,         # 搜索时限（秒）：到点先返回已收集结果，0 = 不限
    "health_threshold": 3,         # 连续失败多少次进入冷却
    "health_cooldown": 90,         # 冷却秒数
    "proxy": "",                   # 代理地址，如 http://127.0.0.1:7890
    "auto_resume": True,           # 启动时自动继续排队中的任务
    "seed_done": False,            # 是否已写入首次启动的示例书源
    "reader_font_size": 17,        # 阅读器正文字号（磅）
    "reader_theme": "paper",       # 阅读器主题：paper 纸白 / sepia 暖黄 / green 护眼 / dark 夜间
    "reader_toc_open": True,       # 阅读器默认展开目录面板
}

_LIMITS = {
    "max_parallel_tasks": (1, 4),
    "chapter_workers": (1, 16),
    "max_retries": (0, 6),
    "retry_backoff": (0.1, 5.0),
    "search_workers": (1, 24),
    "search_limit": (1, 100),
    "search_deadline": (0, 180),
    "health_threshold": (1, 10),
    "health_cooldown": (5, 1800),
}


class Settings:
    def __init__(self, db):
        self.db = db
        self._defaults = copy.deepcopy(DEFAULTS)
        self._defaults["download_dir"] = str(paths.default_download_dir())

    def default(self, key: str):
        return self._defaults.get(key)


def get(settings: Settings, key: str):
    v = settings.db.kv_get("setting:" + key, None)
    if v is None:
        v = settings.default(key)
    if key in _LIMITS and isinstance(v, (int, float)):
        lo, hi = _LIMITS[key]
        if key in ("max_parallel_tasks", "chapter_workers", "max_retries", "search_workers", "search_limit", "search_deadline", "health_threshold", "health_cooldown"):
            v = int(max(lo, min(hi, v)))
        else:
            v = float(max(lo, min(hi, v)))
    return v


def set_value(settings: Settings, key: str, value) -> None:
    if key in _LIMITS and isinstance(value, (int, float, str)):
        try:
            lo, hi = _LIMITS[key]
            if key in ("retry_backoff",):
                value = float(max(lo, min(hi, float(value))))
            else:
                value = int(max(lo, min(hi, int(float(value)))))
        except Exception:
            value = settings.default(key)
    settings.db.kv_set("setting:" + key, value)


def all_values(settings: Settings) -> dict:
    return {k: get(settings, k) for k in DEFAULTS}


def download_dir(settings: Settings) -> str:
    d = str(get(settings, "download_dir") or "").strip()
    return d or str(paths.default_download_dir())