"""脚本化 `ModelGateway` 测试替身（不联网、不写库，确定性返回）。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel

from traceproof.config import BudgetConfig
from traceproof.core.contracts.ms3 import ModelMessage
from traceproof.gateway.contracts import ModelOutputError

T = TypeVar("T", bound=BaseModel)
ResponseItem = (
    BaseModel | Mapping[str, Any] | Callable[[str, tuple[ModelMessage, ...], BudgetConfig | None], Any]
)


@dataclass(frozen=True)
class GatewayCall:
    """一次 `complete()` 调用的入参记录。"""

    task_id: str
    schema_name: str
    messages: tuple[ModelMessage, ...]
    budget: BudgetConfig | None


class FakeModelGateway:
    """按脚本顺序返回响应；可用 `by_schema` 按 schema 类名分队列。

    - 脚本项可以是 schema 实例、dict（交给 `schema.model_validate`）或可调用对象；
    - `error` 非空时每次调用都抛出该异常（用于预算触顶 / 上游失败用例）；
    - 脚本耗尽抛 `ModelOutputError`，避免测试静默拿到假数据。
    """

    def __init__(
        self,
        responses: Sequence[ResponseItem] | None = None,
        *,
        by_schema: Mapping[str, Sequence[ResponseItem]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.responses: list[ResponseItem] = list(responses or ())
        self.by_schema: dict[str, list[ResponseItem]] = {
            name: list(items) for name, items in (by_schema or {}).items()
        }
        self.error = error
        self.calls: list[GatewayCall] = []

    @property
    def remaining(self) -> int:
        return len(self.responses) + sum(len(items) for items in self.by_schema.values())

    def _next_item(self, schema_name: str) -> ResponseItem:
        queue = self.by_schema.get(schema_name)
        if queue:
            return queue.pop(0)
        if self.responses:
            return self.responses.pop(0)
        raise ModelOutputError(f"FakeModelGateway 无更多脚本化响应：schema={schema_name}")

    async def complete(
        self,
        task_id: str,
        schema: type[T],
        messages: Sequence[ModelMessage],
        budget: BudgetConfig | None = None,
    ) -> T:
        recorded = tuple(messages)
        self.calls.append(
            GatewayCall(task_id=task_id, schema_name=schema.__name__, messages=recorded, budget=budget)
        )
        if self.error is not None:
            raise self.error
        item = self._next_item(schema.__name__)
        if callable(item) and not isinstance(item, BaseModel):
            item = item(task_id, recorded, budget)
        if isinstance(item, schema):
            return item
        if isinstance(item, BaseModel):
            item = item.model_dump(mode="json", exclude_none=True)
        if isinstance(item, Mapping):
            return schema.model_validate(dict(item))
        raise ModelOutputError(
            f"FakeModelGateway 响应类型不符：{type(item).__name__}，期望 {schema.__name__}"
        )


__all__ = ["FakeModelGateway", "GatewayCall", "ResponseItem"]
