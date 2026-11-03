"""统一日志（V5.1 重构）

单点装配：root logger + RichHandler（rich 已是项目依赖，与终端表格同风格）。
StructuredLogger 保留为门面（info/warning/error/debug/exception/timed 签名不变，
全部调用点零改动），内部只做 LogContext → message 尾部 key=value 渲染。

级别优先级：FCLI_LOG_LEVEL 环境变量 > Settings.log_level > WARNING（CLI 默认安静，INFO 不刷屏）。
"""

import logging
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from rich.logging import RichHandler

# 默认日志格式（RichHandler 自带时间/级别/名字渲染，message 保持简洁）
DEFAULT_FORMAT = "%(message)s"

_CONFIGURED = False


@dataclass
class LogContext:
    """日志上下文"""

    operation: str
    market: str | None = None
    code: str | None = None
    source: str | None = None
    cache_hit: bool | None = None
    duration_ms: float | None = None
    error: str | None = None
    extra: dict[str, Any] | None = None

    def to_kv(self) -> str:
        """渲染为 `k=v k=v` 键值串（排除 operation，它已体现在 message 里）。"""
        parts: list[str] = []
        if self.market:
            parts.append(f"market={self.market}")
        if self.code:
            parts.append(f"code={self.code}")
        if self.source:
            parts.append(f"source={self.source}")
        if self.cache_hit is not None:
            parts.append(f"cache_hit={self.cache_hit}")
        if self.duration_ms is not None:
            parts.append(f"duration_ms={round(self.duration_ms, 2)}")
        if self.error:
            parts.append(f"error={self.error}")
        if self.extra:
            parts.extend(f"{k}={v}" for k, v in self.extra.items())
        return " ".join(parts)

    # 兼容旧字段名（to_dict 曾被外部用于 JSON 渲染）
    def to_dict(self) -> dict[str, Any]:
        result = {"operation": self.operation, "timestamp": datetime.now().isoformat()}
        kv = self.to_kv()
        if kv:
            result["context"] = kv
        return result


def _resolve_level() -> int:
    """默认 WARNING（CLI 输出安静）；FCLI_LOG_LEVEL=INFO/DEBUG 可开诊断日志。"""
    level_str = os.environ.get("FCLI_LOG_LEVEL", "").upper()
    if not level_str:
        try:
            from fcli.config import config

            level_str = config.log_level.upper()
        except Exception:
            level_str = "WARNING"
    return getattr(logging, level_str, logging.WARNING)


def configure_logging() -> None:
    """单点装配 root logger + RichHandler（幂等）。"""
    global _CONFIGURED
    if _CONFIGURED:
        return
    handler = RichHandler(
        rich_tracebacks=True,
        show_path=False,
        markup=False,
    )
    handler.setFormatter(logging.Formatter(DEFAULT_FORMAT))
    root = logging.getLogger()
    root.setLevel(_resolve_level())
    root.addHandler(handler)
    _CONFIGURED = True


class StructuredLogger:
    """结构化日志门面 —— 全部走 root 单 sink。"""

    def __init__(self, name: str, level: int | None = None):
        configure_logging()
        self.logger = logging.getLogger(name)
        if level is not None:
            self.logger.setLevel(level)

    def _render(self, message: str, context: LogContext | None) -> str:
        if context is None:
            return message
        kv = context.to_kv()
        return f"{message} | {kv}" if kv else message

    def _log(self, level: int, message: str, *args, context: LogContext | None = None, **kwargs):
        rendered = self._render(message, context)
        if args:  # 允许常规 % 格式化参数
            rendered = rendered % args
        self.logger.log(level, rendered, **kwargs)

    def info(self, message: str, *args, context: LogContext | None = None):
        self._log(logging.INFO, message, *args, context=context)

    def warning(self, message: str, *args, context: LogContext | None = None):
        self._log(logging.WARNING, message, *args, context=context)

    def error(self, message: str, *args, context: LogContext | None = None):
        self._log(logging.ERROR, message, *args, context=context)

    def debug(self, message: str, *args, context: LogContext | None = None):
        self._log(logging.DEBUG, message, *args, context=context)

    def exception(self, message: str, *args, context: LogContext | None = None):
        self.logger.exception(self._render(message, context), *args)

    @contextmanager
    def timed(self, operation: str, **context_kwargs):
        """计时上下文管理器"""
        start_time = time.time()
        context = LogContext(operation=operation, **context_kwargs)

        try:
            yield context
        except Exception as e:
            context.error = str(e)
            self.error(f"{operation} failed", context)
            raise
        finally:
            context.duration_ms = (time.time() - start_time) * 1000
            self.info(f"{operation} completed", context)


# 预定义的日志器
quote_logger = StructuredLogger("fcli.quote")
cache_logger = StructuredLogger("fcli.cache")
http_logger = StructuredLogger("fcli.http")


def get_logger(name: str) -> StructuredLogger:
    """获取结构化日志器"""
    return StructuredLogger(name)
