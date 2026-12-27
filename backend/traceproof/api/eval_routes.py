"""评测 API（G5-3 / G5-4）：种子缺陷基准运行、指标与模型版本只读信息。

契约见 `docs/contracts/ms5-api-contract.md`。
"""

from __future__ import annotations

import threading

from fastapi import APIRouter, Query, Request, status

from traceproof.api.ms4_deps import get_store
from traceproof.config import AppConfig, load_config
from traceproof.core.contracts.eval import EvalModelInfo, EvalRunCreate, EvalRunDetail, EvalRunList
from traceproof.evaluation import service as eval_service
from traceproof.evidence.store import EvidenceStore
from traceproof.orchestrator.regression import build_evidence_store
from traceproof.orchestrator.store import OrchestrationStore

router = APIRouter(prefix="/api", tags=["evals"])


def _config(request: Request) -> AppConfig:
    config = getattr(request.app.state, "config", None)
    if isinstance(config, AppConfig):
        return config
    return load_config()


def _evidence_store(request: Request, config: AppConfig) -> EvidenceStore:
    store = getattr(request.app.state, "evidence_store", None)
    if isinstance(store, EvidenceStore):
        return store
    return build_evidence_store(config)


def _run_lock(request: Request) -> threading.Lock:
    lock = getattr(request.app.state, "eval_run_lock", None)
    if lock is None:
        lock = threading.Lock()
        request.app.state.eval_run_lock = lock
    return lock  # type: ignore[no-any-return]


@router.post("/evals", status_code=status.HTTP_202_ACCEPTED, response_model=EvalRunDetail)
def create_eval(request: Request, payload: EvalRunCreate) -> EvalRunDetail:
    """同步执行 `seed-demo` 种子缺陷基准并返回 202 + 结果详情。"""
    store: OrchestrationStore = get_store(request)
    config = _config(request)
    evidence_store = _evidence_store(request, config)
    with _run_lock(request):
        return eval_service.create_eval_run(
            store,
            config,
            evidence_store,
            payload,
            execute=True,
        )


@router.get("/evals", response_model=EvalRunList)
def list_evals(request: Request, limit: int = Query(20, ge=1, le=100)) -> EvalRunList:
    """列出最近评测运行（按创建时间倒序）。"""
    store: OrchestrationStore = get_store(request)
    return eval_service.list_eval_runs(store, limit=limit)


@router.get("/evals/model-info", response_model=EvalModelInfo)
def eval_model_info(request: Request) -> EvalModelInfo:
    """评测页只读的模型 / 版本 / 镜像 digest / 环境开关信息。"""
    return eval_service.eval_model_info(_config(request))


@router.get("/evals/{eval_id}", response_model=EvalRunDetail)
def get_eval(request: Request, eval_id: str) -> EvalRunDetail:
    """评测运行详情（含指标明细）。"""
    store: OrchestrationStore = get_store(request)
    return eval_service.get_eval_run(store, eval_id)
