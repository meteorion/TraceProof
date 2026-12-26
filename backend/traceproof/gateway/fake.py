"""确定性 fake ModelGateway（T3-1）：仅用于测试 / 演练，不发起任何网络调用。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from traceproof.config import AppConfig, BudgetConfig
from traceproof.core.contracts.ms3 import ModelMessage
from traceproof.gateway.contracts import ModelOutputError, T

Payload = Any  # dict / Exception / Callable[[str, Sequence[ModelMessage]], Any]


@dataclass(frozen=True)
class FakeCall:
    """一次 fake 调用记录（供断言：是否被调用、参数是什么）。"""

    task_id: str
    schema_name: str
    messages: tuple[ModelMessage, ...]
    budget: BudgetConfig | None


class FakeModelGateway:
    """按 `schema.__name__` 返回脚本化响应的 `ModelGateway` 实现。"""

    provider = "fake"

    def __init__(
        self,
        responses: Mapping[str, Payload] | None = None,
        *,
        config: AppConfig | None = None,
        error: Exception | None = None,
        on_call: Callable[[FakeCall], None] | None = None,
    ) -> None:
        self._responses: dict[str, Payload] = dict(responses or {})
        self._config = config
        self._error = error
        self._on_call = on_call
        self.calls: list[FakeCall] = []

    @classmethod
    def from_config(
        cls,
        config: AppConfig,
        *,
        responses: Mapping[str, Payload] | None = None,
        error: Exception | None = None,
        on_call: Callable[[FakeCall], None] | None = None,
    ) -> FakeModelGateway:
        return cls(responses, config=config, error=error, on_call=on_call)

    @property
    def base_url(self) -> str:
        return "fake://in-process"

    @property
    def configured(self) -> bool:
        return True

    async def complete(
        self,
        task_id: str,
        schema: type[T],
        messages: Sequence[ModelMessage],
        budget: BudgetConfig | None = None,
    ) -> T:
        call = FakeCall(
            task_id=task_id,
            schema_name=schema.__name__,
            messages=tuple(messages),
            budget=budget,
        )
        self.calls.append(call)
        if self._on_call is not None:
            self._on_call(call)
        if self._error is not None:
            raise self._error
        try:
            payload = self._responses[schema.__name__]
        except KeyError:
            raise ModelOutputError(f"fake gateway 未提供 {schema.__name__} 的响应") from None
        if isinstance(payload, Exception):
            raise payload
        if callable(payload):
            payload = payload(task_id, messages)
        try:
            return schema.model_validate(payload)
        except ValidationError as exc:
            # 保持 ModelGateway 契约：校验失败一律是 ModelOutputError，不泄漏裸 pydantic 异常。
            raise ModelOutputError(
                f"fake 响应不符合 {schema.__name__}（{exc.error_count()} 处错误）"
            ) from None

    def close(self) -> None:
        """无外部资源，占位以匹配运行时关闭约定。"""


__all__ = ["FakeCall", "FakeModelGateway"]
