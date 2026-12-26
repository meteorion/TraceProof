"""证据归一化与脱敏（G2-2）：关键头过滤、文本脱敏、响应体上限、必需证据类型。

即使 Runner 已在采集阶段过滤过一遍，证据包构建时仍做一次防御性归一化（任何来源的
原始抓包都必须经过本模块才能进入内容寻址存储）。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from traceproof.core.contracts.enums import EvidenceKind
from traceproof_runner.redact import filter_headers, normalize_url, redact_text

REQUIRED_KINDS: tuple[EvidenceKind, ...] = (
    EvidenceKind.SCREENSHOT,
    EvidenceKind.DOM_SNAPSHOT,
    EvidenceKind.NETWORK,
    EvidenceKind.CONSOLE,
)
OPTIONAL_KINDS: tuple[EvidenceKind, ...] = (EvidenceKind.TRACE,)
ALL_KINDS: tuple[EvidenceKind, ...] = REQUIRED_KINDS + OPTIONAL_KINDS

KIND_LABELS: dict[EvidenceKind, str] = {
    EvidenceKind.SCREENSHOT: "页面截图",
    EvidenceKind.DOM_SNAPSHOT: "DOM 快照",
    EvidenceKind.NETWORK: "Network 抓包",
    EvidenceKind.CONSOLE: "Console 日志",
    EvidenceKind.TRACE: "Playwright trace",
}

FILE_BY_KIND: dict[EvidenceKind, str] = {
    EvidenceKind.SCREENSHOT: "screenshot.png",
    EvidenceKind.DOM_SNAPSHOT: "dom.html",
    EvidenceKind.NETWORK: "network.json",
    EvidenceKind.CONSOLE: "console.json",
    EvidenceKind.TRACE: "trace.zip",
}

CONTENT_TYPE_BY_KIND: dict[EvidenceKind, str] = {
    EvidenceKind.SCREENSHOT: "image/png",
    EvidenceKind.DOM_SNAPSHOT: "text/html; charset=utf-8",
    EvidenceKind.NETWORK: "application/json",
    EvidenceKind.CONSOLE: "application/json",
    EvidenceKind.TRACE: "application/zip",
}

FULL_RETENTION_KINDS: frozenset[EvidenceKind] = frozenset(
    {EvidenceKind.SCREENSHOT, EvidenceKind.DOM_SNAPSHOT, EvidenceKind.TRACE, EvidenceKind.VIDEO}
)
SUMMARY_RETENTION_KINDS: frozenset[EvidenceKind] = frozenset(
    {
        EvidenceKind.NETWORK,
        EvidenceKind.CONSOLE,
        EvidenceKind.DB_SNAPSHOT,
        EvidenceKind.LOG,
    }
)

MAX_REQUEST_BODY_BYTES = 16 * 1024


def sanitize_network_entries(
    raw_entries: Any, *, body_max_bytes: int
) -> tuple[list[dict[str, Any]], bool, bool]:
    """归一化抓包条目：重建允许字段、过滤关键字头、脱敏、响应体截断。

    返回 `(entries, redacted, truncated)`。
    """
    entries: list[dict[str, Any]] = []
    redacted = False
    truncated_any = False
    if not isinstance(raw_entries, list):
        return entries, True, False
    for index, raw in enumerate(raw_entries):
        if not isinstance(raw, dict):
            redacted = True
            continue
        url = normalize_url(str(raw.get("url") or ""))
        request = raw.get("request") if isinstance(raw.get("request"), dict) else {}
        req_headers, req_changed = filter_headers(request.get("headers") or {})
        redacted = redacted or req_changed
        req_body_raw = request.get("body")
        req_body: str | None = None
        if isinstance(req_body_raw, str):
            encoded = req_body_raw.encode("utf-8")
            if len(encoded) > MAX_REQUEST_BODY_BYTES:
                req_body_raw = encoded[:MAX_REQUEST_BODY_BYTES].decode("utf-8", "ignore")
                redacted = True
            req_body, body_changed = redact_text(req_body_raw)
            redacted = redacted or bool(body_changed)
        response_out: dict[str, Any] | None = None
        raw_response = raw.get("response")
        if isinstance(raw_response, dict):
            resp_headers, resp_changed = filter_headers(raw_response.get("headers") or {})
            redacted = redacted or resp_changed
            body_raw = raw_response.get("body")
            body_text: str | None = None
            item_truncated = bool(raw_response.get("truncated"))
            if isinstance(body_raw, str):
                encoded = body_raw.encode("utf-8")
                if len(encoded) > body_max_bytes:
                    body_raw = encoded[:body_max_bytes].decode("utf-8", "ignore")
                    item_truncated = True
                    redacted = True
                body_text, body_changed = redact_text(body_raw)
                redacted = redacted or bool(body_changed)
            truncated_any = truncated_any or item_truncated
            response_out = {
                "status": raw_response.get("status", raw.get("status")),
                "headers": resp_headers,
                "content_type": str(raw_response.get("content_type") or ""),
                "body": body_text,
                "body_bytes": raw_response.get("body_bytes"),
                "truncated": item_truncated,
                "error": raw_response.get("error"),
            }
        failure_value: str | None = None
        if raw.get("failure") is not None:
            failure_value, failure_changed = redact_text(str(raw.get("failure")))
            redacted = redacted or bool(failure_changed)
        entries.append(
            {
                "seq": int(raw.get("seq", index + 1)),
                "method": str(raw.get("method") or "?"),
                "url": url,
                "path": str(raw.get("path") or urlsplit(url).path),
                "resource_type": str(raw.get("resource_type") or "?"),
                "status": raw.get("status"),
                "request": {"headers": req_headers, "body": req_body},
                "response": response_out,
                "failure": failure_value,
            }
        )
    entries.sort(key=lambda item: item["seq"])
    return entries, redacted, truncated_any


def sanitize_console_entries(raw_entries: Any) -> tuple[list[dict[str, Any]], bool]:
    entries: list[dict[str, Any]] = []
    redacted = False
    if not isinstance(raw_entries, list):
        return entries, True
    for index, raw in enumerate(raw_entries):
        if not isinstance(raw, dict):
            redacted = True
            continue
        text, changed = redact_text(str(raw.get("text") or ""))
        redacted = redacted or bool(changed)
        entries.append(
            {
                "seq": int(raw.get("seq", index + 1)),
                "type": str(raw.get("type") or "log"),
                "text": text or "",
            }
        )
    return entries, redacted


def compute_completeness(
    present_required: dict[EvidenceKind, bool], truncated_required: set[EvidenceKind]
) -> float:
    """必需证据完整度：present 且未截断才算完整；4 项全完整为 1.0，否则严格 < 1。"""
    total = len(REQUIRED_KINDS)
    complete = sum(
        1 for kind in REQUIRED_KINDS if present_required.get(kind) and kind not in truncated_required
    )
    return round(complete / total, 4)


__all__ = [
    "ALL_KINDS",
    "CONTENT_TYPE_BY_KIND",
    "FILE_BY_KIND",
    "FULL_RETENTION_KINDS",
    "KIND_LABELS",
    "OPTIONAL_KINDS",
    "REQUIRED_KINDS",
    "SUMMARY_RETENTION_KINDS",
    "compute_completeness",
    "sanitize_console_entries",
    "sanitize_network_entries",
]
