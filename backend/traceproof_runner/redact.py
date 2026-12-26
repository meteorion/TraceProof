"""证据脱敏与归一化工具（Runner 采集时即过滤，关键头不落盘）。

- 敏感头（`authorization` / `cookie` / `set-cookie` 等）在采集阶段就丢弃，不写内存日志、
  不写 raw 目录，也不进证据包（G2 门禁：关键头不落盘）；
- URL 去掉 fragment，敏感查询参数值替换为 `***`；
- 自由文本中的邮箱 / 手机号 / Bearer 令牌脱敏为占位符。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SENSITIVE_HEADER_NAMES = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-auth-token",
        "x-access-token",
        "x-session-token",
        "x-csrf-token",
        "x-xsrf-token",
    }
)
_SENSITIVE_HEADER_MARKERS = ("authorization", "cookie", "token", "secret", "api-key", "apikey", "x-auth")
_SENSITIVE_QUERY_KEYS = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "key",
        "api_key",
        "password",
        "secret",
        "session",
        "sessionid",
    }
)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")


def is_sensitive_header(name: str) -> bool:
    lowered = name.strip().lower()
    if lowered in SENSITIVE_HEADER_NAMES:
        return True
    return any(marker in lowered for marker in _SENSITIVE_HEADER_MARKERS)


def filter_headers(headers: Mapping[str, Any] | None) -> tuple[dict[str, str], bool]:
    """丢弃敏感头并脱敏剩余头值。返回 `(过滤后的头, 是否发生过滤/脱敏)`。"""
    cleaned: dict[str, str] = {}
    changed = False
    for name, value in (headers or {}).items():
        header_name = str(name)
        if is_sensitive_header(header_name):
            changed = True
            continue
        raw_value = str(value)
        masked, was_masked = redact_text(raw_value)
        if was_masked:
            changed = True
        cleaned[header_name] = masked
    return cleaned, changed


def redact_text(text: str | None) -> tuple[str | None, bool]:
    """自由文本脱敏：邮箱 / 手机号 / Bearer 令牌。"""
    if text is None:
        return None, False
    masked = _EMAIL_RE.sub("<email>", text)
    masked = _PHONE_RE.sub("<phone>", masked)
    masked = _BEARER_RE.sub("Bearer <redacted>", masked)
    return masked, masked != text


def redact_value(value: Any) -> tuple[Any, bool]:
    """递归脱敏 JSON 值（字符串叶子走 `redact_text`）。"""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        changed = False
        items = []
        for item in value:
            masked, item_changed = redact_value(item)
            changed = changed or item_changed
            items.append(masked)
        return items, changed
    if isinstance(value, dict):
        changed = False
        result: dict[str, Any] = {}
        for key, item in value.items():
            masked, item_changed = redact_value(item)
            changed = changed or item_changed
            result[key] = masked
        return result, changed
    return value, False


def normalize_url(url: str) -> str:
    """URL 归一化：去掉 fragment；敏感查询参数值替换为 `***`；查询参数按名称排序。"""
    parts = urlsplit(url)
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    normalized_pairs: list[tuple[str, str]] = []
    for key, value in query_pairs:
        if key.lower() in _SENSITIVE_QUERY_KEYS:
            normalized_pairs.append((key, "***"))
        else:
            normalized_pairs.append((key, value))
    normalized_pairs.sort(key=lambda pair: (pair[0], pair[1]))
    query = urlencode(normalized_pairs)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


__all__ = [
    "SENSITIVE_HEADER_NAMES",
    "filter_headers",
    "is_sensitive_header",
    "normalize_url",
    "redact_text",
    "redact_value",
]
