"""定位器注册表纯函数 / 静默失效检查单测（MS4 T4-2 G4-2）。"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from traceproof.assets.locators import (
    STRATEGY_PRIORITY,
    LocatorCheckRequest,
    LocatorCreate,
    PageElement,
    evaluate_locator_staleness,
    evaluate_locators_staleness,
    normalize_rank,
    strategy_priority,
    validate_rank,
)


def _locator(
    *,
    locator_id: str = "LOC-00000001",
    name: str = "提交订单按钮",
    strategy: str = "role",
    value: str = 'button[name="提交订单"]',
) -> dict[str, Any]:
    return {"id": locator_id, "name": name, "strategy": strategy, "value": value}


@pytest.mark.parametrize(
    ("strategy", "expected"),
    [("role", 10), ("testid", 20), ("css", 100)],
)
def test_strategy_priority_defaults(strategy: str, expected: int) -> None:
    assert strategy_priority(strategy) == expected
    assert STRATEGY_PRIORITY[strategy] == expected
    assert normalize_rank(strategy) == expected


def test_strategy_priority_rejects_unknown_strategy() -> None:
    with pytest.raises(ValueError, match="未知的定位策略"):
        strategy_priority("xpath")
    with pytest.raises(ValueError, match="未知的定位策略"):
        normalize_rank("xpath")


@pytest.mark.parametrize(
    ("strategy", "rank", "expected"),
    [
        ("role", 1, 1),
        ("role", 10, 10),
        ("role", 19, 19),
        ("testid", 20, 20),
        ("testid", 50, 50),
        ("testid", 99, 99),
        ("css", 100, 100),
        ("css", 500, 500),
        ("css", 999, 999),
    ],
)
def test_normalize_rank_accepts_band_values(strategy: str, rank: int, expected: int) -> None:
    assert validate_rank(strategy, rank) == expected
    assert normalize_rank(strategy, rank) == expected


@pytest.mark.parametrize(
    ("strategy", "rank"),
    [
        ("role", 0),
        ("role", 20),
        ("role", 100),
        ("role", 1000),
        ("testid", 10),
        ("testid", 19),
        ("testid", 100),
        ("css", 19),
        ("css", 99),
        ("css", 1000),
        ("role", "10"),
        ("role", True),
    ],
)
def test_validate_rank_rejects_values_outside_strategy_band(strategy: str, rank: Any) -> None:
    with pytest.raises(ValueError):
        validate_rank(strategy, rank)
    with pytest.raises(ValueError):
        normalize_rank(strategy, rank)


def test_locator_create_defaults_rank_and_validates_bands() -> None:
    payload = LocatorCreate.model_validate(
        {
            "project_id": "proj-demo",
            "case_id": "TC-0142",
            "name": "提交订单按钮",
            "strategy": "role",
            "value": 'button[name="提交订单"]',
        }
    )
    assert payload.rank is None
    assert payload.project_id == "proj-demo"
    assert normalize_rank(payload.strategy, payload.rank) == 10

    normalized = LocatorCreate.model_validate(
        {
            "name": "旧样式",
            "strategy": "css",
            "value": "#legacy-submit",
            "rank": 150,
        }
    )
    assert normalized.rank == 150
    assert normalized.project_id is None
    assert normalized.case_id is None

    with pytest.raises(ValidationError, match="rank"):
        LocatorCreate.model_validate(
            {
                "name": "错档",
                "strategy": "role",
                "value": "button",
                "rank": 50,
            }
        )


def test_locator_create_rejects_unknown_fields_bad_strategy_and_bad_role_value() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        LocatorCreate.model_validate({"name": "x", "strategy": "testid", "value": "x", "unexpected": 1})
    with pytest.raises(ValidationError):
        LocatorCreate.model_validate({"name": "x", "strategy": "xpath", "value": "//button"})
    with pytest.raises(ValidationError, match="role 定位器格式"):
        LocatorCreate.model_validate({"name": "x", "strategy": "role", "value": "button[aria-label=x]"})
    with pytest.raises(ValidationError):
        LocatorCreate.model_validate({"name": "x", "strategy": "css", "value": "  "})
    with pytest.raises(ValidationError, match="name 不能为空"):
        LocatorCreate.model_validate({"name": "x", "strategy": "role", "value": 'button[name="  "]'})


def test_page_element_rejects_unknown_fields_and_empty_css_item() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        PageElement.model_validate({"role": "button", "unexpected": 1})
    with pytest.raises(ValidationError, match="css 选择器不能为空"):
        PageElement(css=("#submit", "  "))


def test_evaluate_role_locator_match_and_stale_fallback() -> None:
    element = PageElement(
        role="button",
        name="提交订单",
        testid="submit-btn",
        css=("#submit",),
    )
    matched = evaluate_locator_staleness(_locator(), [element])
    assert matched.matched is True
    assert matched.status == "active"
    assert matched.stale_reason is None
    assert matched.candidate_replacement is None
    assert matched.matched_index == 0

    role_only = evaluate_locator_staleness(_locator(value="button"), [element], hint="whatever")
    assert role_only.matched is True

    stale = evaluate_locator_staleness(
        _locator(value='button[name="提交订单"]'),
        [PageElement(role="button", name="取消")],
    )
    assert stale.matched is False
    assert stale.status == "stale"
    assert stale.candidate_replacement == 'button[name="取消"]'
    assert stale.stale_reason is not None
    assert '建议替换为 button[name="取消"]' in stale.stale_reason

    with pytest.raises(ValueError, match="role 定位器格式"):
        evaluate_locator_staleness(_locator(value="button[aria-label=x]"), [element])


def test_evaluate_role_name_match_is_case_and_whitespace_tolerant_on_role_only() -> None:
    element = PageElement(role="  BUTTON ", name="提交  订单")
    # role 大小写无关；name 做空白归一后精确比较。
    assert evaluate_locator_staleness(_locator(value='button[name="提交 订单"]'), [element]).matched
    assert not evaluate_locator_staleness(_locator(value='button[name="取消"]'), [element]).matched


def test_evaluate_testid_and_css_match() -> None:
    element = PageElement(testid=" submit-btn ", css=("#submit  button",))
    testid = evaluate_locator_staleness(
        _locator(name="提交", strategy="testid", value=" submit-btn "), [element]
    )
    assert testid.matched is True
    assert testid.matched_index == 0
    css = evaluate_locator_staleness(_locator(name="提交", strategy="css", value="#submit button"), [element])
    assert css.matched is True


@pytest.mark.parametrize(
    ("element", "hint", "expected"),
    [
        (
            PageElement(
                role="button",
                name="提交订单",
                testid="submit-btn",
                css=("#submit",),
            ),
            "提交订单",
            'button[name="提交订单"]',
        ),
        (
            PageElement(name="提交订单", testid="submit-btn", css=("#submit",)),
            "提交订单",
            "testid=submit-btn",
        ),
        (
            PageElement(name="提交订单", css=("#submit",)),
            "提交订单",
            "css=#submit",
        ),
        (
            PageElement(role="button", testid="submit-btn"),
            "submit",
            "button",
        ),
    ],
)
def test_candidate_replacement_priority_is_role_then_testid_then_css(
    element: PageElement, hint: str, expected: str
) -> None:
    result = evaluate_locator_staleness(
        _locator(name="不匹配的名字", strategy="css", value="#old"),
        [element],
        hint=hint,
    )
    assert result.status == "stale"
    assert result.candidate_replacement == expected
    assert result.stale_reason is not None
    assert f"建议替换为 {expected}" in result.stale_reason


def test_candidate_replacement_quotes_name_and_roundtrips() -> None:
    double_quote_name = PageElement(role="button", name='确认"支付"', testid="pay")
    result = evaluate_locator_staleness(
        _locator(name="确认", strategy="testid", value="old-pay"), [double_quote_name]
    )
    assert result.candidate_replacement == "button[name='确认\"支付\"']"

    single_quote_name = PageElement(role="button", name="Don't pay", testid="pay")
    result_single = evaluate_locator_staleness(
        _locator(name="Don't", strategy="testid", value="old-pay"), [single_quote_name]
    )
    assert result_single.candidate_replacement == 'button[name="Don\'t pay"]'

    both_quotes = PageElement(role="button", name="a\"b'c", testid="pay")
    result_both = evaluate_locator_staleness(
        _locator(name="a\"b'c", strategy="testid", value="old-pay"), [both_quotes]
    )
    assert result_both.candidate_replacement == "button"


def test_staleness_without_hint_chooses_exact_match_then_index() -> None:
    elements = [
        PageElement(role="button", name="提交订单按钮"),
        PageElement(role="button", name="提交订单"),
    ]
    result = evaluate_locator_staleness(_locator(name="提交订单", strategy="css", value="#old"), elements)
    assert result.candidate_replacement == 'button[name="提交订单"]'

    no_hint_elements = [
        PageElement(testid="a", name="甲"),
        PageElement(testid="b", name="乙"),
    ]
    no_hint = evaluate_locator_staleness(
        {"id": "LOC-X", "strategy": "css", "value": "#old"}, no_hint_elements
    )
    assert no_hint.candidate_replacement is None
    assert no_hint.stale_reason is not None
    assert "没有可用候选替换元素" in no_hint.stale_reason


def test_staleness_empty_snapshot_and_invalid_inputs() -> None:
    empty = evaluate_locator_staleness(_locator(), [])
    assert empty.status == "stale"
    assert empty.candidate_replacement is None
    assert empty.stale_reason is not None
    assert "0 个页面元素" in empty.stale_reason

    with pytest.raises(ValueError, match="strategy 非法"):
        evaluate_locator_staleness(_locator(strategy="xpath"), [])
    with pytest.raises(ValueError, match="value 不能为空"):
        evaluate_locator_staleness({"id": "LOC-1", "name": "x", "strategy": "css", "value": "  "}, [])
    with pytest.raises(ValueError, match="候选页面元素非法"):
        evaluate_locator_staleness(_locator(), [{"unexpected": 1}])


def test_evaluate_locators_staleness_batch_preserves_order_and_hints() -> None:
    locators = [
        _locator(locator_id="LOC-1", name="提交", strategy="role", value='button[name="提交订单"]'),
        _locator(locator_id="LOC-2", name="取消", strategy="testid", value="cancel-btn"),
        _locator(locator_id="LOC-3", name="旧样式", strategy="css", value="#legacy"),
    ]
    elements = [
        PageElement(role="button", name="提交订单"),
        PageElement(testid="cancel-btn", name="取消按钮"),
    ]
    results = evaluate_locators_staleness(locators, elements, hints={"LOC-3": "提交订单"})
    assert [result.locator_id for result in results] == ["LOC-1", "LOC-2", "LOC-3"]
    assert [result.status for result in results] == ["active", "active", "stale"]
    assert results[0].matched_index == 0
    assert results[1].matched_index == 1
    assert results[2].candidate_replacement == 'button[name="提交订单"]'
    assert results[2].stale_reason is not None


def test_staleness_result_does_not_accept_unknown_fields_and_check_request_defaults() -> None:
    request = LocatorCheckRequest.model_validate({})
    assert request.elements == ()
    assert request.hint is None
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        LocatorCheckRequest.model_validate({"elements": [], "unexpected": True})
