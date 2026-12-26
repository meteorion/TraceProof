"""G3-8 真实标定入口（golden_run）测试：用 fake gateway 走通拆解→GenerationResult→评估。"""

from __future__ import annotations

import asyncio
import json
import pathlib

from traceproof.gateway.fake import FakeModelGateway
from traceproof.generation.golden_eval import (
    evaluate_golden_set,
    load_generation_result,
    load_golden_set,
)
from traceproof.generation.golden_run import (
    build_golden_source_context,
    generation_result_to_json,
    run_golden_generation,
    write_generation_result,
)
from traceproof.generation.sources import parse_anchors

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
GOLDEN_SET_PATH = REPO_ROOT / "examples" / "golden" / "golden_set.json"


def _payload(golden) -> dict:
    """按黄金集生成一份完全正确的模型输出（锚点用真实的 anchor_key）。"""
    parsed_by_line = {}
    for anchor in parse_anchors(golden.prd_text):
        parsed_by_line[(anchor.line_start, anchor.line_end)] = anchor
    candidates = []
    for case in golden.cases:
        anchor = parsed_by_line[(case.anchor.line_start, case.anchor.line_end)]
        if case.expected_candidates:
            for expected in case.expected_candidates:
                candidates.append(
                    {
                        "title": expected.title,
                        "steps": [{"action": step} for step in expected.steps],
                        "data": dict(expected.data),
                        "suggested_expected": (
                            case.anchor.quote if case.expected_basis is not None else None
                        ),
                        "expected_basis": (
                            case.expected_basis.value if case.expected_basis is not None else None
                        ),
                        "anchor_key": anchor.anchor_key,
                        "quote": anchor.quote,
                        "ac_refs": [case.ac_id],
                    }
                )
        else:
            candidates.append(
                {
                    "title": f"{case.ac_id} 候选",
                    "steps": [{"action": case.ac_text}],
                    "data": {},
                    "suggested_expected": None,
                    "expected_basis": None,
                    "anchor_key": anchor.anchor_key,
                    "quote": anchor.quote,
                    "ac_refs": [case.ac_id],
                }
            )
    return {"candidates": candidates}


def test_golden_run_fake_gateway_end_to_end():
    golden = load_golden_set(GOLDEN_SET_PATH)
    payload = _payload(golden)
    gateway = FakeModelGateway({"DecomposeOutput": payload})

    result = asyncio.run(run_golden_generation(golden, gateway, run_id="RUN-GOLDEN-TEST", model="fake"))

    assert len(gateway.calls) == 1
    assert gateway.calls[0].schema_name == "DecomposeOutput"
    assert result.run_id == "RUN-GOLDEN-TEST"
    assert result.model == "fake"
    assert len(result.cases) == 16
    assert sum(len(case.candidates) for case in result.cases) == 17
    # 三个无依据样本在 review 阶段被空断言守卫拦截
    denied = {case.ac_id for case in result.cases if case.guard.blocked}
    assert denied == {"AC-M1-05", "AC-M2-06", "AC-M3-05"}

    report = evaluate_golden_set(golden, result)
    assert report.passed is True
    metrics = {metric.name: metric.value for metric in report.metrics}
    assert metrics["citation_accuracy"] == 1.0
    assert metrics["adoption_rate"] == 1.0
    assert metrics["empty_assertion_interception_rate"] == 1.0
    assert metrics["unsupported_expected_leaks"] == 0.0


def test_golden_run_unresolved_anchor_counts_as_citation_miss():
    golden = load_golden_set(GOLDEN_SET_PATH)
    payload = _payload(golden)
    # 去掉第一条候选的锚点：decompose 归一后 citation 为空，属引用失败
    payload["candidates"][0]["anchor_key"] = "NOPE"
    payload["candidates"][0]["quote"] = None
    payload["candidates"][0]["suggested_expected"] = None
    gateway = FakeModelGateway({"DecomposeOutput": payload})

    result = asyncio.run(run_golden_generation(golden, gateway, run_id="RUN-BAD", model="fake"))
    report = evaluate_golden_set(golden, result)
    metrics = {metric.name: metric for metric in report.metrics}
    accuracy = metrics["citation_accuracy"]
    assert accuracy.numerator == 16
    assert accuracy.denominator == 17
    assert accuracy.passed is False
    assert report.passed is False


def test_golden_run_result_json_roundtrip(tmp_path):
    golden = load_golden_set(GOLDEN_SET_PATH)
    gateway = FakeModelGateway({"DecomposeOutput": _payload(golden)})
    result = asyncio.run(run_golden_generation(golden, gateway, run_id="RUN-RT", model="fake"))

    path = write_generation_result(result, tmp_path / "generation.json")
    loaded = load_generation_result(path)
    assert loaded == result
    assert json.loads(generation_result_to_json(result))["run_id"] == "RUN-RT"


def test_golden_source_context_uses_parsed_anchors():
    golden = load_golden_set(GOLDEN_SET_PATH)
    context = build_golden_source_context(golden)
    assert context.source_id == golden.source_id
    assert context.source_type.value == "prd"
    assert len(context.anchors) == len(parse_anchors(golden.prd_text))
