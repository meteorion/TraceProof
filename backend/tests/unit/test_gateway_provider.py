"""T3-1 OpenAI 兼容 provider 单测：结构化输出 / 修复重试 / 调用重试 / 记账 / 预算 / 脱敏。

全程不联网：注入 stub client（`openai` client 的替身），不建立任何真实连接。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from traceproof.config import AppConfig, BudgetConfig, ModelConfig, StorageConfig
from traceproof.core.contracts.ms3 import ModelMessage
from traceproof.db.models import ModelUsageRow
from traceproof.gateway.contracts import (
    BudgetExceeded,
    GatewayNotConfiguredError,
    ModelCallError,
    ModelOutputError,
)
from traceproof.gateway.provider import OpenAICompatibleGateway
from traceproof.gateway.usage import (
    CompletionResult,
    UsageRecord,
    UsageStore,
    begin_capture,
    finish_capture,
    prompt_hash,
)

TASK_ID = "TASK-261226-001"
SECRET = "sk-unit-test-secret-1234567890"
API_KEY_ENV = "TRACEPROOF_UNIT_KEY"
BASE_URL = "https://unit.example.invalid/v1"


class DemoOutput(BaseModel):
    """结构化输出测试用 schema。"""

    name: str
    score: int


def make_config(
    tmp_path: Path,
    *,
    max_retries: int = 2,
    retain_prompts: bool = False,
    base_url: str = BASE_URL,
    model: str = "tx-unit",
    task_usd: float = 1.0,
    day_usd: float = 10.0,
) -> AppConfig:
    return AppConfig(
        model=ModelConfig(
            base_url=base_url,
            model=model,
            api_key_env=API_KEY_ENV,
            max_retries=max_retries,
            retain_prompts=retain_prompts,
        ),
        budget=BudgetConfig(task_usd=task_usd, day_usd=day_usd),
        storage=StorageConfig(db_path=str(tmp_path / "usage.db")),
    )


def prompt(text: str = "PRD 正文：用户要能登录并看到错误提示") -> list[ModelMessage]:
    return [
        ModelMessage(role="system", content="你是测试分析师，请输出结构化 JSON"),
        ModelMessage(role="user", content=text),
    ]


class StubCompletions:
    """`chat.completions` 替身：按脚本返回 / 抛异常，并记录每次请求参数。"""

    def __init__(self, responses: list[Any]) -> None:
        self._responses = responses
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        index = min(len(self.calls) - 1, len(self._responses) - 1)
        item = self._responses[index]
        if isinstance(item, BaseException):
            raise item
        return item


class StubClient:
    def __init__(self, responses: list[Any]) -> None:
        self.completions = StubCompletions(responses)
        self.chat = SimpleNamespace(completions=self.completions)

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.completions.calls


def stub_response(
    content: str,
    *,
    request_id: str = "req_unit_1",
    model: str = "tx-unit-2026-01-01",
    prompt_tokens: int = 1000,
    completion_tokens: int = 500,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=request_id,
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


async def _call(
    gateway: OpenAICompatibleGateway, messages: list[ModelMessage], *, capture: bool
) -> tuple[Any, CompletionResult | None]:
    token = begin_capture() if capture else None
    value = await gateway.complete(TASK_ID, DemoOutput, messages, None)
    return value, finish_capture(token) if capture else None


def run(gateway: OpenAICompatibleGateway) -> Any:
    """同步执行一次 complete（成功路径）。"""
    return asyncio.run(_call(gateway, prompt(), capture=False))[0]


def run_capture(gateway: OpenAICompatibleGateway) -> tuple[Any, CompletionResult | None]:
    """同步执行一次 complete，并返回本次调用的 request_id / usage 元数据。"""
    return asyncio.run(_call(gateway, prompt(), capture=True))


def usage_rows(config: AppConfig) -> list[ModelUsageRow]:
    store = UsageStore.from_config(config)
    try:
        with Session(store.engine, expire_on_commit=False) as session:
            return list(session.scalars(select(ModelUsageRow).order_by(ModelUsageRow.id)))
    finally:
        store.close()


def seed_usage(config: AppConfig, *, task_id: str = TASK_ID, cost_usd: float) -> None:
    store = UsageStore.from_config(config)
    try:
        store.record(
            UsageRecord(
                task_id=task_id,
                provider="openai_compatible",
                model="tx-unit",
                cost_usd=cost_usd,
                status="ok",
            )
        )
    finally:
        store.close()


def test_structured_output_success_records_usage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    config = make_config(tmp_path)
    client = StubClient([stub_response('{"name": "login", "score": 7}')])
    gateway = OpenAICompatibleGateway(config, client=client)
    try:
        value, captured = run_capture(gateway)
    finally:
        gateway.close()

    assert isinstance(value, DemoOutput)
    assert value.name == "login" and value.score == 7
    sent = client.calls[0]
    assert sent["model"] == "tx-unit"
    assert sent["response_format"]["type"] == "json_schema"
    assert sent["response_format"]["json_schema"]["name"] == "DemoOutput"
    assert sent["messages"][0]["role"] == "system" and sent["messages"][1]["role"] == "user"

    assert captured is not None
    assert captured.request_id == "req_unit_1"
    assert captured.model == "tx-unit" and captured.model_version == "tx-unit-2026-01-01"
    assert captured.usage.total_tokens == 1500
    assert captured.usage.cost_usd == pytest.approx((1000 * 0.15 + 500 * 0.60) / 1_000_000)

    rows = usage_rows(config)
    assert len(rows) == 1
    row = rows[0]
    assert (row.task_id, row.schema_name, row.attempt, row.status) == (TASK_ID, "DemoOutput", 1, "ok")
    assert row.provider == "openai_compatible" and row.model == "tx-unit"
    assert row.model_version == "tx-unit-2026-01-01" and row.request_id == "req_unit_1"
    assert (row.prompt_tokens, row.completion_tokens, row.total_tokens) == (1000, 500, 1500)
    assert row.error_code is None
    assert row.latency_ms >= 0
    assert row.prompt_hash == prompt_hash(prompt())
    assert row.prompt_json is None and row.response_json is None  # retain_prompts=false：只存 hash


def test_repair_retry_then_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    config = make_config(tmp_path, max_retries=2)
    client = StubClient(
        [
            stub_response("这不是 JSON"),
            stub_response('{"name": "ok", "score": 1}', request_id="req_unit_2"),
        ]
    )
    gateway = OpenAICompatibleGateway(config, client=client)
    try:
        value = run(gateway)
    finally:
        gateway.close()

    assert value.name == "ok"
    assert len(client.calls) == 2
    second = client.calls[1]["messages"]
    assert len(second) == 4
    assert second[-2]["role"] == "assistant" and second[-1]["role"] == "user"
    assert "DemoOutput" in second[-1]["content"]

    rows = usage_rows(config)
    assert [row.status for row in rows] == ["invalid", "ok"]
    assert rows[0].error_code == "model_output_invalid" and rows[0].attempt == 1
    assert rows[1].attempt == 2 and rows[1].request_id == "req_unit_2"


def test_repair_retries_exhausted_raises_model_output_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    config = make_config(tmp_path, max_retries=2)
    client = StubClient([stub_response("依然不是 JSON")])
    gateway = OpenAICompatibleGateway(config, client=client)
    try:
        with pytest.raises(ModelOutputError) as info:
            run(gateway)
    finally:
        gateway.close()

    assert len(client.calls) == 3  # 1 次原始 + 2 次修复重试
    assert info.value.code == "model_output_invalid" and info.value.status_code == 502
    rows = usage_rows(config)
    assert [row.status for row in rows] == ["invalid", "invalid", "invalid"]
    assert [row.error_code for row in rows] == ["model_output_invalid"] * 3
    assert all(row.cost_usd > 0 for row in rows)  # 无效输出也真实消耗了上游 token，照记成本


def test_upstream_status_error_retries_then_model_call_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    config = make_config(tmp_path, max_retries=1)
    upstream = openai.APIStatusError(
        f"upstream 502 for key {SECRET}",
        response=httpx.Response(502, request=httpx.Request("POST", f"{BASE_URL}/chat/completions")),
        body=None,
    )
    client = StubClient([upstream, upstream])
    gateway = OpenAICompatibleGateway(config, client=client)
    try:
        with pytest.raises(ModelCallError) as info:
            run(gateway)
    finally:
        gateway.close()

    assert len(client.calls) == 2  # 上游失败也按 max_retries 重试
    assert info.value.code == "model_call_failed" and info.value.status_code == 502
    assert SECRET not in str(info.value)
    assert client.calls[1]["messages"] == client.calls[0]["messages"]  # 调用重试不带修复提示
    rows = usage_rows(config)
    assert [row.status for row in rows] == ["error", "error"]
    assert [row.error_code for row in rows] == ["model_call_failed", "model_call_failed"]
    assert [row.attempt for row in rows] == [1, 2]


def test_upstream_timeout_raises_model_call_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    config = make_config(tmp_path, max_retries=0)
    timeout = openai.APITimeoutError(request=httpx.Request("POST", f"{BASE_URL}/chat/completions"))
    client = StubClient([timeout])
    gateway = OpenAICompatibleGateway(config, client=client)
    try:
        with pytest.raises(ModelCallError) as info:
            run(gateway)
    finally:
        gateway.close()

    assert len(client.calls) == 1
    assert info.value.code == "model_call_failed" and info.value.status_code == 502
    assert SECRET not in str(info.value)
    rows = usage_rows(config)
    assert len(rows) == 1
    assert rows[0].status == "error" and rows[0].error_code == "model_call_failed"
    assert rows[0].attempt == 1 and rows[0].prompt_tokens == 0


def test_task_budget_exceeded_blocks_upstream_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    config = make_config(tmp_path, task_usd=0.5, day_usd=10.0)
    seed_usage(config, cost_usd=0.6)
    client = StubClient([stub_response('{"name": "x", "score": 1}')])
    gateway = OpenAICompatibleGateway(config, client=client)
    try:
        with pytest.raises(BudgetExceeded) as info:
            run(gateway)
    finally:
        gateway.close()

    assert client.calls == []  # 触顶：不发起上游调用
    assert info.value.code == "budget_exceeded" and info.value.status_code == 409
    assert info.value.details["task_id"] == TASK_ID
    assert info.value.details["limit_type"] == "task"
    assert info.value.details["spent_usd"] == pytest.approx(0.6)
    assert info.value.details["limit_usd"] == pytest.approx(0.5)
    assert len(usage_rows(config)) == 1  # 只有种下的那条，没有新记账


def test_day_budget_exceeded_blocks_upstream(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    config = make_config(tmp_path, task_usd=0.05, day_usd=0.05)
    seed_usage(config, task_id="TASK-261226-999", cost_usd=0.06)
    client = StubClient([stub_response('{"name": "x", "score": 1}')])
    gateway = OpenAICompatibleGateway(config, client=client)
    try:
        with pytest.raises(BudgetExceeded) as info:
            run(gateway)
    finally:
        gateway.close()

    assert client.calls == []
    assert info.value.details["limit_type"] == "day"
    assert info.value.details["task_id"] == TASK_ID
    assert info.value.details["limit_usd"] == pytest.approx(0.05)


def test_caller_budget_tightens_task_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    config = make_config(tmp_path, task_usd=1.0, day_usd=10.0)
    seed_usage(config, cost_usd=0.02)
    client = StubClient([stub_response('{"name": "x", "score": 1}')])
    gateway = OpenAICompatibleGateway(config, client=client)
    caller_budget = BudgetConfig(task_usd=0.01, day_usd=10.0)
    try:
        with pytest.raises(BudgetExceeded) as info:
            asyncio.run(gateway.complete(TASK_ID, DemoOutput, prompt(), caller_budget))
    finally:
        gateway.close()

    assert client.calls == []
    assert info.value.details["limit_usd"] == pytest.approx(0.01)


def test_retain_prompts_true_stores_prompt_and_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    config = make_config(tmp_path, retain_prompts=True)
    content = '{"name": "retained", "score": 3}'
    client = StubClient([stub_response(content)])
    gateway = OpenAICompatibleGateway(config, client=client)
    try:
        value = run(gateway)
    finally:
        gateway.close()

    assert value.name == "retained"
    row = usage_rows(config)[0]
    assert row.prompt_json is not None and "你是测试分析师" in row.prompt_json
    assert row.response_json == content
    assert row.prompt_hash == prompt_hash(prompt())


def test_not_configured_without_base_url_or_model(tmp_path: Path) -> None:
    config = make_config(tmp_path, base_url="", model="")
    gateway = OpenAICompatibleGateway(config, client=StubClient([]))
    try:
        with pytest.raises(GatewayNotConfiguredError) as info:
            run(gateway)
    finally:
        gateway.close()

    assert info.value.code == "model_not_configured" and info.value.status_code == 503
    assert usage_rows(config) == []


def test_not_configured_without_key(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    gateway = OpenAICompatibleGateway(config, client=StubClient([]), resolver=lambda _config: None)
    try:
        with pytest.raises(GatewayNotConfiguredError) as info:
            run(gateway)
    finally:
        gateway.close()

    assert info.value.code == "model_not_configured" and info.value.status_code == 503
    assert API_KEY_ENV in str(info.value)  # 只提示环境变量名，不提示密钥
    assert usage_rows(config) == []


def test_secret_never_leaks_to_error_or_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    config = make_config(tmp_path, max_retries=0, retain_prompts=True)
    client = StubClient([RuntimeError(f"auth failed for key {SECRET}")])
    gateway = OpenAICompatibleGateway(config, client=client)
    try:
        with pytest.raises(ModelCallError) as info:
            run(gateway)
    finally:
        gateway.close()

    assert SECRET not in str(info.value)
    assert SECRET not in repr(info.value.details)
    rows = usage_rows(config)
    assert len(rows) == 1 and rows[0].status == "error"
    persisted = json.dumps(
        [[row.prompt_json, row.response_json, row.error_code, row.prompt_hash] for row in rows],
        ensure_ascii=False,
    )
    assert SECRET not in persisted
