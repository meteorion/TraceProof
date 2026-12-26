"""真实回归执行器（MS2 / G2-4）：把薄 Runner + Evidence Pack + 判定引擎接进编排阶段机。

阶段分派（`task_type == regression` 时由 `AutoExecutor` 路由到本执行器）：

- `intake`：扫描用例目录，固化运行清单（`RunManifest`）；
- `queue_run`：确认清单（队列由 worker 自身驱动，这里只产出摘要）；
- `execute`：在 demo SUT 上执行清单内用例（`traceproof_runner.run_cases`），
  为每个用例构建 EvidencePack 并作为 `RunSpec.evidence` 随 Run 一起提交；
- `verify`：对每个证据包调用判定引擎，追加 Verdict（`record_computed_verdict`）；
- `report`：聚合报告摘要；
- `baseline`：Phase 0 仅跳过（基线固化在 MS4）。

环境变量：
- `TRACEPROOF_EXECUTOR`：`auto`（默认，回归走真实执行器）/ `fake`（MS1 假执行器）/ `real`；
- `TRACEPROOF_FAKE_STAGE_DELAY_MS`：假执行器每阶段模拟耗时（沿用 MS1 测试约定）。
"""

from __future__ import annotations

import os
import tempfile
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from traceproof.config import AppConfig, resolve_cases_dir, resolve_evidence_root
from traceproof.core.contracts.base import ErrorInfo
from traceproof.evidence import EvidenceBuildError, EvidenceStore
from traceproof.logging import get_logger
from traceproof.orchestrator.executor import (
    EvidenceSpec,
    FakeExecutor,
    RunSpec,
    StageContext,
    StageExecutor,
    StageResult,
)
from traceproof.orchestrator.store import OrchestrationStore
from traceproof_runner.case import CaseDefinition, CaseLoadError, iter_case_files, load_case_file
from traceproof_runner.runner import RunnerOptions, run_cases

logger = get_logger("regression")

EXECUTOR_ENV = "TRACEPROOF_EXECUTOR"
FAKE_STAGE_DELAY_ENV = "TRACEPROOF_FAKE_STAGE_DELAY_MS"


class RegressionExecutor:
    """真实回归执行器：只编排调用，不直接改业务表（落库由 StageResult 提交事务完成）。"""

    def __init__(
        self,
        *,
        store: OrchestrationStore,
        evidence: EvidenceStore,
        cases_dir: Path,
        base_url: str,
        case_timeout_s: float = 120.0,
        capture_overrides: Mapping[str, bool] | None = None,
    ) -> None:
        self.store = store
        self.evidence = evidence
        self.cases_dir = Path(cases_dir)
        self.base_url = base_url.rstrip("/")
        self.case_timeout_s = max(1.0, float(case_timeout_s))
        self.capture_overrides = dict(capture_overrides or {})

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
            ctx.task_id, entries, ctx.env, created_by="regression-executor", actor="system"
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
        try:
            with tempfile.TemporaryDirectory(prefix="traceproof-run-") as tmp:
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
            },
            runs=tuple(runs),
        )

    # ------------------------------------------------------------ verify / report / baseline

    async def _verify(self, ctx: StageContext) -> StageResult:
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

    async def _report(self, ctx: StageContext) -> StageResult:
        report = self.store.build_report(ctx.task_id)
        summary = report.get("summary") or {}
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
            }
        )

    async def _baseline(self, ctx: StageContext) -> StageResult:
        return StageResult(output={"baseline": "skipped", "note": "Phase 0 基线固化在 MS4"})

    # ------------------------------------------------------------ 内部

    def _load_cases(self) -> list[CaseDefinition]:
        files = iter_case_files(self.cases_dir)
        return [load_case_file(path) for path in files]


def fake_stage_delay_s() -> float:
    raw = os.environ.get(FAKE_STAGE_DELAY_ENV, "0")
    try:
        return max(0.0, float(raw) / 1000.0)
    except ValueError:
        return 0.0


class AutoExecutor:
    """按任务类型路由：regression 走真实回归执行器，其余（generate / eval）暂走假执行器。"""

    def __init__(self, *, fake: StageExecutor, regression: StageExecutor) -> None:
        self.fake = fake
        self.regression = regression

    async def execute(self, ctx: StageContext) -> StageResult:
        target = self.regression if ctx.task_type == "regression" else self.fake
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
    regression = RegressionExecutor(
        store=store,
        evidence=evidence or build_evidence_store(config),
        cases_dir=resolve_cases_dir(config),
        base_url=config.runner.demo_base_url,
        case_timeout_s=float(config.runner.case_timeout_s),
    )
    if chosen == "real":
        return regression
    return AutoExecutor(fake=fake, regression=regression)


__all__ = [
    "EXECUTOR_ENV",
    "AutoExecutor",
    "RegressionExecutor",
    "build_evidence_store",
    "build_stage_executor",
    "executor_mode",
    "fake_stage_delay_s",
]
