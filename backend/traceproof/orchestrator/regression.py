"""真实回归执行器（MS2 / MS4 G4-5 T4-8）：把 Runner 批量执行 + Evidence Pack + 判定引擎接进编排阶段机。

阶段分派（`task_type == regression` 时由 `AutoExecutor` 路由到本执行器）：
- `intake`：扫描用例目录，固化运行清单（MS2 旧路径）；对由 `POST /api/runs` 预建了
  `case_execution` 的回归任务，则复用 Run 绑定的清单；
- `queue_run`：确认清单（队列由 worker 自身驱动，这里只产出摘要）；
- `execute`：
  * 多 Run 路径（T4-8）：执行任务下所有 `queued` / `running` 的 Run，每个 Run 按自己的清单
    调用 `traceproof_runner.batch.execute_manifest`（并行分片、瞬时错误重试、flaky 独立重跑），
    并把 `case_execution / attempt / evidence_pack / verdict` 写回；`verdict.labels=["flaky"]`
    标记 flaky 通过，不新增 `outcome=flaky`；
  * MS2 旧路径：单清单 `traceproof_runner.run_cases`，每个用例产出一个 RunSpec；
- `verify`：多 Run 路径在写回时已逐 attempt 判定，这里只汇总；MS2 旧路径保持
  `record_computed_verdict`；
- `report`：聚合报告摘要，并输出跨 Run 汇总（total/passed/failed/error/blocked/cannot_verify
  与总成本，V7）；
- `human_confirm` / `baseline`：Phase 0 不额外处理。

环境变量：
- `TRACEPROOF_EXECUTOR`：`auto`（默认，回归走真实执行器）/ `fake`（MS1 假执行器）/ `real`；
- `TRACEPROOF_FAKE_STAGE_DELAY_MS`：假执行器每阶段模拟耗时（沿用 MS1 测试约定）。
"""

from __future__ import annotations

import json
import os
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from traceproof.config import AppConfig, resolve_cases_dir, resolve_evidence_root
from traceproof.core.contracts.base import ErrorInfo
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.enums import EventType
from traceproof.core.contracts.manifest import ManifestEntry, RunManifest
from traceproof.db.models import (
    AttemptRow,
    CaseExecutionRow,
    CaseVersionRow,
    EvidencePackRow,
    RunRow,
    VerdictRow,
)
from traceproof.evidence import EvidenceBuildError, EvidenceStore
from traceproof.evidence.verdict import evaluate_and_judge
from traceproof.generation.compiler import build_runner_case
from traceproof.logging import get_logger
from traceproof.orchestrator.executor import (
    EvidenceSpec,
    FakeExecutor,
    RunSpec,
    StageContext,
    StageExecutor,
    StageResult,
)
from traceproof.orchestrator.store import OrchestrationStore, _json, _next_id
from traceproof.runners.sandbox import (
    SandboxError,
    SandboxPolicyError,
    SandboxRequest,
    SandboxResult,
    SandboxRunner,
    SandboxSpec,
)
from traceproof_runner.batch import (
    CaseExecutionResult,
    RunExecutionResult,
    execute_manifest,
)
from traceproof_runner.case import (
    CaseDefinition,
    CaseLoadError,
    iter_case_files,
    load_case_data,
    load_case_file,
)
from traceproof_runner.runner import RunnerOptions, run_cases
from traceproof_runner.sandbox_job import (
    DEFAULT_CONTAINER_OUT_DIR,
    SANDBOX_JOB_PROTOCOL,
    SandboxJobError,
    build_cases_job_payload,
    build_manifest_job_payload,
    materialize_job_output,
    parse_job_output,
)

logger = get_logger("regression")

EXECUTOR_ENV = "TRACEPROOF_EXECUTOR"
FAKE_STAGE_DELAY_ENV = "TRACEPROOF_FAKE_STAGE_DELAY_MS"

#: Run 处于这些状态时视作“待执行 / 执行中”，会被多 Run 执行路径消费。
_PENDING_RUN_STATUSES: tuple[str, ...] = ("queued", "running")

#: 摘要键（契约 §3.5 summary）。
_SUMMARY_KEYS: tuple[str, ...] = (
    "total",
    "passed",
    "failed",
    "error",
    "blocked",
    "cannot_verify",
)

#: 兼容 MS2 旧路径：Verdict.outcome → 摘要键。
_OUTCOME_SUMMARY_KEY: dict[str, str] = {
    "pass": "passed",
    "fail": "failed",
    "error": "error",
    "blocked": "blocked",
    "cannot_verify": "cannot_verify",
}

#: 任务级 ``run_summary.verdicts`` 累计使用的五态键（与 VerdictOutcome 一致）。
_VERDICT_KEYS: tuple[str, ...] = ("pass", "fail", "error", "blocked", "cannot_verify")

_ACTOR = "regression-executor"

#: 沙箱容器内 runner 入口（stdin 收 job JSON、stdout 回 job JSON，不经宿主挂载）。
SANDBOX_JOB_COMMAND: tuple[str, ...] = ("python", "-m", "traceproof_runner.sandbox_job")


@dataclass(frozen=True)
class _RunRef:
    """任务下 RunRow 的轻量只读快照（避免跨事务持有 ORM 对象）。"""

    run_id: str
    manifest_id: str | None
    env: str
    status: str


def _empty_summary() -> dict[str, int]:
    return {key: 0 for key in _SUMMARY_KEYS}


class RegressionExecutor:
    """真实回归执行器：只编排调用，不直接改业务表（MS2 路径落库由 StageResult 提交事务完成；
    多 Run 路径由本执行器在独立短事务里写回 `case_execution / attempt / evidence_pack / verdict`）。
    """

    def __init__(
        self,
        *,
        store: OrchestrationStore,
        evidence: EvidenceStore,
        cases_dir: Path,
        base_url: str,
        case_timeout_s: float = 120.0,
        capture_overrides: Mapping[str, bool] | None = None,
        parallel: int = 2,
        max_retries: int = 1,
        flaky_rerun: bool = True,
        sandbox_runner: SandboxRunner | None = None,
    ) -> None:
        self.store = store
        self.evidence = evidence
        self.cases_dir = Path(cases_dir)
        self.base_url = base_url.rstrip("/")
        self.case_timeout_s = max(1.0, float(case_timeout_s))
        self.capture_overrides = dict(capture_overrides or {})
        self.parallel = max(1, min(8, int(parallel)))
        self.max_retries = max(0, int(max_retries))
        self.flaky_rerun = bool(flaky_rerun)
        self.sandbox_runner = sandbox_runner

    @property
    def sandbox_enabled(self) -> bool:
        return self.sandbox_runner is not None

    # ------------------------------------------------------------ 沙箱 job

    @staticmethod
    def _sandbox_audit(result: SandboxResult) -> dict[str, Any]:
        return {
            "enabled": True,
            "job_protocol": SANDBOX_JOB_PROTOCOL,
            "image": result.image,
            "image_digest": result.digest,
            "container_id": result.container_id,
            "container_name": result.container_name,
            "sandbox_id": result.sandbox_id,
            "proxy_container_id": result.proxy_container_id,
            "target_url": result.target_url,
            "allowed_hosts": list(result.allowed_hosts),
            "exit_code": result.exit_code,
            "timed_out": result.timed_out,
            "duration_s": result.duration_s,
            "cleanup_warnings": list(result.cleanup_warnings),
        }

    def _run_sandbox_job(
        self,
        payload: Mapping[str, Any],
        *,
        out_dir: str,
        task_id: str,
    ) -> tuple[Any, SandboxResult]:
        """经每任务 Docker 沙箱执行 runner job，并把证据文件落到 out_dir。"""
        runner = self.sandbox_runner
        if runner is None:
            raise SandboxError("未配置沙箱执行器")
        target_url = runner.spec.authorize_target(self.base_url)
        if target_url is None:
            raise SandboxPolicyError("沙箱执行目标 URL 不能为空")
        job_payload = {
            **dict(payload),
            "base_url": target_url,
            "out_dir": DEFAULT_CONTAINER_OUT_DIR,
        }
        request = SandboxRequest(
            command=SANDBOX_JOB_COMMAND,
            task_id=task_id,
            target_url=self.base_url,
            stdin=json.dumps(job_payload, ensure_ascii=False),
        )
        result = runner.run(request)
        if result.timed_out:
            raise SandboxError(
                f"沙箱任务超时（{result.duration_s}s）: image_digest={result.digest} "
                f"container_id={result.container_id} sandbox_id={result.sandbox_id} "
                f"stderr={(result.stderr or '').strip()[-500:]!r}"
            )
        if result.exit_code != 0:
            raise SandboxError(
                f"沙箱任务退出码 {result.exit_code}: image_digest={result.digest} "
                f"container_id={result.container_id} sandbox_id={result.sandbox_id} "
                f"stderr={(result.stderr or '').strip()[-800:]!r}"
            )
        try:
            job_output = parse_job_output(result.stdout)
            materialized = materialize_job_output(job_output, Path(out_dir))
        except SandboxJobError as exc:
            raise SandboxError(
                f"沙箱 runner 输出非法：{exc}; image_digest={result.digest} "
                f"container_id={result.container_id} sandbox_id={result.sandbox_id}"
            ) from exc
        return materialized, result

    # ------------------------------------------------------------ 阶段入口

    async def execute(self, ctx: StageContext) -> StageResult:
        handlers = {
            "intake": self._intake,
            "queue_run": self._queue_run,
            "execute": self._execute,
            "verify": self._verify,
            "report": self._report,
            "baseline": self._baseline,
        }
        handler = handlers.get(ctx.stage_key)
        if handler is None:
            return StageResult(
                output={"stage": ctx.stage_key, "executor": ctx.executor, "attempt": ctx.attempt}
            )
        if ctx.cancelled():
            return StageResult(cancelled=True)
        return await handler(ctx)

    # ------------------------------------------------------------ intake / queue

    async def _intake(self, ctx: StageContext) -> StageResult:
        runs = self._runs_for_task(ctx.task_id)
        if self._has_run_path(ctx.task_id):
            payload = self._intake_runs_payload(runs)
            if payload is None:
                return StageResult(
                    error=ErrorInfo(
                        code="manifest_missing",
                        message="回归 Run 绑定的运行清单缺失",
                        retryable=False,
                    )
                )
            return StageResult(output=payload)
        return self._legacy_intake(ctx)

    def _intake_runs_payload(self, runs: Sequence[_RunRef]) -> dict[str, Any] | None:
        manifests: list[dict[str, Any]] = []
        for run in runs:
            manifest = self._manifest_for_run(run)
            if manifest is None:
                continue
            manifests.append(
                {
                    "run_id": run.run_id,
                    "manifest_id": manifest.id,
                    "manifest_hash": manifest.hash,
                    "cases": [entry.ref for entry in manifest.entries],
                }
            )
        if not manifests:
            return None
        first = manifests[0]
        return {
            "manifest_id": first["manifest_id"],
            "manifest_hash": first["manifest_hash"],
            "cases": first["cases"],
            "manifests": manifests,
            "runs": [run.run_id for run in runs],
        }

    def _legacy_intake(self, ctx: StageContext) -> StageResult:
        try:
            cases = self._load_cases()
        except CaseLoadError as exc:
            return StageResult(
                error=ErrorInfo(code="case_load_failed", message=f"用例加载失败：{exc}", retryable=False)
            )
        if not cases:
            return StageResult(
                error=ErrorInfo(
                    code="no_cases",
                    message=f"用例目录为空：{self.cases_dir}",
                    retryable=False,
                )
            )
        entries = [(case.case_id, case.case_version) for case in cases]
        manifest = self.store.create_manifest(
            ctx.task_id, entries, ctx.env, created_by=_ACTOR, actor="system"
        )
        return StageResult(
            output={
                "manifest_id": manifest.id,
                "manifest_hash": manifest.hash,
                "cases": [entry.ref for entry in manifest.entries],
                "cases_dir": str(self.cases_dir),
            }
        )

    async def _queue_run(self, ctx: StageContext) -> StageResult:
        if self._has_run_path(ctx.task_id):
            runs = self._queued_runs(ctx.task_id)
            manifests = [
                {
                    "run_id": run.run_id,
                    "manifest_id": run.manifest_id,
                    "queued": len(self._manifest_entries(run)),
                }
                for run in runs
            ]
            if not manifests:
                # 任务下 Run 都已执行完（如阶段重试）：保持成功继续下一阶段。
                return StageResult(output={"runs": [], "queued": 0})
            return StageResult(
                output={"manifests": manifests, "queued": sum(item["queued"] for item in manifests)}
            )
        manifest = self.store.get_task_manifest(ctx.task_id)
        if manifest is None:
            return StageResult(
                error=ErrorInfo(
                    code="manifest_missing", message="运行清单缺失，intake 未完成", retryable=False
                )
            )
        return StageResult(
            output={
                "manifest_id": manifest.id,
                "manifest_hash": manifest.hash,
                "queued": len(manifest.entries),
            }
        )

    # ------------------------------------------------------------ execute

    async def _execute(self, ctx: StageContext) -> StageResult:
        if self._has_run_path(ctx.task_id):
            queued = self._queued_runs(ctx.task_id)
            if not queued:
                # 阶段重试时所有 Run 已写回完成：保持成功，不再回落到 MS2 单清单路径。
                return StageResult(
                    output={
                        "runs": [],
                        "cases": 0,
                        "aggregate": _empty_summary(),
                        "total_cost_usd": 0.0,
                        "base_url": self.base_url,
                        "attempt": ctx.attempt,
                    }
                )
            return await self._execute_runs(ctx, queued)
        return await self._legacy_execute(ctx)

    async def _execute_runs(self, ctx: StageContext, runs: Sequence[_RunRef]) -> StageResult:
        executed: list[dict[str, Any]] = []
        sandbox_audits: list[dict[str, Any]] = []
        aggregate = _empty_summary()
        total_cost = 0.0
        for run in runs:
            manifest = self._manifest_for_run(run)
            if manifest is None:
                return StageResult(
                    error=ErrorInfo(
                        code="manifest_missing",
                        message=f"Run {run.run_id} 未绑定运行清单",
                        retryable=False,
                    )
                )
            cases = self._load_pinned_cases(manifest.entries)
            self._mark_run_started(run.run_id, ctx.task_id)
            options = RunnerOptions(
                default_timeout_s=self.case_timeout_s,
                capture_overrides=dict(self.capture_overrides),
            )
            sandbox_audit: dict[str, Any] | None = None
            with tempfile.TemporaryDirectory(prefix="traceproof-run-") as tmp:
                try:
                    if self.sandbox_runner is not None:
                        payload = build_manifest_job_payload(
                            entries=manifest.entries,
                            cases=cases,
                            base_url=self.base_url,
                            env=run.env,
                            options=options,
                            parallel=self.parallel,
                            case_timeout_s=self.case_timeout_s,
                            max_retries=self.max_retries,
                            flaky_rerun=self.flaky_rerun,
                            run_id=run.run_id,
                            manifest_id=manifest.id,
                            missing_case_policy="record",
                        )
                        materialized, sandbox_result = self._run_sandbox_job(
                            payload,
                            out_dir=tmp,
                            task_id=f"{ctx.task_id}:{run.run_id}",
                        )
                        if materialized.run_result is None:
                            raise SandboxError("沙箱 manifest job 未返回 run_result")
                        result = materialized.run_result
                        sandbox_audit = {
                            **self._sandbox_audit(sandbox_result),
                            "run_id": run.run_id,
                        }
                        sandbox_audits.append(sandbox_audit)
                    else:
                        result = await execute_manifest(
                            manifest.entries,
                            cases,
                            base_url=self.base_url,
                            out_dir=tmp,
                            env=run.env,
                            options=options,
                            parallel=self.parallel,
                            case_timeout_s=self.case_timeout_s,
                            max_retries=self.max_retries,
                            flaky_rerun=self.flaky_rerun,
                            run_id=run.run_id,
                            manifest_id=manifest.id,
                            missing_case_policy="record",
                        )
                except SandboxPolicyError as exc:
                    return StageResult(
                        error=ErrorInfo(
                            code="sandbox_policy_rejected",
                            message=f"Run {run.run_id} 沙箱策略拒绝：{exc}",
                            retryable=False,
                        )
                    )
                except SandboxError as exc:
                    return StageResult(
                        error=ErrorInfo(
                            code="sandbox_error",
                            message=f"Run {run.run_id} 沙箱执行失败：{exc}",
                            retryable=True,
                        )
                    )
                except Exception as exc:  # noqa: BLE001 - 执行器错误交由阶段机重试
                    return StageResult(
                        error=ErrorInfo(
                            code="runner_error",
                            message=f"Run {run.run_id} 执行失败：{type(exc).__name__}: {exc}",
                            retryable=True,
                        )
                    )
                if ctx.cancelled():
                    return StageResult(cancelled=True)
                summary = self._persist_run_result(
                    task_id=ctx.task_id,
                    run_id=run.run_id,
                    manifest=manifest,
                    result=result,
                    sandbox=sandbox_audit,
                )
            entry: dict[str, Any] = {
                "run_id": run.run_id,
                "manifest_id": manifest.id,
                "status": result.status,
                "summary": summary,
                "cost_usd": float(result.cost_usd),
            }
            if sandbox_audit is not None:
                entry["sandbox"] = sandbox_audit
            executed.append(entry)
            for key in _SUMMARY_KEYS:
                aggregate[key] += int(summary.get(key, 0))
            total_cost += float(result.cost_usd)
            logger.info(
                "regression.run_executed task_id=%s run_id=%s cases=%s summary=%s cost_usd=%s",
                ctx.task_id,
                run.run_id,
                summary.get("total", 0),
                summary,
                result.cost_usd,
            )
        return StageResult(
            output={
                "runs": executed,
                "cases": aggregate["total"],
                "aggregate": aggregate,
                "total_cost_usd": round(total_cost, 6),
                "base_url": self.base_url,
                "attempt": ctx.attempt,
                "sandbox": sandbox_audits,
            }
        )

    async def _legacy_execute(self, ctx: StageContext) -> StageResult:
        manifest = self.store.get_task_manifest(ctx.task_id)
        if manifest is None:
            return StageResult(
                error=ErrorInfo(
                    code="manifest_missing", message="运行清单缺失，intake 未完成", retryable=False
                )
            )
        try:
            available = {(case.case_id, case.case_version): case for case in self._load_cases()}
        except CaseLoadError as exc:
            return StageResult(
                error=ErrorInfo(code="case_load_failed", message=f"用例加载失败：{exc}", retryable=False)
            )
        missing = [
            entry.ref for entry in manifest.entries if (entry.case_id, entry.case_version) not in available
        ]
        if missing:
            return StageResult(
                error=ErrorInfo(
                    code="case_missing",
                    message=f"运行清单中的用例版本不存在：{', '.join(missing)}",
                    retryable=False,
                )
            )
        cases: list[CaseDefinition] = [
            available[(entry.case_id, entry.case_version)] for entry in manifest.entries
        ]
        options = RunnerOptions(
            default_timeout_s=self.case_timeout_s,
            capture_overrides=dict(self.capture_overrides),
        )
        sandbox_audits: list[dict[str, Any]] = []
        try:
            with tempfile.TemporaryDirectory(prefix="traceproof-run-") as tmp:
                if self.sandbox_runner is not None:
                    payload = build_cases_job_payload(
                        cases=cases,
                        base_url=self.base_url,
                        env=ctx.env,
                        options=options,
                        attempt=ctx.attempt,
                    )
                    materialized, sandbox_result = self._run_sandbox_job(
                        payload,
                        out_dir=tmp,
                        task_id=ctx.task_id,
                    )
                    results = list(materialized.raw_results or ())
                    sandbox_audits.append(
                        {
                            **self._sandbox_audit(sandbox_result),
                            "manifest_id": manifest.id,
                        }
                    )
                else:
                    results = await run_cases(
                        cases,
                        base_url=self.base_url,
                        out_dir=tmp,
                        env=ctx.env,
                        options=options,
                        attempt=ctx.attempt,
                    )
                if ctx.cancelled():
                    return StageResult(cancelled=True)
                runs: list[RunSpec] = []
                for raw_result in results:
                    case_id = str(raw_result.get("case_id", ""))
                    case_version = int(raw_result.get("case_version", 1))
                    raw_dir = Path(tmp) / case_id
                    pack_id = self.store.allocate_evidence_pack_id()
                    built = self.evidence.build_pack(
                        raw_result, raw_dir, pack_id=pack_id, attempt=ctx.attempt
                    )
                    runs.append(
                        RunSpec(
                            status="completed",
                            manifest_id=manifest.id,
                            summary={
                                "case_id": case_id,
                                "case_version": case_version,
                                "attempt": ctx.attempt,
                                "raw_status": raw_result.get("status"),
                                "evidence_pack_id": built.pack.id,
                                "evidence_completeness": built.pack.completeness,
                            },
                            evidence=EvidenceSpec(
                                pack=built.pack,
                                manifest_hash=built.manifest_hash,
                                raw_result=raw_result,
                                raw_result_hash=built.raw_result_hash,
                            ),
                        )
                    )
        except SandboxPolicyError as exc:
            return StageResult(
                error=ErrorInfo(
                    code="sandbox_policy_rejected",
                    message=f"沙箱策略拒绝：{exc}",
                    retryable=False,
                )
            )
        except SandboxError as exc:
            return StageResult(
                error=ErrorInfo(
                    code="sandbox_error",
                    message=f"沙箱执行失败：{exc}",
                    retryable=True,
                )
            )
        except EvidenceBuildError as exc:
            return StageResult(
                error=ErrorInfo(code="evidence_build_failed", message=str(exc), retryable=False)
            )
        statuses = Counter(str(item.summary.get("raw_status")) for item in runs)
        logger.info(
            "regression.executed task_id=%s cases=%s statuses=%s base_url=%s",
            ctx.task_id,
            len(runs),
            dict(statuses),
            self.base_url,
        )
        return StageResult(
            output={
                "manifest_id": manifest.id,
                "cases": len(runs),
                "raw_statuses": dict(statuses),
                "base_url": self.base_url,
                "attempt": ctx.attempt,
                "sandbox": sandbox_audits,
            },
            runs=tuple(runs),
        )

    # ------------------------------------------------------------ 多 Run 写回

    def _mark_run_started(self, run_id: str, task_id: str) -> None:
        with self.store._session() as session:
            row = session.get(RunRow, run_id)
            if row is None:
                return
            at = self.store.now()
            row.status = "running"
            if row.started_at is None:
                row.started_at = at
            self.store._append_event(
                session,
                event_type=EventType.RUN_STARTED,
                actor=_ACTOR,
                now=at,
                task_id=task_id,
                run_id=run_id,
                payload={"manifest_id": row.manifest_id, "env": row.env},
            )

    def _persist_run_result(
        self,
        *,
        task_id: str,
        run_id: str,
        manifest: RunManifest,
        result: RunExecutionResult,
        sandbox: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """写回一个 Run 的 `case_execution / attempt / evidence_pack / verdict` 与 Run 摘要。

        重入（阶段重试）时先清掉该 Run 上一次的写回行再重建，保证幂等。
        """
        summary: dict[str, Any] = {key: int(result.summary.get(key, 0)) for key in _SUMMARY_KEYS}
        verdicts = {key: 0 for key in _VERDICT_KEYS}
        for ce in result.case_executions:
            if ce.status in verdicts:
                verdicts[ce.status] += 1
        summary["verdicts"] = verdicts
        with self.store._session() as session:
            run_row = session.get(RunRow, run_id)
            if run_row is None:
                raise RuntimeError(f"Run {run_id} 不存在，无法写回结果")
            existing = list(
                session.scalars(select(CaseExecutionRow).where(CaseExecutionRow.run_id == run_id))
            )
            by_case = {row.case_id: row for row in existing}
            execution_ids = [row.id for row in existing]
            if execution_ids:
                for old in session.scalars(
                    select(AttemptRow).where(AttemptRow.case_execution_id.in_(execution_ids))
                ):
                    session.delete(old)
            for old in session.scalars(select(VerdictRow).where(VerdictRow.run_id == run_id)):
                session.delete(old)
            for old in session.scalars(select(EvidencePackRow).where(EvidencePackRow.run_id == run_id)):
                session.delete(old)
            session.flush()

            version_ids = self._case_version_ids(session, result.case_executions)
            missing_dir = Path(tempfile.gettempdir()) / "traceproof-missing-evidence"
            for ce in result.case_executions:
                at = self.store.now()
                row = by_case.get(ce.case_id)
                if row is None:
                    row = CaseExecutionRow(
                        id=_next_id(session, CaseExecutionRow.id, "CEX", at),
                        run_id=run_id,
                        manifest_id=manifest.id,
                        task_id=task_id,
                        case_id=ce.case_id,
                        case_version=ce.case_version,
                        case_version_id=version_ids.get((ce.case_id, ce.case_version)),
                        priority=ce.priority or "P1",
                        status="pending",
                        flaky=False,
                        cost_usd=0.0,
                        duration_ms=0,
                        created_at=at,
                        updated_at=at,
                    )
                    session.add(row)
                    session.flush()
                row.case_version = ce.case_version
                row.case_version_id = version_ids.get((ce.case_id, ce.case_version)) or row.case_version_id
                row.status = ce.status
                row.flaky = bool(ce.flaky)
                row.cost_usd = float(ce.cost_usd)
                row.duration_ms = int(round(ce.duration_ms))
                row.updated_at = at

                last_verdict_id: str | None = None
                for attempt in ce.attempts:
                    at = self.store.now()
                    raw_dir = Path(attempt.evidence_dir) if attempt.evidence_dir else missing_dir
                    pack_id = _next_id(session, EvidencePackRow.id, "EP", at)
                    built = self.evidence.build_pack(
                        attempt.raw_result,
                        raw_dir,
                        pack_id=pack_id,
                        attempt=attempt.attempt_no,
                        run_id=run_id,
                        now=at,
                    )
                    self.store._persist_evidence_pack_in_session(
                        session,
                        pack=built.pack,
                        manifest_hash=built.manifest_hash,
                        raw_result=attempt.raw_result,
                        raw_result_hash=built.raw_result_hash,
                        task_id=task_id,
                        run_id=run_id,
                        at=at,
                        actor=_ACTOR,
                    )
                    session.add(
                        AttemptRow(
                            id=_next_id(session, AttemptRow.id, "ATT", at),
                            case_execution_id=row.id,
                            attempt_no=attempt.attempt_no,
                            trigger=attempt.trigger,
                            status=attempt.status,
                            transient_error=bool(attempt.transient_error),
                            error_code=attempt.error_code,
                            evidence_pack_id=pack_id,
                            duration_ms=int(round(attempt.duration_ms)),
                            started_at=self._parse_ts(attempt.started_at) or at,
                            ended_at=self._parse_ts(attempt.ended_at) or at,
                        )
                    )
                    session.flush()

                    verdict_id = _next_id(session, VerdictRow.id, "VRD", at)
                    labels: tuple[str, ...] = (
                        ("flaky",) if ce.flaky and attempt.trigger == "flaky_rerun" else ()
                    )
                    verdict, evaluations = evaluate_and_judge(
                        attempt.raw_result,
                        built.pack,
                        verdict_id=verdict_id,
                        run_id=run_id,
                        manifest_id=manifest.id,
                        case_id=ce.case_id,
                        case_version=ce.case_version,
                        attempt=attempt.attempt_no,
                        labels=labels,
                        now=at,
                    )
                    session.add(
                        VerdictRow(
                            id=verdict.id,
                            task_id=task_id,
                            run_id=run_id,
                            case_id=verdict.case_id,
                            case_version=verdict.case_version,
                            attempt=verdict.attempt,
                            outcome=verdict.outcome.value,
                            evidence_pack_id=verdict.evidence_pack_id,
                            evidence_hash=verdict.evidence_hash,
                            engine_version=verdict.engine_version,
                            verdict_json=verdict.model_dump_json(),
                            evaluations_json=_json(evaluations),
                            supersedes_id=None,
                            actor=_ACTOR,
                            created_at=at,
                        )
                    )
                    session.flush()
                    self.store._append_event(
                        session,
                        event_type=EventType.VERDICT_COMPUTED,
                        actor=_ACTOR,
                        now=at,
                        task_id=task_id,
                        run_id=run_id,
                        payload={
                            "verdict_id": verdict.id,
                            "case_id": verdict.case_id,
                            "case_version": verdict.case_version,
                            "attempt": verdict.attempt,
                            "outcome": verdict.outcome.value,
                            "evidence_pack_id": verdict.evidence_pack_id,
                            "evidence_hash": verdict.evidence_hash,
                            "completeness": verdict.evidence_completeness,
                            "labels": list(verdict.labels),
                        },
                    )
                    last_verdict_id = verdict_id
                row.verdict_id = last_verdict_id
            run_row.status = result.status or "completed"
            run_row.summary_json = _json(summary)
            run_row.cost_usd = float(result.cost_usd)
            if run_row.started_at is None:
                run_row.started_at = run_row.created_at
            run_row.ended_at = self.store.now()
            completed_payload: dict[str, Any] = {
                "manifest_id": manifest.id,
                "status": run_row.status,
                "summary": summary,
                "cost_usd": float(result.cost_usd),
            }
            if sandbox is not None:
                completed_payload["sandbox"] = dict(sandbox)
            self.store._append_event(
                session,
                event_type=EventType.RUN_COMPLETED,
                actor=_ACTOR,
                now=run_row.ended_at,
                task_id=task_id,
                run_id=run_id,
                payload=completed_payload,
            )
        return summary

    def _case_version_ids(
        self, session: Any, executions: Sequence[CaseExecutionResult]
    ) -> dict[tuple[str, int], str]:
        pairs = {(ce.case_id, int(ce.case_version)) for ce in executions}
        case_ids = {case_id for case_id, _version in pairs}
        if not case_ids:
            return {}
        rows = session.scalars(select(CaseVersionRow).where(CaseVersionRow.case_id.in_(case_ids)))
        return {
            (row.case_id, int(row.version)): row.id
            for row in rows
            if (row.case_id, int(row.version)) in pairs
        }

    # ------------------------------------------------------------ verify / report / baseline

    async def _verify(self, ctx: StageContext) -> StageResult:
        if self._has_run_path(ctx.task_id):
            return self._verify_runs(ctx)
        manifest = self.store.get_task_manifest(ctx.task_id)
        if manifest is None:
            return StageResult(
                error=ErrorInfo(
                    code="manifest_missing", message="运行清单缺失，intake 未完成", retryable=False
                )
            )
        records = [rec for rec in self.store.list_evidence_pack_records(task_id=ctx.task_id) if rec["run_id"]]
        if not records:
            return StageResult(
                error=ErrorInfo(
                    code="no_evidence", message="没有可判定的证据包（execute 未产出）", retryable=False
                )
            )
        outcomes: Counter[str] = Counter()
        issues = 0
        for rec in records:
            detail = self.store.get_evidence_pack(rec["id"])
            verdict = self.store.record_computed_verdict(
                task_id=ctx.task_id,
                run_id=str(rec["run_id"]),
                manifest_id=manifest.id,
                pack_id=rec["id"],
                raw_result=detail["raw_result"],
            )
            outcome = str(verdict.get("outcome"))
            outcomes[outcome] += 1
            if outcome != "pass":
                issues += 1
        logger.info("regression.verified task_id=%s outcomes=%s", ctx.task_id, dict(outcomes))
        return StageResult(
            output={
                "manifest_id": manifest.id,
                "verdicts": dict(outcomes),
                "issues": issues,
                "cases": len(records),
            }
        )

    def _verify_runs(self, ctx: StageContext) -> StageResult:
        """多 Run 路径：`execute` 已为每个 attempt 写好 verdict，这里做汇总与一致性检查。"""
        run_ids = [run.run_id for run in self._runs_for_task(ctx.task_id)]
        with self.store._session() as session:
            verdicts = (
                list(session.scalars(select(VerdictRow).where(VerdictRow.run_id.in_(run_ids))))
                if run_ids
                else []
            )
            executions = list(
                session.scalars(select(CaseExecutionRow).where(CaseExecutionRow.task_id == ctx.task_id))
            )
        outcomes: Counter[str] = Counter(str(row.outcome) for row in verdicts)
        issues = sum(1 for row in verdicts if row.outcome != "pass")
        logger.info("regression.verified_runs task_id=%s outcomes=%s", ctx.task_id, dict(outcomes))
        return StageResult(
            output={
                "runs": run_ids,
                "verdicts": dict(outcomes),
                "issues": issues,
                "cases": len(executions),
            }
        )

    async def _report(self, ctx: StageContext) -> StageResult:
        report = self.store.build_report(ctx.task_id)
        summary = report.get("summary") or {}
        runs = report.get("runs") or []
        aggregate = _empty_summary()
        total_cost = 0.0
        run_rows: list[dict[str, Any]] = []
        for run in runs:
            run_summary = run.get("summary")
            if isinstance(run_summary, Mapping) and "total" in run_summary:
                for key in _SUMMARY_KEYS:
                    aggregate[key] += int(run_summary.get(key, 0) or 0)
            else:
                verdict = run.get("verdict")
                outcome = str(verdict.get("outcome")) if isinstance(verdict, Mapping) else "error"
                key = _OUTCOME_SUMMARY_KEY.get(outcome, "error")
                aggregate["total"] += 1
                aggregate[key] += 1
            raw_cost = run.get("cost_usd")
            run_cost = (
                float(raw_cost)
                if isinstance(raw_cost, (int, float)) and not isinstance(raw_cost, bool)
                else 0.0
            )
            total_cost += run_cost
            run_rows.append(
                {
                    "run_id": run.get("run_id"),
                    "status": run.get("status"),
                    "manifest_id": run.get("manifest_id"),
                    "summary": run_summary,
                    "cost_usd": run_cost,
                }
            )
        issue_rows = [
            {
                "run_id": item.get("run_id"),
                "case_id": item.get("case_id"),
                "outcome": item.get("outcome"),
                "reason_codes": item.get("reason_codes", []),
            }
            for item in report.get("issues", [])
        ]
        return StageResult(
            output={
                "summary": summary,
                "issues": issue_rows,
                "runs": run_rows,
                "aggregate": aggregate,
                "total_cost_usd": round(total_cost, 6),
            }
        )

    async def _baseline(self, ctx: StageContext) -> StageResult:
        return StageResult(output={"baseline": "skipped", "note": "Phase 0 基线固化在 MS4"})

    # ------------------------------------------------------------ 内部查询 / 辅助

    def _load_cases(self) -> list[CaseDefinition]:
        files = iter_case_files(self.cases_dir)
        return [load_case_file(path) for path in files]

    def _runs_for_task(self, task_id: str) -> list[_RunRef]:
        with self.store._session() as session:
            rows = list(
                session.scalars(
                    select(RunRow).where(RunRow.task_id == task_id).order_by(RunRow.created_at, RunRow.id)
                )
            )
        return [
            _RunRef(
                run_id=row.id,
                manifest_id=row.manifest_id,
                env=row.env,
                status=row.status,
            )
            for row in rows
        ]

    def _queued_runs(self, task_id: str) -> list[_RunRef]:
        return [
            run
            for run in self._runs_for_task(task_id)
            if run.status in _PENDING_RUN_STATUSES and run.manifest_id
        ]

    def _has_run_path(self, task_id: str) -> bool:
        """任务是否走 T4-8 多 Run 路径：存在预建/写回的 case_execution 行。"""
        with self.store._session() as session:
            found = session.scalar(
                select(CaseExecutionRow.id).where(CaseExecutionRow.task_id == task_id).limit(1)
            )
        return found is not None

    def _manifest_for_run(self, run: _RunRef) -> RunManifest | None:
        if not run.manifest_id:
            return None
        try:
            return self.store.get_manifest(run.manifest_id)
        except Exception:  # noqa: BLE001 - 清单缺失按错误返回，不让执行器崩溃
            logger.warning(
                "regression.run_manifest_missing run_id=%s manifest_id=%s", run.run_id, run.manifest_id
            )
            return None

    def _manifest_entries(self, run: _RunRef) -> tuple[ManifestEntry, ...]:
        manifest = self._manifest_for_run(run)
        return manifest.entries if manifest is not None else ()

    def _load_pinned_cases(self, entries: Sequence[ManifestEntry]) -> list[CaseDefinition]:
        case_ids = {entry.case_id for entry in entries}
        if not case_ids:
            return []
        with self.store._session() as session:
            rows = list(session.scalars(select(CaseVersionRow).where(CaseVersionRow.case_id.in_(case_ids))))
        index = {(row.case_id, int(row.version)): row for row in rows}
        loaded: list[CaseDefinition] = []
        for entry in entries:
            row = index.get((entry.case_id, int(entry.case_version)))
            if row is None:
                logger.warning(
                    "regression.pinned_case_missing case_id=%s case_version=%s",
                    entry.case_id,
                    entry.case_version,
                )
                continue
            try:
                spec = CaseSpec.model_validate_json(row.spec_json)
                raw = build_runner_case(spec)
                loaded.append(load_case_data(raw, source=f"{entry.case_id} v{entry.case_version}"))
            except ValueError as exc:
                logger.warning(
                    "regression.pinned_case_invalid case_id=%s case_version=%s error=%s",
                    entry.case_id,
                    entry.case_version,
                    exc,
                )
        return loaded

    @staticmethod
    def _parse_ts(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)


def fake_stage_delay_s() -> float:
    raw = os.environ.get(FAKE_STAGE_DELAY_ENV, "0")
    try:
        return max(0.0, float(raw) / 1000.0)
    except ValueError:
        return 0.0


class AutoExecutor:
    """路由：regression → 真实回归执行器；explore 阶段 → browser-use 探索执行器；其余暂走假执行器。"""

    def __init__(
        self,
        *,
        fake: StageExecutor,
        regression: StageExecutor,
        explore: StageExecutor | None = None,
    ) -> None:
        self.fake = fake
        self.regression = regression
        self.explore = explore

    async def execute(self, ctx: StageContext) -> StageResult:
        if ctx.task_type == "regression":
            target = self.regression
        elif ctx.executor == "explore" and self.explore is not None:
            target = self.explore
        else:
            target = self.fake
        return await target.execute(ctx)


def build_evidence_store(config: AppConfig) -> EvidenceStore:
    return EvidenceStore(
        resolve_evidence_root(config),
        body_max_bytes=config.evidence.body_max_kb * 1024,
        full_retention_days=config.evidence.full_retention_days,
        summary_retention_days=config.evidence.summary_retention_days,
    )


def executor_mode(mode: str | None = None) -> str:
    raw = (mode if mode is not None else os.environ.get(EXECUTOR_ENV, "auto")).strip().lower()
    if raw not in {"auto", "real", "fake"}:
        return "auto"
    return raw


def build_stage_executor(
    config: AppConfig,
    store: OrchestrationStore,
    *,
    evidence: EvidenceStore | None = None,
    mode: str | None = None,
) -> StageExecutor:
    chosen = executor_mode(mode)
    fake = FakeExecutor(stage_delay_s=fake_stage_delay_s())
    if chosen == "fake":
        return fake
    sandbox_runner: SandboxRunner | None = None
    if config.sandbox.enabled or config.runner.allow_real_env:
        # 真实环境总开关为 true 时强制走每任务 Docker 沙箱；sandbox.enabled 可单独开启。
        sandbox_runner = SandboxRunner(SandboxSpec.from_config(config))
    regression = RegressionExecutor(
        store=store,
        evidence=evidence or build_evidence_store(config),
        cases_dir=resolve_cases_dir(config),
        base_url=config.runner.demo_base_url,
        case_timeout_s=float(config.runner.case_timeout_s),
        parallel=int(config.runner.parallel),
        max_retries=int(config.runner.max_retries),
        sandbox_runner=sandbox_runner,
    )
    if chosen == "real":
        return regression
    from traceproof.orchestrator.explore_executor import ExploreExecutor

    explore = ExploreExecutor(store=store, config=config)
    return AutoExecutor(fake=fake, regression=regression, explore=explore)


__all__ = [
    "EXECUTOR_ENV",
    "AutoExecutor",
    "RegressionExecutor",
    "build_evidence_store",
    "build_stage_executor",
    "executor_mode",
    "fake_stage_delay_s",
]
