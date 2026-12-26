"""模型调用记账 / 预算硬上限 / 最近一次调用结果（`model_usage` 表）。

- `UsageStore`：写 `model_usage`（含重试的每次调用）并汇总单任务 / 单日 cost_usd；
- `check_budget`：每次调用前校验预算，触顶抛 frozen `BudgetExceeded`（不重试、不调用上游）；
- `CompletionResult` + ContextVar：给 `/api/internal/model` 提供本次调用的 request_id /
  usage（`ModelGateway.complete` 冻结签名只返回 schema 实例，不破坏协议）。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from traceproof.config import AppConfig, BudgetConfig, resolve_db_path
from traceproof.core.contracts.ms3 import ModelMessage, ModelUsageSummary
from traceproof.db.base import utcnow
from traceproof.db.engine import create_sqlite_engine
from traceproof.db.migrate import upgrade_db
from traceproof.db.models import ModelUsageRow
from traceproof.gateway.contracts import BudgetExceeded

MessageLike = ModelMessage | dict[str, str]


@dataclass(frozen=True)
class UsageRecord:
    """一次上游调用（含重试）的记账条目，字段对齐 `ModelUsageRow`。"""

    provider: str
    model: str
    task_id: str | None = None
    stage_id: str | None = None
    model_version: str | None = None
    schema_name: str | None = None
    request_id: str | None = None
    attempt: int = 1
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    status: str = "ok"
    error_code: str | None = None
    prompt_hash: str | None = None
    prompt_json: str | None = None
    response_json: str | None = None


@dataclass(frozen=True)
class CompletionResult:
    """最近一次 `complete()` 的成功结果元数据（供内部端点组装响应）。"""

    request_id: str
    model: str
    model_version: str | None
    usage: ModelUsageSummary


_LAST_COMPLETION: ContextVar[CompletionResult | None] = ContextVar("traceproof_last_completion", default=None)


def begin_capture() -> Token[CompletionResult | None]:
    return _LAST_COMPLETION.set(None)


def finish_capture(token: Token[CompletionResult | None]) -> CompletionResult | None:
    result = _LAST_COMPLETION.get()
    _LAST_COMPLETION.reset(token)
    return result


def set_last_completion(result: CompletionResult) -> None:
    _LAST_COMPLETION.set(result)


def canonical_messages(messages: Sequence[MessageLike]) -> list[dict[str, str]]:
    """把（可能含修复提示的）消息序列规范化成 OpenAI 风格 dict。"""
    out: list[dict[str, str]] = []
    for message in messages:
        if isinstance(message, dict):
            out.append({"role": str(message.get("role", "user")), "content": str(message.get("content", ""))})
        else:
            out.append({"role": message.role, "content": message.content})
    return out


def canonical_prompt_json(messages: Sequence[MessageLike]) -> str:
    return json.dumps(canonical_messages(messages), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def prompt_hash(messages: Sequence[MessageLike]) -> str:
    """prompt 内容哈希（sha256 hex，64 字符）；`retain_prompts=false` 时只存它。"""
    return hashlib.sha256(canonical_prompt_json(messages).encode("utf-8")).hexdigest()


def estimate_cost_usd(prompt_tokens: int, completion_tokens: int, config: AppConfig) -> float:
    model = config.model
    return (
        prompt_tokens * model.input_price_per_mtok_usd + completion_tokens * model.output_price_per_mtok_usd
    ) / 1_000_000.0


def estimate_reservation_cost_usd(messages: Sequence[MessageLike], config: AppConfig) -> float:
    """每次调用的最坏成本预留额：输入按 UTF-8 字节上界 + 消息协议开销，输出按 max_tokens 上限。"""
    prompt_upper_tokens = 0
    for message in canonical_messages(messages):
        prompt_upper_tokens += len(message["content"].encode("utf-8")) + 24
    return estimate_cost_usd(prompt_upper_tokens, int(config.model.max_output_tokens), config)


class UsageStore:
    """`model_usage` 记账与预算汇总（同步 SQLite；复用 app 的 engine 可共享连接池）。"""

    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        engine: Engine | None = None,
        auto_upgrade: bool = True,
    ) -> None:
        if engine is not None:
            self.engine = engine
            self._owns_engine = False
        else:
            if db_path is None:
                raise ValueError("UsageStore 需要 db_path 或 engine")
            path = Path(db_path)
            if auto_upgrade:
                upgrade_db(path)
            self.engine = create_sqlite_engine(path)
            self._owns_engine = True

    @classmethod
    def from_config(
        cls, config: AppConfig, *, engine: Engine | None = None, auto_upgrade: bool = True
    ) -> UsageStore:
        if engine is not None:
            return cls(engine=engine)
        return cls(resolve_db_path(config), auto_upgrade=auto_upgrade)

    def close(self) -> None:
        if self._owns_engine:
            self.engine.dispose()

    @contextmanager
    def _session(self) -> Iterator[Session]:
        session = Session(self.engine, expire_on_commit=False)
        try:
            with session.begin():
                yield session
        finally:
            session.close()

    def _sum_usd(self, where: Any = None) -> float:
        statement = select(func.coalesce(func.sum(ModelUsageRow.cost_usd), 0.0))
        if where is not None:
            statement = statement.where(where)
        with self._session() as session:
            value = session.scalar(statement)
        return float(value or 0.0)

    def task_spend_usd(self, task_id: str) -> float:
        """该 task_id 已发生的模型费用合计（USD）。"""
        return self._sum_usd(ModelUsageRow.task_id == task_id)

    def day_spend_usd(self, at: datetime | None = None) -> float:
        """UTC 自然日内（`[00:00, 次日00:00)`）已发生的模型费用合计（USD）。"""
        moment = (at or utcnow()).astimezone(UTC)
        start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        return self._sum_usd((ModelUsageRow.created_at >= start) & (ModelUsageRow.created_at < end))

    def record(self, entry: UsageRecord, *, at: datetime | None = None) -> None:
        moment = (at or utcnow()).astimezone(UTC)
        row = ModelUsageRow(
            task_id=entry.task_id,
            stage_id=entry.stage_id,
            provider=entry.provider,
            model=entry.model,
            model_version=entry.model_version,
            schema_name=entry.schema_name,
            request_id=entry.request_id,
            attempt=entry.attempt,
            prompt_tokens=entry.prompt_tokens,
            completion_tokens=entry.completion_tokens,
            total_tokens=entry.total_tokens,
            cost_usd=entry.cost_usd,
            latency_ms=entry.latency_ms,
            status=entry.status,
            error_code=entry.error_code,
            prompt_hash=entry.prompt_hash,
            prompt_json=entry.prompt_json,
            response_json=entry.response_json,
            created_at=moment,
        )
        with self._session() as session:
            session.add(row)

    def reserve(
        self,
        entry: UsageRecord,
        *,
        budget: BudgetConfig | None,
        config: AppConfig,
        at: datetime | None = None,
    ) -> int:
        """原子执行「预算检查 + 插入预留行」（同一 `BEGIN IMMEDIATE` 事务）。

        预留行写入 `model_usage`（`status="reserved"`、`cost_usd=最坏成本`），
        因此并发请求看到的已花费额包含尚未结算的预留额；随后由 `settle` 原位替换为
        实际 usage，或在异常中止时由 `release` 删除。触顶抛 `BudgetExceeded`。
        """
        moment = (at or utcnow()).astimezone(UTC)
        task_limit, day_limit = _budget_limits(config, budget)
        reserve_usd = max(0.0, float(entry.cost_usd))
        day_start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        with self._session() as session:
            task_spent = float(
                session.scalar(
                    select(func.coalesce(func.sum(ModelUsageRow.cost_usd), 0.0)).where(
                        ModelUsageRow.task_id == entry.task_id
                    )
                )
                or 0.0
            )
            if task_spent >= task_limit or task_spent + reserve_usd > task_limit + 1e-12:
                raise BudgetExceeded(
                    task_id=entry.task_id,
                    limit_type="task",
                    spent_usd=task_spent,
                    limit_usd=task_limit,
                )
            day_spent = float(
                session.scalar(
                    select(func.coalesce(func.sum(ModelUsageRow.cost_usd), 0.0)).where(
                        (ModelUsageRow.created_at >= day_start) & (ModelUsageRow.created_at < day_end)
                    )
                )
                or 0.0
            )
            if day_spent >= day_limit or day_spent + reserve_usd > day_limit + 1e-12:
                raise BudgetExceeded(
                    task_id=entry.task_id,
                    limit_type="day",
                    spent_usd=day_spent,
                    limit_usd=day_limit,
                )
            row = ModelUsageRow(
                task_id=entry.task_id,
                stage_id=entry.stage_id,
                provider=entry.provider,
                model=entry.model,
                model_version=entry.model_version,
                schema_name=entry.schema_name,
                request_id=entry.request_id,
                attempt=entry.attempt,
                prompt_tokens=entry.prompt_tokens,
                completion_tokens=entry.completion_tokens,
                total_tokens=entry.total_tokens,
                cost_usd=reserve_usd,
                latency_ms=entry.latency_ms,
                status="reserved",
                error_code=entry.error_code,
                prompt_hash=entry.prompt_hash,
                prompt_json=entry.prompt_json,
                response_json=entry.response_json,
                created_at=moment,
            )
            session.add(row)
            session.flush()
            return int(row.id)

    def settle(self, reservation_id: int, entry: UsageRecord) -> None:
        """把预留行原位结算为实际 usage（成功 / 校验失败 / 上游失败）。"""
        with self._session() as session:
            row = session.get(ModelUsageRow, reservation_id)
            if row is None:
                raise RuntimeError(f"usage 预留记录不存在：{reservation_id}")
            row.status = entry.status
            row.error_code = entry.error_code
            row.prompt_tokens = entry.prompt_tokens
            row.completion_tokens = entry.completion_tokens
            row.total_tokens = entry.total_tokens
            row.cost_usd = entry.cost_usd
            row.latency_ms = entry.latency_ms
            row.model_version = entry.model_version
            row.request_id = entry.request_id
            row.prompt_hash = entry.prompt_hash
            row.prompt_json = entry.prompt_json
            row.response_json = entry.response_json

    def release(self, reservation_id: int) -> None:
        """删除未结算的预留行（仅用于调用被意外中断、未产生实际 usage 的兜底）。"""
        with self._session() as session:
            row = session.get(ModelUsageRow, reservation_id)
            if row is not None:
                session.delete(row)


def _budget_limits(config: AppConfig, budget: BudgetConfig | None) -> tuple[float, float]:
    """单任务 / 单日上限：调用方预算只能收紧单任务与单日上限，不能抬高单日上限。"""
    task_limit = budget.task_usd if budget is not None else config.budget.task_usd
    day_limit = config.budget.day_usd
    if budget is not None:
        day_limit = min(budget.day_usd, day_limit)
    return task_limit, day_limit


def check_budget(
    store: UsageStore | None,
    task_id: str,
    budget: BudgetConfig | None,
    config: AppConfig,
    *,
    at: datetime | None = None,
) -> None:
    """单任务 / 单日预算硬上限校验；触顶抛 `BudgetExceeded`（调用方不得重试）。

    单任务上限取调用方 `budget.task_usd`，否则 `config.budget.task_usd`；
    单日上限取 `budget.day_usd`，否则 `config.budget.day_usd`。无记账存储时不校验。
    """
    if store is None:
        return
    task_limit, day_limit = _budget_limits(config, budget)
    task_spent = store.task_spend_usd(task_id)
    if task_spent >= task_limit:
        raise BudgetExceeded(task_id=task_id, limit_type="task", spent_usd=task_spent, limit_usd=task_limit)
    day_spent = store.day_spend_usd(at)
    if day_spent >= day_limit:
        raise BudgetExceeded(task_id=task_id, limit_type="day", spent_usd=day_spent, limit_usd=day_limit)


__all__ = [
    "CompletionResult",
    "UsageRecord",
    "UsageStore",
    "begin_capture",
    "canonical_messages",
    "canonical_prompt_json",
    "check_budget",
    "estimate_cost_usd",
    "estimate_reservation_cost_usd",
    "finish_capture",
    "prompt_hash",
    "set_last_completion",
]
