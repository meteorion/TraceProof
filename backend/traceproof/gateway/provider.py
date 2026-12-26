"""OpenAI 兼容 ModelGateway（T3-1）。

能力：结构化输出（`response_format=json_schema`）+ Pydantic 校验 + 修复重试；上游超时 /
网络 / 5xx 转 `ModelCallError` 并重试；每次调用（含重试）写 `model_usage`；单任务 / 单日
预算硬上限；密钥只从环境变量 / keyring 读取且永不落日志 / DB / 异常消息 / 响应。
"""

from __future__ import annotations

import inspect
import json
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime
from time import monotonic
from typing import Any

from pydantic import ValidationError
from sqlalchemy.engine import Engine

from traceproof.config import AppConfig, BudgetConfig
from traceproof.core.contracts.ms3 import ModelMessage, ModelUsageSummary
from traceproof.db.base import utcnow
from traceproof.gateway.contracts import (
    GatewayNotConfiguredError,
    ModelCallError,
    ModelOutputError,
    T,
)
from traceproof.gateway.secrets import (
    Resolver,
    redact_secrets,
    resolve_model_api_key,
    secret_candidates,
)
from traceproof.gateway.usage import (
    CompletionResult,
    UsageRecord,
    UsageStore,
    canonical_messages,
    canonical_prompt_json,
    estimate_cost_usd,
    estimate_reservation_cost_usd,
    prompt_hash,
    set_last_completion,
)

_MAX_REPAIR_OUTPUT_CHARS = 4000
_MAX_REPAIR_ERROR_CHARS = 1500
_MAX_VALIDATION_ERROR_PARTS = 5


def _extract_usage(raw: Any) -> tuple[int, int, int]:
    usage = getattr(raw, "usage", None)
    prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion = int(getattr(usage, "completion_tokens", 0) or 0)
    total = int(getattr(usage, "total_tokens", 0) or 0)
    if total <= 0:
        total = prompt + completion
    return prompt, completion, total


def _extract_content(raw: Any) -> str:
    choices = getattr(raw, "choices", None) or []
    if not choices:
        raise ValueError("上游响应缺少 choices")
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", None)
    if content is None or not str(content).strip():
        raise ValueError("上游响应 content 为空")
    return str(content)


def _repair_messages(schema: type[Any], content: str | None, error: str) -> list[dict[str, str]]:
    """结构化校验失败后追加的修复提示（assistant 回显 + user 指令）。"""
    echo = (content or "").strip()[:_MAX_REPAIR_OUTPUT_CHARS] or "(空响应)"
    detail = error[:_MAX_REPAIR_ERROR_CHARS]
    return [
        {"role": "assistant", "content": echo},
        {
            "role": "user",
            "content": (
                f"上一条输出未通过 {schema.__name__} 的结构化校验：{detail}\n"
                "请只输出一个符合该 JSON Schema 的 JSON 对象，不要解释、不要 Markdown 代码块。"
            ),
        },
    ]


def _validation_detail(schema: type[Any], exc: BaseException) -> str:
    """把输出校验异常压成不含模型原始输出的摘要（schema 名 / 错误数 / 字段与错误类型）。"""
    if isinstance(exc, ValidationError):
        errors = exc.errors()
        parts: list[str] = []
        for item in errors[:_MAX_VALIDATION_ERROR_PARTS]:
            loc = ".".join(str(part) for part in item.get("loc", ())) or "<root>"
            kind = str(item.get("type", "invalid"))
            parts.append(f"{loc}: {kind}")
        suffix = ""
        if len(errors) > _MAX_VALIDATION_ERROR_PARTS:
            suffix = f"；另 {len(errors) - _MAX_VALIDATION_ERROR_PARTS} 处略"
        joined = "; ".join(parts)
        return f"{schema.__name__} 校验失败：{len(errors)} 处错误（{joined}{suffix}）"
    if isinstance(exc, json.JSONDecodeError):
        return f"{schema.__name__} 输出不是合法 JSON（第 {exc.lineno} 行第 {exc.colno} 列）"
    return f"{schema.__name__} 输出校验失败（{type(exc).__name__}）"


class OpenAICompatibleGateway:
    """`ModelGateway` 协议的 OpenAI 兼容实现（同步记账，异步上游调用）。"""

    provider = "openai_compatible"

    def __init__(
        self,
        config: AppConfig,
        *,
        store: UsageStore | None = None,
        client: Any = None,
        resolver: Resolver | None = None,
        clock: Callable[[], datetime] | None = None,
        engine: Engine | None = None,
    ) -> None:
        self._config = config
        self._store = store if store is not None else UsageStore.from_config(config, engine=engine)
        self._client = client
        self._resolver: Resolver = resolver or resolve_model_api_key
        self._clock: Callable[[], datetime] = clock or utcnow
        self.provider = config.model.provider

    # ---------------------------------------------------------------- 对外
    async def complete(
        self,
        task_id: str,
        schema: type[T],
        messages: Sequence[ModelMessage],
        budget: BudgetConfig | None = None,
    ) -> T:
        max_attempts = int(self._config.model.max_retries) + 1
        base_prompt: list[dict[str, str]] = canonical_messages(messages)
        sent = base_prompt
        key = self._require_configured()
        retain = bool(self._config.model.retain_prompts)
        owns_client = self._client is None
        client = self._client if self._client is not None else self._build_client(key)
        try:
            for attempt in range(1, max_attempts + 1):
                reservation_id = self._reserve_usage(
                    task_id=task_id,
                    schema=schema,
                    attempt=attempt,
                    prompt=sent,
                    retain=retain,
                    budget=budget,
                )
                settled = False
                try:
                    started = monotonic()
                    try:
                        raw = await self._invoke(client, schema, sent)
                        content = _extract_content(raw)
                    except Exception as exc:
                        latency_ms = int((monotonic() - started) * 1000)
                        self._settle_usage(
                            reservation_id,
                            task_id=task_id,
                            schema=schema,
                            attempt=attempt,
                            status="error",
                            error_code="model_call_failed",
                            latency_ms=latency_ms,
                            prompt=sent,
                            retain=retain,
                        )
                        settled = True
                        detail = self._redact(str(exc), key)
                        if attempt >= max_attempts:
                            raise ModelCallError(
                                f"上游模型调用失败（已尝试 {attempt} 次）：{detail}"
                            ) from None
                        continue

                    prompt_tokens, completion_tokens, total_tokens = _extract_usage(raw)
                    request_id = str(getattr(raw, "id", "") or "") or f"req_{uuid.uuid4().hex}"
                    model_version = getattr(raw, "model", None) or None
                    try:
                        value = schema.model_validate(json.loads(content))
                    except Exception as exc:
                        latency_ms = int((monotonic() - started) * 1000)
                        cost_usd = estimate_cost_usd(prompt_tokens, completion_tokens, self._config)
                        self._settle_usage(
                            reservation_id,
                            task_id=task_id,
                            schema=schema,
                            attempt=attempt,
                            status="invalid",
                            error_code="model_output_invalid",
                            latency_ms=latency_ms,
                            prompt=sent,
                            retain=retain,
                            prompt_tokens=prompt_tokens,
                            completion_tokens=completion_tokens,
                            total_tokens=total_tokens,
                            request_id=request_id,
                            model_version=model_version,
                            response_json=content,
                            cost_usd=cost_usd,
                        )
                        settled = True
                        detail = _validation_detail(schema, exc)
                        if attempt >= max_attempts:
                            raise ModelOutputError(
                                f"结构化输出校验失败（修复重试耗尽，已尝试 {attempt} 次）：{detail}"
                            ) from None
                        sent = base_prompt + _repair_messages(schema, content, detail)
                        continue

                    latency_ms = int((monotonic() - started) * 1000)
                    cost_usd = estimate_cost_usd(prompt_tokens, completion_tokens, self._config)
                    self._settle_usage(
                        reservation_id,
                        task_id=task_id,
                        schema=schema,
                        attempt=attempt,
                        status="ok",
                        error_code=None,
                        latency_ms=latency_ms,
                        prompt=sent,
                        retain=retain,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                        request_id=request_id,
                        model_version=model_version,
                        response_json=content,
                        cost_usd=cost_usd,
                    )
                    settled = True
                    usage = ModelUsageSummary(
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                        cost_usd=cost_usd,
                        latency_ms=latency_ms,
                        model=self._config.model.model,
                        model_version=model_version,
                    )
                    set_last_completion(
                        CompletionResult(
                            request_id=request_id,
                            model=self._config.model.model,
                            model_version=model_version,
                            usage=usage,
                        )
                    )
                    return value
                finally:
                    if not settled and reservation_id is not None:
                        self._store.release(reservation_id)
        finally:
            if owns_client:
                closed = client.close()
                if inspect.isawaitable(closed):
                    await closed
        raise ModelOutputError("模型调用未产生任何尝试")  # pragma: no cover（max_retries ≥ 0）

    def close(self) -> None:
        self._store.close()

    # ---------------------------------------------------------------- 内部
    def _require_configured(self) -> str:
        base_url = (self._config.model.base_url or "").strip()
        model = (self._config.model.model or "").strip()
        if not base_url or not model:
            raise GatewayNotConfiguredError("未配置模型 base_url / model（config [model]）")
        key = self._resolve_key()
        if not key:
            raise GatewayNotConfiguredError(
                f"未解析到模型密钥（环境变量 {self._config.model.api_key_env} 或 keyring）"
            )
        return key

    def _resolve_key(self) -> str | None:
        try:
            value = self._resolver(self._config)
        except Exception:
            return None
        return value.strip() if value and value.strip() else None

    def _build_client(self, key: str) -> Any:
        from openai import AsyncOpenAI

        return AsyncOpenAI(
            api_key=key,
            base_url=(self._config.model.base_url or "").strip() or None,
            timeout=self._config.model.timeout_s,
            max_retries=0,
        )

    async def _invoke(self, client: Any, schema: type[Any], messages: list[dict[str, str]]) -> Any:
        request: dict[str, Any] = {
            "model": self._config.model.model,
            "messages": list(messages),
            "timeout": self._config.model.timeout_s,
            "max_tokens": self._config.model.max_output_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
            },
        }
        return await client.chat.completions.create(**request)

    def _redact(self, text: str, key: str | None) -> str:
        return redact_secrets(text, secret_candidates(self._config, key))

    def _usage_entry(
        self,
        *,
        task_id: str,
        schema: type[Any],
        attempt: int,
        status: str,
        error_code: str | None,
        latency_ms: int,
        prompt: list[dict[str, str]],
        retain: bool,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        request_id: str | None = None,
        model_version: str | None = None,
        response_json: str | None = None,
        cost_usd: float | None = None,
    ) -> UsageRecord:
        return UsageRecord(
            task_id=task_id,
            provider=self.provider,
            model=self._config.model.model,
            model_version=model_version,
            schema_name=schema.__name__,
            request_id=request_id,
            attempt=attempt,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=(
                cost_usd
                if cost_usd is not None
                else estimate_cost_usd(prompt_tokens, completion_tokens, self._config)
            ),
            latency_ms=latency_ms,
            status=status,
            error_code=error_code,
            prompt_hash=prompt_hash(prompt),
            prompt_json=canonical_prompt_json(prompt) if retain else None,
            response_json=response_json if retain else None,
        )

    def _reserve_usage(
        self,
        *,
        task_id: str,
        schema: type[Any],
        attempt: int,
        prompt: list[dict[str, str]],
        retain: bool,
        budget: BudgetConfig | None,
    ) -> int | None:
        if self._store is None:
            return None
        entry = self._usage_entry(
            task_id=task_id,
            schema=schema,
            attempt=attempt,
            status="reserved",
            error_code=None,
            latency_ms=0,
            prompt=prompt,
            retain=retain,
            cost_usd=estimate_reservation_cost_usd(prompt, self._config),
        )
        return self._store.reserve(entry, budget=budget, config=self._config, at=self._clock())

    def _settle_usage(
        self,
        reservation_id: int | None,
        *,
        task_id: str,
        schema: type[Any],
        attempt: int,
        status: str,
        error_code: str | None,
        latency_ms: int,
        prompt: list[dict[str, str]],
        retain: bool,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        request_id: str | None = None,
        model_version: str | None = None,
        response_json: str | None = None,
        cost_usd: float | None = None,
    ) -> None:
        if self._store is None or reservation_id is None:
            return
        entry = self._usage_entry(
            task_id=task_id,
            schema=schema,
            attempt=attempt,
            status=status,
            error_code=error_code,
            latency_ms=latency_ms,
            prompt=prompt,
            retain=retain,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            request_id=request_id,
            model_version=model_version,
            response_json=response_json,
            cost_usd=cost_usd,
        )
        self._store.settle(reservation_id, entry)


__all__ = ["OpenAICompatibleGateway"]
