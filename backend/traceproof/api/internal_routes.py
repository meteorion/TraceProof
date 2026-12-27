"""进程内模型调用路由 `/api/internal/model*`（T3-1）。

契约见 `docs/contracts/ms3-api-contract.md` §6.3：token 校验（请求头 `X-TraceProof-Internal-Token`）、
`schema_name` 白名单、最小消息校验；错误统一由 `api/errors.py` 转 `ErrorEnvelope`；
密钥永不进入响应 / 日志 / 响应体。健康端点按契约只回 provider / configured / model /
base_url / key_source，不返回密钥本体。
"""

from __future__ import annotations

import secrets as _secrets
import uuid
from time import monotonic

from fastapi import APIRouter, Request
from pydantic import ValidationError

from traceproof.config import AppConfig, BudgetConfig, load_config
from traceproof.core.contracts.ms3 import (
    GatewayHealthOut,
    InternalModelRequest,
    InternalModelResponse,
    ModelUsageSummary,
)
from traceproof.gateway import runtime
from traceproof.gateway.contracts import ModelOutputError
from traceproof.gateway.schemas import get_schema
from traceproof.gateway.usage import begin_capture, finish_capture
from traceproof.logging import get_logger
from traceproof.orchestrator.errors import InvalidInputError

MIN_TOTAL_CONTENT_CHARS = 8

router = APIRouter(prefix="/api", tags=["internal"])
logger = get_logger("api.internal")


def _require_internal_token(request: Request) -> None:
    provided = (request.headers.get(runtime.INTERNAL_TOKEN_HEADER) or "").strip()
    if not provided:
        raise InvalidInputError(
            f"缺少内部调用 token（请求头 {runtime.INTERNAL_TOKEN_HEADER}）", status_code=401
        )
    if not _secrets.compare_digest(provided, runtime.internal_token()):
        raise InvalidInputError("内部调用 token 不匹配", status_code=403)


def _call_budget(payload: InternalModelRequest, config: AppConfig) -> BudgetConfig | None:
    """调用方 `budget_usd` 仅收紧单任务上限；单日上限恒取全局 `config.budget.day_usd`。

    请求体不能抬高单日上限；`budget_usd` 大于单日上限时仍保留其作为任务上限，
    由网关按单日上限拦截（`BudgetConfig` 的校验约束不允许构造时为 day < task，
    因此该场景用 `model_construct` 原样透传）。
    """
    if payload.budget_usd is None:
        return None
    task_usd = payload.budget_usd
    day_usd = config.budget.day_usd
    if task_usd <= day_usd:
        return BudgetConfig(task_usd=task_usd, day_usd=day_usd)
    return BudgetConfig.model_construct(task_usd=task_usd, day_usd=day_usd)


@router.post("/internal/model", response_model=InternalModelResponse)
async def internal_model(request: Request, payload: InternalModelRequest) -> InternalModelResponse:
    """按 schema 调用模型；预算 / 上游 / 校验失败经统一信封返回（409 / 502 / 503 / 422）。"""
    _require_internal_token(request)
    schema = get_schema(payload.schema_name)
    if schema is None:
        raise InvalidInputError(f"未知 schema_name：{payload.schema_name}")
    total_chars = sum(len(message.content) for message in payload.messages)
    if total_chars < MIN_TOTAL_CONTENT_CHARS:
        raise InvalidInputError(
            f"messages 总 content 字符数需 ≥ {MIN_TOTAL_CONTENT_CHARS}（实际 {total_chars}）"
        )
    config = load_config()
    gateway = runtime.gateway_runtime()
    budget = _call_budget(payload, config)
    capture = begin_capture()
    started = monotonic()
    try:
        value = await gateway.complete(payload.task_id, schema, payload.messages, budget)
    except ValidationError as exc:
        # 契约兜底：provider 的修复循环耗尽时抛 ModelOutputError；若某个实现泄漏裸 pydantic
        # 异常，这里仍按 §6.3 转 502 且不回显原始输出内容。
        raise ModelOutputError(
            f"模型输出未通过 {schema.__name__} 校验（{exc.error_count()} 处错误）"
        ) from None
    finally:
        result = finish_capture(capture)
    latency_ms = int((monotonic() - started) * 1000)
    data = value.model_dump(mode="json")
    if result is not None:
        return InternalModelResponse(
            request_id=result.request_id,
            model=result.model,
            model_version=result.model_version,
            data=data,
            usage=result.usage,
        )
    provider = str(getattr(gateway, "provider", "") or "")
    if provider == "fake":
        # fake 网关没有真实模型捕获路径：契约测试期望无 usage 记录时模型名为 "fake"。
        model_name = "fake"
    else:
        model_name = (config.model.model or "").strip() or provider or "fake"
    return InternalModelResponse(
        request_id=f"req_{uuid.uuid4().hex}",
        model=model_name,
        data=data,
        usage=ModelUsageSummary(model=model_name, latency_ms=latency_ms),
    )


@router.get("/internal/model/health", response_model=GatewayHealthOut)
def internal_model_health() -> GatewayHealthOut:
    """gateway 健康信息；不返回密钥本体（契约此处不要求 token）。"""
    config = load_config()
    return GatewayHealthOut(**runtime.gateway_health(config))
