"""G2-3 断言求值引擎单元测试：全比较算子表驱动 + expected/actual 求值状态。"""

from __future__ import annotations

import pytest

from traceproof.evidence import compare_values, evaluate_assertion_record, evaluate_assertions


@pytest.mark.parametrize(
    ("actual", "expected", "comparator", "expected_result"),
    [
        (1, 1, "eq", True),
        (1.0, 1, "eq", True),
        (169.2, 169.2000000001, "eq", True),
        (169.2, 169.3, "eq", False),
        ("¥169.20", " ¥169.20 ", "eq", True),
        ("¥169.20", "¥196.20", "eq", False),
        (True, True, "eq", True),
        (True, 1, "eq", False),
        (None, None, "eq", True),
        (1, 1, "neq", False),
        ("a", "b", "neq", True),
        ("¥169.20", "169", "contains", True),
        ("¥169.20", "169.20", "contains", True),
        ("¥169.20", "196", "contains", False),
        ({"code": "ok"}, "code", "contains", True),
        (["pass", "fail"], "pass", "contains", True),
        (["pass"], "fail", "contains", False),
        (None, "x", "contains", False),
        ("¥169.20", "196", "not_contains", True),
        ("¥169.20", "169", "not_contains", False),
        ({"code": "ok"}, "code", "not_contains", False),
        (["pass"], "fail", "not_contains", True),
        (None, "x", "not_contains", True),
        ("¥169.20", r"¥\d+\.\d{2}", "regex", True),
        ("¥169.20", r"^169", "regex", False),
        (169.2, r"169", "regex", False),
        (5, 3, "gte", True),
        (3, 3, "gte", True),
        (2, 3, "gte", False),
        ("5.5", "5", "gte", True),
        ("abc", 1, "gte", False),
        (2, 3, "lte", True),
        (3, 3, "lte", True),
        (4, 3, "lte", False),
        ("2.5", 3, "lte", True),
        (0, 0, "exists", True),
        ("", "", "exists", True),
        (None, 1, "exists", False),
        (None, None, "exists", False),
    ],
)
def test_compare_values_table(actual, expected, comparator: str, expected_result: bool) -> None:
    assert compare_values(actual, expected, comparator) is expected_result


def test_compare_values_invalid_comparator_and_regex() -> None:
    with pytest.raises(ValueError, match="未知比较算子"):
        compare_values(1, 1, "between")
    with pytest.raises(ValueError, match="regex"):
        compare_values("abc", 123, "regex")


def _record(**overrides) -> dict:
    base = {
        "key": "a1",
        "kind": "ui_text",
        "target": "[data-testid='payable-amount']",
        "comparator": "eq",
        "expected": "¥169.20",
        "actual": "¥169.20",
        "resolution": "resolved",
        "resolution_detail": None,
        "step_key": "s8",
        "extract": None,
    }
    base.update(overrides)
    return base


def test_evaluate_matched_and_mismatched() -> None:
    matched = evaluate_assertion_record(_record())
    assert matched["status"] == "matched"
    assert matched["reason_code"] is None
    assert matched["expected"] == "¥169.20"
    assert matched["actual"] == "¥169.20"

    mismatched = evaluate_assertion_record(_record(actual="¥196.20"))
    assert mismatched["status"] == "mismatched"
    assert mismatched["reason_code"] == "assertion_mismatch"
    assert "¥169.20" in mismatched["reason"] and "¥196.20" in mismatched["reason"]


def test_evaluate_expected_missing_is_unresolved() -> None:
    result = evaluate_assertion_record(_record(expected=None))
    assert result["status"] == "unresolved"
    assert result["reason_code"] == "expected_missing"
    assert result["actual"] == "¥169.20"


def test_evaluate_missing_evidence_is_unresolved() -> None:
    result = evaluate_assertion_record(
        _record(
            kind="api_json",
            resolution="missing_evidence",
            resolution_detail="Network 抓包未启用",
            actual=None,
        )
    )
    assert result["status"] == "unresolved"
    assert result["reason_code"] == "evidence_missing"


def test_evaluate_unsupported_kind() -> None:
    result = evaluate_assertion_record(_record(kind="db_row", resolution="unsupported_kind"))
    assert result["status"] == "unresolved"
    assert result["reason_code"] == "unsupported_assertion_kind"


def test_evaluate_resolution_failure_compares_against_none() -> None:
    # target_not_found → actual 视为 None：eq 判 mismatch
    mismatch = evaluate_assertion_record(_record(resolution="target_not_found", actual=None))
    assert mismatch["status"] == "mismatched"
    assert mismatch["actual"] is None
    # exists 断言期望元素存在：actual=None → mismatch
    exists = evaluate_assertion_record(
        _record(comparator="exists", expected="visible", resolution="target_not_found", actual=None)
    )
    assert exists["status"] == "mismatched"
    # neq 期望不相等：actual=None ≠ "x" → matched
    neq = evaluate_assertion_record(
        _record(comparator="neq", expected="visible", resolution="target_not_found", actual=None)
    )
    assert neq["status"] == "matched"
    # 截断导致取不到 actual → unresolved evidence_missing
    truncated = evaluate_assertion_record(
        _record(
            kind="api_json",
            resolution="extract_missing",
            resolution_detail="响应体被截断（超过上限）",
            actual=None,
        )
    )
    assert truncated["status"] == "unresolved"
    assert truncated["reason_code"] == "evidence_missing"


def test_evaluate_invalid_regex_expected() -> None:
    result = evaluate_assertion_record(_record(comparator="regex", expected="[", actual="abc"))
    assert result["status"] == "unresolved"
    assert result["reason_code"] == "invalid_expected"


def test_evaluate_assertions_empty_and_list() -> None:
    assert evaluate_assertions({}) == []
    assert evaluate_assertions({"assertions": "bad"}) == []
    evaluations = evaluate_assertions(
        {
            "assertions": [
                _record(key="a1"),
                _record(key="a2", actual="¥196.20"),
                {"key": "a3", "kind": "ui_text", "target": "#x", "expected": None, "actual": "x"},
            ]
        }
    )
    assert [item["key"] for item in evaluations] == ["a1", "a2", "a3"]
    assert [item["status"] for item in evaluations] == ["matched", "mismatched", "unresolved"]
