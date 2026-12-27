"""FastAPI 路由：AI 拆解 / 候选池 / 确认点（T3-6 / G3-3）。

路由与状态码对齐 `docs/contracts/ms3-api-contract.md` §3；错误统一抛 `OrchestrationError`
子类，由 `api/errors.py` 的全局处理器输出 `{"error": {...}}` 信封。

依赖注入：
- DB 引擎来自 `app.state.store`（lifespan 初始化，含自动迁移）；
- 模型网关优先取 `app.state.model_gateway`（测试 / 演练注入 `FakeModelGateway`），
  未注入时按配置与密钥构建进程内单例 `gateway_runtime()`；无模型配置或密钥缺失时
  由网关抛 `GatewayNotConfiguredError`（503 `model_not_configured`），预算触顶抛
  `BudgetExceeded`（409 `budget_exceeded`）——本路由不做任何重试，也不回显密钥。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request

from traceproof.config import AppConfig, ConfigError, load_config
from traceproof.core.contracts.ms3 import (
    BatchAdoptRequest,
    BatchAdoptResponse,
    CandidateList,
    CandidateOut,
    CandidatePoolOut,
    CandidateStatus,
    ConfirmationPointList,
    ConfirmationPointOut,
    ConfirmationResolveRequest,
    ConfirmationResolveResponse,
    DecomposeRequest,
    DecomposeResponse,
)
from traceproof.gateway.contracts import ModelGateway
from traceproof.gateway.runtime import gateway_runtime
from traceproof.generation.candidates import CandidateService
from traceproof.generation.decompose import DecomposeService
from traceproof.orchestrator.errors import InvalidStateError, OrchestrationError
from traceproof.orchestrator.store import OrchestrationStore

router = APIRouter(prefix="/api", tags=["decompose"])

ConfirmationStatus = Annotated[str | None, Query(pattern="^(open|resolved)$")]


def _store(request: Request) -> OrchestrationStore:
    store = getattr(request.app.state, "store", None)
    if store is None:
        raise InvalidStateError("编排存储未初始化", code="store_unavailable", status_code=503)
    return store


def _service(request: Request) -> CandidateService:
    return CandidateService(_store(request).engine)


def _config(request: Request) -> AppConfig:
    config = getattr(request.app.state, "config", None)
    if config is not None:
        return config
    try:
        return load_config()
    except ConfigError as exc:
        raise OrchestrationError(
            "配置加载失败",
            code="config_error",
            status_code=500,
            details={"error": type(exc).__name__},
        ) from exc


def _gateway(request: Request) -> ModelGateway:
    """优先取测试注入的 `app.state.model_gateway`，否则按配置 / 密钥构建真实网关。"""
    gateway = getattr(request.app.state, "model_gateway", None)
    if gateway is not None:
        return gateway
    try:
        return gateway_runtime()
    except ConfigError as exc:
        raise OrchestrationError(
            "配置加载失败",
            code="config_error",
            status_code=500,
            details={"error": type(exc).__name__},
        ) from exc


# ------------------------------------------------------------------ 拆解
@router.post("/generate/decompose", response_model=DecomposeResponse)
async def decompose(payload: DecomposeRequest, request: Request) -> DecomposeResponse:
    """按来源（Source + anchors）拆解出候选卡 + 确认点；模型调用经 ModelGateway。"""
    service = DecomposeService(
        _service(request),
        _gateway(request),
        config=_config(request),
        store=_store(request),
    )
    return await service.decompose(payload)


# ------------------------------------------------------------------ 候选
@router.get("/projects/{project_id}/candidates", response_model=CandidateList)
def list_candidates(
    project_id: str,
    request: Request,
    task_id: str | None = None,
    source_id: str | None = None,
    status: CandidateStatus | None = None,
) -> CandidateList:
    return _service(request).list_candidates(project_id, task_id=task_id, source_id=source_id, status=status)


@router.get("/candidates/{candidate_id}", response_model=CandidateOut)
def get_candidate(candidate_id: str, request: Request) -> CandidateOut:
    return _service(request).get_candidate(candidate_id)


# ------------------------------------------------------------------ 候选池
@router.get("/projects/{project_id}/candidate-pool", response_model=CandidatePoolOut)
def candidate_pool(project_id: str, request: Request, include_merged: bool = False) -> CandidatePoolOut:
    return _service(request).candidate_pool(project_id, include_merged=include_merged)


@router.post("/projects/{project_id}/candidate-pool/batch-adopt", response_model=BatchAdoptResponse)
def batch_adopt(project_id: str, payload: BatchAdoptRequest, request: Request) -> BatchAdoptResponse:
    return _service(request).batch_adopt(project_id, payload)


# ------------------------------------------------------------------ 确认点
@router.get("/projects/{project_id}/confirmation-points", response_model=ConfirmationPointList)
def list_confirmation_points(
    project_id: str,
    request: Request,
    status: ConfirmationStatus = None,
    task_id: str | None = None,
) -> ConfirmationPointList:
    return _service(request).list_confirmation_points(project_id, status=status, task_id=task_id)


@router.get("/confirmation-points/{point_id}", response_model=ConfirmationPointOut)
def get_confirmation_point(point_id: str, request: Request) -> ConfirmationPointOut:
    return _service(request).get_confirmation_point(point_id)


@router.post("/confirmation-points/{point_id}/resolve", response_model=ConfirmationResolveResponse)
def resolve_confirmation_point(
    point_id: str, payload: ConfirmationResolveRequest, request: Request
) -> ConfirmationResolveResponse:
    return _service(request).resolve_confirmation_point(point_id, payload)
