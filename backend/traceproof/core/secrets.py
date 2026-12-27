"""密钥保险箱：OS keychain（`keyring`）封装（T3-2 / G3-2）。

硬约束（`docs/contracts/ms3-api-contract.md` §0 / §1.1）：

- `secret` 只在创建请求里出现一次：写入 OS keychain 后，SQLite 只保存引用字符串
  （形如 `keyring:<service_name>:<key>`），**永不**回写明文；
- keychain 不可用 / 读写失败抛 `SecretStoreError`（错误码 `secret_store_failed`，
  HTTP 500），**不得**回退为明文落库；
- 日志只记录 `service` / `key` / 异常类型，绝不打印 secret 值本身；
- `get_secret` 供 T3-1 ModelGateway / 工具层读取（HTTP API 层只写不读回）。

测试友好：`KeyringVault(service_name, keyring_module=fake)` 可注入假后端；
也可 `monkeypatch.setattr("traceproof.core.secrets.keyring", fake)`（构造时按模块全局解析）。
"""

from __future__ import annotations

from typing import Any, Protocol

import keyring

from traceproof.logging import get_logger
from traceproof.orchestrator.errors import OrchestrationError

logger = get_logger("secrets")

SECRET_STORE_PROVIDER = "keyring"
DEFAULT_SERVICE_NAME = "traceproof"
REDACTED = "[REDACTED]"

# 删除时后端以这些异常表示“条目本来就不存在”（尽力而为删除按 False 处理）。
_MISSING_ENTRY_ERRORS: tuple[type[Exception], ...] = (keyring.errors.PasswordDeleteError,)


class SecretStoreError(OrchestrationError):
    """OS keychain 不可用 / 读写失败（映射错误信封 `secret_store_failed` / HTTP 500）。"""

    code = "secret_store_failed"
    status_code = 500


class SecretReader(Protocol):
    """供 ModelGateway / 工具层注入的最小密钥读取接口（T3-1 依赖此形状）。"""

    def get_secret(self, key: str) -> str | None:  # pragma: no cover - 协议声明
        ...


def secret_ref_for(service_name: str, key: str) -> str:
    """`secret_ref` 统一形状：`keyring:<service_name>:<key>`。"""
    return f"{SECRET_STORE_PROVIDER}:{service_name}:{key}"


def redact(value: str | None) -> str:
    """日志脱敏：任何 secret 值到了日志位置都替换成固定掩码。"""
    return REDACTED if value else ""


class KeyringVault:
    """`keyring` 后端的最小封装（`service_name` 注入，便于测试与多环境隔离）。"""

    def __init__(self, service_name: str = DEFAULT_SERVICE_NAME, *, keyring_module: Any = None) -> None:
        if not service_name:
            raise ValueError("service_name 不能为空")
        self.service_name = service_name
        self._keyring: Any = keyring if keyring_module is None else keyring_module

    @property
    def provider(self) -> str:
        return SECRET_STORE_PROVIDER

    def secret_ref(self, key: str) -> str:
        return secret_ref_for(self.service_name, key)

    def set_secret(self, key: str, secret: str) -> str:
        """写入 keychain 并返回 `secret_ref`；失败抛 `SecretStoreError`（绝不落明文）。"""
        try:
            self._keyring.set_password(self.service_name, key, secret)
        except Exception as exc:  # 任何后端异常都映射为 secret_store_failed
            logger.warning(
                "secrets.set_failed service=%s key=%s error=%s",
                self.service_name,
                key,
                type(exc).__name__,
            )
            raise SecretStoreError(
                "OS 密钥保险箱写入失败",
                details={"service": self.service_name, "key": key, "error": type(exc).__name__},
            ) from exc
        logger.info("secrets.stored service=%s key=%s", self.service_name, key)
        return self.secret_ref(key)

    def get_secret(self, key: str) -> str | None:
        """读取 secret（`None` 表示条目不存在）；后端故障抛 `SecretStoreError`。"""
        try:
            value = self._keyring.get_password(self.service_name, key)
        except Exception as exc:  # 任何后端异常都映射为 secret_store_failed
            logger.warning(
                "secrets.get_failed service=%s key=%s error=%s",
                self.service_name,
                key,
                type(exc).__name__,
            )
            raise SecretStoreError(
                "OS 密钥保险箱读取失败",
                details={"service": self.service_name, "key": key, "error": type(exc).__name__},
            ) from exc
        logger.info("secrets.read service=%s key=%s found=%s", self.service_name, key, value is not None)
        return value

    def delete_secret(self, key: str) -> bool:
        """尽力删除 keychain 条目；条目不存在返回 `False`，后端故障抛 `SecretStoreError`。"""
        try:
            self._keyring.delete_password(self.service_name, key)
        except _MISSING_ENTRY_ERRORS:
            logger.info("secrets.delete_missing service=%s key=%s", self.service_name, key)
            return False
        except Exception as exc:  # 任何后端异常都映射为 secret_store_failed
            logger.warning(
                "secrets.delete_failed service=%s key=%s error=%s",
                self.service_name,
                key,
                type(exc).__name__,
            )
            raise SecretStoreError(
                "OS 密钥保险箱删除失败",
                details={"service": self.service_name, "key": key, "error": type(exc).__name__},
            ) from exc
        logger.info("secrets.deleted service=%s key=%s", self.service_name, key)
        return True


def set_secret(service_name: str, key: str, secret: str) -> str:
    """模块级入口：写入指定 service 的 keychain 条目，返回 `secret_ref`。"""
    return KeyringVault(service_name).set_secret(key, secret)


def get_secret(service_name: str, key: str) -> str | None:
    """模块级入口：读取指定 service 的 keychain 条目（供 gateway / 工具层使用）。"""
    return KeyringVault(service_name).get_secret(key)


def delete_secret(service_name: str, key: str) -> bool:
    """模块级入口：尽力删除指定 service 的 keychain 条目。"""
    return KeyringVault(service_name).delete_secret(key)


__all__ = [
    "DEFAULT_SERVICE_NAME",
    "KeyringVault",
    "REDACTED",
    "SECRET_STORE_PROVIDER",
    "SecretReader",
    "SecretStoreError",
    "delete_secret",
    "get_secret",
    "redact",
    "secret_ref_for",
    "set_secret",
]
