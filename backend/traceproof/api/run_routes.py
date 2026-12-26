"""运行 API（G4-5，工作包 T4-8）。

端点（T4-P0 先登记）：
- `POST /api/runs`：`{set_id | manifest_id | case_ids, env, started_by?}`；
- `GET /api/runs/{run_id}`：运行详情（清单号 / 用例执行 / attempt / 成本）。
报告端点 `GET /api/runs/{run_id}/report` 由 `report_routes.py` 提供。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from traceproof.api.ms4_deps import get_store, not_implemented

router = APIRouter(prefix="/api", tags=["runs"])


@router.post("/runs")
def create_run(request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-8", "创建运行（集合求值 / 生成清单 / 入队）")


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-8", f"运行详情（{run_id}）")
