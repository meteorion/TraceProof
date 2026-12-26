"""用例库纯函数单测（T4-1 / G4-1）：标签互转 / 弃用语义 / 状态机表 / 结构化 diff。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from traceproof.assets.cases import (
    CASE_STATUS_TRANSITIONS,
    diff_case_specs,
    dynamic_member_eligible,
    evaluate_member,
    is_executable_status,
    static_member_executable,
    tags_from_json,
    tags_to_json,
)
from traceproof.core.contracts.base import canonical_json
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.enums import CaseStatus
from traceproof.core.contracts.enums import TestSetKind as SetKind


def _spec_data(fixtures_dir: Path) -> dict[str, Any]:
    return json.loads((fixtures_dir / "sample_spec_draft.json").read_text(encoding="utf-8"))


def _spec(fixtures_dir: Path, **overrides: Any) -> CaseSpec:
    data = copy.deepcopy(_spec_data(fixtures_dir))
    data.update(overrides)
    return CaseSpec.model_validate(data)


# ------------------------------------------------------------------ 标签 JSON <-> 数组
def test_tags_roundtrip_and_sanitize() -> None:
    raw = tags_to_json([" settlement ", "coupon", "settlement", "", "  "])
    assert raw == canonical_json(["settlement", "coupon"])
    assert tags_from_json(raw) == ("settlement", "coupon")
    assert tags_to_json([]) == "[]"
    assert tags_from_json("[]") == ()
    assert tags_to_json(("a", "a", "b")) == canonical_json(["a", "b"])


@pytest.mark.parametrize("raw", [None, "", "not-json", "{}", "123", '["ok", 1, null, " ok ", "b"]'])
def test_tags_from_json_tolerates_legacy_and_bad_payloads(raw: str | None) -> None:
    tags = tags_from_json(raw)
    if raw == '["ok", 1, null, " ok ", "b"]':
        assert tags == ("ok", "b")
    else:
        assert tags == ()


# ------------------------------------------------------------------ 弃用语义 / 可执行性
@pytest.mark.parametrize(
    ("kind", "status", "expected"),
    [
        (SetKind.STATIC, CaseStatus.DRAFT, (True, False)),
        (SetKind.STATIC, CaseStatus.REVIEWED, (True, False)),
        (SetKind.STATIC, CaseStatus.ACTIVE, (True, True)),
        (SetKind.STATIC, CaseStatus.DEPRECATED, (True, False)),
        (SetKind.DYNAMIC, CaseStatus.DRAFT, (True, False)),
        (SetKind.DYNAMIC, CaseStatus.REVIEWED, (True, False)),
        (SetKind.DYNAMIC, CaseStatus.ACTIVE, (True, True)),
        (SetKind.DYNAMIC, CaseStatus.DEPRECATED, (False, False)),
    ],
)
def test_evaluate_member_matrix(kind: SetKind, status: CaseStatus, expected: tuple[bool, bool]) -> None:
    assert evaluate_member(kind, status) == expected


def test_evaluate_member_accepts_plain_strings() -> None:
    assert evaluate_member("static", "deprecated") == (True, False)
    assert evaluate_member("dynamic", "deprecated") == (False, False)
    assert evaluate_member("dynamic", "active") == (True, True)


@pytest.mark.parametrize(
    ("kind", "status"),
    [("view", "active"), ("static", "removed"), ("static", "")],
)
def test_evaluate_member_rejects_unknown_values(kind: str, status: str) -> None:
    with pytest.raises(ValueError):
        evaluate_member(kind, status)


def test_governance_helpers_agree_with_matrix() -> None:
    assert is_executable_status("active") is True
    for status in ("draft", "reviewed", "deprecated"):
        assert is_executable_status(status) is False
    assert dynamic_member_eligible("deprecated") is False
    assert dynamic_member_eligible("draft") is True
    assert static_member_executable("deprecated") is False
    assert static_member_executable("active") is True
    with pytest.raises(ValueError):
        is_executable_status("bogus")
    with pytest.raises(ValueError):
        dynamic_member_eligible("bogus")


# ------------------------------------------------------------------ 状态机迁移表
def test_case_status_transition_table_is_exact() -> None:
    expected = {
        CaseStatus.DRAFT: (CaseStatus.REVIEWED,),
        CaseStatus.REVIEWED: (CaseStatus.ACTIVE, CaseStatus.DEPRECATED),
        CaseStatus.ACTIVE: (CaseStatus.DEPRECATED,),
        CaseStatus.DEPRECATED: (),
    }
    assert dict(CASE_STATUS_TRANSITIONS) == expected
    for status in CaseStatus:
        assert status in CASE_STATUS_TRANSITIONS
        assert status not in CASE_STATUS_TRANSITIONS[status]


# ------------------------------------------------------------------ 结构化 diff
def test_diff_case_specs_identical_is_all_unchanged(fixtures_dir: Path) -> None:
    spec = _spec(fixtures_dir)
    diff = diff_case_specs(spec, spec)
    for name in (
        "title",
        "priority",
        "scenario_type",
        "authority",
        "journey",
        "notes",
        "preconditions",
        "data",
    ):
        assert getattr(diff, name).changed is False
    assert diff.tags.added == ()
    assert diff.tags.removed == ()
    assert diff.steps.added == ()
    assert diff.steps.removed == ()
    assert diff.steps.changed == ()
    assert diff.assertions.added == ()
    assert diff.assertions.removed == ()
    assert diff.assertions.changed == ()


def test_diff_case_specs_reports_structured_changes(fixtures_dir: Path) -> None:
    before = _spec(fixtures_dir)
    data = copy.deepcopy(_spec_data(fixtures_dir))
    data.update(
        {
            "title": "示例：会员使用 CUT30 券后按 8 折结算",
            "priority": "P0",
            "tags": ["settlement", "new-tag"],
            "journey": "J2 会员权益",
            "notes": "改版说明",
            "data": {"account": "buyer@demo.local", "coupon": "CUT30", "extra": True},
            "assertions": [
                {
                    "key": "a1",
                    "kind": "ui_text",
                    "target": "结算页.实付金额",
                    "step_key": "s3",
                    "comparator": "eq",
                    "expected": "¥150.40",
                    "basis": "l1_source",
                    "citation": {
                        "source_type": "prd",
                        "source_id": "SRC-SAMPLE",
                        "section": "R2 会员折扣结算",
                        "line_start": 7,
                        "line_end": 8,
                        "quote": "使用 CUT30 券后，实付金额为 ¥169.20。",
                    },
                },
                {
                    "key": "a2",
                    "kind": "api_json",
                    "target": "POST /api/orders",
                    "expected": {"status": "ok"},
                    "basis": "human_confirmed",
                    "confirmed_by": "qa@demo.local",
                },
            ],
        }
    )
    data["steps"] = [
        {"key": "s1", "action": "打开登录页", "target": "/login", "input": {}},
        {"key": "s3", "action": "选择 CUT30 券并确认", "target": "CUT30", "input": {}},
        {"key": "s4", "action": "提交订单", "target": "submit", "input": {}},
    ]
    after = CaseSpec.model_validate(data)

    diff = diff_case_specs(before, after)
    assert diff.title.changed is True
    assert diff.title.before == "示例：会员使用 CUT30 券后按 9 折结算"
    assert diff.title.after == "示例：会员使用 CUT30 券后按 8 折结算"
    assert diff.priority.changed is True
    assert diff.priority.before == "P1"
    assert diff.priority.after == "P0"
    assert diff.scenario_type.changed is False
    assert diff.authority.changed is False
    assert diff.journey.changed is True
    assert diff.notes.changed is True
    assert diff.data.changed is True
    assert diff.preconditions.changed is False
    assert diff.tags.before == ("settlement", "coupon")
    assert diff.tags.after == ("settlement", "new-tag")
    assert diff.tags.added == ("new-tag",)
    assert diff.tags.removed == ("coupon",)
    assert diff.steps.added == ("s4",)
    assert diff.steps.removed == ("s2",)
    assert diff.steps.changed == ("s3",)
    assert diff.assertions.added == ("a2",)
    assert diff.assertions.removed == ()
    assert diff.assertions.changed == ("a1",)
