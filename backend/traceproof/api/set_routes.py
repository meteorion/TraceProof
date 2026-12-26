"""测试集（集合）API（G4-3，工作包 T4-6）。

端点（T4-P0 先登记）：
- `GET /api/sets`、`POST /api/sets`；
- `PATCH /api/sets/{set_id}`；
- `GET /api/sets/{set_id}/resolve`：纯函数规则求值的当前视图。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from traceproof.api.ms4_deps import get_store, not_implemented

router = APIRouter(prefix="/api", tags=["sets"])


@router.get("/sets")
def list_sets(request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-6", "测试集树 / 列表")


@router.post("/sets")
def create_set(request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-6", "测试集创建")


@router.patch("/sets/{set_id}")
def patch_set(set_id: str, request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-6", f"测试集更新（{set_id}）")


@router.get("/sets/{set_id}/resolve")
def resolve_set(set_id: str, request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-6", f"测试集求值（{set_id}）")
