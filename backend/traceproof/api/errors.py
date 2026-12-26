"""API 统一错误信封：`{error: {code, message, details?}, trace_id?}`（对齐 `ErrorEnvelope` 契约）。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from traceproof.core.contracts.base import ErrorBody, ErrorEnvelope
from traceproof.logging import get_trace_id
from traceproof.orchestrator.errors import InvalidInputError, OrchestrationError


def envelope_response(
    status_code: int,
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    current_trace = get_trace_id()
    envelope = ErrorEnvelope(
        error=ErrorBody(
            code=(code or "error")[:80],
            message=(message or code or "error")[:2000],
            details=details or None,
        ),
        trace_id=current_trace if current_trace != "-" else None,
    )
    return JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(mode="json", exclude_none=True),
    )


def _validation_details(exc: RequestValidationError) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    for error in exc.errors():
        loc = ".".join(str(part) for part in error.get("loc", ())) or "<root>"
        details.append(
            {"loc": loc, "msg": str(error.get("msg", "invalid")), "type": str(error.get("type", ""))}
        )
    return details


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(OrchestrationError)
    async def _orchestration_handler(_request: Request, exc: OrchestrationError) -> JSONResponse:
        return envelope_response(exc.status_code, code=exc.code, message=exc.message, details=exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = _validation_details(exc)
        return envelope_response(
            422,
            code="validation_error",
            message="请求参数校验失败",
            details={"errors": errors},
        )

    @app.exception_handler(InvalidInputError)
    async def _input_handler(_request: Request, exc: InvalidInputError) -> JSONResponse:
        return envelope_response(exc.status_code, code=exc.code, message=exc.message, details=exc.details)
