"""ModelGateway 冻结接口（T3-0）：所有模型调用只经此协议。

实现方（T3-1）提供 `OpenAICompatibleGateway` / `FakeGateway` / `build_gateway`；
调用方（T3-6 拆解、T3-7 spec、探索/诊断阶段）只依赖本模块，便于并行开发与单测替身。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from traceproof.config import BudgetConfig
from traceproof.core.contracts.ms3 import ModelMessage
from traceproof.orchestrator.errors import OrchestrationError

T = TypeVar("T", bound=BaseModel)
LimitType = Literal["task", "day"]


class ModelGatewayError(OrchestrationError):
    """ModelGateway 异常基类；错误信封由 API 层统一输出。"""

    code = "model_gateway_error"
    status_code = 502

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message, code=code, details=details, status_code=status_code)


class BudgetExceeded(ModelGatewayError):
    """单任务 / 单日模型费用触顶：调用方必须让任务 blocked/budget_exceeded，不得重试。"""

    code = "budget_exceeded"
    status_code = 409

    def __init__(
        self,
        message: str | None = None,
        *,
        task_id: str | None = None,
        limit_type: LimitType = "task",
        spent_usd: float = 0.0,
        limit_usd: float = 0.0,
    ) -> None:
        self.task_id = task_id
        self.limit_type = limit_type
        self.spent_usd = spent_usd
        self.limit_usd = limit_usd
        scope = "单任务" if limit_type == "task" else "单日"
        super().__init__(
            message or f"{scope}模型预算已触顶（已用 ${spent_usd:.4f} / 上限 ${limit_usd:.4f}）",
            details={
                "task_id": task_id,
                "limit_type": limit_type,
                "spent_usd": round(spent_usd, 6),
                "limit_usd": round(limit_usd, 6),
            },
        )


class ModelCallError(ModelGatewayError):
    code = "model_call_failed"
    status_code = 502


class ModelOutputError(ModelGatewayError):
    """模型输出无法通过 Pydantic 校验（重试耗尽后）。"""

    code = "model_output_invalid"
    status_code = 502


class GatewayNotConfiguredError(ModelGatewayError):
    code = "model_not_configured"
    status_code = 503


@runtime_checkable
class ModelGateway(Protocol):
    """模型网关协议：结构化输出 + Pydantic 校验；记账与预算在实现内完成。

    - `task_id`：记账 / 单任务预算的作用域；阶段级调用可把阶段 id 放 details，由实现记录。
    - `schema`：期望输出的 Pydantic 模型类，返回值为已校验的实例。
    - `messages`：OpenAI 风格消息（role/content），按原样发送。
    - `budget`：为空时使用 `config.toml` 的 `[budget]`；预算触顶抛 `BudgetExceeded`。
    """

    async def complete(
        self,
        task_id: str,
        schema: type[T],
        messages: Sequence[ModelMessage],
        budget: BudgetConfig | None = None,
    ) -> T: ...


__all__ = [
    "BudgetExceeded",
    "GatewayNotConfiguredError",
    "LimitType",
    "ModelCallError",
    "ModelGateway",
    "ModelGatewayError",
    "ModelOutputError",
    "T",
]
