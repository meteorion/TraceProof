"""FastAPI 路由：项目 / 应用 / 环境 / 健康检查 / 密钥引用 / 来源（T3-2 / G3-2）。

路由与状态码严格对齐 `docs/contracts/ms3-api-contract.md` §2（健康检查端点是
`POST /api/environments/{environment_id}/health-check`）。错误统一抛
`OrchestrationError` 子类，由 `api/errors.py` 的全局处理器输出 `{"error": {...}}` 信封。

依赖注入：DB 引擎来自 `app.state.store`（lifespan 已初始化，含自动迁移），
keychain service 名来自配置（`app.state.config` 缺失时按请求 `load_config()` 解析）。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Request, Response, UploadFile, status

from traceproof.config import ConfigError, load_config
from traceproof.core.contracts.ms3 import (
    ApplicationCreate,
    ApplicationList,
    ApplicationOut,
    ApplicationUpdate,
    CredentialCreate,
    CredentialList,
    CredentialRefOut,
    EnvironmentCreate,
    EnvironmentList,
    EnvironmentOut,
    EnvironmentUpdate,
    HealthCheckOut,
    ProjectCreate,
    ProjectList,
    ProjectOut,
    ProjectUpdate,
    SourceCreate,
    SourceOut,
    SourceSummaryList,
)
from traceproof.core.projects import ProjectsService
from traceproof.core.secrets import KeyringVault
from traceproof.evidence.store import EvidenceBuildError, EvidenceStore
from traceproof.orchestrator.errors import InvalidInputError, InvalidStateError, OrchestrationError
from traceproof.orchestrator.store import OrchestrationStore

router = APIRouter(prefix="/api", tags=["projects"])

_MAX_UPLOAD_BYTES = 2_000_000
_DEFAULT_UPLOAD_TITLE = "上传的需求文档"


def _store(request: Request) -> OrchestrationStore:
    store = getattr(request.app.state, "store", None)
    if store is None:
        raise InvalidStateError("编排存储未初始化", code="store_unavailable", status_code=503)
    return store


def _evidence_store(request: Request) -> EvidenceStore:
    store = getattr(request.app.state, "evidence_store", None)
    if store is None:
        raise InvalidStateError("证据库未初始化", code="evidence_store_unavailable", status_code=503)
    return store


def _service(request: Request) -> ProjectsService:
    store = _store(request)
    config = getattr(request.app.state, "config", None)
    if config is None:
        try:
            config = load_config()
        except ConfigError as exc:
            raise OrchestrationError(
                "配置加载失败",
                code="config_error",
                status_code=500,
                details={"error": type(exc).__name__},
            ) from exc
    return ProjectsService(store.engine, vault=KeyringVault(config.secrets.service_name))


# ------------------------------------------------------------------ 项目
@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, request: Request) -> ProjectOut:
    return _service(request).create_project(payload)


@router.get("/projects", response_model=ProjectList)
def list_projects(request: Request) -> ProjectList:
    return _service(request).list_projects()


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: str, request: Request) -> ProjectOut:
    return _service(request).get_project(project_id)


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(project_id: str, payload: ProjectUpdate, request: Request) -> ProjectOut:
    return _service(request).update_project(project_id, payload)


@router.delete("/projects/{project_id}", response_class=Response, status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: str, request: Request) -> Response:
    _service(request).delete_project(project_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ 应用
@router.post(
    "/projects/{project_id}/applications",
    response_model=ApplicationOut,
    status_code=status.HTTP_201_CREATED,
)
def create_application(project_id: str, payload: ApplicationCreate, request: Request) -> ApplicationOut:
    return _service(request).create_application(project_id, payload)


@router.get("/projects/{project_id}/applications", response_model=ApplicationList)
def list_applications(project_id: str, request: Request) -> ApplicationList:
    return _service(request).list_applications(project_id)


@router.get("/applications/{application_id}", response_model=ApplicationOut)
def get_application(application_id: str, request: Request) -> ApplicationOut:
    return _service(request).get_application(application_id)


@router.patch("/applications/{application_id}", response_model=ApplicationOut)
def update_application(application_id: str, payload: ApplicationUpdate, request: Request) -> ApplicationOut:
    return _service(request).update_application(application_id, payload)


@router.delete(
    "/applications/{application_id}", response_class=Response, status_code=status.HTTP_204_NO_CONTENT
)
def delete_application(application_id: str, request: Request) -> Response:
    _service(request).delete_application(application_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ 环境
@router.post(
    "/applications/{application_id}/environments",
    response_model=EnvironmentOut,
    status_code=status.HTTP_201_CREATED,
)
def create_environment(application_id: str, payload: EnvironmentCreate, request: Request) -> EnvironmentOut:
    return _service(request).create_environment(application_id, payload)


@router.get("/applications/{application_id}/environments", response_model=EnvironmentList)
def list_environments(application_id: str, request: Request) -> EnvironmentList:
    return _service(request).list_environments(application_id)


@router.get("/environments/{environment_id}", response_model=EnvironmentOut)
def get_environment(environment_id: str, request: Request) -> EnvironmentOut:
    return _service(request).get_environment(environment_id)


@router.patch("/environments/{environment_id}", response_model=EnvironmentOut)
def update_environment(environment_id: str, payload: EnvironmentUpdate, request: Request) -> EnvironmentOut:
    return _service(request).update_environment(environment_id, payload)


@router.delete(
    "/environments/{environment_id}", response_class=Response, status_code=status.HTTP_204_NO_CONTENT
)
def delete_environment(environment_id: str, request: Request) -> Response:
    _service(request).delete_environment(environment_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/environments/{environment_id}/health-check", response_model=HealthCheckOut)
def check_health(environment_id: str, request: Request) -> HealthCheckOut:
    return _service(request).check_health(environment_id)


# ------------------------------------------------------------------ 密钥引用
@router.post(
    "/projects/{project_id}/credentials",
    response_model=CredentialRefOut,
    status_code=status.HTTP_201_CREATED,
)
def create_credential(project_id: str, payload: CredentialCreate, request: Request) -> CredentialRefOut:
    return _service(request).create_credential(project_id, payload)


@router.get("/projects/{project_id}/credentials", response_model=CredentialList)
def list_credentials(project_id: str, request: Request) -> CredentialList:
    return _service(request).list_credentials(project_id)


@router.delete(
    "/projects/{project_id}/credentials/{credential_id}",
    response_class=Response,
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_credential(project_id: str, credential_id: str, request: Request) -> Response:
    _service(request).delete_credential(project_id, credential_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ 来源
@router.post(
    "/projects/{project_id}/sources",
    response_model=SourceOut,
    status_code=status.HTTP_201_CREATED,
)
def create_source(project_id: str, payload: SourceCreate, request: Request) -> SourceOut:
    return _service(request).create_source(project_id, payload)


@router.post(
    "/projects/{project_id}/sources/upload",
    response_model=SourceOut,
    status_code=status.HTTP_201_CREATED,
)
def upload_source(
    project_id: str,
    request: Request,
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form()] = None,
) -> SourceOut:
    """上传 UTF-8 文本：原始字节入内容寻址证据库，正文与锚点入 `source` 表。"""
    data = file.file.read()
    if len(data) > _MAX_UPLOAD_BYTES:
        raise InvalidInputError(
            f"上传文件过大（上限 {_MAX_UPLOAD_BYTES} 字节）",
            details={"size_bytes": len(data), "max_bytes": _MAX_UPLOAD_BYTES},
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidInputError(
            "上传文件必须是 UTF-8 文本",
            details={"filename": file.filename or "", "error": type(exc).__name__},
        ) from exc
    try:
        sha256, size_bytes = _evidence_store(request).put_bytes(data, "text/plain; charset=utf-8")
    except (EvidenceBuildError, ValueError) as exc:
        raise InvalidInputError(
            "上传内容无法写入证据库",
            details={"filename": file.filename or "", "error": type(exc).__name__},
        ) from exc
    payload = SourceCreate(
        kind="upload",
        title=title or file.filename or _DEFAULT_UPLOAD_TITLE,
        content=text,
        meta={
            "filename": file.filename or "",
            "file_sha256": sha256,
            "size_bytes": size_bytes,
            "content_type": file.content_type or "text/plain",
        },
    )
    return _service(request).create_source(project_id, payload)


@router.get("/projects/{project_id}/sources", response_model=SourceSummaryList)
def list_sources(project_id: str, request: Request) -> SourceSummaryList:
    return _service(request).list_sources(project_id)


@router.get("/sources/{source_id}", response_model=SourceOut)
def get_source(source_id: str, request: Request) -> SourceOut:
    return _service(request).get_source(source_id)


@router.delete("/sources/{source_id}", response_class=Response, status_code=status.HTTP_204_NO_CONTENT)
def delete_source(source_id: str, request: Request) -> Response:
    _service(request).delete_source(source_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
