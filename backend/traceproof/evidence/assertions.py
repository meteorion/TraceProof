"""断言求值引擎（G2-3）：expected / actual 比较与逐条断言状态。

- 支持的比较算子：eq / neq / contains / not_contains / regex / gte / lte / exists；
- 断言 actual 由 Runner 采集（`raw_result["assertions"]`），本模块只做纯求值：
  - 匹配 → `matched`
  - 不匹配 → `mismatched`
  - 缺 expected / 缺证据 / 不支持的断言类型 / 正则不合法 → `unresolved`
- 判定引擎（`verdict.py`）据逐条状态与证据完整度归并出 Verdict 五态。
"""

from __future__ import annotations

import math
import re
from typing import Any

COMPARATORS: frozenset[str] = frozenset(
    {"eq", "neq", "contains", "not_contains", "regex", "gte", "lte", "exists"}
)
MISSING_EVIDENCE_RESOLUTIONS: frozenset[str] = frozenset({"missing_evidence"})


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _as_number(value: Any) -> float | None:
    if _is_number(value):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _normalize_text(value: str) -> str:
    return value.strip()


def compare_values(actual: Any, expected: Any, comparator: str) -> bool:
    """比较算子实现（纯函数；不合法算子抛 ValueError）。"""
    if comparator not in COMPARATORS:
        raise ValueError(f"未知比较算子：{comparator}")
    if comparator == "exists":
        return actual is not None
    if comparator == "eq":
        if isinstance(actual, bool) or isinstance(expected, bool):
            return actual is expected
        if _is_number(actual) and _is_number(expected):
            return math.isclose(float(actual), float(expected), rel_tol=0.0, abs_tol=1e-9)
        if isinstance(actual, str) and isinstance(expected, str):
            return _normalize_text(actual) == _normalize_text(expected)
        if actual is None or expected is None:
            return actual is expected
        return bool(actual == expected)
    if comparator == "neq":
        return not compare_values(actual, expected, "eq")
    if comparator == "contains":
        if actual is None:
            return False
        if isinstance(actual, str):
            return str(expected) in actual
        if isinstance(actual, dict):
            return expected in actual or str(expected) in actual
        if isinstance(actual, (list, tuple)):
            return any(compare_values(item, expected, "eq") for item in actual)
        return str(expected) in str(actual)
    if comparator == "not_contains":
        if actual is None:
            return True
        if isinstance(actual, str):
            return str(expected) not in actual
        if isinstance(actual, dict):
            return expected not in actual and str(expected) not in actual
        if isinstance(actual, (list, tuple)):
            return not any(compare_values(item, expected, "eq") for item in actual)
        return str(expected) not in str(actual)
    if comparator == "regex":
        if not isinstance(actual, str):
            return False
        if not isinstance(expected, str):
            raise ValueError("regex 的 expected 必须是字符串")
        try:
            return re.search(expected, actual) is not None
        except re.error as exc:
            raise ValueError(f"正则表达式不合法：{exc}") from exc
    # gte / lte
    left = _as_number(actual)
    right = _as_number(expected)
    if left is None or right is None:
        return False
    return left >= right if comparator == "gte" else left <= right


def _evaluation(
    record: dict[str, Any],
    *,
    status: str,
    reason_code: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    return {
        "key": record.get("key"),
        "kind": record.get("kind"),
        "target": record.get("target"),
        "step_key": record.get("step_key"),
        "comparator": record.get("comparator", "eq"),
        "expected": record.get("expected"),
        "actual": record.get("actual"),
        "extract": record.get("extract"),
        "status": status,
        "reason_code": reason_code,
        "reason": reason,
    }


def evaluate_assertion_record(record: dict[str, Any]) -> dict[str, Any]:
    """求值一条 Runner 断言记录（`raw_result["assertions"][i]`）。"""
    expected = record.get("expected")
    if expected is None:
        return _evaluation(
            record, status="unresolved", reason_code="expected_missing", reason="断言缺少 expected"
        )
    kind = record.get("kind")
    resolution = record.get("resolution") or "resolved"
    detail = record.get("resolution_detail")
    if resolution in MISSING_EVIDENCE_RESOLUTIONS:
        return _evaluation(
            record,
            status="unresolved",
            reason_code="evidence_missing",
            reason=detail or "缺少断言所需证据",
        )
    if resolution == "unsupported_kind":
        return _evaluation(
            record,
            status="unresolved",
            reason_code="unsupported_assertion_kind",
            reason=detail or f"不支持的断言类型：{kind}",
        )
    if resolution != "resolved":
        # 目标元素 / 抓包条目 / JSON 字段不存在：按“实际值不存在”参与比较
        if detail and "截断" in str(detail):
            return _evaluation(
                record,
                status="unresolved",
                reason_code="evidence_missing",
                reason=f"证据被截断，无法取得 actual：{detail}",
            )
        comparator = record.get("comparator", "eq")
        try:
            matched = compare_values(None, expected, comparator)
        except ValueError as exc:
            return _evaluation(record, status="unresolved", reason_code="invalid_expected", reason=str(exc))
        return _evaluation(
            record,
            status="matched" if matched else "mismatched",
            reason_code=None if matched else "assertion_mismatch",
            reason=detail if not matched else None,
        )
    comparator = record.get("comparator", "eq")
    try:
        matched = compare_values(record.get("actual"), expected, comparator)
    except ValueError as exc:
        return _evaluation(record, status="unresolved", reason_code="invalid_expected", reason=str(exc))
    if matched:
        return _evaluation(record, status="matched")
    return _evaluation(
        record,
        status="mismatched",
        reason_code="assertion_mismatch",
        reason=f"{record.get('target')} 期望 {expected!r}（{comparator}），实际 {record.get('actual')!r}",
    )


def evaluate_assertions(raw_result: dict[str, Any]) -> list[dict[str, Any]]:
    """对一条 `raw_result` 的全部断言求值；无断言返回空列表（判定引擎将判 cannot_verify）。"""
    records = raw_result.get("assertions")
    if not isinstance(records, list):
        return []
    return [evaluate_assertion_record(item) for item in records if isinstance(item, dict)]


__all__ = [
    "COMPARATORS",
    "MISSING_EVIDENCE_RESOLUTIONS",
    "compare_values",
    "evaluate_assertion_record",
    "evaluate_assertions",
]
