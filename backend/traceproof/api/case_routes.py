"""用例库 API（G4-1，工作包 T4-1）。

已实现（对齐 `docs/contracts/ms4-api-contract.md` §3.1，路径 / 方法 / 查询参数名不变）：

- `GET /api/cases`：搜索 / 筛选（project_id、status、priority、tag、owner、journey、q、limit、offset）
  → `{items, total}`；
- `GET /api/cases/{case_id}`：用例实体 + 版本摘要（升序）+ 当前版本全量（含 spec）
  → `{case, versions, current_version}`（版本只读，不可回写）；
- `GET /api/cases/{case_id}/sets`：引用反查 → `{case_id, sets: [{id, name, kind, status}]}`
  （`test_set_ref` 显式引用 + 动态集合规则 / 嵌套 `ref` 求值命中；由 T4-6 `SetsService` 提供）。

契约扩展（`docs/contracts/ms4-api-contract.md` 尚未覆盖，由 Integrator 回写契约；请求 / 响应模型在
`traceproof/assets/cases.py`）：

- `POST /api/cases`（201）：创建用例实体 + v1 版本（校验 `CaseSpec` 与空断言守卫）；
  请求 `{project_id, spec, actor?, owner?, source_task_id?}`，响应同详情；
- `POST /api/cases/{case_id}/versions`（201）：追加不可变版本（版本号连续递增、旧版本标 `stale`，
  并复用 MS3 下游重置）；请求 `{spec, actor?, owner?, expected_version?}`，
  响应 `{case, version, downstream}`；
- `POST /api/cases/{case_id}/transitions`（200）：状态机 `draft → reviewed → active → deprecated`
  / `reviewed → deprecated` / `active → deprecated`；请求 `{to_status, actor?, comment?}`，
  响应 `{case, version, review}`（`review` 为追加的 `case_review` 记录）；
- `GET /api/cases/{case_id}/diff?from_version=&to_version=`：版本结构化 diff，响应
  `{case_id, from_version, to_version, from_hash, to_hash, changes, structured}`，其中
  `changes` 同 MS3 `SpecDiffResponse` 的字段级 JSON Pointer 变更，`structured` 给出标题 /
  优先级 / 场景类型 / 权限级别 / 旅程 / 备注 / 前置条件 / 数据 / 标签 / 步骤 / 断言差异。

错误统一走 `OrchestrationError`（404 `not_found`、409 `conflict` / `invalid_state`、
422 校验 / `empty_assertion`），由 `api/errors.py` 输出错误信封。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from traceproof.api.ms4_deps import get_store
from traceproof.assets.cases import (
    CaseCreateInput,
    CaseDetailOut,
    CaseDiffOut,
    CaseLibraryService,
    CaseListOut,
    CaseSaveOut,
    CaseSetsOut,
    CaseTransitionInput,
    CaseTransitionOut,
    CaseVersionCreate,
)
from traceproof.assets.sets import SetsService
from traceproof.core.contracts.enums import CaseStatus

router = APIRouter(prefix="/api", tags=["cases"])


def _service(request: Request) -> CaseLibraryService:
    store = get_store(request)
    return CaseLibraryService(store.engine, store=store)


# ------------------------------------------------------------------ 搜索 / 创建
@router.get("/cases", response_model=CaseListOut)
def list_cases(
    request: Request,
    project_id: Annotated[str | None, Query(max_length=40)] = None,
    status_filter: Annotated[CaseStatus | None, Query(alias="status")] = None,
    priority: Annotated[str | None, Query(max_length=4)] = None,
    tag: Annotated[str | None, Query(max_length=80)] = None,
    owner: Annotated[str | None, Query(max_length=80)] = None,
    journey: Annotated[str | None, Query(max_length=120)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CaseListOut:
    return _service(request).list_cases(
        project_id=project_id,
        status=status_filter,
        priority=priority,
        tag=tag,
        owner=owner,
        journey=journey,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post("/cases", response_model=CaseDetailOut, status_code=status.HTTP_201_CREATED)
def create_case(payload: CaseCreateInput, request: Request) -> CaseDetailOut:
    return _service(request).create_case(payload)


# ------------------------------------------------------------------ 详情 / 引用反查 / diff
@router.get("/cases/{case_id}", response_model=CaseDetailOut)
def get_case(case_id: str, request: Request) -> CaseDetailOut:
    return _service(request).get_case(case_id)


@router.get("/cases/{case_id}/sets", response_model=CaseSetsOut)
def list_case_sets(case_id: str, request: Request) -> CaseSetsOut:
    store = get_store(request)
    return SetsService(store.engine, store=store).list_case_sets(case_id)


@router.get("/cases/{case_id}/diff", response_model=CaseDiffOut)
def diff_case(
    case_id: str,
    request: Request,
    from_version: Annotated[int, Query(ge=1, le=9999)],
    to_version: Annotated[int, Query(ge=1, le=9999)],
) -> CaseDiffOut:
    return _service(request).diff_case(case_id, from_version=from_version, to_version=to_version)


# ------------------------------------------------------------------ 版本追加 / 状态迁移
@router.post(
    "/cases/{case_id}/versions",
    response_model=CaseSaveOut,
    status_code=status.HTTP_201_CREATED,
)
def save_case_version(case_id: str, payload: CaseVersionCreate, request: Request) -> CaseSaveOut:
    return _service(request).save_case_version(case_id, payload)


@router.post("/cases/{case_id}/transitions", response_model=CaseTransitionOut)
def transition_case(case_id: str, payload: CaseTransitionInput, request: Request) -> CaseTransitionOut:
    return _service(request).transition_case(case_id, payload)
