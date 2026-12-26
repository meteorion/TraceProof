"""T3-1 internal 路由契约测试（§6.3）：token 校验 / schema 白名单 / messages 校验 / health。

不联网：POST 走 `FakeModelGateway`；未配置场景靠空 base_url/model 触发 503，也不发起真实调用。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from traceproof.config import load_config
from traceproof.gateway import runtime
from traceproof.gateway.contracts import BudgetExceeded, ModelOutputError
from traceproof.gateway.fake import FakeModelGateway

TOKEN = "unit-internal-token-0123456789"
TASK_ID = "TASK-261226-001"
SECRET = "sk-contract-secret-0123456789"
PROMPT = "PRD：用户要能登录并看到错误提示"


@pytest.fixture(autouse=True)
def _clean_gateway_state() -> Iterator[None]:
    runtime.reset_gateway()
    runtime.set_internal_token(None)
    yield
    runtime.reset_gateway()
    runtime.set_internal_token(None)


def install_fake(responses: Any = None, *, error: Exception | None = None) -> FakeModelGateway:
    config = load_config()
    gateway = FakeModelGateway.from_config(config, responses=responses, error=error)
    runtime.set_gateway(gateway, config)
    return gateway


def auth_headers(monkeypatch: pytest.MonkeyPatch, token: str = TOKEN) -> dict[str, str]:
    monkeypatch.setenv(runtime.INTERNAL_TOKEN_ENV, token)
    runtime.set_internal_token(None)
    return {runtime.INTERNAL_TOKEN_HEADER: token}


def make_body(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "task_id": TASK_ID,
        "schema_name": "DecomposeOutput",
        "messages": [{"role": "user", "content": PROMPT}],
    }
    payload.update(overrides)
    return payload


def post_model(client: TestClient, headers: dict[str, str], payload: dict[str, Any] | None = None) -> Any:
    return client.post("/api/internal/model", json=payload or make_body(), headers=headers)


def test_model_returns_structured_output_and_calls_gateway(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = install_fake({"DecomposeOutput": {"items": [{"title": "登录"}]}})
    response = post_model(api_client, auth_headers(monkeypatch))
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["data"] == {"items": [{"title": "登录"}]}
    assert payload["request_id"].startswith("req_")
    assert payload["model"] == "fake"
    assert payload["usage"]["latency_ms"] >= 0
    assert gateway.calls[0].task_id == TASK_ID
    assert gateway.calls[0].schema_name == "DecomposeOutput"
    assert gateway.calls[0].messages[0].content.startswith("PRD")


def test_caller_budget_is_forwarded(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_config()
    gateway = install_fake({"DecomposeOutput": {"items": []}})
    response = post_model(api_client, auth_headers(monkeypatch), make_body(budget_usd=0.02))
    assert response.status_code == 200, response.text
    budget = gateway.calls[0].budget
    assert budget is not None
    assert budget.task_usd == pytest.approx(0.02)
    assert budget.day_usd == pytest.approx(config.budget.day_usd)


def test_caller_budget_cannot_raise_day_limit(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config()
    gateway = install_fake({"DecomposeOutput": {"items": []}})
    # contract 的 budget_usd 上界为 1000；即便取最大值也绝不能抬高单日上限。
    response = post_model(api_client, auth_headers(monkeypatch), make_body(budget_usd=1000))
    assert response.status_code == 200, response.text
    budget = gateway.calls[0].budget
    assert budget is not None
    assert budget.task_usd == pytest.approx(1000)
    assert budget.day_usd == pytest.approx(config.budget.day_usd)


def test_spec_draft_schema_is_whitelisted(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake({"SpecDraftOutput": {"title": "spec"}})
    payload = post_model(api_client, auth_headers(monkeypatch), make_body(schema_name="SpecDraftOutput"))
    assert payload.status_code == 200, payload.text
    assert payload.json()["data"] == {"title": "spec"}


def test_missing_token_is_401_without_calling_gateway(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = install_fake({"DecomposeOutput": {"items": []}})
    response = api_client.post("/api/internal/model", json=make_body())
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_input"
    assert gateway.calls == []


def test_wrong_token_is_403(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    gateway = install_fake({"DecomposeOutput": {"items": []}})
    response = api_client.post(
        "/api/internal/model",
        json=make_body(),
        headers={runtime.INTERNAL_TOKEN_HEADER: "wrong-token-value"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "invalid_input"
    assert gateway.calls == []
    assert TOKEN not in response.text


def test_unknown_schema_is_422_invalid_input(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake({"DecomposeOutput": {"items": []}})
    response = post_model(api_client, auth_headers(monkeypatch), make_body(schema_name="UnknownOutput"))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"
    assert "UnknownOutput" in response.json()["error"]["message"]


def test_empty_messages_is_422_validation_error(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = post_model(api_client, auth_headers(monkeypatch), make_body(messages=[]))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_blank_content_is_422_validation_error(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = make_body(messages=[{"role": "user", "content": ""}])
    response = post_model(api_client, auth_headers(monkeypatch), payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_short_total_content_is_422_invalid_input(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = make_body(messages=[{"role": "user", "content": "hi"}])
    response = post_model(api_client, auth_headers(monkeypatch), payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_bad_task_id_is_422_validation_error(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    response = post_model(api_client, auth_headers(monkeypatch), make_body(task_id="T1"))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_invalid_gateway_output_is_502(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake({"DecomposeOutput": "这不是 JSON 对象"})
    response = post_model(api_client, auth_headers(monkeypatch))
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "model_output_invalid"


def test_gateway_output_error_is_502(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake(error=ModelOutputError("模型输出无法解析"))
    response = post_model(api_client, auth_headers(monkeypatch))
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "model_output_invalid"


def test_budget_exceeded_is_409(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake(error=BudgetExceeded(task_id=TASK_ID, limit_type="task", spent_usd=1.0, limit_usd=1.0))
    response = post_model(api_client, auth_headers(monkeypatch))
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "budget_exceeded"
    assert error["details"]["limit_type"] == "task"
    assert error["details"]["limit_usd"] == pytest.approx(1.0)


def test_unconfigured_gateway_is_503(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACEPROOF_MODEL__BASE_URL", "")
    monkeypatch.setenv("TRACEPROOF_MODEL__MODEL", "")
    config = load_config()
    monkeypatch.delenv(config.model.api_key_env, raising=False)
    response = post_model(api_client, auth_headers(monkeypatch))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_not_configured"
    assert "base_url" in response.json()["error"]["message"]
    assert config.model.api_key_env not in response.text  # 不出现密钥相关值


def test_missing_key_is_503_without_upstream_call(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # base_url/model 齐全但解析不到 key：503 先于任何客户端构建 / 网络调用。
    monkeypatch.setenv("TRACEPROOF_MODEL__BASE_URL", "https://unit.example.invalid/v1")
    monkeypatch.setenv("TRACEPROOF_MODEL__MODEL", "tx-unit")
    config = load_config()
    monkeypatch.delenv(config.model.api_key_env, raising=False)
    monkeypatch.setattr("keyring.get_password", lambda _service, _name: None)
    response = post_model(api_client, auth_headers(monkeypatch))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_not_configured"
    assert config.model.api_key_env in response.json()["error"]["message"]  # 只提示变量名


def test_health_shape_without_secret(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACEPROOF_MODEL__BASE_URL", "")
    monkeypatch.setenv("TRACEPROOF_MODEL__MODEL", "")
    config = load_config()
    monkeypatch.setenv(config.model.api_key_env, SECRET)
    response = api_client.get("/api/internal/model/health")
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"provider", "configured", "model", "base_url", "key_source"}
    assert payload["key_source"] == "env"
    assert payload["configured"] is False
    assert SECRET not in response.text


def test_health_with_fake_provider(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(runtime.FAKE_GATEWAY_ENV, "1")
    monkeypatch.setenv("TRACEPROOF_MODEL__BASE_URL", "")
    monkeypatch.setenv("TRACEPROOF_MODEL__MODEL", "")
    runtime.reset_gateway()
    response = api_client.get("/api/internal/model/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["provider"] == "fake"
    assert payload["configured"] is True
    assert payload["base_url"] == "fake://in-process"
