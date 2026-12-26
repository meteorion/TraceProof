"""MS4 Wave 4.1（G4-5a）：并行分片 / 确定性顺序 / 已钉住版本重放 / 结果结构序列化。"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from traceproof_runner import (
    CaseDefinition,
    ManifestEntry,
    PinnedCaseNotFoundError,
    execute_manifest,
)


def _make_case(case_id: str, version: int = 1) -> CaseDefinition:
    return CaseDefinition(
        case_id=case_id,
        title=f"用例 {case_id}",
        steps=(),
        assertions=(),
        case_version=version,
        env="demo",
    )


def _matched() -> list[dict[str, Any]]:
    return [
        {
            "key": "a1",
            "kind": "ui_text",
            "target": "#x",
            "comparator": "eq",
            "expected": "ok",
            "actual": "ok",
            "resolution": "resolved",
        }
    ]


def _raw(
    case: CaseDefinition,
    *,
    status: str = "completed",
    assertions: list[dict[str, Any]] | None = None,
    error: dict[str, Any] | None = None,
    attempt: int = 1,
    **extra: Any,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "runner_contract": "traceproof_runner.v0",
        "case_id": case.case_id,
        "case_version": case.case_version,
        "title": case.title,
        "status": status,
        "attempt": attempt,
        "error": error,
        "assertions": assertions if assertions is not None else [],
    }
    data.update(extra)
    return data


def test_parallel_results_follow_manifest_order(tmp_path: Path) -> None:
    cases = [_make_case(f"TC-PAR-0{i}") for i in range(1, 4)]
    entries = [
        ManifestEntry("TC-PAR-03", 1),
        ManifestEntry("TC-PAR-01", 1),
        ManifestEntry("TC-PAR-02", 1),
    ]
    delays = {"TC-PAR-01": 0.15, "TC-PAR-02": 0.10, "TC-PAR-03": 0.01}
    state = {"active": 0, "max_active": 0}
    calls: list[tuple[str, int]] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append((case.case_id, kwargs["attempt"]))
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        try:
            await asyncio.sleep(delays[case.case_id])
            return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])
        finally:
            state["active"] -= 1

    result = asyncio.run(
        execute_manifest(
            entries,
            cases,
            base_url="http://example.test",
            out_dir=tmp_path,
            parallel=3,
            case_timeout_s=5,
            max_retries=1,
            flaky_rerun=False,
            case_runner=fake,
        )
    )
    assert [execution.case_id for execution in result.case_executions] == [
        "TC-PAR-03",
        "TC-PAR-01",
        "TC-PAR-02",
    ]
    assert list(result.by_case_id) == ["TC-PAR-03", "TC-PAR-01", "TC-PAR-02"]
    assert result.status == "completed"
    assert result.parallel == 3
    assert state["max_active"] >= 2
    assert result.summary == {
        "total": 3,
        "passed": 3,
        "failed": 0,
        "error": 0,
        "blocked": 0,
        "cannot_verify": 0,
    }
    assert sorted(calls) == [("TC-PAR-01", 1), ("TC-PAR-02", 1), ("TC-PAR-03", 1)]
    for execution in result.case_executions:
        assert execution.status == "pass"
        assert execution.flaky is False
        assert execution.labels == ()
        assert execution.final_attempt_no == 1
        assert len(execution.attempts) == 1
        attempt = execution.attempts[0]
        assert attempt.attempt_no == 1
        assert attempt.trigger == "initial"
        assert attempt.status == "completed"
        assert attempt.outcome == "pass"
        assert attempt.transient_error is False
        assert attempt.error_code is None
        evidence_dir = Path(attempt.evidence_dir or "")
        assert evidence_dir.is_dir()
        assert evidence_dir.name == "attempt-1"
        assert evidence_dir.parent.name.endswith(f"_{execution.case_id}_v1")
        assert (evidence_dir / "raw_result.json").exists()


def test_parallel_semaphore_caps_concurrency(tmp_path: Path) -> None:
    cases = [_make_case(f"TC-SEM-0{i}") for i in range(1, 5)]
    entries = [ManifestEntry(case.case_id, 1) for case in cases]
    state = {"active": 0, "max_active": 0}

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        try:
            await asyncio.sleep(0.05)
            return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])
        finally:
            state["active"] -= 1

    result = asyncio.run(
        execute_manifest(
            entries,
            list(reversed(cases)),
            base_url="http://example.test",
            out_dir=tmp_path,
            parallel=2,
            case_timeout_s=5,
            max_retries=0,
            flaky_rerun=False,
            case_runner=fake,
        )
    )
    assert [execution.case_id for execution in result.case_executions] == [case.case_id for case in cases]
    assert state["max_active"] == 2
    assert all(execution.status == "pass" for execution in result.case_executions)


def test_timeout_isolates_slow_case_without_blocking_batch(tmp_path: Path) -> None:
    cases = [_make_case("TC-SLOW-01"), _make_case("TC-FAST-01")]
    entries = [ManifestEntry("TC-SLOW-01", 1), ManifestEntry("TC-FAST-01", 1)]
    cancelled: list[bool] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        if case.case_id == "TC-SLOW-01":
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.append(True)
                raise
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    started = time.perf_counter()
    result = asyncio.run(
        execute_manifest(
            entries,
            cases,
            base_url="http://example.test",
            out_dir=tmp_path,
            parallel=2,
            case_timeout_s=0.1,
            max_retries=0,
            flaky_rerun=False,
            case_runner=fake,
        )
    )
    elapsed = time.perf_counter() - started
    slow, fast = result.case_executions
    assert fast.case_id == "TC-FAST-01"
    assert fast.status == "pass"
    assert slow.case_id == "TC-SLOW-01"
    assert slow.status == "error"
    assert slow.error_code == "case_timeout"
    assert slow.flaky is False
    assert len(slow.attempts) == 1
    attempt = slow.attempts[0]
    assert attempt.attempt_no == 1
    assert attempt.trigger == "initial"
    assert attempt.status == "error"
    assert attempt.outcome == "error"
    assert attempt.transient_error is True
    assert attempt.error_code == "case_timeout"
    assert attempt.raw_result["status"] == "error"
    assert attempt.raw_result["error"]["code"] == "case_timeout"
    assert attempt.raw_result["error"]["kind"] == "timeout"
    assert Path(attempt.evidence_dir or "").joinpath("raw_result.json").exists()
    assert cancelled == [True]
    assert elapsed < 3.0
    assert result.summary["error"] == 1
    assert result.summary["passed"] == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"parallel": 0},
        {"parallel": 9},
        {"parallel": True},
        {"parallel": 1.5},
        {"case_timeout_s": 0},
        {"case_timeout_s": -1},
        {"case_timeout_s": float("nan")},
        {"case_timeout_s": True},
        {"max_retries": -1},
        {"max_retries": True},
        {"flaky_rerun": "yes"},
        {"flaky_rerun_outcomes": ("blocked",)},
        {"flaky_rerun_outcomes": ("pass",)},
        {"missing_case_policy": "latest"},
    ],
)
def test_invalid_options_are_rejected(tmp_path: Path, kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        asyncio.run(
            execute_manifest(
                [],
                [],
                base_url="http://example.test",
                out_dir=tmp_path,
                **kwargs,
            )
        )


def test_empty_manifest_returns_completed_result(tmp_path: Path) -> None:
    result = asyncio.run(
        execute_manifest(
            [],
            [],
            base_url="http://example.test",
            out_dir=tmp_path,
        )
    )
    assert result.status == "completed"
    assert result.case_executions == []
    assert result.summary == {
        "total": 0,
        "passed": 0,
        "failed": 0,
        "error": 0,
        "blocked": 0,
        "cannot_verify": 0,
    }
    assert result.to_dict()["case_executions"] == []


def test_pinned_replay_runs_requested_version_never_latest(tmp_path: Path) -> None:
    case_v1 = _make_case("TC-PIN-01", 1)
    case_v2 = _make_case("TC-PIN-01", 2)
    seen: list[tuple[str, int]] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        seen.append((case.case_id, case.case_version))
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    result = asyncio.run(
        execute_manifest(
            [ManifestEntry("TC-PIN-01", 1)],
            [case_v1, case_v2],
            base_url="http://example.test",
            out_dir=tmp_path,
            parallel=1,
            case_timeout_s=5,
            flaky_rerun=False,
            case_runner=fake,
        )
    )
    assert seen == [("TC-PIN-01", 1)]
    assert len(result.case_executions) == 1
    execution = result.case_executions[0]
    assert execution.case_id == "TC-PIN-01"
    assert execution.case_version == 1
    assert execution.status == "pass"
    assert execution.attempts[0].raw_result["case_version"] == 1


def test_missing_pinned_version_raises_without_fallback(tmp_path: Path) -> None:
    called: list[str] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        called.append(case.case_id)
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    with pytest.raises(PinnedCaseNotFoundError) as exc_info:
        asyncio.run(
            execute_manifest(
                [ManifestEntry("TC-PIN-01", 1)],
                [_make_case("TC-PIN-01", 2)],
                base_url="http://example.test",
                out_dir=tmp_path,
                case_runner=fake,
            )
        )
    assert [(entry.case_id, entry.case_version) for entry in exc_info.value.missing] == [("TC-PIN-01", 1)]
    assert called == []
    assert list(tmp_path.iterdir()) == []


def test_missing_pinned_version_can_be_recorded(tmp_path: Path) -> None:
    cases = [_make_case("TC-PIN-01", 1), _make_case("TC-PIN-01", 2)]

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    entries = [
        ManifestEntry("TC-PIN-01", 1, "p0"),
        ManifestEntry("TC-PIN-01", 3, "p1"),
        ManifestEntry("TC-NOPE-01", 1, "p2"),
    ]
    result = asyncio.run(
        execute_manifest(
            entries,
            cases,
            base_url="http://example.test",
            out_dir=tmp_path,
            case_timeout_s=5,
            flaky_rerun=False,
            missing_case_policy="record",
            case_runner=fake,
        )
    )
    assert [
        (execution.case_id, execution.case_version, execution.status, execution.error_code)
        for execution in result.case_executions
    ] == [
        ("TC-PIN-01", 1, "pass", None),
        ("TC-PIN-01", 3, "error", "case_version_missing"),
        ("TC-NOPE-01", 1, "error", "case_not_found"),
    ]
    assert [execution.priority for execution in result.case_executions] == ["p0", "p1", "p2"]
    missing = result.case_executions[1:]
    for execution in missing:
        assert execution.attempts == []
        assert execution.flaky is False
        assert execution.labels == ()
        assert execution.final_attempt_no is None
        assert execution.duration_ms == 0
    assert result.summary["passed"] == 1
    assert result.summary["error"] == 2
    assert result.summary["total"] == 3


def test_manifest_entries_accept_common_shapes(tmp_path: Path) -> None:
    cases = [_make_case(f"TC-COE-0{i}", 2) for i in range(1, 5)]
    entries = [
        {"case_id": "TC-COE-01", "case_version": "2", "priority": "p0"},
        SimpleNamespace(case_id="TC-COE-02", case_version=2, priority="p1"),
        ("TC-COE-03", 2, "p2"),
        ManifestEntry("TC-COE-04", 2),
    ]

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    result = asyncio.run(
        execute_manifest(
            entries,
            cases,
            base_url="http://example.test",
            out_dir=tmp_path,
            case_timeout_s=5,
            flaky_rerun=False,
            case_runner=fake,
        )
    )
    assert [(execution.case_id, execution.priority) for execution in result.case_executions] == [
        ("TC-COE-01", "p0"),
        ("TC-COE-02", "p1"),
        ("TC-COE-03", "p2"),
        ("TC-COE-04", None),
    ]
    assert all(execution.status == "pass" for execution in result.case_executions)


def test_result_to_dict_is_json_serializable_and_aligned(tmp_path: Path) -> None:
    case = _make_case("TC-SER-01", 2)

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"], cost_usd=0.12)

    result = asyncio.run(
        execute_manifest(
            [ManifestEntry("TC-SER-01", 2)],
            [case],
            base_url="http://example.test",
            out_dir=tmp_path,
            case_timeout_s=5,
            flaky_rerun=False,
            run_id="run-1",
            manifest_id="manifest-1",
            case_runner=fake,
        )
    )
    data = result.to_dict()
    json.dumps(data, ensure_ascii=False)
    assert data["status"] == "completed"
    assert data["run_id"] == "run-1"
    assert data["manifest_id"] == "manifest-1"
    assert set(data["summary"]) == {"total", "passed", "failed", "error", "blocked", "cannot_verify"}
    assert data["cost_usd"] == 0.12
    assert data["case_executions"][0]["case_id"] == "TC-SER-01"
    execution = data["case_executions"][0]
    assert {
        "case_id",
        "case_version",
        "priority",
        "status",
        "flaky",
        "labels",
        "verdict_id",
        "evidence_pack_id",
        "duration_ms",
        "cost_usd",
        "final_attempt_no",
        "error_code",
        "attempts",
    } <= set(execution)
    assert execution["case_version"] == 2
    assert execution["status"] == "pass"
    assert execution["flaky"] is False
    assert execution["labels"] == []
    assert execution["verdict_id"] is None
    assert execution["evidence_pack_id"] is None
    assert execution["final_attempt_no"] == 1
    assert execution["cost_usd"] == 0.12
    attempt = execution["attempts"][0]
    assert {
        "attempt_no",
        "trigger",
        "status",
        "outcome",
        "transient_error",
        "error_code",
        "duration_ms",
        "started_at",
        "ended_at",
        "evidence_pack_id",
        "evidence_dir",
        "raw_result",
    } <= set(attempt)
    assert attempt["attempt_no"] == 1
    assert attempt["trigger"] == "initial"
    assert attempt["status"] == "completed"
    assert attempt["outcome"] == "pass"
    assert attempt["transient_error"] is False
    assert attempt["error_code"] is None
    assert isinstance(attempt["duration_ms"], int)
    assert attempt["started_at"] and attempt["ended_at"]
    assert attempt["evidence_pack_id"] is None
    assert attempt["raw_result"]["case_id"] == "TC-SER-01"
