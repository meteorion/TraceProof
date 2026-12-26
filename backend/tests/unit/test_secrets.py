"""密钥保险箱单元测试（T3-2）。

keychain 全程使用内存假后端 / monkeypatch 替换 `traceproof.core.secrets.keyring`，
测试绝不接触真实 keychain，也绝不把真实凭据写进任何文件。
"""

from __future__ import annotations

import logging

import keyring
import pytest

from traceproof.core.secrets import (
    REDACTED,
    KeyringVault,
    SecretStoreError,
    delete_secret,
    get_secret,
    redact,
    secret_ref_for,
    set_secret,
)
from traceproof.orchestrator.errors import OrchestrationError

SECRET_VALUE = "sk-live-DO-NOT-LEAK-0001"


class RecordingKeyring:
    """内存 keyring 后端；删除缺失条目时按真实 keyring 语义抛 PasswordDeleteError。"""

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], str] = {}
        self.set_calls: list[tuple[str, str]] = []
        self.deleted: list[tuple[str, str]] = []

    def set_password(self, service: str, key: str, secret: str) -> None:
        self.entries[(service, key)] = secret
        self.set_calls.append((service, key))

    def get_password(self, service: str, key: str) -> str | None:
        return self.entries.get((service, key))

    def delete_password(self, service: str, key: str) -> None:
        self.deleted.append((service, key))
        if self.entries.pop((service, key), None) is None:
            raise keyring.errors.PasswordDeleteError(key)


class FailingKeyring:
    """所有操作都失败的后端，用于验证 secret_store_failed 映射。"""

    def __init__(self, error: type[Exception] = RuntimeError) -> None:
        self.error = error

    def _boom(self, *args: object) -> None:
        raise self.error("keyring backend unavailable")

    set_password = _boom
    get_password = _boom
    delete_password = _boom


class RecordingHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(f"{record.name}: {record.getMessage()}")


@pytest.fixture
def secret_logs():
    handler = RecordingHandler()
    logger = logging.getLogger("traceproof.secrets")
    previous_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)


def test_roundtrip_with_injected_backend() -> None:
    fake = RecordingKeyring()
    vault = KeyringVault("traceproof-test", keyring_module=fake)
    assert vault.provider == "keyring"
    ref = vault.set_secret("demo/crd-000001", SECRET_VALUE)
    assert ref == "keyring:traceproof-test:demo/crd-000001"
    assert fake.entries[("traceproof-test", "demo/crd-000001")] == SECRET_VALUE
    assert vault.get_secret("demo/crd-000001") == SECRET_VALUE
    assert vault.delete_secret("demo/crd-000001") is True
    assert vault.get_secret("demo/crd-000001") is None
    assert fake.deleted == [("traceproof-test", "demo/crd-000001")]


def test_delete_missing_entry_returns_false() -> None:
    fake = RecordingKeyring()
    vault = KeyringVault("traceproof-test", keyring_module=fake)
    assert vault.delete_secret("missing") is False


def test_set_failure_maps_to_secret_store_failed() -> None:
    vault = KeyringVault("traceproof-test", keyring_module=FailingKeyring())
    with pytest.raises(SecretStoreError) as info:
        vault.set_secret("demo/crd-000001", SECRET_VALUE)
    assert info.value.code == "secret_store_failed"
    assert info.value.status_code == 500
    assert isinstance(info.value, OrchestrationError)
    assert info.value.details["error"] == "RuntimeError"


def test_get_failure_maps_to_secret_store_failed() -> None:
    vault = KeyringVault("traceproof-test", keyring_module=FailingKeyring())
    with pytest.raises(SecretStoreError) as info:
        vault.get_secret("demo/crd-000001")
    assert info.value.code == "secret_store_failed"
    assert info.value.status_code == 500


def test_delete_failure_maps_to_secret_store_failed() -> None:
    vault = KeyringVault("traceproof-test", keyring_module=FailingKeyring())
    with pytest.raises(SecretStoreError):
        vault.delete_secret("demo/crd-000001")


def test_empty_service_name_is_rejected() -> None:
    with pytest.raises(ValueError):
        KeyringVault("")


def test_success_logs_never_contain_secret(secret_logs: RecordingHandler) -> None:
    vault = KeyringVault("traceproof-test", keyring_module=RecordingKeyring())
    vault.set_secret("demo/crd-000001", SECRET_VALUE)
    vault.get_secret("demo/crd-000001")
    vault.delete_secret("demo/crd-000001")
    assert secret_logs.messages, "应产生日志（否则本断言无意义）"
    assert all(SECRET_VALUE not in message for message in secret_logs.messages)
    assert any("demo/crd-000001" in message for message in secret_logs.messages)


def test_failure_logs_never_contain_secret(secret_logs: RecordingHandler) -> None:
    vault = KeyringVault("traceproof-test", keyring_module=FailingKeyring())
    with pytest.raises(SecretStoreError):
        vault.set_secret("demo/crd-000001", SECRET_VALUE)
    assert secret_logs.messages, "失败路径也应留日志（不打印 secret）"
    assert all(SECRET_VALUE not in message for message in secret_logs.messages)


def test_module_level_helpers_with_monkeypatched_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = RecordingKeyring()
    monkeypatch.setattr("traceproof.core.secrets.keyring", fake)
    ref = set_secret("traceproof-test", "demo/crd-000009", SECRET_VALUE)
    assert ref == "keyring:traceproof-test:demo/crd-000009"
    assert get_secret("traceproof-test", "demo/crd-000009") == SECRET_VALUE
    assert delete_secret("traceproof-test", "demo/crd-000009") is True
    assert get_secret("traceproof-test", "demo/crd-000009") is None


def test_secret_ref_shape_and_redact() -> None:
    assert secret_ref_for("traceproof", "demo/crd-000001") == "keyring:traceproof:demo/crd-000001"
    assert redact(SECRET_VALUE) == REDACTED
    assert redact(None) == ""
