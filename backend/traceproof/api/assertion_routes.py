"""断言模板与定位器 API（G4-2，工作包 T4-2）。

端点（T4-P0 先登记）：
- `GET /api/assertions`、`POST /api/assertions`；
- `GET /api/locators`、`POST /api/locators`。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from traceproof.api.ms4_deps import get_store, not_implemented

router = APIRouter(prefix="/api", tags=["assertions"])


@router.get("/assertions")
def list_assertions(request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-2", "断言模板列表")


@router.post("/assertions")
def create_assertion(request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-2", "断言模板创建")


@router.get("/locators")
def list_locators(request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-2", "定位器列表")


@router.post("/locators")
def create_locator(request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-2", "定位器登记")
