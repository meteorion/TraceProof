"""模型密钥解析（T3-1 提供接口，T3-2 后续接 OS keyring）。

优先级：环境变量 `config.model.api_key_env` → keyring
`keyring.get_password(config.secrets.service_name, config.secrets.model_key_name)`。

约束：密钥永不写入日志 / DB / 异常消息 / 响应；keyring 不可用时安全降级为 `None`，
由调用方抛 `GatewayNotConfiguredError`（503）。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence

from traceproof.config import AppConfig

KeySource = str  # "env" | "keyring" | "missing"

KEY_SOURCE_ENV = "env"
KEY_SOURCE_KEYRING = "keyring"
KEY_SOURCE_MISSING = "missing"


def _env_key(config: AppConfig) -> str | None:
    raw = os.environ.get(config.model.api_key_env, "")
    value = raw.strip()
    return value or None


def _keyring_key(config: AppConfig) -> str | None:
    try:
        import keyring
    except Exception:  # keyring 缺失 / 导入失败
        return None
    try:
        secret = keyring.get_password(config.secrets.service_name, config.secrets.model_key_name)
    except Exception:  # OS keychain 不可用 / 后端异常
        return None
    if secret is None:
        return None
    value = secret.strip()
    return value or None


def resolve_model_api_key(config: AppConfig) -> str | None:
    """解析模型 API key：先环境变量，再 keyring；任何异常都安全返回 `None`。"""
    return _env_key(config) or _keyring_key(config)


def resolve_key_source(config: AppConfig) -> KeySource:
    """密钥来源：`env` / `keyring` / `missing`（不含密钥本体）。"""
    if _env_key(config) is not None:
        return KEY_SOURCE_ENV
    if _keyring_key(config) is not None:
        return KEY_SOURCE_KEYRING
    return KEY_SOURCE_MISSING


def redact_secrets(text: str, secrets: Sequence[str | None]) -> str:
    """把文本中出现的密钥替换为 `***`（用于异常消息与日志前的最后一道防线）。"""
    redacted = text
    for secret in secrets:
        if secret and len(secret) >= 8 and secret in redacted:
            redacted = redacted.replace(secret, "***")
    return redacted


def secret_candidates(config: AppConfig, resolved: str | None) -> list[str]:
    """可能出现在上游错误文本里的密钥候选（环境变量值 + 已解析 key）。"""
    candidates: list[str | None] = [resolved, _env_key(config)]
    values: list[str] = []
    for item in candidates:
        if item and item not in values:
            values.append(item)
    return values


Resolver = Callable[[AppConfig], str | None]


__all__ = [
    "KEY_SOURCE_ENV",
    "KEY_SOURCE_KEYRING",
    "KEY_SOURCE_MISSING",
    "Resolver",
    "redact_secrets",
    "resolve_key_source",
    "resolve_model_api_key",
    "secret_candidates",
]
