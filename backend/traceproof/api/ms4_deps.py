"""MS4 路由共用依赖（T4-P0）。

T4-P0 只登记路由与契约；具体资产 / 执行逻辑由后续工作包（T4-1 ~ T4-8）替换实现。
未接线的端点统一返回 `501 ms4_not_implemented` 错误信封，避免静默返回空数据。
"""

from __future__ import annotations

from typing import Any, NoReturn

from fastapi import Request

from traceproof.api.errors import envelope_response
from traceproof.orchestrator.errors import InvalidStateError, OrchestrationError
from traceproof.orchestrator.store import OrchestrationStore


def get_store(request: Request) -> OrchestrationStore:
    store = getattr(request.app.state, "store", None)
    if not isinstance(store, OrchestrationStore):
        raise InvalidStateError(
            "编排存储未初始化（服务未完成启动）", code="store_unavailable", status_code=503
        )
    return store


def not_implemented(work_package: str, feature: str) -> NoReturn:
    raise OrchestrationError(
        f"{feature} 属于 {work_package}，路由已登记、实现尚未接入",
        code="ms4_not_implemented",
        status_code=501,
        details={"work_package": work_package, "feature": feature},
    )


def error_envelope(code: str, message: str, details: dict[str, Any] | None = None) -> Any:
    """供路由显式构造错误信封（目前仅导出，测试 / 后续工作包使用）。"""
    return envelope_response(501, code=code, message=message, details=details)
