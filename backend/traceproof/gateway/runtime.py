"""gateway 运行时：进程内单例、internal token、健康信息（T3-1）。

一个进程只建一个 gateway（`gateway_runtime`）；测试 / 演练用 `set_gateway` 覆盖。
`provider="fake"` 时返回确定性 `FakeModelGateway`，不发起任何网络调用。
"""

from __future__ import annotations

import os
import secrets as _secrets
import threading
from typing import Any

from traceproof.config import AppConfig, load_config
from traceproof.gateway.fake import FakeModelGateway
from traceproof.gateway.provider import OpenAICompatibleGateway
from traceproof.gateway.secrets import resolve_key_source, resolve_model_api_key

FAKE_PROVIDER = "fake"
FAKE_GATEWAY_ENV = "TRACEPROOF_FAKE_GATEWAY"
INTERNAL_TOKEN_ENV = "TRACEPROOF_INTERNAL_TOKEN"
INTERNAL_TOKEN_HEADER = "X-TraceProof-Internal-Token"

_lock = threading.Lock()
_token: str | None = None
_gateway: Any = None
_gateway_config: AppConfig | None = None


def internal_token() -> str:
    """进程内 token：`TRACEPROOF_INTERNAL_TOKEN` 优先，未设置时惰性生成。"""
    global _token
    with _lock:
        if _token is None:
            _token = (os.environ.get(INTERNAL_TOKEN_ENV) or "").strip() or _secrets.token_urlsafe(32)
        return _token


def set_internal_token(token: str | None) -> None:
    """覆盖进程内 token（测试用）。"""
    global _token
    with _lock:
        _token = token


def _build(config: AppConfig, engine: Any = None) -> Any:
    if config.model.provider == FAKE_PROVIDER or os.environ.get(FAKE_GATEWAY_ENV) == "1":
        return FakeModelGateway.from_config(config)
    return OpenAICompatibleGateway(config, engine=engine)


def gateway_runtime(config: AppConfig | None = None, *, engine: Any = None) -> Any:
    """进程内单例：无参时按 `load_config()` 建一次；显式 config 与缓存不同则重建。"""
    global _gateway, _gateway_config
    if config is None:
        with _lock:
            if _gateway is None:
                _gateway_config = load_config()
                _gateway = _build(_gateway_config, engine)
            return _gateway
    with _lock:
        if _gateway is None or _gateway_config is not config:
            _gateway = _build(config, engine)
            _gateway_config = config
        return _gateway


def set_gateway(gateway: Any, config: AppConfig | None = None) -> Any:
    """覆盖单例（测试 / 演练）；返回被覆盖前的 gateway 以便恢复。"""
    global _gateway, _gateway_config
    with _lock:
        previous = _gateway
        _gateway = gateway
        _gateway_config = config
    return previous


def reset_gateway() -> None:
    set_gateway(None, None)


def _fake_requested(config: AppConfig) -> bool:
    return config.model.provider == FAKE_PROVIDER or os.environ.get(FAKE_GATEWAY_ENV) == "1"


def gateway_health(config: AppConfig, gateway: Any = None) -> dict[str, Any]:
    """`GatewayHealthOut` 字段；不含密钥本体。`gateway=None` 时不强制构建实例。"""
    if gateway is None:
        gateway = _gateway
        if gateway is None and _fake_requested(config):
            gateway = FakeModelGateway.from_config(config)
    provider = str(getattr(gateway, "provider", "") or config.model.provider)
    base_url = (config.model.base_url or "").strip()
    model = (config.model.model or "").strip()
    key_source = resolve_key_source(config)
    if provider == FAKE_PROVIDER:
        return {
            "provider": provider,
            "configured": True,
            "model": model or FAKE_PROVIDER,
            "base_url": base_url or str(getattr(gateway, "base_url", "fake://in-process")),
            "key_source": key_source,
        }
    return {
        "provider": provider,
        "configured": bool(base_url and model and resolve_model_api_key(config)),
        "model": model,
        "base_url": base_url,
        "key_source": key_source,
    }


__all__ = [
    "FAKE_PROVIDER",
    "FAKE_GATEWAY_ENV",
    "INTERNAL_TOKEN_ENV",
    "INTERNAL_TOKEN_HEADER",
    "gateway_health",
    "gateway_runtime",
    "internal_token",
    "reset_gateway",
    "set_gateway",
    "set_internal_token",
]
