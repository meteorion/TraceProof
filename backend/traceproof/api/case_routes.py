"""用例库 API（G4-1，工作包 T4-1）。

端点（T4-P0 先登记，完整实现由 T4-1 接入）：
- `GET /api/cases`：搜索 / 筛选（project_id、status、priority、tag、owner、q）；
- `GET /api/cases/{case_id}`：用例实体 + 当前版本 + 版本历史；
- `GET /api/cases/{case_id}/sets`：引用反查（哪些集合引用了该用例）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from traceproof.api.ms4_deps import get_store, not_implemented

router = APIRouter(prefix="/api", tags=["cases"])


@router.get("/cases")
def list_cases(request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-1", "用例库搜索 / 筛选")


@router.get("/cases/{case_id}")
def get_case(case_id: str, request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-1", f"用例详情（{case_id}）")


@router.get("/cases/{case_id}/sets")
def list_case_sets(case_id: str, request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-6", f"用例集合引用反查（{case_id}）")
