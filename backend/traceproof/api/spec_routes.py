"""CaseSpec 草稿 / 版本 / 评审 / Diff 路由（T3-7 实现，G3-4）。

端点与语义见 `docs/contracts/ms3-api-contract.md` §4 / §4.1（本文头部注释曾误写 §5，以契约 §4 为准）：

- `POST   /api/projects/{project_id}/specs`                          创建草稿（201，v1）
- `GET    /api/projects/{project_id}/specs`                          每用例最新版本摘要（status/stale 过滤）
- `GET    /api/projects/{project_id}/specs/{case_id}/versions`       版本摘要（升序）
- `GET    /api/projects/{project_id}/specs/{case_id}/versions/{version}` 完整 spec
- `PUT    /api/projects/{project_id}/specs/{case_id}/draft`          保存草稿（原地或新增版本）
- `POST   /api/projects/{project_id}/specs/{case_id}/versions/{version}/review` 评审
- `GET    /api/projects/{project_id}/specs/{case_id}/diff`           版本字段级 diff

依赖注入风格同 `project_routes.py`：DB 引擎与编排存储来自 `app.state.store`；
错误统一抛 `OrchestrationError` 子类，由 `api/errors.py` 输出错误信封。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from traceproof.core.contracts.enums import CaseStatus
from traceproof.core.contracts.ms3 import (
    SpecDiffResponse,
    SpecDraftCreate,
    SpecDraftUpdate,
    SpecReviewRequest,
    SpecReviewResponse,
    SpecSaveResponse,
    SpecVersionList,
    SpecVersionOut,
)
from traceproof.generation.spec_draft import SpecDraftService
from traceproof.orchestrator.errors import InvalidStateError
from traceproof.orchestrator.store import OrchestrationStore

router = APIRouter(prefix="/api", tags=["spec"])


def _service(request: Request) -> SpecDraftService:
    store: OrchestrationStore | None = getattr(request.app.state, "store", None)
    if store is None:
        raise InvalidStateError("编排存储未初始化", code="store_unavailable", status_code=503)
    return SpecDraftService(store.engine, store=store)


# ------------------------------------------------------------------ 草稿创建 / 列表
@router.post(
    "/projects/{project_id}/specs",
    response_model=SpecVersionOut,
    status_code=status.HTTP_201_CREATED,
)
def create_spec_draft(project_id: str, payload: SpecDraftCreate, request: Request) -> SpecVersionOut:
    return _service(request).create_draft(project_id, payload)


@router.get("/projects/{project_id}/specs", response_model=SpecVersionList)
def list_latest_spec_versions(
    project_id: str,
    request: Request,
    status_filter: Annotated[CaseStatus | None, Query(alias="status")] = None,
    stale: Annotated[bool | None, Query()] = None,
) -> SpecVersionList:
    return _service(request).list_latest(project_id, status=status_filter, stale=stale)


# ------------------------------------------------------------------ 版本摘要 / 完整 spec
@router.get("/projects/{project_id}/specs/{case_id}/versions", response_model=SpecVersionList)
def list_spec_versions(project_id: str, case_id: str, request: Request) -> SpecVersionList:
    return _service(request).list_versions(project_id, case_id)


@router.get(
    "/projects/{project_id}/specs/{case_id}/versions/{version}",
    response_model=SpecVersionOut,
)
def get_spec_version(project_id: str, case_id: str, version: int, request: Request) -> SpecVersionOut:
    return _service(request).get_version(project_id, case_id, version)


# ------------------------------------------------------------------ 草稿保存
@router.put("/projects/{project_id}/specs/{case_id}/draft", response_model=SpecSaveResponse)
def save_spec_draft(
    project_id: str, case_id: str, payload: SpecDraftUpdate, request: Request
) -> SpecSaveResponse:
    return _service(request).save_draft(project_id, case_id, payload)


# ------------------------------------------------------------------ 评审
@router.post(
    "/projects/{project_id}/specs/{case_id}/versions/{version}/review",
    response_model=SpecReviewResponse,
)
def review_spec_version(
    project_id: str,
    case_id: str,
    version: int,
    payload: SpecReviewRequest,
    request: Request,
) -> SpecReviewResponse:
    return _service(request).review(project_id, case_id, version, payload)


# ------------------------------------------------------------------ 版本 diff
@router.get("/projects/{project_id}/specs/{case_id}/diff", response_model=SpecDiffResponse)
def diff_spec_versions(
    project_id: str,
    case_id: str,
    request: Request,
    from_version: Annotated[int, Query(ge=1)],
    to_version: Annotated[int, Query(ge=1)],
) -> SpecDiffResponse:
    return _service(request).diff(project_id, case_id, from_version=from_version, to_version=to_version)
