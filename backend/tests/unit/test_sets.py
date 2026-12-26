"""集合求值纯函数单测（T4-6 / G4-3）。

只测 ``traceproof.assets.sets`` 的纯函数（不建库、不起 app），覆盖：
并 / 差 / 嵌套 ref / 空集 / 确定性 / 循环与嵌套深度错误 / 静态引用缺失 warning /
``deprecated`` 成员的可执行标记（复用 ``assets.cases.evaluate_member`` 矩阵）。
"""

from __future__ import annotations

import pytest

from traceproof.assets.cases import evaluate_member
from traceproof.assets.sets import (
    CaseFacts,
    RuleError,
    SetDefinition,
    evaluate_membership,
    matches_filter,
    parse_rule,
    rule_set_refs,
)
from traceproof.core.contracts.enums import (
    CaseStatus,
    RuleOp,
    SetField,
    SetOperator,
)
from traceproof.core.contracts.enums import TestSetKind as SetKind
from traceproof.core.contracts.test_set import MAX_RULE_DEPTH

S = SetKind.STATIC
D = SetKind.DYNAMIC


def _case(
    case_id: str = "TC-1",
    *,
    priority: str = "P1",
    status: str = "active",
    scenario_type: str = "normal",
    tags: tuple[str, ...] = (),
    journey: str | None = None,
) -> CaseFacts:
    return CaseFacts(
        case_id=case_id,
        current_version=1,
        priority=priority,
        status=status,
        scenario_type=scenario_type,
        tags=tags,
        journey=journey,
    )


def _filter(field: str, operator: str, values: list[str] | tuple[str, ...]) -> dict:
    return {"op": "filter", "field": field, "operator": operator, "values": list(values)}


# ------------------------------------------------------------------ 规则解析 / ref 提取
def test_parse_rule_accepts_contract_rule_shapes() -> None:
    rule = parse_rule(_filter("priority", "in", ["P0", "P1"]))
    assert rule.op is RuleOp.FILTER
    assert rule.field is SetField.PRIORITY
    assert rule.operator is SetOperator.IN
    assert rule.values == ("P0", "P1")

    ref = parse_rule({"op": "ref", "set_id": "smoke"})
    assert ref.op is RuleOp.REF and ref.set_id == "smoke"

    union = parse_rule({"op": "union", "operands": [_filter("status", "eq", ["active"]), ref]})
    assert union.op is RuleOp.UNION and len(union.operands) == 2

    diff = parse_rule(
        {
            "op": "diff",
            "include": {"op": "ref", "set_id": "all"},
            "exclude": {"op": "ref", "set_id": "deprecated"},
        }
    )
    assert diff.op is RuleOp.DIFF
    assert diff.include is not None and diff.include.set_id == "all"
    assert diff.exclude is not None and diff.exclude.set_id == "deprecated"


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        "filter",
        {"op": "nope"},
        {"op": "filter", "field": "priority", "operator": "in", "values": []},
        {"op": "filter", "field": "unknown", "operator": "in", "values": ["P0"]},
        {"op": "ref"},
        {"op": "union", "operands": [{"op": "ref", "set_id": "a"}]},
        {"op": "diff", "include": {"op": "ref", "set_id": "a"}},
    ],
)
def test_parse_rule_rejects_invalid_shape(raw: object) -> None:
    with pytest.raises(RuleError):
        parse_rule(raw)


def test_parse_rule_rejects_depth_beyond_limit() -> None:
    node: dict = _filter("priority", "in", ["P0"])
    for _ in range(MAX_RULE_DEPTH):
        node = {"op": "union", "operands": [node, {"op": "ref", "set_id": "smoke"}]}
    with pytest.raises(RuleError):
        parse_rule(node)


def test_rule_set_refs_walks_direct_and_nested_refs_in_order() -> None:
    rule = parse_rule(
        {
            "op": "diff",
            "include": {
                "op": "union",
                "operands": [
                    {"op": "ref", "set_id": "alpha"},
                    {"op": "ref", "set_id": "beta"},
                ],
            },
            "exclude": {"op": "ref", "set_id": "alpha"},
        }
    )
    assert rule_set_refs(rule) == ("alpha", "beta")
    assert rule_set_refs(parse_rule(_filter("tag", "eq", ["smoke"]))) == ()
    assert rule_set_refs(None) == ()


def test_rule_set_refs_filters_nested_and_deduplicates() -> None:
    rule = parse_rule(
        {
            "op": "union",
            "operands": [
                {"op": "ref", "set_id": "alpha"},
                {
                    "op": "diff",
                    "include": {"op": "ref", "set_id": "beta"},
                    "exclude": {"op": "ref", "set_id": "alpha"},
                },
            ],
        }
    )
    assert rule_set_refs(rule) == ("alpha", "beta")


# ------------------------------------------------------------------ filter 语义矩阵
@pytest.mark.parametrize(
    ("field", "operator", "values", "case", "expected"),
    [
        ("priority", "in", ["P0", "P1"], _case(priority="P1"), True),
        ("priority", "in", ["P0", "P1"], _case(priority="P2"), False),
        ("priority", "not_in", ["P0"], _case(priority="P1"), True),
        ("priority", "not_in", ["P0"], _case(priority="P0"), False),
        ("priority", "eq", ["P0"], _case(priority="P0"), True),
        ("priority", "eq", ["P0", "P1"], _case(priority="P0"), False),
        ("priority", "neq", ["P0"], _case(priority="P1"), True),
        ("priority", "neq", ["P0"], _case(priority="P0"), False),
        ("priority", "neq", ["P0", "P1"], _case(priority="P2"), False),
        ("priority", "contains", ["0"], _case(priority="P0"), True),
        ("priority", "contains", ["9"], _case(priority="P0"), False),
        ("status", "in", ["active", "reviewed"], _case(status="reviewed"), True),
        ("status", "eq", ["draft"], _case(status="draft"), True),
        ("status", "not_in", ["deprecated"], _case(status="active"), True),
        ("scenario_type", "eq", ["boundary"], _case(scenario_type="boundary"), True),
        ("scenario_type", "neq", ["normal"], _case(scenario_type="boundary"), True),
        ("journey", "eq", ["J1 结算主路径"], _case(journey="J1 结算主路径"), True),
        # 缺失 journey 按空串语义参与比较
        ("journey", "not_in", ["J1 结算主路径"], _case(journey=None), True),
        ("journey", "contains", ["结算"], _case(journey="J1 结算主路径"), True),
        ("journey", "eq", [""], _case(journey=None), True),
        ("tag", "in", ["smoke"], _case(tags=("smoke", "settlement")), True),
        ("tag", "in", ["smoke"], _case(tags=("settlement",)), False),
        ("tag", "not_in", ["smoke"], _case(tags=("settlement",)), True),
        ("tag", "not_in", ["smoke"], _case(tags=("smoke", "settlement")), False),
        ("tag", "eq", ["smoke"], _case(tags=("smoke", "settlement")), True),
        ("tag", "eq", ["smoke"], _case(tags=("settlement",)), False),
        ("tag", "eq", ["smoke", "coupon"], _case(tags=("smoke",)), False),
        ("tag", "neq", ["smoke"], _case(tags=("settlement",)), True),
        ("tag", "neq", ["smoke"], _case(tags=("smoke",)), False),
        ("tag", "contains", ["mok"], _case(tags=("smoke",)), True),
        ("tag", "contains", ["mok"], _case(tags=()), False),
        ("tag", "in", ["smoke"], _case(tags=()), False),
    ],
)
def test_matches_filter_matrix(
    field: str,
    operator: str,
    values: list[str],
    case: CaseFacts,
    expected: bool,
) -> None:
    assert matches_filter(case, parse_rule(_filter(field, operator, values))) is expected


def test_matches_filter_rejects_non_filter_rule() -> None:
    with pytest.raises(RuleError):
        matches_filter(_case(), parse_rule({"op": "ref", "set_id": "smoke"}))


# ------------------------------------------------------------------ 静态集
def test_static_membership_keeps_existing_and_warns_missing_case() -> None:
    definitions = {"smoke": SetDefinition("smoke", S, refs=("TC-1", "TC-GONE"))}
    cases = {"TC-1": _case("TC-1")}
    warnings: set[str] = set()
    members = evaluate_membership("smoke", sets=definitions, cases=cases, warnings=warnings)
    assert members == {"TC-1": frozenset({"smoke"})}
    assert warnings == {"静态集合 smoke 引用的用例不存在：TC-GONE"}


def test_static_deprecated_member_is_kept_with_source() -> None:
    definitions = {"regression": SetDefinition("regression", S, refs=("TC-OLD",))}
    cases = {"TC-OLD": _case("TC-OLD", status=CaseStatus.DEPRECATED)}
    members = evaluate_membership("regression", sets=definitions, cases=cases)
    assert members == {"TC-OLD": frozenset({"regression"})}


# ------------------------------------------------------------------ 并 / 差 / 嵌套 / 空集
def test_union_merges_sources_and_orders_members() -> None:
    definitions = {
        "smoke": SetDefinition("smoke", S, refs=("TC-2", "TC-1")),
        "sb": SetDefinition("sb", S, refs=("TC-2",)),
        "both": SetDefinition(
            "both",
            D,
            rule=parse_rule(
                {
                    "op": "union",
                    "operands": [{"op": "ref", "set_id": "smoke"}, {"op": "ref", "set_id": "sb"}],
                }
            ),
        ),
    }
    cases = {"TC-1": _case("TC-1"), "TC-2": _case("TC-2")}
    members = evaluate_membership("both", sets=definitions, cases=cases)
    assert list(members) == ["TC-1", "TC-2"]
    assert members["TC-1"] == frozenset({"smoke"})
    assert members["TC-2"] == frozenset({"smoke", "sb"})


def test_diff_subtracts_exclude_members() -> None:
    definitions = {
        "all": SetDefinition("all", S, refs=("TC-1", "TC-2", "TC-3")),
        "legacy": SetDefinition("legacy", S, refs=("TC-2",)),
        "current": SetDefinition(
            "current",
            D,
            rule=parse_rule(
                {
                    "op": "diff",
                    "include": {"op": "ref", "set_id": "all"},
                    "exclude": {"op": "ref", "set_id": "legacy"},
                }
            ),
        ),
    }
    cases = {case_id: _case(case_id) for case_id in ("TC-1", "TC-2", "TC-3")}
    members = evaluate_membership("current", sets=definitions, cases=cases)
    assert list(members) == ["TC-1", "TC-3"]
    assert members["TC-1"] == frozenset({"all"})


def test_nested_ref_inherits_filter_source_set() -> None:
    definitions = {
        "sub": SetDefinition(
            "sub",
            D,
            rule=parse_rule(_filter("priority", "in", ["P0"])),
        ),
        "outer": SetDefinition("outer", D, rule=parse_rule({"op": "ref", "set_id": "sub"})),
    }
    cases = {
        "TC-1": _case("TC-1", priority="P0"),
        "TC-2": _case("TC-2", priority="P1"),
    }
    members = evaluate_membership("outer", sets=definitions, cases=cases)
    # filter 的来源集合是拥有该规则的动态集合 sub，不是外层 outer
    assert members == {"TC-1": frozenset({"sub"})}


def test_empty_sets_and_no_match_filters_return_empty_membership() -> None:
    definitions = {
        "empty_static": SetDefinition("empty_static", S, refs=()),
        "empty_union": SetDefinition(
            "empty_union",
            D,
            rule=parse_rule(
                {
                    "op": "union",
                    "operands": [
                        {"op": "ref", "set_id": "empty_static"},
                        {"op": "ref", "set_id": "empty_static"},
                    ],
                }
            ),
        ),
        "no_match": SetDefinition("no_match", D, rule=parse_rule(_filter("priority", "in", ["P0"]))),
    }
    cases = {"TC-1": _case("TC-1", priority="P1")}
    assert evaluate_membership("empty_static", sets=definitions, cases=cases) == {}
    assert evaluate_membership("empty_union", sets=definitions, cases=cases) == {}
    assert evaluate_membership("no_match", sets=definitions, cases=cases) == {}


def test_evaluation_is_deterministic_regardless_of_case_mapping_order() -> None:
    definitions = {
        "sf": SetDefinition("sf", D, rule=parse_rule(_filter("status", "in", ["active", "reviewed"]))),
        "sg": SetDefinition("sg", D, rule=parse_rule(_filter("tag", "contains", ["smoke"]))),
        "su": SetDefinition(
            "su",
            D,
            rule=parse_rule(
                {
                    "op": "union",
                    "operands": [{"op": "ref", "set_id": "sf"}, {"op": "ref", "set_id": "sg"}],
                }
            ),
        ),
    }
    forward = {
        f"TC-{index:02d}": _case(
            f"TC-{index:02d}",
            status="active" if index % 2 else "reviewed",
            tags=("smoke",) if index % 3 == 0 else ("other",),
        )
        for index in range(1, 10)
    }
    reversed_cases = dict(reversed(list(forward.items())))
    first = evaluate_membership("su", sets=definitions, cases=forward)
    second = evaluate_membership("su", sets=definitions, cases=reversed_cases)
    assert first == second
    assert list(first) == sorted(first)
    assert list(first) == [f"TC-{index:02d}" for index in range(1, 10)]


# ------------------------------------------------------------------ 规则错误
def test_missing_ref_set_is_warning_not_error() -> None:
    definitions = {"root": SetDefinition("root", D, rule=parse_rule({"op": "ref", "set_id": "later"}))}
    warnings: set[str] = set()
    assert evaluate_membership("root", sets=definitions, cases={}, warnings=warnings) == {}
    assert warnings == {"引用的集合不存在：later"}


def test_ref_to_dynamic_set_without_rule_is_error() -> None:
    definitions = {
        "broken": SetDefinition("broken", D, rule=None),
        "root": SetDefinition("root", D, rule=parse_rule({"op": "ref", "set_id": "broken"})),
    }
    with pytest.raises(RuleError, match="缺少 rule"):
        evaluate_membership("root", sets=definitions, cases={})


def test_direct_cycle_and_self_reference_are_rejected() -> None:
    a = SetDefinition("sa", D, rule=parse_rule({"op": "ref", "set_id": "sb"}))
    b = SetDefinition("sb", D, rule=parse_rule({"op": "ref", "set_id": "sa"}))
    with pytest.raises(RuleError, match="循环"):
        evaluate_membership("sa", sets={"sa": a, "sb": b}, cases={})
    self_ref = SetDefinition("self", D, rule=parse_rule({"op": "ref", "set_id": "self"}))
    with pytest.raises(RuleError, match="循环"):
        evaluate_membership("self", sets={"self": self_ref}, cases={})


def _ref_chain(length: int) -> dict[str, SetDefinition]:
    """``d1 → d2 → … → d{length-1} → base``：共 ``length`` 个集合的 ref 链（根为 ``d1``）。"""

    base = SetDefinition("base", S, refs=("TC-1",))
    definitions: dict[str, SetDefinition] = {"base": base}
    for index in range(length - 1):
        set_id = f"d{index + 1}"
        target = "base" if index + 2 == length else f"d{index + 2}"
        definitions[set_id] = SetDefinition(set_id, D, rule=parse_rule({"op": "ref", "set_id": target}))
    return definitions


def test_ref_chain_of_max_depth_is_allowed() -> None:
    definitions = _ref_chain(MAX_RULE_DEPTH)
    members = evaluate_membership(
        "d1",
        sets=definitions,
        cases={"TC-1": _case("TC-1")},
    )
    assert members == {"TC-1": frozenset({"base"})}


def test_ref_chain_beyond_max_depth_is_rejected() -> None:
    definitions = _ref_chain(MAX_RULE_DEPTH + 1)
    with pytest.raises(RuleError, match=f"超过 {MAX_RULE_DEPTH} 层"):
        evaluate_membership("d1", sets=definitions, cases={"TC-1": _case("TC-1")})


def test_unknown_root_set_is_error() -> None:
    with pytest.raises(RuleError, match="集合不存在"):
        evaluate_membership("ghost", sets={}, cases={})


def test_corrupt_definition_problem_surfaces_as_rule_error() -> None:
    definitions = {
        "bad": SetDefinition("bad", D, problem="动态集合 bad 缺少 rule"),
        "root": SetDefinition("root", D, rule=parse_rule({"op": "ref", "set_id": "bad"})),
    }
    with pytest.raises(RuleError, match="缺少 rule"):
        evaluate_membership("root", sets=definitions, cases={})


# ------------------------------------------------------------------ deprecated / 可执行标记
@pytest.mark.parametrize(
    ("kind", "status", "included", "executable"),
    [
        (S, "active", True, True),
        (S, "draft", True, False),
        (S, "reviewed", True, False),
        (S, "deprecated", True, False),
        (D, "active", True, True),
        (D, "draft", True, False),
        (D, "reviewed", True, False),
        (D, "deprecated", False, False),
    ],
)
def test_member_flags_follow_shared_evaluate_member_matrix(
    kind: SetKind, status: str, included: bool, executable: bool
) -> None:
    assert evaluate_member(kind, status) == (included, executable)


def test_static_deprecated_member_is_executable_false_and_dynamic_one_excluded() -> None:
    cases = {"TC-OLD": _case("TC-OLD", status="deprecated")}
    static_sets = {"s": SetDefinition("s", S, refs=("TC-OLD",))}
    dynamic_sets = {"d": SetDefinition("d", D, rule=parse_rule(_filter("status", "in", ["deprecated"])))}
    assert "TC-OLD" in evaluate_membership("s", sets=static_sets, cases=cases)
    assert "TC-OLD" in evaluate_membership("d", sets=dynamic_sets, cases=cases)
    assert evaluate_member(S, "deprecated") == (True, False)
    assert evaluate_member(D, "deprecated") == (False, False)
