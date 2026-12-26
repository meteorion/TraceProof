"""断言模板库纯函数 / 契约校验单测（MS4 T4-2 G4-2）。"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from traceproof.assets.assertions import (
    BUILTIN_TEMPLATES,
    TEMPLATE_CATEGORIES,
    TEMPLATE_KINDS,
    AssertionCreate,
    AssertionTemplate,
    builtin_templates,
    instantiate_assertion,
    render_template,
    template_placeholders,
    validate_origin_ref,
)
from traceproof.core.contracts.case_spec import Assertion
from traceproof.core.contracts.enums import AssertionKind, Comparator, ExpectedBasis


def _assertion_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "project_id": "proj-demo",
        "name": "网络响应断言",
        "kind": "network",
        "description": "优惠券接口返回 200",
        "template": {
            "kind": "network",
            "target": "POST /api/coupons",
            "comparator": "eq",
            "expected": 200,
        },
        "basis": "l1_source",
        "origin_ref": "PRD-142#§3.2 AC-3",
    }
    payload.update(overrides)
    return payload


def _citation() -> dict[str, Any]:
    return {
        "source_type": "prd",
        "source_id": "PRD-142",
        "section": "§3.2 AC-3 优惠券叠加",
        "line_start": 42,
        "line_end": 44,
        "quote": "提交优惠券后接口返回 200，code=OK。",
    }


def test_builtin_templates_cover_ui_network_api_json() -> None:
    catalog = builtin_templates()
    assert catalog.total == len(BUILTIN_TEMPLATES) == 4
    assert len(catalog.items) == catalog.total
    assert {item.category for item in catalog.items} == set(TEMPLATE_CATEGORIES)
    assert {item.kind for item in catalog.items} == set(TEMPLATE_KINDS)
    for item in catalog.items:
        assert item.kind in TEMPLATE_CATEGORIES[item.category]
        assert item.template.kind is item.kind
        assert item.template.target
        assert item.slug

    for category, kinds in TEMPLATE_CATEGORIES.items():
        filtered = builtin_templates(category)
        assert filtered.total == len(kinds) or category == "ui"
        assert filtered.items
        assert {item.category for item in filtered.items} == {category}
        assert {item.kind for item in filtered.items} == set(kinds)

    with pytest.raises(ValueError, match="未知的模板类别"):
        builtin_templates("db")


@pytest.mark.parametrize(
    ("basis", "origin_ref", "expected"),
    [
        (ExpectedBasis.L1_SOURCE, "  PRD-142#§3.2 AC-3  ", "PRD-142#§3.2 AC-3"),
        (ExpectedBasis.L1_SOURCE, "PRD-142#L43", "PRD-142#L43"),
        ("l1_source", "PRD-142#https://example.test/ac", "PRD-142#https://example.test/ac"),
        (ExpectedBasis.HUMAN_CONFIRMED, "  human:qa@demo.local ", "human:qa@demo.local"),
        (ExpectedBasis.HUMAN_CONFIRMED, "confirm:HT-261226-001", "confirm:HT-261226-001"),
        ("human_confirmed", "human:张三", "human:张三"),
    ],
)
def test_validate_origin_ref_accepts_basis_shaped_refs(
    basis: ExpectedBasis | str, origin_ref: str, expected: str
) -> None:
    assert validate_origin_ref(basis, origin_ref) == expected


@pytest.mark.parametrize(
    ("basis", "origin_ref"),
    [
        (ExpectedBasis.L1_SOURCE, ""),
        (ExpectedBasis.L1_SOURCE, "PRD-142"),
        (ExpectedBasis.L1_SOURCE, "PRD-142#"),
        (ExpectedBasis.L1_SOURCE, "#L43"),
        (ExpectedBasis.L1_SOURCE, "human:qa@demo.local"),
        (ExpectedBasis.HUMAN_CONFIRMED, "PRD-142#L43"),
        (ExpectedBasis.HUMAN_CONFIRMED, "human:"),
        (ExpectedBasis.HUMAN_CONFIRMED, "reviewer:qa@demo.local"),
        ("unknown_basis", "PRD-142#L43"),
        (ExpectedBasis.L1_SOURCE, "S" * 80 + "#" + "A" * 220),
    ],
)
def test_validate_origin_ref_rejects_invalid_refs(basis: ExpectedBasis | str, origin_ref: str) -> None:
    with pytest.raises(ValueError):
        validate_origin_ref(basis, origin_ref)


def test_validate_origin_ref_rejects_non_string() -> None:
    with pytest.raises(ValueError, match="字符串"):
        validate_origin_ref(ExpectedBasis.L1_SOURCE, 42)  # type: ignore[arg-type]


def test_template_placeholders_and_render_preserve_value_types() -> None:
    template = {
        "kind": "ui_text",
        "target": "按钮 {{label}} / {{ target }}",
        "expected": {
            "文本": "{{expected}}",
            "标签": ["{{label}}", "fixed"],
        },
        "comparator": "eq",
    }
    assert template_placeholders(template) == ("expected", "label", "target")
    rendered = render_template(
        template,
        {
            "label": "提交",
            "target": "主按钮",
            "expected": {"count": 2, "items": ["a"]},
        },
        kind=AssertionKind.UI_TEXT,
    )
    assert rendered.key == "a1"
    assert rendered.kind is AssertionKind.UI_TEXT
    assert rendered.comparator is Comparator.EQ
    assert rendered.target == "按钮 提交 / 主按钮"
    assert rendered.expected == {
        "文本": {"count": 2, "items": ["a"]},
        "标签": ["提交", "fixed"],
    }
    assert rendered.step_key is None


def test_render_template_accepts_template_json_string_and_overrides_step_key() -> None:
    template_json = '{"target": "按钮 {{label}}", "expected": "{{value}}", "step_key": "s1"}'
    rendered = render_template(
        template_json,
        {"label": "提交", "value": "enabled"},
        kind="ui_state",
        key="a3",
        step_key="s2",
    )
    assert rendered.key == "a3"
    assert rendered.step_key == "s2"
    assert rendered.target == "按钮 提交"
    assert rendered.expected == "enabled"


def test_assertion_template_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        AssertionTemplate.model_validate({"target": "按钮", "expected": "x", "unexpected": True})


def test_render_template_requires_exact_param_set() -> None:
    template = {"target": "按钮 {{label}}", "expected": "{{expected}}"}
    with pytest.raises(ValueError, match=r"缺少模板参数：\['expected'\]"):
        render_template(template, {"label": "提交"}, kind="ui_text")
    with pytest.raises(ValueError, match=r"多余模板参数：\['extra'\]"):
        render_template(
            template,
            {"label": "提交", "expected": "enabled", "extra": 1},
            kind="ui_text",
        )
    with pytest.raises(ValueError, match="参数名非法"):
        render_template(template, {"bad-name": "x"}, kind="ui_text")


def test_render_template_rejects_empty_target_and_invalid_kind() -> None:
    with pytest.raises(ValueError, match="target 不能为空"):
        render_template({"target": "{{label}}"}, {"label": "   "}, kind="ui_text")
    with pytest.raises(ValueError, match="不一致"):
        render_template(
            {"kind": "ui_state", "target": "按钮", "expected": "x"},
            kind="ui_text",
        )
    with pytest.raises(ValueError, match="未知的断言类型"):
        render_template({"target": "按钮"}, kind="bogus")
    with pytest.raises(ValueError, match="断言模板库仅支持"):
        render_template({"target": "按钮"}, kind="db")
    with pytest.raises(ValueError, match="模板参数名非法"):
        render_template(
            {"target": "{{label}}", "expected": "{{expected}}"},
            {"label": "x", "expected": "y", "bad-key": "z"},
            kind="ui_text",
        )


def test_template_rejects_non_template_kind() -> None:
    with pytest.raises(ValidationError, match="断言模板库仅支持"):
        AssertionTemplate(kind=AssertionKind.DB, target="SELECT 1")


def test_assertion_create_accepts_valid_payload() -> None:
    payload = AssertionCreate.model_validate(_assertion_payload())
    assert payload.kind is AssertionKind.NETWORK
    assert payload.basis is ExpectedBasis.L1_SOURCE
    assert payload.template.comparator is Comparator.EQ
    assert payload.origin_ref == "PRD-142#§3.2 AC-3"

    human = AssertionCreate.model_validate(
        _assertion_payload(
            name="按钮状态",
            kind="ui_state",
            template={"kind": "ui_state", "target": "提交按钮", "expected": "enabled"},
            basis="human_confirmed",
            origin_ref="human:qa@demo.local",
        )
    )
    assert human.basis is ExpectedBasis.HUMAN_CONFIRMED
    assert human.template.kind is AssertionKind.UI_STATE


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"unexpected": True}, "Extra inputs are not permitted"),
        ({"kind": "db"}, "断言模板库仅支持"),
        (
            {"template": {"kind": "ui_text", "target": "按钮", "expected": "x"}},
            "不一致",
        ),
        ({"basis": "l1_source", "origin_ref": "PRD-142"}, "origin_ref"),
        ({"basis": "human_confirmed", "origin_ref": "human:"}, "origin_ref"),
        (
            {
                "template": {
                    "kind": "network",
                    "target": "GET /x",
                    "comparator": "approximately",
                    "expected": 200,
                }
            },
            "Input should be",
        ),
        (
            {
                "template": {
                    "kind": "network",
                    "target": "GET /x",
                    "expected": 200,
                    "unknown": 1,
                }
            },
            "Extra inputs are not permitted",
        ),
    ],
)
def test_assertion_create_rejects_unknown_or_invalid_fields(overrides: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        AssertionCreate.model_validate(_assertion_payload(**overrides))


def test_instantiate_l1_source_requires_citation_and_builds_assertion() -> None:
    definition = {
        "kind": "network",
        "basis": "l1_source",
        "origin_ref": "PRD-142#§3.2 AC-3",
        "template": {
            "kind": "network",
            "target": "{{method}} {{path}}",
            "comparator": "eq",
            "expected": {"status": 200, "code": "OK"},
        },
    }
    with pytest.raises(ValueError, match="必须提供 citation"):
        instantiate_assertion(definition, {"method": "POST", "path": "/api/coupons"})

    assertion = instantiate_assertion(
        definition,
        {"method": "POST", "path": "/api/coupons"},
        key="a2",
        citation=_citation(),
    )
    assert isinstance(assertion, Assertion)
    assert assertion.key == "a2"
    assert assertion.kind is AssertionKind.NETWORK
    assert assertion.target == "POST /api/coupons"
    assert assertion.expected == {"status": 200, "code": "OK"}
    assert assertion.basis is ExpectedBasis.L1_SOURCE
    assert assertion.citation is not None
    assert assertion.citation.source_id == "PRD-142"
    assert assertion.citation.line_start == 42
    assert assertion.confirmed_by is None


def test_instantiate_human_confirmed_derives_or_overrides_confirmed_by() -> None:
    definition = {
        "kind": "ui_state",
        "basis": "human_confirmed",
        "origin_ref": "human:qa@demo.local",
        "template": {"target": "提交按钮", "expected": "enabled"},
    }
    derived = instantiate_assertion(definition)
    assert derived.basis is ExpectedBasis.HUMAN_CONFIRMED
    assert derived.confirmed_by == "qa@demo.local"
    assert derived.citation is None
    assert derived.expected == "enabled"

    overridden = instantiate_assertion(definition, confirmed_by="  lead-zhang  ")
    assert overridden.confirmed_by == "lead-zhang"


def test_instantiate_existence_assertion_omits_evidence_fields() -> None:
    definition = {
        "kind": "ui_state",
        "basis": "l1_source",
        "origin_ref": "PRD-142#L43",
        "template": {"target": "下单按钮", "expected": None},
    }
    assertion = instantiate_assertion(definition, citation=_citation())
    assert assertion.expected is None
    assert assertion.basis is None
    assert assertion.citation is None
    assert assertion.confirmed_by is None


def test_instantiate_rejects_bad_definition_refs_and_missing_fields() -> None:
    base = {
        "kind": "network",
        "basis": "l1_source",
        "origin_ref": "PRD-142#L43",
        "template": {"target": "GET /x", "expected": 200},
    }
    bad_ref = {**base, "origin_ref": "PRD-142"}
    with pytest.raises(ValueError):
        instantiate_assertion(bad_ref, citation=_citation())

    missing = {key: value for key, value in base.items() if key != "origin_ref"}
    with pytest.raises(ValueError, match="缺少字段"):
        instantiate_assertion(missing, citation=_citation())

    with pytest.raises(ValueError, match="citation 不符合契约"):
        instantiate_assertion(
            base,
            citation={**_citation(), "quote": ""},
        )
