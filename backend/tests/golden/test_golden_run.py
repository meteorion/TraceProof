"""G3-8 真实标定入口（golden_run）测试：用 fake gateway 走通拆解→GenerationResult→评估。"""

from __future__ import annotations

import asyncio
import json
import pathlib

import pytest

from traceproof.config import AppConfig
from traceproof.gateway.fake import FakeModelGateway
from traceproof.gateway.provider import OpenAICompatibleGateway
from traceproof.gateway.usage import UsageRecord, UsageStore
from traceproof.generation.golden_eval import (
    evaluate_golden_set,
    load_generation_result,
    load_golden_set,
)
from traceproof.generation.golden_run import (
    TASK_SCOPE_MAX_LEN,
    _usage_store_for,
    build_golden_source_context,
    generation_result_to_json,
    run_calibration,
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


def _payload_with_unmapped(golden) -> dict:
    """正确输出之外多吐一条无法挂到任何黄金 AC 的候选（无引用/无锚点/无标题重合）。"""
    payload = _payload(golden)
    payload["candidates"].append(
        {
            "title": "zzzzzz qqqqqq",
            "steps": [{"action": "zzzzzz"}],
            "data": {},
            "suggested_expected": "zzzzzz",
            "expected_basis": None,
            "anchor_key": None,
            "quote": None,
            "ac_refs": [],
        }
    )
    return payload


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


def test_golden_run_unmapped_candidate_counted_in_full_candidate_metrics(tmp_path):
    golden = load_golden_set(GOLDEN_SET_PATH)
    gateway = FakeModelGateway({"DecomposeOutput": _payload_with_unmapped(golden)})
    result_path = tmp_path / "generation.json"
    report_path = tmp_path / "report.json"

    result, report = asyncio.run(
        run_calibration(
            golden,
            gateway,
            result_path=result_path,
            report_path=report_path,
            run_id="RUN-UNMAPPED",
            model="fake",
        )
    )

    # 结果对象与结果 JSON 都显式保留未映射候选（不进按 AC 的 cases）。
    assert result.unmatched_candidates == 1
    details = result.unmatched_candidate_details
    assert len(details) == 1
    assert details[0].draft_index == 17
    assert details[0].title == "zzzzzz qqqqqq"
    assert sum(len(case.candidates) for case in result.cases) == 17
    result_json = json.loads(result_path.read_text(encoding="utf-8"))
    assert result_json["unmatched_candidates"] == 1
    assert result_json["unmatched_candidate_details"][0]["draft_index"] == 17
    assert result_json["unmatched_candidate_details"][0]["title"] == "zzzzzz qqqqqq"

    # 报告按全候选口径计分母：引用准确率与生成候选采纳率都由 1.0 降为 17/18。
    assert report.mapped_candidates == 17
    assert report.unmatched_candidates == 1
    assert report.total_candidates == 18
    assert report.mapped_citation_accuracy == pytest.approx(1.0)
    assert report.citation_accuracy_all_candidates == pytest.approx(17 / 18)
    citation = report.metric("citation_accuracy")
    assert citation is not None
    assert citation.numerator == 17
    assert citation.denominator == 18
    assert citation.value == pytest.approx(17 / 18)
    assert citation.passed is False
    assert citation.gated is True
    candidate_adoption = report.metric("candidate_adoption_rate")
    assert candidate_adoption is not None
    assert candidate_adoption.numerator == 17
    assert candidate_adoption.denominator == 18
    assert candidate_adoption.value == pytest.approx(17 / 18)
    assert report.candidate_adoption_rate == pytest.approx(17 / 18)
    assert report.mapped_candidate_adoption_rate == pytest.approx(1.0)
    # 预期候选采纳率（adoption_rate）口径不变，不因未映射生成候选而改变。
    assert report.metric("adoption_rate").value == pytest.approx(1.0)
    assert report.passed is False
    assert any(item.startswith("citation_accuracy:") for item in report.failures)

    report_json = json.loads(report_path.read_text(encoding="utf-8"))
    assert report_json["unmatched_candidates"] == 1
    assert report_json["mapped_candidates"] == 17
    assert report_json["total_candidates"] == 18
    assert report_json["unmatched_candidate_details"][0]["draft_index"] == 17
    assert report_json["citation_accuracy_all_candidates"] == pytest.approx(17 / 18)


def test_golden_run_task_scope_independent_per_run_and_budget_passthrough(tmp_path):
    golden = load_golden_set(GOLDEN_SET_PATH)
    gateway = FakeModelGateway({"DecomposeOutput": _payload(golden)})

    _, first = asyncio.run(
        run_calibration(
            golden,
            gateway,
            result_path=tmp_path / "generation-1.json",
            report_path=tmp_path / "report-1.json",
            model="fake",
        )
    )
    _, second = asyncio.run(
        run_calibration(
            golden,
            gateway,
            result_path=tmp_path / "generation-2.json",
            report_path=tmp_path / "report-2.json",
            model="fake",
        )
    )

    assert len(gateway.calls) == 2
    first_call, second_call = gateway.calls
    assert first_call.task_id != second_call.task_id
    for call in gateway.calls:
        assert call.task_id.startswith("golden:")
        assert len(call.task_id) <= TASK_SCOPE_MAX_LEN
        assert call.budget is None
    assert first.task_scope == first_call.task_id
    assert second.task_scope == second_call.task_id
    assert first.passed is True
    assert second.passed is True
    for report in (first, second):
        assert report.usage is not None
        assert report.usage.task_scope == report.task_scope
        assert report.usage.calls == 1
        assert report.usage.recorded_calls == 0
        assert report.usage.cost_usd == 0.0

    explicit = asyncio.run(
        run_golden_generation(
            golden,
            gateway,
            run_id="RUN-EXPLICIT",
            model="fake",
            task_scope="golden:explicit-01",
            task_budget_usd=0.25,
        )
    )
    assert gateway.calls[-1].task_id == "golden:explicit-01"
    assert gateway.calls[-1].budget is not None
    assert gateway.calls[-1].budget.task_usd == 0.25
    assert explicit.task_scope == "golden:explicit-01"

    with pytest.raises(ValueError):
        asyncio.run(
            run_golden_generation(
                golden,
                gateway,
                run_id="RUN-BAD-SCOPE",
                model="fake",
                task_scope="golden:" + "x" * TASK_SCOPE_MAX_LEN,
            )
        )


def test_golden_run_usage_summary_reads_gateway_usage_sqlite(tmp_path):
    golden = load_golden_set(GOLDEN_SET_PATH)
    store = UsageStore(tmp_path / "usage.db")

    class RecordingGateway(FakeModelGateway):
        def __init__(self, payload: dict, usage_store: UsageStore) -> None:
            super().__init__({"DecomposeOutput": payload})
            self._store = usage_store

        async def complete(self, task_id, schema, messages, budget=None):
            value = await super().complete(task_id, schema, messages, budget)
            self._store.record(
                UsageRecord(
                    provider="fake",
                    model="fake",
                    task_id=task_id,
                    schema_name=schema.__name__,
                    cost_usd=0.125,
                    status="ok",
                )
            )
            return value

    try:
        gateway = RecordingGateway(_payload(golden), store)
        _, first = asyncio.run(
            run_calibration(
                golden,
                gateway,
                result_path=tmp_path / "generation-1.json",
                report_path=tmp_path / "report-1.json",
                run_id="RUN-USAGE-1",
                model="fake",
            )
        )
        assert first.usage is not None
        assert first.usage.task_scope == gateway.calls[0].task_id
        assert first.usage.calls == 1
        assert first.usage.recorded_calls == 1
        assert first.usage.cost_usd == pytest.approx(0.125)
        report_json = json.loads((tmp_path / "report-1.json").read_text(encoding="utf-8"))
        assert report_json["usage"]["task_scope"] == gateway.calls[0].task_id
        assert report_json["usage"]["recorded_calls"] == 1
        assert report_json["usage"]["cost_usd"] == pytest.approx(0.125)

        # 第二次标定独立作用域：只读到本次的记录，不累计第一次的 0.125。
        _, second = asyncio.run(
            run_calibration(
                golden,
                gateway,
                result_path=tmp_path / "generation-2.json",
                report_path=tmp_path / "report-2.json",
                run_id="RUN-USAGE-2",
                model="fake",
            )
        )
        assert second.usage is not None
        assert second.usage.task_scope != first.usage.task_scope
        assert second.usage.recorded_calls == 1
        assert second.usage.cost_usd == pytest.approx(0.125)

        # 真实 OpenAICompatibleGateway 的 usage store 挂载可被标定入口识别（不发起网络调用）。
        real_gateway = OpenAICompatibleGateway(AppConfig(), store=store)
        assert _usage_store_for(real_gateway) is store
    finally:
        store.close()
