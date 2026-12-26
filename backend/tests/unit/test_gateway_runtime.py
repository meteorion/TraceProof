"""T3-1 gateway runtime 单测：进程内单例 / 覆盖 / internal token / health / 密钥解析。

不联网：gateway 单例始终走 `FakeModelGateway`（或只读 health 字段），不构造真实客户端。
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest

from traceproof.config import load_config
from traceproof.gateway import runtime
from traceproof.gateway.fake import FakeModelGateway
from traceproof.gateway.secrets import (
    KEY_SOURCE_ENV,
    KEY_SOURCE_KEYRING,
    KEY_SOURCE_MISSING,
    redact_secrets,
    resolve_key_source,
    resolve_model_api_key,
)

SECRET = "sk-runtime-secret-abcdef0123456789"


@pytest.fixture(autouse=True)
def _reset_runtime() -> Iterator[None]:
    runtime.reset_gateway()
    runtime.set_internal_token(None)
    yield
    runtime.reset_gateway()
    runtime.set_internal_token(None)


def test_internal_token_prefers_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(runtime.INTERNAL_TOKEN_ENV, "env-token-0123456789")
    assert runtime.internal_token() == "env-token-0123456789"


def test_internal_token_generated_once_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(runtime.INTERNAL_TOKEN_ENV, raising=False)
    first = runtime.internal_token()
    assert len(first) >= 32
    assert runtime.internal_token() == first
    runtime.set_internal_token(None)
    monkeypatch.setenv(runtime.INTERNAL_TOKEN_ENV, "env-token-0123456789")
    assert runtime.internal_token() == "env-token-0123456789"


def test_gateway_runtime_singleton_with_fake_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(runtime.FAKE_GATEWAY_ENV, "1")
    first = runtime.gateway_runtime()
    assert isinstance(first, FakeModelGateway)
    assert runtime.gateway_runtime() is first
    explicit = load_config()
    assert runtime.gateway_runtime(explicit) is not first
    assert runtime.gateway_runtime(explicit) is runtime.gateway_runtime(explicit)


def test_set_gateway_overrides_and_reports_previous() -> None:
    fake = FakeModelGateway({"DecomposeOutput": {"items": []}})
    previous = runtime.set_gateway(fake)
    assert previous is None
    assert runtime.gateway_runtime() is fake
    other = FakeModelGateway()
    assert runtime.set_gateway(other) is fake
    assert runtime.gateway_runtime() is other


def test_health_reports_fake_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(runtime.FAKE_GATEWAY_ENV, "1")
    monkeypatch.setenv("TRACEPROOF_MODEL__BASE_URL", "")
    monkeypatch.setenv("TRACEPROOF_MODEL__MODEL", "")
    config = load_config()
    health = runtime.gateway_health(config)
    assert health["provider"] == "fake"
    assert health["configured"] is True
    assert health["base_url"] == "fake://in-process"
    assert set(health) == {"provider", "configured", "model", "base_url", "key_source"}


def test_health_not_configured_without_model_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(runtime.FAKE_GATEWAY_ENV, raising=False)
    monkeypatch.setenv("TRACEPROOF_MODEL__BASE_URL", "")
    monkeypatch.setenv("TRACEPROOF_MODEL__MODEL", "")
    config = load_config()
    health = runtime.gateway_health(config)
    assert health["provider"] == "openai_compatible"
    assert health["configured"] is False
    assert health["base_url"] == "" and health["model"] == ""


def test_health_never_contains_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACEPROOF_MODEL__BASE_URL", "")
    monkeypatch.setenv("TRACEPROOF_MODEL__MODEL", "")
    config = load_config()
    monkeypatch.setenv(config.model.api_key_env, SECRET)
    health = runtime.gateway_health(config)
    assert health["key_source"] == KEY_SOURCE_ENV
    assert SECRET not in json.dumps(health)


def test_resolve_model_api_key_prefers_env(monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_config()
    monkeypatch.setenv(config.model.api_key_env, SECRET)
    monkeypatch.setattr("keyring.get_password", lambda _service, _name: "keyring-should-not-win-123")
    assert resolve_model_api_key(config) == SECRET
    assert resolve_key_source(config) == KEY_SOURCE_ENV


def test_resolve_model_api_key_falls_back_to_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_config()
    monkeypatch.delenv(config.model.api_key_env, raising=False)
    calls: list[tuple[str, str]] = []

    def fake_get_password(service: str, name: str) -> str:
        calls.append((service, name))
        return "keyring-secret-0123456789"

    monkeypatch.setattr("keyring.get_password", fake_get_password)
    assert resolve_model_api_key(config) == "keyring-secret-0123456789"
    assert resolve_key_source(config) == KEY_SOURCE_KEYRING
    expected = (config.secrets.service_name, config.secrets.model_key_name)
    assert calls and all(call == expected for call in calls)  # 解析与 key_source 各查一次


def test_keyring_failure_is_safely_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_config()
    monkeypatch.delenv(config.model.api_key_env, raising=False)

    def boom(_service: str, _name: str) -> str:
        raise RuntimeError("keychain backend unavailable")

    monkeypatch.setattr("keyring.get_password", boom)
    assert resolve_model_api_key(config) is None
    assert resolve_key_source(config) == KEY_SOURCE_MISSING


def test_redact_secrets_masks_only_long_values() -> None:
    assert redact_secrets(f"auth failed for key {SECRET}", [SECRET]) == "auth failed for key ***"
    assert redact_secrets("nothing to hide", ["short"]) == "nothing to hide"
    assert redact_secrets("no secret here", [None]) == "no secret here"
