"""运行清单 / 基线 API（G4-4，工作包 T4-7）。

`GET /api/manifests/{manifest_id}` 由 `report_routes.py` 提供（MS2 已有），本文件登记
基线与 diff 相关端点，避免同一路径重复注册：

- `POST /api/baselines`（201，契约 §3.4）；
- `GET /api/baselines/{baseline_id}`；
- `GET /api/runs/{run_id}/baseline-diff`（无基线时 `baseline_id=null` 且全部成员进 added）。
"""

from __future__ import annotations

from fastapi import APIRouter, Request, status

from traceproof.api.ms4_deps import get_store
from traceproof.assets.baselines import (
    BaselineCreateRequest,
    BaselineDiff,
    BaselineService,
)
from traceproof.core.contracts.manifest import Baseline

router = APIRouter(prefix="/api", tags=["manifests"])


def _service(request: Request) -> BaselineService:
    store = get_store(request)
    return BaselineService(store.engine, store=store)


@router.post("/baselines", response_model=Baseline, status_code=status.HTTP_201_CREATED)
def create_baseline(payload: BaselineCreateRequest, request: Request) -> Baseline:
    return _service(request).create_baseline(
        payload.manifest_id,
        payload.name,
        project_id=payload.project_id,
        note=payload.note,
    )


@router.get("/baselines/{baseline_id}", response_model=Baseline)
def get_baseline(baseline_id: str, request: Request) -> Baseline:
    return _service(request).get_baseline(baseline_id)


@router.get("/runs/{run_id}/baseline-diff", response_model=BaselineDiff)
def get_baseline_diff(run_id: str, request: Request) -> BaselineDiff:
    return _service(request).run_baseline_diff(run_id)
