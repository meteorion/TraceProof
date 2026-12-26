"""运行清单 / 基线 API（G4-4，工作包 T4-7）。

`GET /api/manifests/{manifest_id}` 由 `report_routes.py` 提供（MS2 已有），本文件登记
基线与 diff 相关端点，避免同一路径重复注册：
- `POST /api/baselines`、`GET /api/baselines/{baseline_id}`；
- `GET /api/runs/{run_id}/baseline-diff`。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from traceproof.api.ms4_deps import get_store, not_implemented

router = APIRouter(prefix="/api", tags=["manifests"])


@router.post("/baselines")
def create_baseline(request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-7", "基线创建（只指向 run_manifest）")


@router.get("/baselines/{baseline_id}")
def get_baseline(baseline_id: str, request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-7", f"基线详情（{baseline_id}）")


@router.get("/runs/{run_id}/baseline-diff")
def get_baseline_diff(run_id: str, request: Request) -> dict[str, Any]:
    get_store(request)
    not_implemented("T4-7", f"运行 vs 基线差异（{run_id}）")
