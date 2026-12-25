"""结构化 JSON 日志：每条一行，带 `trace_id`，可附加 `task_id` / `run_id` 等字段。

规则：CLI 业务结果走 stdout，日志一律走 stderr；密钥不进日志（本模块不主动读取任何密钥）。
"""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import TextIO

_trace_id: ContextVar[str] = ContextVar("traceproof_trace_id", default="-")

_LOGGER_NAME = "traceproof"
_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "taskName"}


def set_trace_id(value: str) -> None:
    _trace_id.set(value)


def get_trace_id() -> str:
    return _trace_id.get()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            "trace_id": _trace_id.get(),
        }
        for key, value in record.__dict__.items():
            if key in _RESERVED or key.startswith("_"):
                continue
            payload[key] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def parse_level(level: str) -> int:
    value = getattr(logging, str(level).upper(), None)
    if not isinstance(value, int):
        raise ValueError(f"未知日志级别：{level}（可选 DEBUG / INFO / WARNING / ERROR）")
    return value


def configure_logging(level: str = "INFO", stream: TextIO | None = None) -> None:
    """配置 `traceproof` logger 输出 JSON 行到 stderr（重复调用会重置 handler）。"""
    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(parse_level(level))
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.propagate = False


def get_logger(name: str = _LOGGER_NAME) -> logging.Logger:
    if name == _LOGGER_NAME or name.startswith(_LOGGER_NAME + "."):
        return logging.getLogger(name)
    return logging.getLogger(f"{_LOGGER_NAME}.{name}")
