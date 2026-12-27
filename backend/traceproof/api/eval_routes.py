"""评测 API（G5-3 / G5-4）：种子缺陷基准运行、指标与模型版本只读信息。

契约见 `docs/ms5-api-contract.md`。T5-P0 登记路由与请求模型；T5-5 在
`traceproof/evaluation/` 实现后原位替换各端点实现，路径 / 方法 / 字段名不改。
未接线时统一返回 `501 ms5_not_implemented` 错误信封，避免静默返回空数据。
"""

from __future__ import annotations

from typing import NoReturn

from fastapi import APIRouter, Request, status

from traceproof.api.ms4_deps import get_store
from traceproof.core.contracts.eval import EvalModelInfo, EvalRunCreate, EvalRunDetail, EvalRunList
from traceproof.orchestrator.errors import OrchestrationError

router = APIRouter(prefix="/api", tags=["evals"])


def _not_implemented(work_package: str, feature: str) -> NoReturn:
    raise OrchestrationError(
        f"{feature} 属于 {work_package}，路由已登记、实现尚未接入",
        code="ms5_not_implemented",
        status_code=501,
        details={"work_package": work_package, "feature": feature},
    )


@router.post("/evals", status_code=status.HTTP_202_ACCEPTED, response_model=EvalRunDetail)
def create_eval(request: Request, payload: EvalRunCreate) -> EvalRunDetail:
    """启动一次基准评测（`benchmark="seed-demo"`）；T5-5 接入前返回 501。"""
    get_store(request)
    _not_implemented("T5-5", "种子缺陷基准评测运行")


@router.get("/evals", response_model=EvalRunList)
def list_evals(request: Request, limit: int = 20) -> EvalRunList:
    """列出最近评测运行（按创建时间倒序）；T5-5 接入前返回 501。"""
    get_store(request)
    _not_implemented("T5-5", "最近评测列表")


@router.get("/evals/model-info", response_model=EvalModelInfo)
def eval_model_info(request: Request) -> EvalModelInfo:
    """评测页只读的模型 / 版本 / 镜像 digest / 环境开关信息；T5-5 接入前返回 501。"""
    get_store(request)
    _not_implemented("T5-5", "评测模型与版本信息")


@router.get("/evals/{eval_id}", response_model=EvalRunDetail)
def get_eval(request: Request, eval_id: str) -> EvalRunDetail:
    """评测运行详情（含指标明细）；T5-5 接入前返回 501。"""
    get_store(request)
    _not_implemented("T5-5", "评测运行详情")
