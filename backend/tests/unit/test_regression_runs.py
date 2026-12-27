"""回归执行器 / Run API 单元测试（T4-8）：请求校验、Phase 0 env 策略与 flaky 写回。

写回测试用临时 SQLite + 临时证据目录，直接驱动 ``RegressionExecutor._persist_run_result``，
验证：每个 attempt 产出一条 evidence_pack 与一条 verdict、flaky 独立重跑打
``labels=["flaky"]`` 且不新增 ``outcome=flaky``、Run 摘要/成本落库。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from traceproof.api.run_routes import RunCreatePayload, _enqueue_run, _validate_env
from traceproof.config import load_config
from traceproof.db.models import (
    AttemptRow,
    CaseEntityRow,
    CaseExecutionRow,
    CaseVersionRow,
    EvidencePackRow,
    ProjectRow,
    RunRow,
    VerdictRow,
)
from traceproof.evidence import EvidenceStore
from traceproof.orchestrator.errors import InvalidInputError
from traceproof.orchestrator.regression import RegressionExecutor, build_stage_executor
from traceproof.orchestrator.store import OrchestrationStore
from traceproof.runners.sandbox import SandboxPolicyError, SandboxRunner, SandboxSpec
from traceproof_runner.batch import AttemptResult, CaseExecutionResult, RunExecutionResult

T = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
CASE_ID = "TC-FLAKY-01"
TASK_ID = "TASK-261226-001"
CASE_VERSION_ID = "CV-261226-001"


# ------------------------------------------------------------------ 请求校验


def test_run_payload_requires_env_and_exactly_one_source() -> None:
    with pytest.raises(ValidationError):
        RunCreatePayload(set_id="core")
    with pytest.raises(ValidationError):
        RunCreatePayload(env="demo")
    with pytest.raises(ValidationError):
        RunCreatePayload(env="demo", set_id="core", manifest_id="MAN-1")
    with pytest.raises(ValidationError):
        RunCreatePayload(env="demo", case_ids=["TC-1"], manifest_id="MAN-1")
    with pytest.raises(ValidationError):
        RunCreatePayload(env="demo", case_ids=[])
    with pytest.raises(ValidationError):
        RunCreatePayload(env="   ", set_id="core")

    payload = RunCreatePayload(env=" demo ", case_ids=["TC-1", "TC-1", " TC-2 "])
    assert payload.env == "demo"
    assert payload.case_ids == ["TC-1", "TC-2"]


def test_validate_env_phase0_allows_demo_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRACEPROOF_RUNNER__ALLOW_REAL_ENV", raising=False)
    config = load_config()
    assert config.runner.allow_real_env is False
    _validate_env(config, "demo")

    with pytest.raises(InvalidInputError) as excinfo:
        _validate_env(config, "production")
    assert excinfo.value.code == "validation_error"
    assert excinfo.value.status_code == 422

    monkeypatch.setenv("TRACEPROOF_RUNNER__ALLOW_REAL_ENV", "1")
    config = load_config()
    assert config.runner.allow_real_env is True
    _validate_env(config, "production")


# ------------------------------------------------------------------ 沙箱路由


def test_build_stage_executor_enables_sandbox_for_real_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRACEPROOF_SANDBOX__ENABLED", raising=False)
    monkeypatch.setenv("TRACEPROOF_RUNNER__ALLOW_REAL_ENV", "1")
    config = load_config()
    assert config.sandbox.enabled is False
    assert config.runner.allow_real_env is True

    executor = build_stage_executor(
        config,
        cast(Any, None),
        evidence=cast(Any, object()),
        mode="real",
    )

    assert isinstance(executor, RegressionExecutor)
    assert executor.sandbox_enabled is True
    assert executor.sandbox_runner is not None
    assert executor.sandbox_runner.spec.allow_real_env is True


def test_build_stage_executor_keeps_host_runner_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRACEPROOF_SANDBOX__ENABLED", raising=False)
    monkeypatch.delenv("TRACEPROOF_RUNNER__ALLOW_REAL_ENV", raising=False)
    config = load_config()
    assert config.sandbox.enabled is False
    assert config.runner.allow_real_env is False

    executor = build_stage_executor(
        config,
        cast(Any, None),
        evidence=cast(Any, object()),
        mode="real",
    )

    assert isinstance(executor, RegressionExecutor)
    assert executor.sandbox_enabled is False


def test_sandbox_rejects_non_demo_target_when_real_env_disabled(tmp_path: Path) -> None:
    spec = SandboxSpec(
        allow_real_env=False,
        demo_base_url="http://127.0.0.1:8790",
        egress_allowlist=("demo-sut", "127.0.0.1"),
    )
    executor = RegressionExecutor(
        store=cast(Any, None),
        evidence=cast(Any, None),
        cases_dir=tmp_path,
        base_url="http://127.0.0.1:9999",
        sandbox_runner=SandboxRunner(spec),
    )

    with pytest.raises(SandboxPolicyError, match="只允许 demo SUT"):
        executor._run_sandbox_job({}, out_dir=str(tmp_path / "out"), task_id="TASK-REJECT")
    assert not (tmp_path / "out").exists()


# ------------------------------------------------------------------ flaky 写回


@pytest.fixture
def store(tmp_path: Path) -> Iterator[OrchestrationStore]:
    store = OrchestrationStore(tmp_path / "regression.db")
    yield store
    store.close()


def _seed_case(store: OrchestrationStore) -> None:
    with store._session() as session:
        session.add(ProjectRow(id="demo", name="Demo", created_at=T, updated_at=T))
        session.flush()
        session.add(
            CaseEntityRow(
                id=CASE_ID,
                project_id="demo",
                title="Flaky case",
                priority="P1",
                scenario_type="normal",
                status="active",
                current_version=1,
                created_at=T,
                updated_at=T,
            )
        )
        session.add(
            CaseVersionRow(
                id=CASE_VERSION_ID,
                case_id=CASE_ID,
                version=1,
                status="active",
                review_status="approved",
                spec_json="{}",
                spec_hash="0" * 64,
                stale=False,
                created_by="tester",
                created_at=T,
                updated_at=T,
            )
        )
        session.flush()


def _raw_result(actual: str) -> dict[str, Any]:
    return {
        "case_id": CASE_ID,
        "case_version": 1,
        "status": "completed",
        "capture": {
            "screenshot": True,
            "dom": True,
            "network": True,
            "console": True,
            "trace": False,
        },
        "assertions": [
            {
                "key": "a1",
                "kind": "ui_text",
                "target": "[data-testid='payable-amount']",
                "comparator": "eq",
                "expected": "OK",
                "actual": actual,
                "resolution": "resolved",
            }
        ],
    }


def _evidence_dir(tmp_path: Path) -> Path:
    raw_dir = tmp_path / "attempt-1"
    raw_dir.mkdir()
    (raw_dir / "screenshot.png").write_bytes(b"\x89PNG-fake")
    (raw_dir / "dom.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
    (raw_dir / "network.json").write_text("[]", encoding="utf-8")
    (raw_dir / "console.json").write_text("[]", encoding="utf-8")
    return raw_dir


def test_persist_run_result_writes_flaky_labels_and_attempts(
    store: OrchestrationStore, tmp_path: Path
) -> None:
    _seed_case(store)
    task = store.create_task(
        task_type="regression",
        env="demo",
        project_id="demo",
        goal="flaky writeback",
        source="unit",
        actor="tester",
    )
    task_id = task.task.id
    manifest = store.create_manifest(task_id, [(CASE_ID, 1)], "demo", created_by="unit")
    run_id, _created_at = _enqueue_run(store, task_id=task_id, manifest=manifest, env="demo", actor="unit")

    raw_dir = _evidence_dir(tmp_path)
    started = "2026-12-26T12:00:00Z"
    ended = "2026-12-26T12:00:01Z"
    first = AttemptResult(
        attempt_no=1,
        trigger="initial",
        status="completed",
        outcome="fail",
        transient_error=False,
        error_code=None,
        duration_ms=10,
        started_at=started,
        ended_at=ended,
        evidence_dir=str(raw_dir),
        raw_result=_raw_result("BAD"),
    )
    rerun = AttemptResult(
        attempt_no=2,
        trigger="flaky_rerun",
        status="completed",
        outcome="pass",
        transient_error=False,
        error_code=None,
        duration_ms=10,
        started_at=started,
        ended_at=ended,
        evidence_dir=str(raw_dir),
        raw_result=_raw_result("OK"),
    )
    execution = CaseExecutionResult(
        case_id=CASE_ID,
        case_version=1,
        status="pass",
        attempts=[first, rerun],
        flaky=True,
        labels=("flaky",),
        priority="P1",
        final_attempt_no=2,
        duration_ms=20,
        cost_usd=0.0,
    )
    result = RunExecutionResult(
        status="completed",
        env="demo",
        parallel=2,
        case_timeout_s=10.0,
        max_retries=1,
        duration_ms=20,
        case_executions=[execution],
        cost_usd=0.0,
        manifest_id=manifest.id,
        run_id=run_id,
    )
    executor = RegressionExecutor(
        store=store,
        evidence=EvidenceStore(tmp_path / "evidence"),
        cases_dir=tmp_path,
        base_url="http://example.test",
    )

    summary = executor._persist_run_result(task_id=task_id, run_id=run_id, manifest=manifest, result=result)

    assert summary == {
        "total": 1,
        "passed": 1,
        "failed": 0,
        "error": 0,
        "blocked": 0,
        "cannot_verify": 0,
        "verdicts": {
            "pass": 1,
            "fail": 0,
            "error": 0,
            "blocked": 0,
            "cannot_verify": 0,
        },
    }
    with store._session() as session:
        executions = list(session.scalars(select(CaseExecutionRow).where(CaseExecutionRow.run_id == run_id)))
        assert len(executions) == 1
        execution_row = executions[0]
        assert execution_row.status == "pass"
        assert execution_row.flaky is True
        assert execution_row.case_version_id == CASE_VERSION_ID

        attempts = list(
            session.scalars(
                select(AttemptRow)
                .where(AttemptRow.case_execution_id == execution_row.id)
                .order_by(AttemptRow.attempt_no)
            )
        )
        assert [(a.attempt_no, a.trigger, a.status) for a in attempts] == [
            (1, "initial", "completed"),
            (2, "flaky_rerun", "completed"),
        ]
        assert all(a.evidence_pack_id for a in attempts)

        packs = list(session.scalars(select(EvidencePackRow).where(EvidencePackRow.run_id == run_id)))
        assert len(packs) == 2

        verdicts = list(
            session.scalars(select(VerdictRow).where(VerdictRow.run_id == run_id).order_by(VerdictRow.seq))
        )
        assert [v.outcome for v in verdicts] == ["fail", "pass"]
        assert all(v.outcome != "flaky" for v in verdicts)
        assert json.loads(verdicts[0].verdict_json)["labels"] == []
        assert json.loads(verdicts[1].verdict_json)["labels"] == ["flaky"]
        assert execution_row.verdict_id == verdicts[-1].id

        run_row = session.get(RunRow, run_id)
        assert run_row is not None
        assert run_row.status == "completed"
        assert json.loads(run_row.summary_json) == summary
        assert run_row.ended_at is not None
