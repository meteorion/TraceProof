"""进程内 ModelGateway：预算、脱敏、审计（MS3）。"""

from traceproof.gateway.contracts import (
    BudgetExceeded,
    GatewayNotConfiguredError,
    ModelCallError,
    ModelGateway,
    ModelGatewayError,
    ModelOutputError,
)
from traceproof.gateway.fake import FakeModelGateway
from traceproof.gateway.provider import OpenAICompatibleGateway
from traceproof.gateway.secrets import (
    KEY_SOURCE_ENV,
    KEY_SOURCE_KEYRING,
    KEY_SOURCE_MISSING,
    resolve_key_source,
    resolve_model_api_key,
)

__all__ = [
    "BudgetExceeded",
    "FakeModelGateway",
    "GatewayNotConfiguredError",
    "KEY_SOURCE_ENV",
    "KEY_SOURCE_KEYRING",
    "KEY_SOURCE_MISSING",
    "ModelCallError",
    "ModelGateway",
    "ModelGatewayError",
    "ModelOutputError",
    "OpenAICompatibleGateway",
    "resolve_key_source",
    "resolve_model_api_key",
]
