"""编排层异常：携带错误码与 HTTP 状态，API 层统一转成 `ErrorEnvelope`。"""

from __future__ import annotations

from typing import Any


class OrchestrationError(Exception):
    code: str = "orchestration_error"
    status_code: int = 400

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.details = details


class NotFoundError(OrchestrationError):
    code = "not_found"
    status_code = 404

    def __init__(self, resource: str, key: str) -> None:
        super().__init__(f"{resource} 不存在：{key}", details={"resource": resource, "key": key})


class InvalidStateError(OrchestrationError):
    code = "invalid_state"
    status_code = 409


class LeaseLostError(OrchestrationError):
    code = "lease_lost"
    status_code = 409


class InvalidInputError(OrchestrationError):
    code = "invalid_input"
    status_code = 422


__all__ = [
    "InvalidInputError",
    "InvalidStateError",
    "LeaseLostError",
    "NotFoundError",
    "OrchestrationError",
]
