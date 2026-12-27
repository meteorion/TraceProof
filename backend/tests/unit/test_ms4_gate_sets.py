"""T4-9 MS4 门禁纯函数单测：集合求值（并 / 差 / 嵌套 / 空集 / 确定性）。

只测 ``traceproof.assets.sets`` 的纯函数，不建库、不起 app；与既有
``tests/unit/test_sets.py`` 互补，集中验证 V5 / 集合门禁口径。
"""

from __future__ import annotations

from traceproof.assets.sets import (
    CaseFacts,
    SetDefinition,
    evaluate_membership,
    parse_rule,
    rule_set_refs,
)
from traceproof.core.contracts.enums import SetField, SetOperator
from traceproof.core.contracts.enums import TestSetKind as SetKind
from traceproof.orchestrator.store import summarize_runs

S = SetKind.STATIC
D = SetKind.DYNAMIC


def _case(
    case_id: str,
    *,
    priority: str = "P1",
    status: str = "active",
    tags: tuple[str, ...] = (),
) -> CaseFacts:
    return CaseFacts(
        case_id=case_id,
        current_version=1,
        priority=priority,
        status=status,
        scenario_type="normal",
        tags=tags,
    )


def _filter(field: str, operator: str, values: list[str] | tuple[str, ...]) -> dict:
    return {"op": "filter", "field": field, "operator": operator, "values": list(values)}


def _ref(set_id: str) -> dict:
    return {"op": "ref", "set_id": set_id}


def _union(*operands: dict) -> dict:
    return {"op": "union", "operands": list(operands)}


def _diff(include: dict, exclude: dict) -> dict:
    return {"op": "diff", "include": include, "exclude": exclude}


def _dynamic(set_id: str, rule: dict) -> SetDefinition:
    return SetDefinition(set_id, D, rule=parse_rule(rule))


def _cases() -> dict[str, CaseFacts]:
    return {
        "TC-1": _case("TC-1", priority="P0"),
        "TC-2": _case("TC-2", priority="P1"),
        "TC-3": _case("TC-3", priority="P2", tags=("skip",)),
    }


# ------------------------------------------------------------------ 并 / 差
def test_gate_union_merges_sources_and_dedups_overlap() -> None:
    definitions = {
        "base": SetDefinition("base", S, refs=("TC-1",)),
        "u": _dynamic("u", _union(_ref("base"), _filter("priority", "in", ["P1"]))),
        "overlap": _dynamic(
            "overlap",
            _union(_ref("base"), _ref("base"), _filter("priority", "in", ["P0"])),
        ),
    }
    membership = evaluate_membership("u", sets=definitions, cases=_cases())
    assert list(membership) == ["TC-1", "TC-2"]
    assert membership["TC-1"] == frozenset({"base"})
    assert membership["TC-2"] == frozenset({"u"})

    # 同一来源重复出现 / ref + filter 同时命中不重复计成员
    overlap = evaluate_membership("overlap", sets=definitions, cases=_cases())
    assert list(overlap) == ["TC-1"]
    assert overlap["TC-1"] == frozenset({"base", "overlap"})


def test_gate_diff_and_nested_ref_remove_members_deterministically() -> None:
    definitions = {
        "all": SetDefinition("all", S, refs=("TC-1", "TC-2", "TC-3")),
        "legacy": SetDefinition("legacy", S, refs=("TC-2",)),
        "current": _dynamic("current", _diff(_ref("all"), _ref("legacy"))),
        "nested": _dynamic(
            "nested",
            _diff(_ref("current"), _filter("tag", "contains", ["skip"])),
        ),
    }
    current = evaluate_membership("current", sets=definitions, cases=_cases())
    assert list(current) == ["TC-1", "TC-3"]
    assert current["TC-1"] == frozenset({"all"})
    assert current["TC-3"] == frozenset({"all"})
    assert "TC-2" not in current

    # 差集再嵌一层 ref + filter：TC-3 被排除；成员只继承 include 的来源集合
    nested = evaluate_membership("nested", sets=definitions, cases=_cases())
    assert nested == {"TC-1": frozenset({"all"})}
    assert rule_set_refs(parse_rule(_diff(_ref("current"), _filter("tag", "contains", ["skip"])))) == (
        "current",
    )


# ------------------------------------------------------------------ 空集
def test_gate_empty_set_variants_return_no_members() -> None:
    definitions = {
        "empty_static": SetDefinition("empty_static", S, refs=()),
        "all": SetDefinition("all", S, refs=("TC-1", "TC-2", "TC-3")),
        "legacy": SetDefinition("legacy", S, refs=("TC-2",)),
        "self_diff": _dynamic("self_diff", _diff(_ref("all"), _ref("all"))),
        "exclude_superset": _dynamic("exclude_superset", _diff(_ref("legacy"), _ref("all"))),
        "empty_union": _dynamic(
            "empty_union",
            _union(_ref("empty_static"), _filter("priority", "in", ["P3"])),
        ),
        "no_match": _dynamic("no_match", _filter("priority", "in", ["P9"])),
    }
    for set_id in (
        "empty_static",
        "self_diff",
        "exclude_superset",
        "empty_union",
        "no_match",
    ):
        assert evaluate_membership(set_id, sets=definitions, cases=_cases()) == {}, set_id


# ------------------------------------------------------------------ 确定性
def test_gate_evaluation_is_deterministic_across_input_order_and_repeats() -> None:
    base_defs = {
        "base": SetDefinition("base", S, refs=("TC-1",)),
        "tagged": SetDefinition("tagged", S, refs=("TC-3", "TC-2", "TC-1")),
        "u": _dynamic(
            "u",
            _union(_ref("tagged"), _filter("priority", "in", ["P1"]), _ref("base")),
        ),
        "u_reordered": _dynamic(
            "u_reordered",
            _union(_filter("priority", "in", ["P1"]), _ref("base"), _ref("tagged")),
        ),
    }
    cases_forward = _cases()
    cases_reverse = dict(reversed(list(_cases().items())))
    defs_reverse = dict(reversed(list(base_defs.items())))

    first = evaluate_membership("u", sets=base_defs, cases=cases_forward)
    for _ in range(3):
        assert evaluate_membership("u", sets=base_defs, cases=cases_forward) == first
    assert evaluate_membership("u", sets=defs_reverse, cases=cases_reverse) == first
    assert evaluate_membership("u", sets=base_defs, cases=cases_reverse) == first
    assert list(first) == sorted(first) == ["TC-1", "TC-2", "TC-3"]
    assert first["TC-1"] == frozenset({"base", "tagged"})
    assert first["TC-2"] == frozenset({"tagged", "u"})
    assert first["TC-3"] == frozenset({"tagged"})

    reordered = evaluate_membership("u_reordered", sets=base_defs, cases=cases_reverse)
    assert list(reordered) == ["TC-1", "TC-2", "TC-3"]
    assert reordered["TC-1"] == first["TC-1"]
    assert reordered["TC-2"] == frozenset({"tagged", "u_reordered"})
    assert reordered["TC-3"] == first["TC-3"]

    # 静态 refs 顺序颠倒不影响成员集合与来源
    flipped = SetDefinition("flipped", S, refs=("TC-1", "TC-2", "TC-3"))
    assert evaluate_membership("flipped", sets={"flipped": flipped}, cases=cases_forward) == {
        case_id: frozenset({"flipped"}) for case_id in ("TC-1", "TC-2", "TC-3")
    }


def test_gate_filter_field_and_operator_parse_roundtrip() -> None:
    rule = parse_rule(_filter("priority", "in", ["P0", "P1"]))
    assert rule.field is SetField.PRIORITY
    assert rule.operator is SetOperator.IN
    assert rule.values == ("P0", "P1")


# ------------------------------------------------------------------ V7 任务级 Run 聚合
def test_gate_v7_task_run_summary_accumulates_regression_verdicts() -> None:
    run = {
        "id": "RUN-GATE-1",
        "status": "completed",
        "summary": {
            "total": 2,
            "passed": 1,
            "failed": 1,
            "error": 0,
            "blocked": 0,
            "cannot_verify": 0,
            "verdicts": {
                "pass": 1,
                "fail": 1,
                "error": 0,
                "blocked": 0,
                "cannot_verify": 0,
            },
        },
        "cost_usd": 0.5,
    }
    summarized = summarize_runs([run])
    assert summarized["total_runs"] == 1
    assert summarized["cost_usd"] == 0.5
    assert summarized["verdicts"].get("pass") == 1
    assert summarized["verdicts"].get("fail") == 1
