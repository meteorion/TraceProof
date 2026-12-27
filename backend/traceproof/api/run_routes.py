"""运行 API（G4-5 / T4-8）：创建回归 Run、查询运行列表与运行详情。

契约 `docs/contracts/ms4-api-contract.md` §3.5：
- `POST /api/runs`：`set_id` / `manifest_id` / `case_ids` 三选一 + `env` 必填 + 可选 `task_id`。
  * `set_id` → 求值测试集合并生成新清单（mode=set）；
  * `manifest_id` → 按历史清单重放，新建 mode=replay 清单并钉住版本；
  * `case_ids` → 按用例当前版本生成清单（mode=cases）。
  新的 Run 以 `status="queued"` 入队；**不自动开始执行**，由
  `POST /api/tasks/{task_id}/start` 或 CLI `traceproof run --start` 启动该任务下全部待执行 Run。
- `GET /api/runs`：按 `project_id`（经 `RunRow.task_id -> TaskRow.project_id`）与 `status`
  过滤运行列表，`created_at desc, id desc` 排序，返回 `{items, total}`（`total` 为 limit 前总数）。
  每项与 `GET /api/runs/{run_id}` 详情同形。
- `GET /api/runs/{run_id}`：运行状态、聚合摘要、各用例执行的 attempts / verdict_id。

Phase 0 环境策略：只允许 demo SUT。`config.runner.allow_real_env=False` 时向真实环境
（非 `demo`）的请求一律拒绝并返回 422 `validation_error`（契约 §4 参数类错误）。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from traceproof.api.ms4_deps import get_store
from traceproof.assets.manifests import (
    create_manifest_for_cases,
    create_manifest_from_manifest,
    create_manifest_from_set,
)
from traceproof.config import AppConfig, load_config
from traceproof.core.contracts.enums import (
    TaskStatus,
    TaskType,
    TestSetStatus,
    to_api_case_execution_status,
)
from traceproof.core.contracts.manifest import RunManifest
from traceproof.db.models import (
    AttemptRow,
    CaseEntityRow,
    CaseExecutionRow,
    CaseVersionRow,
    RunManifestRow,
    RunRow,
    TaskRow,
    TestSetRow,
    VerdictRow,
)
from traceproof.orchestrator.errors import InvalidInputError, InvalidStateError, NotFoundError
from traceproof.orchestrator.store import OrchestrationStore, _json, _loads, _next_id

router = APIRouter(prefix="/api", tags=["runs"])

#: Phase 0 只开放的 SUT 环境。
PHASE0_ALLOWED_ENVS: tuple[str, ...] = ("demo",)

#: CaseExecution.status / Verdict.outcome → Run 摘要字段的映射。
_SUMMARY_FIELD_BY_STATUS: dict[str, str] = {
    "pass": "passed",
    "passed": "passed",
    "fail": "failed",
    "failed": "failed",
    "error": "error",
    "blocked": "blocked",
    "cannot_verify": "cannot_verify",
}

_EMPTY_SUMMARY_KEYS: tuple[str, ...] = (
    "total",
    "passed",
    "failed",
    "error",
    "blocked",
    "cannot_verify",
)

#: Verdict.outcome 五态（flaky 是 label，不是 outcome）。
_VERDICT_KEYS: tuple[str, ...] = ("pass", "fail", "error", "blocked", "cannot_verify")

#: 运行状态合法值（与 `web/src/api/exec.ts` 的 `RunStatus` 及回归执行器写入值一致）。
_RUN_STATUSES: tuple[str, ...] = ("queued", "running", "completed", "failed", "cancelled")


# ------------------------------------------------------------------ 请求模型


class RunCreatePayload(BaseModel):
    """`POST /api/runs` 请求体（契约 §3.5）。

    校验在 Pydantic 层完成，失败时由全局 handler 转成 422 `validation_error`。
    """

    model_config = ConfigDict(extra="forbid")

    env: str = Field(min_length=1, max_length=80)
    set_id: str | None = Field(default=None, min_length=1, max_length=80)
    manifest_id: str | None = Field(default=None, min_length=1, max_length=40)
    case_ids: list[str] | None = None
    task_id: str | None = Field(default=None, min_length=1, max_length=40)
    started_by: str | None = Field(default=None, max_length=80)

    @field_validator("env")
    @classmethod
    def _strip_env(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("env 不能为空")
        return text

    @field_validator("set_id", "manifest_id", "task_id", "started_by")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if not text:
            raise ValueError("参数不能为空白字符串")
        return text

    @field_validator("case_ids")
    @classmethod
    def _clean_case_ids(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned: list[str] = []
        for case_id in value:
            text = case_id.strip() if isinstance(case_id, str) else ""
            if not text:
                raise ValueError("case_ids 不能包含空值")
            if text not in cleaned:
                cleaned.append(text)
        if not cleaned:
            raise ValueError("case_ids 不能为空列表")
        return cleaned

    @model_validator(mode="after")
    def _validate_single_source(self) -> RunCreatePayload:
        sources = [name for name in ("set_id", "manifest_id", "case_ids") if getattr(self, name) is not None]
        if len(sources) != 1:
            raise ValueError("set_id / manifest_id / case_ids 必须且只能提供一个")
        return self


# ------------------------------------------------------------------ 辅助函数


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _now(store: OrchestrationStore) -> datetime:
    return store.now()


def _validate_env(config: AppConfig, env: str) -> None:
    """Phase 0 仅允许 demo 环境；允许真实环境（`allow_real_env=true`）时放行任意非空 env。"""
    if env in PHASE0_ALLOWED_ENVS or config.runner.allow_real_env:
        return
    raise InvalidInputError(
        f"Phase 0 仅允许 demo 环境（收到 env={env!r}）",
        code="validation_error",
        details={
            "field": "env",
            "value": env,
            "allowed": list(PHASE0_ALLOWED_ENVS),
            "allow_real_env": bool(config.runner.allow_real_env),
        },
    )


def _create_manifest(
    store: OrchestrationStore,
    payload: RunCreatePayload,
    *,
    actor: str,
) -> RunManifest:
    """按三选一来源生成/重放清单，统一委托 T4-7 `ManifestService`。"""
    if payload.set_id is not None:
        return create_manifest_from_set(
            store,
            payload.set_id,
            env=payload.env,
            task_id=payload.task_id,
            created_by=actor,
            actor=actor,
        )
    if payload.manifest_id is not None:
        return create_manifest_from_manifest(
            store,
            payload.manifest_id,
            env=payload.env,
            task_id=payload.task_id,
            created_by=actor,
            actor=actor,
        )
    return create_manifest_for_cases(
        store,
        payload.case_ids or [],
        env=payload.env,
        task_id=payload.task_id,
        created_by=actor,
        actor=actor,
    )


def _validate_task_for_run(store: OrchestrationStore, task_id: str) -> TaskRow:
    with store._session() as session:
        task = session.get(TaskRow, task_id)
    if task is None:
        raise NotFoundError("task", task_id)
    if task.type != TaskType.REGRESSION.value:
        raise InvalidInputError(
            f"任务 {task_id} 不是 regression 任务（type={task.type}）",
            code="validation_error",
            details={"task_id": task_id, "task_type": task.type},
        )
    if task.status != TaskStatus.PENDING_EXECUTION.value:
        raise InvalidStateError(
            f"任务 {task_id} 当前状态为 {task.status}，仅 pending_execution 任务可追加 Run",
            code="invalid_state",
            details={"task_id": task_id, "status": task.status},
        )
    return task


def _validate_set_for_run(store: OrchestrationStore, set_id: str) -> None:
    """归档集合不可用于发起运行（契约 §3.5 / 错误表 409 invalid_state）。"""
    with store._session() as session:
        row = session.get(TestSetRow, set_id)
    if row is not None and row.status == TestSetStatus.ARCHIVED.value:
        raise InvalidStateError(
            f"集合 {set_id} 已归档，不能用于发起运行",
            code="invalid_state",
            details={"set_id": set_id, "status": row.status},
        )


def _derive_project_id(store: OrchestrationStore, manifest: RunManifest) -> str:
    """从清单首个用例推断项目；无可用用例时回退 `demo`。"""
    first_case_id = manifest.entries[0].case_id if manifest.entries else None
    if first_case_id is None:
        return "demo"
    with store._session() as session:
        entity = session.get(CaseEntityRow, first_case_id)
        if entity is not None and entity.project_id:
            return str(entity.project_id)
    return "demo"


def _create_regression_task(
    store: OrchestrationStore,
    manifest: RunManifest,
    *,
    env: str,
    actor: str,
) -> str:
    """为未指定 `task_id` 的运行新建 1 个回归任务（pending_execution，不自动开始）。"""
    result = store.create_task(
        task_type=TaskType.REGRESSION,
        env=env,
        project_id=_derive_project_id(store, manifest),
        goal=f"回归运行 {manifest.id}（{len(manifest.entries)} 条用例）",
        source="run-api",
        actor=actor,
    )
    task_id = result.task.id
    with store._session() as session:
        manifest_row = session.get(RunManifestRow, manifest.id)
        if manifest_row is not None and manifest_row.task_id is None:
            manifest_row.task_id = task_id
        store._append_audit(
            session,
            actor=actor,
            action="run.task_bound",
            resource=f"run_task:{task_id}",
            now=_now(store),
            before=None,
            after={"task_id": task_id, "manifest_id": manifest.id, "env": env},
        )
    return task_id


def _enqueue_run(
    store: OrchestrationStore,
    *,
    task_id: str,
    manifest: RunManifest,
    env: str,
    actor: str,
) -> tuple[str, datetime]:
    """创建 `status=queued` 的 RunRow 并为每个清单条目预建 pending CaseExecutionRow。"""
    now = _now(store)
    initial_summary = {key: 0 for key in _EMPTY_SUMMARY_KEYS}
    initial_summary["total"] = len(manifest.entries)
    with store._session() as session:
        run_id = _next_id(session, RunRow.id, "RUN", now)
        session.add(
            RunRow(
                id=run_id,
                task_id=task_id,
                manifest_id=manifest.id,
                env=env,
                status="queued",
                summary_json=_json(initial_summary),
                cost_usd=0.0,
                created_at=now,
            )
        )
        session.flush()
        for entry in manifest.entries:
            version_row = session.scalars(
                select(CaseVersionRow)
                .where(
                    CaseVersionRow.case_id == entry.case_id,
                    CaseVersionRow.version == entry.case_version,
                )
                .limit(1)
            ).first()
            execution_id = _next_id(session, CaseExecutionRow.id, "CEX", now)
            session.add(
                CaseExecutionRow(
                    id=execution_id,
                    run_id=run_id,
                    manifest_id=manifest.id,
                    task_id=task_id,
                    case_id=entry.case_id,
                    case_version=entry.case_version,
                    case_version_id=version_row.id if version_row is not None else None,
                    priority=entry.priority,
                    status="pending",
                    flaky=False,
                    cost_usd=0.0,
                    duration_ms=0,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.flush()
        store._append_audit(
            session,
            actor=actor,
            action="run.create",
            resource=f"run:{run_id}",
            now=now,
            before=None,
            after={
                "task_id": task_id,
                "manifest_id": manifest.id,
                "env": env,
                "status": "queued",
                "entries": len(manifest.entries),
            },
        )
    return run_id, now


def _summarize_statuses(statuses: list[str | None]) -> dict[str, int]:
    summary = {key: 0 for key in _EMPTY_SUMMARY_KEYS}
    for value in statuses:
        key = _SUMMARY_FIELD_BY_STATUS.get(value or "")
        if key is not None:
            summary[key] += 1
    summary["total"] = len(statuses)
    return summary


def _current_verdict(execution: CaseExecutionRow, case_verdicts: list[VerdictRow]) -> VerdictRow | None:
    """当前判定：优先取 case_execution.verdict_id，缺省回退该用例最新追加的 Verdict。"""
    if execution.verdict_id:
        for verdict in case_verdicts:
            if verdict.id == execution.verdict_id:
                return verdict
    return case_verdicts[-1] if case_verdicts else None


def _verdicts_by_case(verdict_rows: list[VerdictRow]) -> dict[str, list[VerdictRow]]:
    grouped: dict[str, list[VerdictRow]] = {}
    for verdict in verdict_rows:
        grouped.setdefault(verdict.case_id, []).append(verdict)
    return grouped


def _summarize_verdicts(
    execution_rows: list[CaseExecutionRow], verdicts_by_case: dict[str, list[VerdictRow]]
) -> dict[str, int]:
    counts = {key: 0 for key in _VERDICT_KEYS}
    for execution in execution_rows:
        current = _current_verdict(execution, verdicts_by_case.get(execution.case_id, []))
        if current is not None and current.outcome in counts:
            counts[current.outcome] += 1
    return counts


def _summary_count(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def _attempt_to_api(row: AttemptRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "attempt_no": int(row.attempt_no),
        "trigger": row.trigger,
        "status": row.status,
        "transient_error": bool(row.transient_error),
        "error_code": row.error_code,
        "evidence_pack_id": row.evidence_pack_id,
        "duration_ms": int(row.duration_ms or 0),
        "started_at": _iso(row.started_at),
        "ended_at": _iso(row.ended_at),
    }


def _load_case_executions(
    session: Session, run_ids: list[str]
) -> tuple[
    dict[str, list[CaseExecutionRow]],
    dict[str, list[AttemptRow]],
    dict[str, list[VerdictRow]],
]:
    """批量加载若干 Run 的 case_execution / attempt / verdict，避免列表查询逐 Run N+1。"""
    executions_by_run: dict[str, list[CaseExecutionRow]] = {}
    attempts_by_execution: dict[str, list[AttemptRow]] = {}
    verdicts_by_run: dict[str, list[VerdictRow]] = {}
    if not run_ids:
        return executions_by_run, attempts_by_execution, verdicts_by_run
    execution_rows = list(
        session.scalars(
            select(CaseExecutionRow).where(CaseExecutionRow.run_id.in_(run_ids)).order_by(CaseExecutionRow.id)
        )
    )
    for row in execution_rows:
        executions_by_run.setdefault(row.run_id, []).append(row)
    execution_ids = [row.id for row in execution_rows]
    if execution_ids:
        attempts = list(
            session.scalars(
                select(AttemptRow)
                .where(AttemptRow.case_execution_id.in_(execution_ids))
                .order_by(AttemptRow.case_execution_id, AttemptRow.attempt_no)
            )
        )
        for attempt in attempts:
            attempts_by_execution.setdefault(attempt.case_execution_id, []).append(attempt)
        verdict_rows = list(
            session.scalars(select(VerdictRow).where(VerdictRow.run_id.in_(run_ids)).order_by(VerdictRow.seq))
        )
        for verdict in verdict_rows:
            verdicts_by_run.setdefault(verdict.run_id, []).append(verdict)
    return executions_by_run, attempts_by_execution, verdicts_by_run


def _run_to_api(
    run_row: RunRow,
    execution_rows: list[CaseExecutionRow],
    attempts_by_execution: dict[str, list[AttemptRow]],
    verdict_rows: list[VerdictRow],
) -> dict[str, Any]:
    """把 RunRow + 其 case_execution / attempt 序列化为 API 对象（详情与列表共用）。"""
    if execution_rows:
        summary = _summarize_statuses([row.status for row in execution_rows])
        grouped_verdicts = _verdicts_by_case(verdict_rows)
        summary["verdicts"] = _summarize_verdicts(execution_rows, grouped_verdicts)
        if len(execution_rows) == 1:
            current = _current_verdict(execution_rows[0], grouped_verdicts.get(execution_rows[0].case_id, []))
            summary["verdict"] = current.outcome if current is not None else None
        else:
            # 多用例 Run 不制造整体判定；顶层 verdict 仅报告端点按契约提供。
            summary["verdict"] = None
    else:
        # 兼容 MS2 旧路径（无 CaseExecutionRow 的 Run）：沿用已存摘要。
        loaded = _loads(run_row.summary_json, {})
        summary = dict(loaded) if isinstance(loaded, dict) else {}
        stored_verdicts = summary.get("verdicts")
        if not isinstance(stored_verdicts, dict):
            stored_verdicts = {}
        summary["verdicts"] = {key: _summary_count(stored_verdicts.get(key)) for key in _VERDICT_KEYS}
        summary.setdefault("verdict", None)

    case_executions = []
    for execution in execution_rows:
        attempts = attempts_by_execution.get(execution.id, [])
        case_executions.append(
            {
                "id": execution.id,
                "case_id": execution.case_id,
                "case_version": execution.case_version,
                "case_version_id": execution.case_version_id,
                "priority": execution.priority,
                "status": to_api_case_execution_status(execution.status),
                "flaky": bool(execution.flaky),
                "cost_usd": float(execution.cost_usd or 0.0),
                "duration_ms": int(execution.duration_ms or 0),
                "attempts": [_attempt_to_api(attempt) for attempt in attempts],
                "verdict_id": execution.verdict_id,
            }
        )

    return {
        "run_id": run_row.id,
        "task_id": run_row.task_id,
        "manifest_id": run_row.manifest_id,
        "env": run_row.env,
        "status": run_row.status,
        "summary": summary,
        "cost_usd": float(run_row.cost_usd or 0.0),
        "created_at": _iso(run_row.created_at),
        "started_at": _iso(run_row.started_at),
        "ended_at": _iso(run_row.ended_at),
        "case_executions": case_executions,
    }


# ------------------------------------------------------------------ 路由


def enqueue_run(
    store: OrchestrationStore,
    *,
    config: AppConfig,
    env: str,
    set_id: str | None = None,
    manifest_id: str | None = None,
    case_ids: list[str] | None = None,
    task_id: str | None = None,
    actor: str = "api",
) -> dict[str, Any]:
    """创建回归 Run（供 HTTP 端点与 CLI 复用）：来源三选一 + env 校验，生成清单并入队。"""
    payload = RunCreatePayload(
        env=env,
        set_id=set_id,
        manifest_id=manifest_id,
        case_ids=case_ids,
        task_id=task_id,
    )
    _validate_env(config, payload.env)
    if payload.set_id is not None:
        _validate_set_for_run(store, payload.set_id)
    if payload.task_id is not None:
        _validate_task_for_run(store, payload.task_id)
    manifest = _create_manifest(store, payload, actor=actor)
    resolved_task_id = payload.task_id
    if resolved_task_id is None:
        resolved_task_id = _create_regression_task(store, manifest, env=payload.env, actor=actor)
    run_id, created_at = _enqueue_run(
        store,
        task_id=resolved_task_id,
        manifest=manifest,
        env=payload.env,
        actor=actor,
    )
    return {
        "run_id": run_id,
        "manifest_id": manifest.id,
        "task_id": resolved_task_id,
        "status": "queued",
        "created_at": _iso(created_at),
    }


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
def create_run(payload: RunCreatePayload, request: Request) -> dict[str, Any]:
    """创建回归 Run（契约 §3.5）。响应 202，Run 以 queued 入队但不自动开始。"""
    store = get_store(request)
    return enqueue_run(
        store,
        config=load_config(),
        env=payload.env,
        set_id=payload.set_id,
        manifest_id=payload.manifest_id,
        case_ids=payload.case_ids,
        task_id=payload.task_id,
        actor=payload.started_by or "api",
    )


@router.get("/runs")
def list_runs(
    request: Request,
    project_id: str | None = Query(default=None, max_length=40, description="按项目过滤（经任务归属）"),
    status: str | None = Query(
        default=None,
        max_length=16,
        description="按运行状态过滤：queued / running / completed / failed / cancelled",
    ),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """查询运行列表（契约 §3.5）：`created_at desc, id desc` 稳定排序。

    `project_id` 通过 `RunRow.task_id -> TaskRow.project_id` 过滤，无任务或未知项目的运行不返回；
    `total` 是应用过滤后、`limit` 之前的匹配总数。列表项与 `GET /api/runs/{run_id}` 同形。
    """
    store = get_store(request)
    if status is not None and status not in _RUN_STATUSES:
        allowed = ", ".join(_RUN_STATUSES)
        raise InvalidInputError(
            f"未知运行状态 {status!r}（可选：{allowed}）",
            details={"field": "status", "value": status, "allowed": list(_RUN_STATUSES)},
        )

    conditions = []
    if project_id:
        project_task_ids = select(TaskRow.id).where(TaskRow.project_id == project_id)
        conditions.append(RunRow.task_id.in_(project_task_ids))
    if status is not None:
        conditions.append(RunRow.status == status)

    with store._session() as session:
        count_stmt = select(func.count()).select_from(RunRow)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
        total = int(session.scalar(count_stmt) or 0)

        stmt = select(RunRow)
        if conditions:
            stmt = stmt.where(*conditions)
        rows = list(session.scalars(stmt.order_by(RunRow.created_at.desc(), RunRow.id.desc()).limit(limit)))
        executions_by_run, attempts_by_execution, verdicts_by_run = _load_case_executions(
            session, [row.id for row in rows]
        )
        items = [
            _run_to_api(
                row,
                executions_by_run.get(row.id, []),
                attempts_by_execution,
                verdicts_by_run.get(row.id, []),
            )
            for row in rows
        ]
    return {"items": items, "total": total}


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request) -> dict[str, Any]:
    """查询运行状态、聚合摘要与 case_executions（含 attempts / verdict_id）。"""
    store = get_store(request)
    with store._session() as session:
        run_row = session.get(RunRow, run_id)
        if run_row is None:
            raise NotFoundError("run", run_id)
        executions_by_run, attempts_by_execution, verdicts_by_run = _load_case_executions(session, [run_id])
        return _run_to_api(
            run_row,
            executions_by_run.get(run_id, []),
            attempts_by_execution,
            verdicts_by_run.get(run_id, []),
        )
