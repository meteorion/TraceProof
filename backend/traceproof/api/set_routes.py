"""测试集（集合）API（G4-3，工作包 T4-6）。

端点（对齐 `docs/contracts/ms4-api-contract.md` §2 / §3.3）：

- `GET /api/sets`：按 `project_id` / `kind` / `status` 过滤（`archived` 可查询）→ `{items, total}`；
- `POST /api/sets`（201）：创建集合（静态只存 `test_set_ref`；动态只存 `test_set_rule`）；
- `PATCH /api/sets/{set_id}`：改 `name / description / status / refs / rule`，不升用例版本；
- `GET /api/sets/{set_id}/resolve`：纯函数规则求值的当前视图（只读）。

集合 CRUD / 求值的编号在契约 §3.3；成员求值语义见 `traceproof/assets/sets.py`。
`/api/cases/{case_id}/sets` 的引用反查由 `api/case_routes.py` 出具，服务实现同模块。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from traceproof.api.ms4_deps import get_store
from traceproof.assets.sets import (
    SetCreateInput,
    SetListOut,
    SetPatchInput,
    SetResolveOut,
    SetsService,
)
from traceproof.core.contracts.enums import TestSetKind, TestSetStatus
from traceproof.core.contracts.test_set import TestSet

router = APIRouter(prefix="/api", tags=["sets"])


def _service(request: Request) -> SetsService:
    store = get_store(request)
    return SetsService(store.engine, store=store)


@router.get("/sets", response_model=SetListOut)
def list_sets(
    request: Request,
    project_id: Annotated[str | None, Query(max_length=40)] = None,
    kind: Annotated[TestSetKind | None, Query()] = None,
    status_filter: Annotated[TestSetStatus | None, Query(alias="status")] = None,
) -> SetListOut:
    return _service(request).list_sets(project_id=project_id, kind=kind, status=status_filter)


@router.post("/sets", response_model=TestSet, status_code=status.HTTP_201_CREATED)
def create_set(payload: SetCreateInput, request: Request) -> TestSet:
    return _service(request).create_set(payload)


@router.patch("/sets/{set_id}", response_model=TestSet)
def patch_set(set_id: str, payload: SetPatchInput, request: Request) -> TestSet:
    return _service(request).patch_set(set_id, payload)


@router.get("/sets/{set_id}/resolve", response_model=SetResolveOut)
def resolve_set(set_id: str, request: Request) -> SetResolveOut:
    return _service(request).resolve_set(set_id)
