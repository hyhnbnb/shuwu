"""统一错误类型：把网络、HTTP、解析、配置等异常整理成可读的中文信息。"""

from __future__ import annotations


class AppError(Exception):
    """应用内可展示给用户的错误基类。"""

    kind = "error"

    def __init__(self, message: str, *, kind: str | None = None, detail: str = "",
                 retryable: bool = False, status: int | None = None, url: str = ""):
        super().__init__(message)
        self.message = message
        if kind:
            self.kind = kind
        self.detail = detail
        self.retryable = retryable
        self.status = status
        self.url = url

    def __str__(self) -> str:  # pragma: no cover - 简单代理
        return self.message


class FetchError(AppError):
    """网络 / HTTP 层错误。kind: timeout | network | http | blocked | cancelled | protocol"""

    kind = "network"


class ParseError(AppError):
    """解析失败：选择器不匹配、结构变化、响应格式异常等。"""

    kind = "parse"


class ContentEmptyError(ParseError):
    kind = "empty"


class SourceConfigError(AppError):
    """书源配置不合法。"""

    kind = "config"


def friendly_error(exc: BaseException) -> str:
    """把任意异常转成一行中文说明。"""
    if isinstance(exc, AppError):
        return exc.message or str(exc)
    if isinstance(exc, MemoryError):
        return "内存不足，操作未能完成"
    if isinstance(exc, KeyboardInterrupt):
        return "已中断"
    text = str(exc).strip() or type(exc).__name__
    return f"{type(exc).__name__}: {text}"