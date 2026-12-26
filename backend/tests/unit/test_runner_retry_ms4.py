"""MS4 Wave 4.1（G4-5a）：重试策略 / flaky 独立重跑 / 错误分类。"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest

from traceproof_runner import (
    FLAKY_LABEL,
    OUTCOMES,
    CaseDefinition,
    ManifestEntry,
    classify_raw_result,
    execute_manifest,
    is_transient_failure,
)

BASE_URL = "http://example.test"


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


def _mismatched() -> list[dict[str, Any]]:
    return [
        {
            "key": "a1",
            "kind": "ui_text",
            "target": "#x",
            "comparator": "eq",
            "expected": "ok",
            "actual": "bad",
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
) -> dict[str, Any]:
    return {
        "runner_contract": "traceproof_runner.v0",
        "case_id": case.case_id,
        "case_version": case.case_version,
        "title": case.title,
        "status": status,
        "attempt": attempt,
        "error": error,
        "assertions": assertions if assertions is not None else [],
    }


async def _run(
    tmp_path: Path,
    case: CaseDefinition,
    runner: Any,
    **kwargs: Any,
) -> Any:
    defaults: dict[str, Any] = {
        "base_url": BASE_URL,
        "out_dir": tmp_path,
        "parallel": 2,
        "case_timeout_s": 5,
        "max_retries": 1,
        "flaky_rerun": True,
        "case_runner": runner,
    }
    defaults.update(kwargs)
    return await execute_manifest(
        [ManifestEntry(case.case_id, case.case_version)],
        [case],
        **defaults,
    )


def test_transient_error_retried_then_passes(tmp_path: Path) -> None:
    case = _make_case("TC-RETRY-01")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        if kwargs["attempt"] == 1:
            return _raw(
                case,
                status="error",
                error={"code": "step_failed", "message": "步骤 s1 失败", "kind": "error"},
                attempt=kwargs["attempt"],
            )
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    result = asyncio.run(_run(tmp_path, case, fake))
    assert calls == [1, 2]
    execution = result.case_executions[0]
    assert execution.status == "pass"
    assert execution.flaky is False
    assert execution.labels == ()
    assert execution.final_attempt_no == 2
    assert execution.error_code is None
    assert [attempt.attempt_no for attempt in execution.attempts] == [1, 2]
    assert [attempt.trigger for attempt in execution.attempts] == ["initial", "retry"]
    first, second = execution.attempts
    assert first.status == "error"
    assert first.outcome == "error"
    assert first.transient_error is True
    assert first.error_code == "step_failed"
    assert second.status == "completed"
    assert second.outcome == "pass"
    assert second.transient_error is False
    assert second.error_code is None
    assert first.evidence_dir != second.evidence_dir
    assert Path(first.evidence_dir or "").name == "attempt-1"
    assert Path(second.evidence_dir or "").name == "attempt-2"
    assert Path(second.evidence_dir or "").joinpath("raw_result.json").exists()
    assert execution.duration_ms == sum(attempt.duration_ms for attempt in execution.attempts)
    assert result.summary["passed"] == 1


def test_transient_blocked_launch_error_is_retried(tmp_path: Path) -> None:
    case = _make_case("TC-RETRY-02")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        if kwargs["attempt"] == 1:
            return _raw(
                case,
                status="blocked",
                error={
                    "code": "browser_unavailable",
                    "message": "Playwright / Chromium 不可用",
                    "kind": "blocked",
                },
                attempt=kwargs["attempt"],
            )
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    result = asyncio.run(_run(tmp_path, case, fake))
    assert calls == [1, 2]
    execution = result.case_executions[0]
    assert [attempt.trigger for attempt in execution.attempts] == ["initial", "retry"]
    first = execution.attempts[0]
    assert first.status == "blocked"
    assert first.outcome == "blocked"
    assert first.transient_error is True
    assert first.error_code == "browser_unavailable"
    assert execution.status == "pass"
    assert execution.flaky is False


def test_explicit_blocked_is_not_retried_or_flaky(tmp_path: Path) -> None:
    case = _make_case("TC-RETRY-03")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        return _raw(
            case,
            status="blocked",
            error={
                "code": "login_failed",
                "message": "登录失败（POST /api/login → HTTP 401）",
                "kind": "blocked",
            },
            attempt=kwargs["attempt"],
        )

    result = asyncio.run(_run(tmp_path, case, fake))
    assert calls == [1]
    execution = result.case_executions[0]
    assert execution.status == "blocked"
    assert execution.error_code == "login_failed"
    assert execution.flaky is False
    assert execution.labels == ()
    assert len(execution.attempts) == 1
    assert execution.attempts[0].transient_error is False
    assert execution.attempts[0].trigger == "initial"
    assert result.summary["blocked"] == 1


def test_assertion_failure_rerun_pass_marks_flaky_label_only(tmp_path: Path) -> None:
    case = _make_case("TC-FLAKY-01")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        if len(calls) == 1:
            return _raw(case, assertions=_mismatched(), attempt=kwargs["attempt"])
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    result = asyncio.run(_run(tmp_path, case, fake))
    assert len(calls) == 2
    execution = result.case_executions[0]
    assert [attempt.attempt_no for attempt in execution.attempts] == [1, 2]
    assert [attempt.trigger for attempt in execution.attempts] == ["initial", "flaky_rerun"]
    first, rerun = execution.attempts
    assert first.outcome == "fail"
    assert first.transient_error is False
    assert first.error_code is None
    assert rerun.outcome == "pass"
    assert rerun.trigger == "flaky_rerun"
    assert execution.status == "pass"
    assert execution.flaky is True
    assert execution.labels == (FLAKY_LABEL,)
    assert execution.final_attempt_no == 2
    assert result.summary["passed"] == 1
    data = result.to_dict()["case_executions"][0]
    assert data["flaky"] is True
    assert data["labels"] == ["flaky"]
    assert data["status"] == "pass"
    assert "flaky" not in OUTCOMES


def test_assertion_failure_without_rerun_is_plain_fail(tmp_path: Path) -> None:
    case = _make_case("TC-FLAKY-02")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        return _raw(case, assertions=_mismatched(), attempt=kwargs["attempt"])

    result = asyncio.run(_run(tmp_path, case, fake, flaky_rerun=False))
    assert calls == [1]
    execution = result.case_executions[0]
    assert execution.status == "fail"
    assert execution.flaky is False
    assert execution.labels == ()
    assert execution.final_attempt_no == 1
    assert len(execution.attempts) == 1
    assert execution.attempts[0].trigger == "initial"
    assert result.summary["failed"] == 1


def test_failed_flaky_rerun_stays_not_flaky(tmp_path: Path) -> None:
    case = _make_case("TC-FLAKY-03")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        return _raw(case, assertions=_mismatched(), attempt=kwargs["attempt"])

    result = asyncio.run(_run(tmp_path, case, fake))
    assert calls == [1, 2]
    execution = result.case_executions[0]
    assert [attempt.trigger for attempt in execution.attempts] == ["initial", "flaky_rerun"]
    assert execution.status == "fail"
    assert execution.flaky is False
    assert execution.labels == ()
    assert execution.final_attempt_no == 2
    assert all(attempt.outcome == "fail" for attempt in execution.attempts)


def test_max_retries_one_gives_at_most_two_attempts(tmp_path: Path) -> None:
    case = _make_case("TC-RETRY-04")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        return _raw(
            case,
            status="error",
            error={"code": "case_timeout", "message": "超时", "kind": "timeout"},
            attempt=kwargs["attempt"],
        )

    result = asyncio.run(_run(tmp_path, case, fake))
    assert calls == [1, 2]
    execution = result.case_executions[0]
    assert [attempt.trigger for attempt in execution.attempts] == ["initial", "retry"]
    assert execution.status == "error"
    assert execution.error_code == "case_timeout"
    assert execution.flaky is False
    assert execution.labels == ()
    assert all(attempt.transient_error for attempt in execution.attempts)
    assert result.summary["error"] == 1


def test_max_retries_zero_does_not_retry(tmp_path: Path) -> None:
    case = _make_case("TC-RETRY-05")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        return _raw(
            case,
            status="error",
            error={"code": "step_failed", "message": "步骤 s1 失败", "kind": "error"},
            attempt=kwargs["attempt"],
        )

    result = asyncio.run(_run(tmp_path, case, fake, max_retries=0))
    assert calls == [1]
    execution = result.case_executions[0]
    assert len(execution.attempts) == 1
    assert execution.attempts[0].trigger == "initial"
    assert execution.status == "error"
    assert execution.flaky is False


def test_wall_clock_timeout_retried_as_transient(tmp_path: Path) -> None:
    case = _make_case("TC-TIMEOUT-01")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        if kwargs["attempt"] == 1:
            await asyncio.sleep(30)
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    started = time.perf_counter()
    result = asyncio.run(_run(tmp_path, case, fake, case_timeout_s=0.1, max_retries=1))
    elapsed = time.perf_counter() - started
    assert calls == [1, 2]
    assert elapsed < 3.0
    execution = result.case_executions[0]
    first, second = execution.attempts
    assert first.status == "error"
    assert first.outcome == "error"
    assert first.error_code == "case_timeout"
    assert first.transient_error is True
    assert first.raw_result["error"]["kind"] == "timeout"
    assert first.raw_result["timeout_s"] == pytest.approx(0.1)
    assert Path(first.evidence_dir or "").joinpath("raw_result.json").exists()
    assert second.trigger == "retry"
    assert second.outcome == "pass"
    assert execution.status == "pass"
    assert execution.flaky is False
    assert execution.final_attempt_no == 2


def test_runner_exception_is_isolated_and_retried(tmp_path: Path) -> None:
    case = _make_case("TC-EXC-01")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        if kwargs["attempt"] == 1:
            raise RuntimeError("boom")
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    result = asyncio.run(_run(tmp_path, case, fake))
    assert calls == [1, 2]
    execution = result.case_executions[0]
    first = execution.attempts[0]
    assert first.status == "error"
    assert first.outcome == "error"
    assert first.error_code == "runner_exception"
    assert first.transient_error is True
    assert "boom" in first.raw_result["error"]["message"]
    assert Path(first.evidence_dir or "").joinpath("raw_result.json").exists()
    assert execution.status == "pass"
    assert execution.flaky is False


def test_sync_runner_exception_is_isolated_and_retried(tmp_path: Path) -> None:
    case = _make_case("TC-EXC-02")
    calls: list[int] = []

    async def ok(attempt: int) -> dict[str, Any]:
        return _raw(case, assertions=_matched(), attempt=attempt)

    def fake(case: CaseDefinition, **kwargs: Any) -> Any:
        calls.append(kwargs["attempt"])
        if kwargs["attempt"] == 1:
            raise ValueError("sync boom")
        return ok(kwargs["attempt"])

    result = asyncio.run(_run(tmp_path, case, fake))
    assert calls == [1, 2]
    execution = result.case_executions[0]
    first = execution.attempts[0]
    assert first.error_code == "runner_exception"
    assert first.transient_error is True
    assert "sync boom" in first.raw_result["error"]["message"]
    assert execution.status == "pass"


def test_classify_and_transient_helpers() -> None:
    case = _make_case("TC-CLS-01")
    assert classify_raw_result(_raw(case, assertions=_matched())) == "pass"
    assert classify_raw_result(_raw(case, assertions=_mismatched())) == "fail"
    assert classify_raw_result(_raw(case, assertions=[])) == "cannot_verify"
    unresolved = [
        {
            "key": "a1",
            "kind": "ui_text",
            "target": "#x",
            "comparator": "eq",
            "expected": None,
            "actual": "x",
            "resolution": "resolved",
        }
    ]
    assert classify_raw_result(_raw(case, assertions=unresolved)) == "cannot_verify"
    missing_evidence = [
        {
            "key": "a1",
            "kind": "network",
            "target": "GET /x",
            "comparator": "eq",
            "expected": 200,
            "actual": None,
            "resolution": "missing_evidence",
        }
    ]
    assert classify_raw_result(_raw(case, assertions=missing_evidence)) == "cannot_verify"
    assert (
        classify_raw_result(_raw(case, status="blocked", error={"code": "login_failed", "message": "x"}))
        == "blocked"
    )
    assert classify_raw_result(_raw(case, status="error", error={"code": "step_failed"})) == "error"
    assert classify_raw_result(_raw(case, status="weird")) == "cannot_verify"
    assert is_transient_failure(_raw(case, status="error", error={"code": "step_failed"})) is True
    assert (
        is_transient_failure(
            _raw(
                case,
                status="blocked",
                error={"code": "browser_unavailable", "message": "x", "kind": "blocked"},
            )
        )
        is True
    )
    assert (
        is_transient_failure(
            _raw(
                case,
                status="blocked",
                error={"code": "env_unreachable", "message": "x", "kind": "blocked"},
            )
        )
        is True
    )
    assert (
        is_transient_failure(
            _raw(
                case,
                status="blocked",
                error={"code": "login_failed", "message": "HTTP 503", "kind": "blocked"},
            )
        )
        is True
    )
    assert (
        is_transient_failure(
            _raw(
                case,
                status="blocked",
                error={
                    "code": "login_failed",
                    "message": "登录失败（POST /api/login → HTTP 401）",
                    "kind": "blocked",
                },
            )
        )
        is False
    )
    assert is_transient_failure(_raw(case, assertions=_mismatched())) is False
    assert (
        is_transient_failure(
            _raw(
                case,
                status="blocked",
                error={"code": "explicit_blocked", "message": "人工 blocked", "kind": "blocked"},
            )
        )
        is False
    )


def test_custom_classifier_is_used(tmp_path: Path) -> None:
    case = _make_case("TC-CLS-02")

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    result = asyncio.run(
        _run(
            tmp_path,
            case,
            fake,
            classifier=lambda raw: "fail",
            flaky_rerun=False,
            max_retries=0,
        )
    )
    execution = result.case_executions[0]
    assert execution.attempts[0].outcome == "fail"
    assert execution.status == "fail"


def test_custom_classifier_invalid_outcome_rejected(tmp_path: Path) -> None:
    case = _make_case("TC-CLS-03")

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    with pytest.raises(ValueError, match="classifier"):
        asyncio.run(_run(tmp_path, case, fake, classifier=lambda raw: "bogus"))


def test_flaky_rerun_outcomes_configurable_for_error(tmp_path: Path) -> None:
    case = _make_case("TC-FLAKY-04")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        if kwargs["attempt"] == 1:
            return _raw(
                case,
                status="error",
                error={"code": "step_failed", "message": "步骤 s1 失败", "kind": "error"},
                attempt=kwargs["attempt"],
            )
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    result = asyncio.run(
        _run(
            tmp_path,
            case,
            fake,
            max_retries=0,
            flaky_rerun=True,
            flaky_rerun_outcomes=("fail", "error"),
        )
    )
    assert calls == [1, 2]
    execution = result.case_executions[0]
    assert [attempt.trigger for attempt in execution.attempts] == ["initial", "flaky_rerun"]
    assert execution.status == "pass"
    assert execution.flaky is True
    assert execution.labels == ("flaky",)


def test_flaky_outcomes_default_excludes_error(tmp_path: Path) -> None:
    case = _make_case("TC-FLAKY-05")
    calls: list[int] = []

    async def fake(case: CaseDefinition, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["attempt"])
        if kwargs["attempt"] == 1:
            return _raw(
                case,
                status="error",
                error={"code": "step_failed", "message": "步骤 s1 失败", "kind": "error"},
                attempt=kwargs["attempt"],
            )
        return _raw(case, assertions=_matched(), attempt=kwargs["attempt"])

    result = asyncio.run(_run(tmp_path, case, fake, max_retries=0))
    assert calls == [1]
    execution = result.case_executions[0]
    assert execution.status == "error"
    assert execution.flaky is False
    assert execution.labels == ()
