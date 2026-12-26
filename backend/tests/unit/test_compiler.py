"""编译器单测（T3-8 / G3-6）：CaseSpec → 可执行 pytest 测试 + Runner 用例。"""

from __future__ import annotations

import ast
import hashlib
import json
from typing import Any

import pytest

from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.enums import AssertionKind, GuardStage
from traceproof.generation.compiler import (
    CompiledCase,
    CompileError,
    build_runner_case,
    compile_case_spec,
    ensure_ready,
    extract_runner_case,
    resolve_step_action,
    runner_case_json,
    spec_json_text,
    spec_path_for,
)
from traceproof.generation.compiler import test_path_for as compile_test_path_for
from traceproof.generation.guards import EmptyAssertionError
from traceproof_runner.case import load_case_data

CASE_ID = "TC-COMPILE-01"
_CITATION: dict[str, Any] = {
    "source_type": "prd",
    "source_id": "SRC-1",
    "section": "R1",
    "line_start": 1,
    "line_end": 1,
    "quote": "实付 ¥169.20",
}


def _spec_dict(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "case_id": CASE_ID,
        "version": 2,
        "status": "draft",
        "title": "编译测试用例",
        "priority": "P1",
        "scenario_type": "normal",
        "authority": "L1",
        "origin": {"source_type": "prd", "source_id": "SRC-1", "citation": dict(_CITATION)},
        "data": {"account": "buyer@demo.local"},
        "steps": [
            {"key": "s1", "action": "goto", "target": "/checkout"},
            {"key": "s2", "action": "click", "target": "[data-testid='pay-button']"},
            {
                "key": "s3",
                "action": "wait_text",
                "target": "[data-testid='order-payable']",
                "input": {"contains": "¥169.20"},
            },
        ],
        "assertions": [
            {
                "key": "a1",
                "kind": "ui_text",
                "target": "[data-testid='payable-amount']",
                "step_key": "s3",
                "comparator": "eq",
                "expected": "¥169.20",
            }
        ],
        "created_at": "2026-12-26T00:00:00Z",
        "created_by": "fixture",
    }
    data.update(overrides)
    if "steps" in overrides and "assertions" not in overrides:
        for item in data["assertions"]:
            item.pop("step_key", None)
    for item in data["assertions"]:
        if item.get("expected") is not None:
            item.setdefault("basis", "human_confirmed")
            item.setdefault("confirmed_by", "reviewer")
    return data


def _make_spec(**overrides: Any) -> CaseSpec:
    return CaseSpec.model_validate(_spec_dict(**overrides))


# ------------------------------------------------------------------ 产物路径 / 内容


def test_compile_case_spec_paths_and_files() -> None:
    spec = _make_spec()
    compiled = compile_case_spec(spec, spec_hash="a" * 64)

    assert isinstance(compiled, CompiledCase)
    assert compiled.case_id == CASE_ID
    assert compiled.version == 2
    assert compiled.spec_hash == "a" * 64
    assert compiled.spec_path == f"cases/{CASE_ID}/v2/spec.json"
    assert compiled.test_path == f"cases/{CASE_ID}/v2/test_case.py"
    assert spec_path_for(CASE_ID, 2) == compiled.spec_path
    assert compile_test_path_for(CASE_ID, 2) == compiled.test_path

    # spec.json：确定性 JSON（排序键、2 空格缩进、尾随换行），可直接反序列化为 CaseSpec
    assert compiled.spec_text == spec_json_text(spec)
    assert (
        compiled.spec_text
        == json.dumps(spec.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )
    assert json.loads(compiled.spec_text)["case_id"] == CASE_ID
    assert spec_json_text(CaseSpec.model_validate(json.loads(compiled.spec_text))) == compiled.spec_text

    # sha256 与文本一致
    assert compiled.spec_sha256 == hashlib.sha256(compiled.spec_text.encode("utf-8")).hexdigest()
    assert compiled.test_sha256 == hashlib.sha256(compiled.test_source.encode("utf-8")).hexdigest()

    # test_case.py 是合法 Python，且包含固定断言与 runner 调用
    ast.parse(compiled.test_source)
    assert "def test_case_passes_on_demo_sut" in compiled.test_source
    assert "def test_spec_snapshot_present" in compiled.test_source
    assert "traceproof_runner" in compiled.test_source
    assert f"SPEC_HASH = {compiled.spec_hash!r}" in compiled.test_source
    assert f"CASE_ID = {CASE_ID!r}" in compiled.test_source
    assert 'RUNNER_CASE_SOURCE = "cases/TC-COMPILE-01/v2/spec.json"' in compiled.test_source


def test_compile_leaves_spec_hash_unset_when_not_given() -> None:
    spec = _make_spec()
    compiled = compile_case_spec(spec)
    assert compiled.spec_hash == content_hash(spec)
    assert f"SPEC_HASH = {compiled.spec_hash!r}" in compiled.test_source


def test_embedded_runner_case_roundtrip_and_runner_validation() -> None:
    spec = _make_spec()
    compiled = compile_case_spec(spec)
    extracted = extract_runner_case(compiled.test_source)
    assert extracted == compiled.runner_case
    literal = json.dumps(runner_case_json(compiled.runner_case), ensure_ascii=False)
    assert f"_RUNNER_CASE_JSON = {literal}" in compiled.test_source

    definition = load_case_data(extracted, source="test_case.py")
    assert definition.case_id == CASE_ID
    assert definition.case_version == 2
    assert [step.key for step in definition.steps] == ["s1", "s2", "s3"]
    assert [item.key for item in definition.assertions] == ["a1"]


def test_build_runner_case_shape() -> None:
    raw = build_runner_case(_make_spec())
    assert raw["case_id"] == CASE_ID
    assert raw["case_version"] == 2
    assert raw["title"] == "编译测试用例"
    assert raw["env"] == "demo"
    assert raw["data"] == {"account": "buyer@demo.local"}
    assert raw["steps"][0] == {"key": "s1", "action": "goto", "target": "/checkout"}
    assert raw["steps"][1] == {"key": "s2", "action": "click", "target": "[data-testid='pay-button']"}
    assert raw["steps"][2] == {
        "key": "s3",
        "action": "wait_text",
        "target": "[data-testid='order-payable']",
        "contains": "¥169.20",
    }
    assert raw["assertions"] == [
        {
            "key": "a1",
            "kind": "ui_text",
            "target": "[data-testid='payable-amount']",
            "step_key": "s3",
            "comparator": "eq",
            "expected": "¥169.20",
        }
    ]


# ------------------------------------------------------------------ 步骤映射


@pytest.mark.parametrize(
    ("action", "verb"),
    [
        ("goto", "goto"),
        ("click", "click"),
        ("fill", "fill"),
        ("check", "check"),
        ("uncheck", "uncheck"),
        ("wait_selector", "wait_selector"),
        ("wait_text", "wait_text"),
        ("wait_url", "wait_url"),
        ("wait_ms", "wait_ms"),
        ("checkpoint", "checkpoint"),
        ("打开登录页", "goto"),
        ("访问 /checkout", "goto"),
        ("点击 支付按钮", "click"),
        ("取消勾选 记住我", "uncheck"),
        ("勾选 同意条款", "check"),
        ("输入 邮箱", "fill"),
        ("等待元素 订单号", "wait_selector"),
        ("等待文本 Success", "wait_text"),
        ("等待跳转 /orders", "wait_url"),
        ("检查点 下单前", "checkpoint"),
        ("提交订单", "click"),
    ],
)
def test_resolve_step_action(action: str, verb: str) -> None:
    assert resolve_step_action(action) == verb


def test_compile_maps_all_step_kinds_and_timeouts() -> None:
    spec = _make_spec(
        steps=[
            {"key": "s1", "action": "goto", "target": "/checkout"},
            {"key": "s2", "action": "click", "target": "#pay"},
            {"key": "s3", "action": "fill", "target": "#email", "input": {"value": "a@b.c"}},
            {"key": "s4", "action": "check", "target": "#remember"},
            {"key": "s5", "action": "uncheck", "target": "#subscribe"},
            {"key": "s6", "action": "wait_selector", "target": "#done", "input": {"timeout_ms": 3000}},
            {
                "key": "s7",
                "action": "wait_text",
                "target": "#total",
                "input": {"contains": "¥169.20"},
            },
            {"key": "s8", "action": "wait_url", "input": {"pattern": "/orders/.*"}},
            {"key": "s9", "action": "wait_url", "target": "/orders"},
            {"key": "s10", "action": "wait_ms", "input": {"ms": 250}},
            {
                "key": "s11",
                "action": "checkpoint",
                "target": "#payable",
                "input": {"name": "下单前"},
            },
            {"key": "s12", "action": "checkpoint", "target": "#done", "input": {"name": "结束"}},
        ],
    )
    raw = build_runner_case(spec)
    by_key = {step["key"]: step for step in raw["steps"]}
    assert by_key["s2"] == {"key": "s2", "action": "click", "target": "#pay"}
    assert by_key["s3"] == {"key": "s3", "action": "fill", "target": "#email", "value": "a@b.c"}
    assert by_key["s4"] == {"key": "s4", "action": "check", "target": "#remember"}
    assert by_key["s5"] == {"key": "s5", "action": "uncheck", "target": "#subscribe"}
    assert by_key["s6"] == {
        "key": "s6",
        "action": "wait_selector",
        "target": "#done",
        "timeout_ms": 3000,
    }
    assert by_key["s7"] == {
        "key": "s7",
        "action": "wait_text",
        "target": "#total",
        "contains": "¥169.20",
    }
    assert by_key["s8"] == {"key": "s8", "action": "wait_url", "pattern": "/orders/.*"}
    assert by_key["s9"] == {"key": "s9", "action": "wait_url", "pattern": "/orders"}
    assert by_key["s10"] == {"key": "s10", "action": "wait_ms", "ms": 250}
    assert by_key["s11"] == {
        "key": "s11",
        "action": "checkpoint",
        "name": "下单前",
        "selector": "#payable",
    }
    assert by_key["s12"] == {
        "key": "s12",
        "action": "checkpoint",
        "name": "结束",
        "selector": "#done",
    }


# ------------------------------------------------------------------ 断言映射


def test_compile_assertion_kinds_probes_and_extracts() -> None:
    spec = _make_spec(
        assertions=[
            {"key": "a1", "kind": "ui_text", "target": "#total", "expected": "¥169.20"},
            {
                "key": "a2",
                "kind": "ui_state",
                "target": "#pay",
                "comparator": "eq",
                "expected": True,
                "step_key": "s2",
            },
            {
                "key": "a3",
                "kind": "network",
                "target": "POST /api/orders",
                "comparator": "eq",
                "expected": 200,
            },
            {
                "key": "a4",
                "kind": "api_json",
                "target": "GET /api/orders/1",
                "comparator": "contains",
                "expected": "paid",
            },
        ]
    )
    raw = build_runner_case(spec)
    by_key = {item["key"]: item for item in raw["assertions"]}
    assert by_key["a1"] == {
        "key": "a1",
        "kind": "ui_text",
        "target": "#total",
        "comparator": "eq",
        "expected": "¥169.20",
    }
    assert by_key["a2"] == {
        "key": "a2",
        "kind": "ui_state",
        "target": "#pay",
        "step_key": "s2",
        "comparator": "eq",
        "expected": True,
        "probe": "visible",
    }
    assert by_key["a3"] == {
        "key": "a3",
        "kind": "network",
        "target": "POST /api/orders",
        "comparator": "eq",
        "expected": 200,
        "extract": "status",
    }
    assert by_key["a4"] == {
        "key": "a4",
        "kind": "api_json",
        "target": "GET /api/orders/1",
        "comparator": "contains",
        "expected": "paid",
        "extract": "body",
    }


@pytest.mark.parametrize("kind", ["db", "log", "visual"])
def test_unsupported_assertion_kind_raises_compile_error(kind: str) -> None:
    spec = _make_spec(
        assertions=[{"key": "a1", "kind": kind, "target": "x", "expected": "y"}],
    )
    with pytest.raises(CompileError) as info:
        build_runner_case(spec)
    assert info.value.details == {"assertion_key": "a1", "kind": kind}
    assert "Runner 无法求值" in str(info.value)


# ------------------------------------------------------------------ 非法输入 → CompileError


@pytest.mark.parametrize(
    ("step", "needle"),
    [
        ({"key": "s1", "action": "goto", "target": "/checkout"}, None),
        (
            {"key": "s1", "action": "goto", "target": "checkout"},
            "站内路由",
        ),
        (
            {"key": "s1", "action": "click", "target": "   "},
            "缺少目标选择器",
        ),
        (
            {"key": "s1", "action": "fill", "target": "#email"},
            "input.value",
        ),
        (
            {"key": "s1", "action": "wait_text", "target": "#total"},
            "input.contains",
        ),
        (
            {"key": "s1", "action": "wait_ms", "input": {"ms": -1}},
            "input.ms",
        ),
        (
            {"key": "s1", "action": "goto", "target": "/x", "input": {"timeout_ms": 0}},
            "timeout_ms",
        ),
        (
            {"key": "s1", "action": "checkpoint", "input": {"name": "无选择器"}},
            "缺少目标选择器",
        ),
    ],
)
def test_invalid_step_inputs_raise_compile_error(step: dict[str, Any], needle: str | None) -> None:
    spec = _make_spec(steps=[step])
    if needle is None:
        assert build_runner_case(spec)["steps"][0]["target"] == "/checkout"
        return
    with pytest.raises(CompileError) as info:
        build_runner_case(spec)
    assert needle in str(info.value)
    assert info.value.details is not None
    assert info.value.details.get("step_key") == "s1"


def test_assertion_empty_target_raises_compile_error() -> None:
    spec = _make_spec(
        assertions=[{"key": "a1", "kind": "ui_text", "target": "#x", "expected": "x"}],
    )
    blank = spec.assertions[0].model_copy(update={"target": "   "})
    spec = spec.model_copy(update={"assertions": (blank,)})
    with pytest.raises(CompileError) as info:
        build_runner_case(spec)
    assert info.value.details == {"assertion_key": "a1", "kind": "ui_text"}
    assert "target 不能为空" in str(info.value)


# ------------------------------------------------------------------ 守卫（延迟导入 T3-7）


def test_ensure_ready_passes_for_complete_assertions() -> None:
    ensure_ready(_make_spec(), GuardStage.COMPILE)
    ensure_ready(_make_spec(), "dry_run")
    ensure_ready(_make_spec(), "commit")


@pytest.mark.parametrize("stage", [GuardStage.COMPILE, GuardStage.DRY_RUN, GuardStage.COMMIT])
def test_ensure_ready_raises_empty_assertion_for_missing_expected(stage: GuardStage) -> None:
    spec = _make_spec(
        status="draft",
        assertions=[{"key": "a1", "kind": "ui_text", "target": "#total"}],
    )
    assert spec.assertions[0].expected is None
    with pytest.raises(EmptyAssertionError) as info:
        ensure_ready(spec, stage)
    assert info.value.code == "empty_assertion"
    assert info.value.details == {
        "stage": stage.value,
        "case_id": CASE_ID,
        "version": 2,
        "missing_assertions": ["a1"],
        "has_assertions": True,
    }


def test_assertion_kind_is_runner_evaluable() -> None:
    assert AssertionKind.UI_TEXT.value == "ui_text"
    assert AssertionKind.UI_STATE.value == "ui_state"
    assert AssertionKind.NETWORK.value == "network"
    assert AssertionKind.API_JSON.value == "api_json"
