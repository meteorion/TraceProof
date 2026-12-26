"""dry-run 单测（T3-8 / G3-6）：execute_dry_run 的尝试次数 / flaky / 失败路径（mock Runner）。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.generation import dry_run
from traceproof.generation.cases_repo import ArtifactFiles
from traceproof.generation.compiler import CompileError, compile_case_spec
from traceproof_runner.case import load_case_data

CASE_ID = "TC-DRY-01"


def _spec() -> CaseSpec:
    return CaseSpec.model_validate(
        {
            "case_id": CASE_ID,
            "version": 1,
            "status": "reviewed",
            "title": "dry-run 测试用例",
            "priority": "P1",
            "scenario_type": "normal",
            "authority": "L1",
            "origin": {
                "source_type": "prd",
                "source_id": "SRC-1",
                "citation": {
                    "source_type": "prd",
                    "source_id": "SRC-1",
                    "section": "R1",
                    "line_start": 1,
                    "line_end": 1,
                    "quote": "下单成功",
                },
            },
            "steps": [
                {"key": "s1", "action": "goto", "target": "/checkout"},
                {"key": "s2", "action": "click", "target": "[data-testid='pay-button']"},
            ],
            "assertions": [
                {
                    "key": "a1",
                    "kind": "ui_text",
                    "target": "[data-testid='order-payable']",
                    "step_key": "s2",
                    "comparator": "eq",
                    "expected": "¥169.20",
                    "basis": "human_confirmed",
                    "confirmed_by": "reviewer",
                }
            ],
            "created_at": "2026-12-26T00:00:00Z",
            "created_by": "fixture",
        }
    )


def _runner_case() -> dict[str, Any]:
    return compile_case_spec(_spec()).runner_case


def _raw(*, matched: bool = True, status: str = "completed", duration_ms: int = 15) -> dict[str, Any]:
    return {
        "status": status,
        "duration_ms": duration_ms,
        "assertions": [
            {
                "key": "a1",
                "kind": "ui_text",
                "target": "[data-testid='order-payable']",
                "comparator": "eq",
                "expected": "¥169.20",
                "resolution": "resolved",
                "actual": "¥169.20" if matched else "¥0.00",
            }
        ],
    }


class FakeRunner:
    """替换 `dry_run.run_cases`：按调用顺序返回预设的 raw_result（或抛异常）。"""

    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, cases: Any, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append({"cases": list(cases), **kwargs})
        outcome = self.outcomes.pop(0) if self.outcomes else _raw()
        if isinstance(outcome, BaseException):
            raise outcome
        return [outcome]


def _install(monkeypatch: pytest.MonkeyPatch, runner: FakeRunner) -> None:
    monkeypatch.setattr(dry_run, "run_cases", runner)


def _exec(runner_case: dict[str, Any] | None = None, **kwargs: Any) -> dry_run.DryRunOutcome:
    params: dict[str, Any] = {
        "runner_case": runner_case or _runner_case(),
        "case_id": CASE_ID,
        "case_version": 1,
        "base_url": "http://demo.invalid:8790",
        "timeout_s": 12.0,
    }
    params.update(kwargs)
    return asyncio.run(dry_run.execute_dry_run(**params))


# ------------------------------------------------------------------ 汇总语义


def test_resolve_attempts_clamps() -> None:
    assert dry_run.resolve_attempts(None, configured=2) == 2
    assert dry_run.resolve_attempts(None, configured=1) == 1
    assert dry_run.resolve_attempts(1, configured=2) == 1
    assert dry_run.resolve_attempts(2, configured=1) == 2
    assert dry_run.resolve_attempts(5, configured=2) == 2
    assert dry_run.resolve_attempts(0, configured=2) == 1
    assert dry_run.resolve_attempts(None, configured=0) == 1


def test_execute_dry_run_passes_with_two_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = FakeRunner([_raw(duration_ms=11), _raw(duration_ms=13)])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=None, configured_attempts=2)

    assert outcome.status == "passed"
    assert outcome.flaky is False
    assert outcome.needs_revision is False
    assert [item.attempt for item in outcome.attempts] == [1, 2]
    assert [item.status for item in outcome.attempts] == ["passed", "passed"]
    assert [item.duration_ms for item in outcome.attempts] == [11, 13]
    assert len(runner.calls) == 2
    first = runner.calls[0]
    assert first["base_url"] == "http://demo.invalid:8790"
    assert first["env"] == "demo"
    assert first["attempt"] == 1
    assert first["options"].default_timeout_s == 12.0
    assert first["cases"] == [load_case_data(_runner_case(), source="x")]
    assert first["run_id"].startswith("RUN-")
    assert first["run_id"] != runner.calls[1]["run_id"]

    summary = outcome.attempts[0].summary
    assert summary["runner_status"] == "completed"
    assert summary["verdict_outcome"] == "pass"
    assert summary["reason_codes"] == []
    assert summary["assertions"] == {
        "total": 1,
        "matched": 1,
        "mismatched": 0,
        "unresolved": 0,
        "other": 0,
    }
    assert summary["evaluations"] == [
        {
            "key": "a1",
            "target": "[data-testid='order-payable']",
            "status": "matched",
            "reason_code": None,
        }
    ]
    assert summary["evidence_pack_id"] is None


def test_execute_dry_run_flaky_label_on_mixed_results(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = FakeRunner([_raw(matched=True), _raw(matched=False)])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=2)

    assert [item.status for item in outcome.attempts] == ["passed", "failed"]
    assert outcome.status == "failed"
    assert outcome.flaky is True
    assert outcome.needs_revision is True
    failed_summary = outcome.attempts[1].summary
    assert failed_summary["verdict_outcome"] == "fail"
    assert failed_summary["reason_codes"] == ["assertion_mismatch"]
    assert failed_summary["evaluations"][0]["status"] == "mismatched"


def test_execute_dry_run_single_failed_attempt_is_not_flaky(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = FakeRunner([_raw(matched=False, duration_ms=7)])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=1)

    assert len(outcome.attempts) == 1
    assert outcome.status == "failed"
    assert outcome.flaky is False
    assert outcome.needs_revision is True


def test_execute_dry_run_runner_error_status(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = FakeRunner([_raw(status="error")])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=1)

    assert outcome.status == "error"
    assert outcome.attempts[0].status == "error"
    assert outcome.attempts[0].summary["reason_codes"] == ["runner_error"]
    assert outcome.needs_revision is True
    assert outcome.flaky is False


def test_execute_dry_run_runner_blocked_status(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = FakeRunner([_raw(status="blocked")])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=1)

    assert outcome.status == "error"
    assert outcome.attempts[0].summary["reason_codes"] == ["runner_blocked"]


def test_execute_dry_run_no_assertions_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = FakeRunner([{"status": "completed", "duration_ms": 5, "assertions": []}])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=1)

    assert outcome.status == "error"
    assert outcome.attempts[0].summary["reason_codes"] == ["no_assertions"]
    assert outcome.needs_revision is True


def test_execute_dry_run_unresolved_assertion_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = _raw()
    raw["assertions"][0]["resolution"] = "missing_evidence"
    runner = FakeRunner([raw])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=1)

    assert outcome.status == "error"
    assert outcome.attempts[0].summary["reason_codes"] == ["evidence_missing"]
    assert outcome.attempts[0].summary["assertions"]["unresolved"] == 1


def test_execute_dry_run_runner_exception_degrades(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = FakeRunner([RuntimeError("playwright crashed")])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=1)

    assert outcome.status == "error"
    attempt = outcome.attempts[0]
    assert attempt.status == "error"
    assert attempt.summary["reason_codes"] == ["runner_exception"]
    assert "playwright crashed" in attempt.summary["verdict_summary"]
    assert attempt.summary["error"]["code"] == "runner_exception"
    assert outcome.needs_revision is True


def test_execute_dry_run_no_result_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class EmptyRunner:
        async def __call__(self, cases: Any, **kwargs: Any) -> list[dict[str, Any]]:
            return []

    monkeypatch.setattr(dry_run, "run_cases", EmptyRunner())

    outcome = _exec(attempts=1)

    assert outcome.status == "error"
    assert outcome.attempts[0].status == "error"
    assert outcome.attempts[0].summary["reason_codes"] == ["runner_error"]
    assert outcome.attempts[0].summary["error"]["code"] == "runner_no_result"


def test_execute_dry_run_flaky_beats_error_mix(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = FakeRunner([_raw(matched=True), _raw(status="blocked")])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=2)

    assert [item.status for item in outcome.attempts] == ["passed", "error"]
    assert outcome.status == "error"
    assert outcome.flaky is True
    assert outcome.needs_revision is True


def test_execute_dry_run_uses_configured_attempts_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = FakeRunner([_raw(), _raw()])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=None, configured_attempts=1)

    assert len(outcome.attempts) == 1
    assert len(runner.calls) == 1
    assert outcome.status == "passed"


def test_execute_dry_run_uses_evidence_store_when_provided(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    judged = [
        {
            "key": "a1",
            "target": "[data-testid='order-payable']",
            "status": "matched",
            "reason_code": None,
        }
    ]

    def fake_build_pack(raw_result: dict[str, Any], raw_dir: Path, **kwargs: Any) -> Any:
        return SimpleNamespace(
            pack=SimpleNamespace(id=kwargs["pack_id"]),
            manifest_hash="manifest-hash",
            raw_result_hash="raw-result-hash",
        )

    def fake_evaluate_and_judge(
        raw_result: dict[str, Any], pack: Any, **kwargs: Any
    ) -> tuple[Any, list[dict[str, Any]]]:
        verdict = SimpleNamespace(
            id=kwargs["verdict_id"],
            outcome=SimpleNamespace(value="pass"),
            reason_codes=[],
            summary="全部断言匹配",
        )
        return verdict, judged

    monkeypatch.setattr(dry_run, "evaluate_and_judge", fake_evaluate_and_judge)
    runner = FakeRunner([_raw()])
    _install(monkeypatch, runner)

    outcome = _exec(attempts=1, evidence=SimpleNamespace(build_pack=fake_build_pack))

    assert outcome.status == "passed"
    summary = outcome.attempts[0].summary
    assert summary["verdict_outcome"] == "pass"
    assert summary["verdict_id"].startswith("VRD-")
    assert summary["evidence_pack_id"].startswith("EP-")
    assert summary["evidence_hash"] == "manifest-hash"
    assert summary["raw_result_hash"] == "raw-result-hash"
    assert summary["assertions"]["matched"] == 1


# ------------------------------------------------------------------ 产物解析


def test_runner_case_from_artifact_roundtrip() -> None:
    compiled = compile_case_spec(_spec())
    artifact = ArtifactFiles(
        case_id=compiled.case_id,
        version=compiled.version,
        spec_path=compiled.spec_path,
        test_path=compiled.test_path,
        spec_text=compiled.spec_text,
        test_source=compiled.test_source,
    )
    assert dry_run.runner_case_from_artifact(artifact) == compiled.runner_case


def test_runner_case_from_artifact_invalid_source_raises_compile_error() -> None:
    artifact = ArtifactFiles(
        case_id=CASE_ID,
        version=1,
        spec_path=f"cases/{CASE_ID}/v1/spec.json",
        test_path=f"cases/{CASE_ID}/v1/test_case.py",
        spec_text="{}",
        test_source="not python [[[",
    )
    with pytest.raises(CompileError) as info:
        dry_run.runner_case_from_artifact(artifact)
    assert info.value.details == {"case_id": CASE_ID, "version": 1}
