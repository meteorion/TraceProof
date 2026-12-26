"""断言模板与定位器 API（G4-2，工作包 T4-2）。

契约 §3.2 端点：
- `GET /api/assertions?project_id=&kind=`、`POST /api/assertions`；
- `GET /api/locators?case_id=&status=`、`POST /api/locators`。

补充端点（已在本工作包实现，供契约回写）：
- `GET /api/assertions/templates?category=`：内置 UI / Network / API JSON 断言模板目录；
- `GET /api/assertions/{assertion_id}`：读取单个断言定义；
- `GET /api/locators/{locator_id}`：读取单个定位器；
- `POST /api/locators/{locator_id}/check`：以候选页面元素快照执行静态失效检查并落库。

错误统一抛 `OrchestrationError` 子类，由 `api/errors.py` 全局处理器输出错误信封。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi import status as http_status

from traceproof.api.ms4_deps import get_store
from traceproof.assets.assertions import (
    AssertionCreate,
    AssertionDefList,
    AssertionDefOut,
    AssertionLibraryService,
    BuiltinTemplateList,
    TemplateCategory,
    builtin_templates,
)
from traceproof.assets.locators import (
    LocatorCheckRequest,
    LocatorCreate,
    LocatorList,
    LocatorOut,
    LocatorRegistryService,
    LocatorStatus,
)
from traceproof.core.contracts.base import CaseId, ProjectId
from traceproof.core.contracts.enums import AssertionKind

router = APIRouter(prefix="/api", tags=["assertions"])


def _assertions(request: Request) -> AssertionLibraryService:
    return AssertionLibraryService(get_store(request).engine)


def _locators(request: Request) -> LocatorRegistryService:
    return LocatorRegistryService(get_store(request).engine)


@router.get("/assertions", response_model=AssertionDefList)
def list_assertions(
    request: Request,
    project_id: Annotated[ProjectId | None, Query()] = None,
    kind: Annotated[AssertionKind | None, Query()] = None,
) -> AssertionDefList:
    return _assertions(request).list_assertions(project_id=project_id, kind=kind)


@router.post(
    "/assertions",
    response_model=AssertionDefOut,
    status_code=http_status.HTTP_201_CREATED,
)
def create_assertion(payload: AssertionCreate, request: Request) -> AssertionDefOut:
    return _assertions(request).create_assertion(payload)


@router.get("/assertions/templates", response_model=BuiltinTemplateList)
def list_builtin_templates(
    category: Annotated[TemplateCategory | None, Query()] = None,
) -> BuiltinTemplateList:
    return builtin_templates(category)


@router.get("/assertions/{assertion_id}", response_model=AssertionDefOut)
def get_assertion(assertion_id: str, request: Request) -> AssertionDefOut:
    return _assertions(request).get_assertion(assertion_id)


@router.get("/locators", response_model=LocatorList)
def list_locators(
    request: Request,
    case_id: Annotated[CaseId | None, Query()] = None,
    status: Annotated[LocatorStatus | None, Query()] = None,
) -> LocatorList:
    return _locators(request).list_locators(case_id=case_id, status=status)


@router.post(
    "/locators",
    response_model=LocatorOut,
    status_code=http_status.HTTP_201_CREATED,
)
def create_locator(payload: LocatorCreate, request: Request) -> LocatorOut:
    return _locators(request).create_locator(payload)


@router.get("/locators/{locator_id}", response_model=LocatorOut)
def get_locator(locator_id: str, request: Request) -> LocatorOut:
    return _locators(request).get_locator(locator_id)


@router.post("/locators/{locator_id}/check", response_model=LocatorOut)
def check_locator(
    locator_id: str,
    payload: LocatorCheckRequest,
    request: Request,
) -> LocatorOut:
    return _locators(request).check_locator(
        locator_id,
        payload.elements,
        hint=payload.hint,
    )
