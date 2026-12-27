"""任务与人工待办 API（MS1 / G1-4，对齐执行计划 §6.2 任务 / 人工两行）。

端点：
- `POST /api/tasks`（`Idempotency-Key`）→ 201 新建 / 200 幂等重放；
- `GET /api/tasks`、`GET /api/tasks/{id}`、`GET /api/tasks/{id}/events`；
- `POST /api/tasks/{id}/start`、`POST /api/tasks/{id}/cancel`；
- `GET /api/human-tasks`、`POST /api/human-tasks/{id}/resolve`。

创建不自动执行；`start` 仅接受 `pending_execution`；`--start`（`auto_start=true`）是 CLI 唯一立即执行入口。
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from traceproof.core.contracts.base import validation_error_lines
from traceproof.core.contracts.enums import TaskStatus
from traceproof.core.contracts.orchestration import TaskBudget
from traceproof.orchestrator.errors import InvalidInputError, InvalidStateError
from traceproof.orchestrator.store import CreateTaskResult, OrchestrationStore

router = APIRouter(prefix="/api", tags=["tasks"])

_PRIORITY = Literal["P0", "P1", "P2", "P3"]
_ENTRY = Literal["prd", "dictation", "pr_issue", "ci_failure", "case_doc", "explore", "test_set", "eval"]


class CreateTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["generate", "regression", "eval"]
    entry: _ENTRY | None = None
    goal: str | None = Field(default=None, max_length=500)
    project_id: str = Field(min_length=2, max_length=40, pattern=r"^[a-z][a-z0-9_-]{1,39}$")
    app_id: str | None = Field(default=None, max_length=80)
    env: str = Field(min_length=1, max_length=80)
    journey: str | None = Field(default=None, max_length=120)
    priority: _PRIORITY = "P1"
    tags: list[str] = Field(default_factory=list, max_length=16)
    source: str | None = Field(default=None, max_length=2000)
    auto_start: bool = False
    budget_usd: float | None = Field(default=None, gt=0, le=1000, description="任务模型费用硬上限（美元）")


class ResolveHumanTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = Field(min_length=1, max_length=80)
    comment: str | None = Field(default=None, max_length=2000)


def _store(request: Request) -> OrchestrationStore:
    store = getattr(request.app.state, "store", None)
    if not isinstance(store, OrchestrationStore):
        raise InvalidStateError(
            "编排存储未初始化（服务未完成启动）", code="store_unavailable", status_code=503
        )
    return store


def _create_payload(result: CreateTaskResult) -> dict[str, Any]:
    task = result.task
    return {
        "task_id": task.id,
        "status": task.status.value,
        "type": task.type.value,
        "entry": task.entry.value if task.entry else None,
        "env": task.env,
        "project_id": task.project_id,
        "priority": task.priority,
        "created": result.created,
        "idempotency_key": task.idempotency_key,
        "stages": [stage.model_dump(mode="json") for stage in result.stages],
        "artifacts": [],
    }


@router.post("/tasks", status_code=201)
def create_task(
    payload: CreateTaskRequest,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    store = _store(request)
    key: str | None = None
    if idempotency_key is not None:
        key = idempotency_key.strip()
        if not key or len(key) > 128:
            raise InvalidInputError("Idempotency-Key 必须为 1–128 个字符")
    try:
        result = store.create_task(
            task_type=payload.type,
            entry=payload.entry,
            goal=payload.goal,
            project_id=payload.project_id,
            app_id=payload.app_id,
            env=payload.env,
            journey=payload.journey,
            priority=payload.priority,
            tags=payload.tags,
            source=payload.source,
            auto_start=payload.auto_start,
            budget=TaskBudget(limit_usd=payload.budget_usd) if payload.budget_usd is not None else None,
            idempotency_key=key,
            actor="api",
        )
    except ValidationError as exc:
        raise InvalidInputError(
            "任务参数不符合契约", details={"errors": validation_error_lines(exc)}
        ) from None
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from None
    response.status_code = 201 if result.created else 200
    return _create_payload(result)


@router.get("/tasks")
def list_tasks(
    request: Request,
    status: str | None = Query(default=None, description="按状态过滤，如 pending_execution / running"),
    task_type: str | None = Query(
        default=None,
        alias="type",
        max_length=32,
        description="按任务类型过滤，如 generate / regression / eval",
    ),
    project_id: str | None = Query(default=None, max_length=40, description="按项目过滤"),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    store = _store(request)
    status_value: TaskStatus | None = None
    if status is not None:
        try:
            status_value = TaskStatus(status)
        except ValueError:
            allowed = ", ".join(item.value for item in TaskStatus)
            raise InvalidInputError(f"未知任务状态 {status!r}（可选：{allowed}）") from None
    tasks = store.list_tasks(status=status_value, project_id=project_id, task_type=task_type, limit=limit)
    return {"tasks": tasks, "total": len(tasks)}


@router.get("/tasks/{task_id}")
def get_task(task_id: str, request: Request) -> dict[str, Any]:
    return _store(request).get_task_detail(task_id)


@router.get("/tasks/{task_id}/events")
def get_task_events(task_id: str, request: Request) -> dict[str, Any]:
    detail = _store(request).get_task_detail(task_id)
    return {"task_id": task_id, "events": detail["events"]}


@router.post("/tasks/{task_id}/start", status_code=202)
def start_task(task_id: str, request: Request) -> dict[str, Any]:
    task = _store(request).start_task(task_id, actor="api", trigger="api")
    return {"task_id": task.id, "status": task.status.value}


@router.post("/tasks/{task_id}/cancel", status_code=202)
def cancel_task(task_id: str, request: Request) -> dict[str, Any]:
    task = _store(request).cancel_task(task_id, actor="api", reason="api cancel")
    return {"task_id": task.id, "status": task.status.value}


@router.get("/human-tasks")
def list_human_tasks(
    request: Request,
    status: str | None = Query(default=None),
    project_id: str | None = Query(default=None, max_length=40, description="按项目过滤（经任务归属）"),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict[str, Any]:
    store = _store(request)
    if status is not None and status not in {"pending", "resolved", "cancelled", "expired"}:
        raise InvalidInputError(f"未知人工待办状态 {status!r}")
    items = store.list_human_tasks(status=status, project_id=project_id, limit=limit)
    total = store.count_human_tasks(status=status, project_id=project_id)
    return {"human_tasks": items, "total": total}


@router.post("/human-tasks/{human_task_id}/resolve")
def resolve_human_task(
    human_task_id: str, payload: ResolveHumanTaskRequest, request: Request
) -> dict[str, Any]:
    human, task = _store(request).resolve_human_task(
        human_task_id, decision=payload.decision, comment=payload.comment, actor="api"
    )
    return {
        "human_task_id": human.id,
        "status": human.status.value,
        "decision": human.decision,
        "task_id": task.id,
        "task_status": task.status.value,
    }
