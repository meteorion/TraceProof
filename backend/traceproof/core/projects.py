"""项目 / 应用 / 环境 / 健康检查 / 密钥引用 / 来源 领域服务（T3-2 / G3-2）。

契约依据 `docs/contracts/ms3-api-contract.md` §0–§2（路由与错误信封以契约文档为准）：

- 所有写操作走短事务（`db/engine.py` 的事务钩子统一 `BEGIN IMMEDIATE`）；健康探测这类慢操作
  在事务之外执行（引擎约定：慢操作不进事务）。
- 级联删除交给数据库外键：`project` → `application` → `environment`，`project` → `credential_ref`
  / `source` → `source_anchor`；删除来源后候选的 `source_id` / `origin_anchor_id` 由
  `ON DELETE SET NULL` 置空。
- 资源 ID：来源 `SRC-XXXXXXXX`（契约示例形如 `SRC-LX4K9A2C`）；凭据 `CRD-NNNNNN`、锚点
  `ANC-NNNNNN`（契约示例形如 `ANC-000001`），按创建顺序递增。
- 密钥只经 `KeyringVault` 写入 OS keychain；本模块不读回明文、不写日志、DB 只存 `secret_ref`，
  keyring 故障抛 `SecretStoreError`（错误信封 `secret_store_failed` / HTTP 500）。
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from traceproof.core.contracts.base import canonical_json, sha256_hex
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
    HealthStatus,
    ProjectCreate,
    ProjectList,
    ProjectOut,
    ProjectUpdate,
    SourceAnchorOut,
    SourceCreate,
    SourceOut,
    SourceSummary,
    SourceSummaryList,
)
from traceproof.core.secrets import KeyringVault, SecretStoreError
from traceproof.db.base import utcnow
from traceproof.db.models import (
    ApplicationRow,
    CredentialRefRow,
    EnvironmentRow,
    ProjectRow,
    SourceAnchorRow,
    SourceRow,
)
from traceproof.generation.sources import parse_anchors
from traceproof.logging import get_logger
from traceproof.orchestrator.errors import NotFoundError, OrchestrationError

logger = get_logger("projects")

HEALTH_CHECK_TIMEOUT_S = 5.0
_ID_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_ID_CODE_LENGTH = 8
_SEQUENCE_WIDTH = 6

_PROJECT = "项目"
_APPLICATION = "应用"
_ENVIRONMENT = "环境"
_CREDENTIAL = "密钥引用"
_SOURCE = "来源"


class ConflictError(OrchestrationError):
    """唯一键冲突（错误信封 `conflict` / HTTP 409）。"""

    code = "conflict"
    status_code = 409


@dataclass(frozen=True)
class ProbeResult:
    """健康探测结果；`detail` 只放非敏感元数据（不含 base_url、不含 secret）。"""

    status: HealthStatus
    latency_ms: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    url_provided: bool = False


def _elapsed_ms(started: float) -> int:
    return max(0, int(round((time.perf_counter() - started) * 1000)))


def probe_environment(base_url: str, *, timeout_s: float = HEALTH_CHECK_TIMEOUT_S) -> ProbeResult:
    """探测 `base_url`：空地址 → `unknown`；2xx/3xx → `ok`；4xx → `degraded`；其余 → `unreachable`。

    超时 5s（可注入）；异常与 URL 都只保留类型名 / 布尔，避免把地址或凭据带进 `health_detail`。
    """
    url = (base_url or "").strip()
    if not url:
        return ProbeResult(status="unknown", latency_ms=None, detail={"reason": "empty_base_url"})
    started = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout_s, follow_redirects=True) as client:
            response = client.get(url)
    except httpx.TimeoutException:
        return ProbeResult(
            status="unreachable",
            latency_ms=_elapsed_ms(started),
            detail={"reason": "timeout", "timeout_s": timeout_s},
            url_provided=True,
        )
    except Exception as exc:
        return ProbeResult(
            status="unreachable",
            latency_ms=_elapsed_ms(started),
            detail={"reason": "probe_error", "error": type(exc).__name__},
            url_provided=True,
        )
    status_code = int(response.status_code)
    if 200 <= status_code < 400:
        return ProbeResult(
            status="ok",
            latency_ms=_elapsed_ms(started),
            detail={"http_status": status_code},
            url_provided=True,
        )
    if 400 <= status_code < 500:
        return ProbeResult(
            status="degraded",
            latency_ms=_elapsed_ms(started),
            detail={"http_status": status_code, "reason": "client_error"},
            url_provided=True,
        )
    return ProbeResult(
        status="unreachable",
        latency_ms=_elapsed_ms(started),
        detail={"http_status": status_code, "reason": "server_error"},
        url_provided=True,
    )


class ProjectsService:
    """项目域同步服务：FastAPI 同步端点直接调用（DB 会话与 store 保持同一套事务约定）。"""

    def __init__(
        self,
        engine: Engine,
        *,
        vault: KeyringVault | None = None,
        clock: Callable[[], datetime] | None = None,
        probe: Callable[[str], ProbeResult] | None = None,
    ) -> None:
        self._engine = engine
        self._vault = vault
        self._clock = clock or utcnow
        self._probe = probe

    # ------------------------------------------------------------------ 基础设施
    @contextmanager
    def _session(self) -> Iterator[Session]:
        session = Session(self._engine, expire_on_commit=False)
        try:
            with session.begin():
                yield session
        finally:
            session.close()

    def _now(self) -> datetime:
        current = self._clock()
        if current.tzinfo is None:
            raise ValueError("clock 必须返回带时区的 datetime")
        return current.astimezone(UTC)

    def _vault_or_default(self) -> KeyringVault:
        return self._vault if self._vault is not None else KeyringVault()

    @staticmethod
    def _new_random_id(session: Session, column: Any, prefix: str) -> str:
        for _ in range(32):
            code = "".join(secrets.choice(_ID_ALPHABET) for _ in range(_ID_CODE_LENGTH))
            candidate = f"{prefix}-{code}"
            if session.scalar(select(column).where(column == candidate)) is None:
                return candidate
        raise OrchestrationError(
            f"{prefix} 资源 ID 生成失败",
            code="id_generation_failed",
            status_code=500,
            details={"prefix": prefix},
        )

    @staticmethod
    def _next_sequence(session: Session, column: Any, prefix: str) -> int:
        last = session.scalar(
            select(column).where(column.like(f"{prefix}-%")).order_by(column.desc()).limit(1)
        )
        if last is not None:
            tail = str(last).rsplit("-", 1)[-1]
            if tail.isdigit():
                return int(tail) + 1
        return 1

    @staticmethod
    def _format_sequence(prefix: str, number: int) -> str:
        return f"{prefix}-{number:0{_SEQUENCE_WIDTH}d}"

    # ------------------------------------------------------------------ 项目
    def create_project(self, payload: ProjectCreate) -> ProjectOut:
        now = self._now()
        try:
            with self._session() as session:
                if session.get(ProjectRow, payload.id) is not None:
                    raise ConflictError(
                        f"{_PROJECT}已存在：{payload.id}",
                        details={"resource": "project", "key": payload.id},
                    )
                row = ProjectRow(
                    id=payload.id,
                    name=payload.name,
                    description=payload.description,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                session.flush()
                return _project_out(row)
        except IntegrityError as exc:
            raise ConflictError(
                f"{_PROJECT}已存在：{payload.id}",
                details={"resource": "project", "key": payload.id},
            ) from exc

    def list_projects(self) -> ProjectList:
        with self._session() as session:
            rows = session.scalars(select(ProjectRow).order_by(ProjectRow.created_at, ProjectRow.id)).all()
            return ProjectList(items=tuple(_project_out(row) for row in rows))

    def get_project(self, project_id: str) -> ProjectOut:
        with self._session() as session:
            row = session.get(ProjectRow, project_id)
            if row is None:
                raise NotFoundError(_PROJECT, project_id)
            return _project_out(row)

    def update_project(self, project_id: str, payload: ProjectUpdate) -> ProjectOut:
        changes = payload.model_dump(exclude_unset=True)
        with self._session() as session:
            row = session.get(ProjectRow, project_id)
            if row is None:
                raise NotFoundError(_PROJECT, project_id)
            touched = False
            if changes.get("name") is not None:
                row.name = changes["name"]
                touched = True
            if changes.get("description") is not None:
                row.description = changes["description"]
                touched = True
            if touched:
                row.updated_at = self._now()
            session.flush()
            return _project_out(row)

    def delete_project(self, project_id: str) -> None:
        with self._session() as session:
            row = session.get(ProjectRow, project_id)
            if row is None:
                raise NotFoundError(_PROJECT, project_id)
            session.delete(row)

    # ------------------------------------------------------------------ 应用
    def create_application(self, project_id: str, payload: ApplicationCreate) -> ApplicationOut:
        now = self._now()
        try:
            with self._session() as session:
                if session.get(ProjectRow, project_id) is None:
                    raise NotFoundError(_PROJECT, project_id)
                if session.get(ApplicationRow, payload.id) is not None:
                    raise ConflictError(
                        f"{_APPLICATION}已存在：{payload.id}",
                        details={"resource": "application", "key": payload.id},
                    )
                if (
                    session.scalar(
                        select(ApplicationRow.id).where(
                            ApplicationRow.project_id == project_id,
                            ApplicationRow.name == payload.name,
                        )
                    )
                    is not None
                ):
                    raise ConflictError(
                        f"{_PROJECT}内同名{_APPLICATION}已存在：{payload.name}",
                        details={"resource": "application", "key": payload.name},
                    )
                row = ApplicationRow(
                    id=payload.id,
                    project_id=project_id,
                    name=payload.name,
                    description=payload.description,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                session.flush()
                return _application_out(row)
        except IntegrityError as exc:
            raise ConflictError(
                f"{_APPLICATION}已存在：{payload.id}",
                details={"resource": "application", "key": payload.id},
            ) from exc

    def list_applications(self, project_id: str) -> ApplicationList:
        with self._session() as session:
            if session.get(ProjectRow, project_id) is None:
                raise NotFoundError(_PROJECT, project_id)
            rows = session.scalars(
                select(ApplicationRow)
                .where(ApplicationRow.project_id == project_id)
                .order_by(ApplicationRow.created_at, ApplicationRow.id)
            ).all()
            return ApplicationList(items=tuple(_application_out(row) for row in rows))

    def get_application(self, application_id: str) -> ApplicationOut:
        with self._session() as session:
            row = session.get(ApplicationRow, application_id)
            if row is None:
                raise NotFoundError(_APPLICATION, application_id)
            return _application_out(row)

    def update_application(self, application_id: str, payload: ApplicationUpdate) -> ApplicationOut:
        changes = payload.model_dump(exclude_unset=True)
        with self._session() as session:
            row = session.get(ApplicationRow, application_id)
            if row is None:
                raise NotFoundError(_APPLICATION, application_id)
            touched = False
            if changes.get("name") is not None and changes["name"] != row.name:
                if (
                    session.scalar(
                        select(ApplicationRow.id).where(
                            ApplicationRow.project_id == row.project_id,
                            ApplicationRow.name == changes["name"],
                            ApplicationRow.id != row.id,
                        )
                    )
                    is not None
                ):
                    raise ConflictError(
                        f"{_PROJECT}内同名{_APPLICATION}已存在：{changes['name']}",
                        details={"resource": "application", "key": changes["name"]},
                    )
                row.name = changes["name"]
                touched = True
            if changes.get("description") is not None:
                row.description = changes["description"]
                touched = True
            if touched:
                row.updated_at = self._now()
            session.flush()
            return _application_out(row)

    def delete_application(self, application_id: str) -> None:
        with self._session() as session:
            row = session.get(ApplicationRow, application_id)
            if row is None:
                raise NotFoundError(_APPLICATION, application_id)
            session.delete(row)

    # ------------------------------------------------------------------ 环境
    def create_environment(self, application_id: str, payload: EnvironmentCreate) -> EnvironmentOut:
        now = self._now()
        try:
            with self._session() as session:
                if session.get(ApplicationRow, application_id) is None:
                    raise NotFoundError(_APPLICATION, application_id)
                if session.get(EnvironmentRow, payload.id) is not None:
                    raise ConflictError(
                        f"{_ENVIRONMENT}已存在：{payload.id}",
                        details={"resource": "environment", "key": payload.id},
                    )
                if (
                    session.scalar(
                        select(EnvironmentRow.id).where(
                            EnvironmentRow.application_id == application_id,
                            EnvironmentRow.name == payload.name,
                        )
                    )
                    is not None
                ):
                    raise ConflictError(
                        f"{_APPLICATION}内同名{_ENVIRONMENT}已存在：{payload.name}",
                        details={"resource": "environment", "key": payload.name},
                    )
                row = EnvironmentRow(
                    id=payload.id,
                    application_id=application_id,
                    name=payload.name,
                    base_url=payload.base_url,
                    kind=payload.kind,
                    health_status="unknown",
                    health_detail_json="{}",
                    health_checked_at=None,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                session.flush()
                return _environment_out(row)
        except IntegrityError as exc:
            raise ConflictError(
                f"{_ENVIRONMENT}已存在：{payload.id}",
                details={"resource": "environment", "key": payload.id},
            ) from exc

    def list_environments(self, application_id: str) -> EnvironmentList:
        with self._session() as session:
            if session.get(ApplicationRow, application_id) is None:
                raise NotFoundError(_APPLICATION, application_id)
            rows = session.scalars(
                select(EnvironmentRow)
                .where(EnvironmentRow.application_id == application_id)
                .order_by(EnvironmentRow.created_at, EnvironmentRow.id)
            ).all()
            return EnvironmentList(items=tuple(_environment_out(row) for row in rows))

    def get_environment(self, environment_id: str) -> EnvironmentOut:
        with self._session() as session:
            row = session.get(EnvironmentRow, environment_id)
            if row is None:
                raise NotFoundError(_ENVIRONMENT, environment_id)
            return _environment_out(row)

    def update_environment(self, environment_id: str, payload: EnvironmentUpdate) -> EnvironmentOut:
        changes = payload.model_dump(exclude_unset=True)
        with self._session() as session:
            row = session.get(EnvironmentRow, environment_id)
            if row is None:
                raise NotFoundError(_ENVIRONMENT, environment_id)
            touched = False
            if changes.get("name") is not None:
                row.name = changes["name"]
                touched = True
            if "base_url" in changes and changes["base_url"] is not None:
                row.base_url = changes["base_url"]
                touched = True
            if changes.get("kind") is not None:
                row.kind = changes["kind"]
                touched = True
            if touched:
                row.updated_at = self._now()
            session.flush()
            return _environment_out(row)

    def delete_environment(self, environment_id: str) -> None:
        with self._session() as session:
            row = session.get(EnvironmentRow, environment_id)
            if row is None:
                raise NotFoundError(_ENVIRONMENT, environment_id)
            session.delete(row)

    # ------------------------------------------------------------------ 健康检查
    def check_health(self, environment_id: str) -> HealthCheckOut:
        with self._session() as session:
            row = session.get(EnvironmentRow, environment_id)
            if row is None:
                raise NotFoundError(_ENVIRONMENT, environment_id)
            base_url = row.base_url or ""
        # 探测是慢操作：放在事务外执行（引擎约定）。
        probe = self._probe or probe_environment
        result = probe(base_url)
        checked_at = self._now()
        detail = dict(result.detail)
        with self._session() as session:
            row = session.get(EnvironmentRow, environment_id)
            if row is None:
                raise NotFoundError(_ENVIRONMENT, environment_id)
            row.health_status = result.status
            row.health_detail_json = canonical_json(detail)
            row.health_checked_at = checked_at
            row.updated_at = checked_at
        return HealthCheckOut(
            environment_id=environment_id,
            status=result.status,
            checked_at=checked_at,
            latency_ms=result.latency_ms,
            detail=detail,
        )

    # ------------------------------------------------------------------ 密钥引用
    def create_credential(self, project_id: str, payload: CredentialCreate) -> CredentialRefOut:
        vault = self._vault_or_default()
        now = self._now()
        try:
            with self._session() as session:
                if session.get(ProjectRow, project_id) is None:
                    raise NotFoundError(_PROJECT, project_id)
                if (
                    session.scalar(
                        select(CredentialRefRow.id).where(
                            CredentialRefRow.project_id == project_id,
                            CredentialRefRow.name == payload.name,
                        )
                    )
                    is not None
                ):
                    raise ConflictError(
                        f"{_PROJECT}内同名{_CREDENTIAL}已存在：{payload.name}",
                        details={"resource": "credential", "key": payload.name},
                    )
                credential_id = self._format_sequence(
                    "CRD", self._next_sequence(session, CredentialRefRow.id, "CRD")
                )
                secret_key = f"{project_id}/{credential_id.lower()}"
                row = CredentialRefRow(
                    id=credential_id,
                    project_id=project_id,
                    name=payload.name,
                    kind=payload.kind,
                    provider=vault.provider,
                    secret_ref=vault.secret_ref(secret_key),
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                session.flush()
                # 先写库内引用、最后写 keychain：keychain 失败 → SecretStoreError → 整个事务回滚，DB 无行。
                vault.set_secret(secret_key, payload.secret)
                return _credential_out(row)
        except IntegrityError as exc:
            raise ConflictError(
                f"{_CREDENTIAL}已存在：{payload.name}",
                details={"resource": "credential", "key": payload.name},
            ) from exc

    def list_credentials(self, project_id: str) -> CredentialList:
        with self._session() as session:
            if session.get(ProjectRow, project_id) is None:
                raise NotFoundError(_PROJECT, project_id)
            rows = session.scalars(
                select(CredentialRefRow)
                .where(CredentialRefRow.project_id == project_id)
                .order_by(CredentialRefRow.created_at, CredentialRefRow.id)
            ).all()
            return CredentialList(items=tuple(_credential_out(row) for row in rows))

    def delete_credential(self, project_id: str, credential_id: str) -> None:
        vault = self._vault_or_default()
        with self._session() as session:
            row = session.get(CredentialRefRow, credential_id)
            if row is None or row.project_id != project_id:
                raise NotFoundError(_CREDENTIAL, credential_id)
            secret_key = _credential_locator(row.secret_ref)
            session.delete(row)
        _best_effort_delete(vault, secret_key)

    # ------------------------------------------------------------------ 来源
    def create_source(self, project_id: str, payload: SourceCreate) -> SourceOut:
        now = self._now()
        parsed = parse_anchors(payload.content)
        with self._session() as session:
            if session.get(ProjectRow, project_id) is None:
                raise NotFoundError(_PROJECT, project_id)
            source_id = self._new_random_id(session, SourceRow.id, "SRC")
            row = SourceRow(
                id=source_id,
                project_id=project_id,
                kind=payload.kind,
                title=payload.title,
                content=payload.content,
                content_hash=sha256_hex(payload.content),
                meta_json=canonical_json(payload.meta),
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            sequence = self._next_sequence(session, SourceAnchorRow.id, "ANC")
            anchor_rows = [
                SourceAnchorRow(
                    id=self._format_sequence("ANC", sequence + offset),
                    source_id=source_id,
                    anchor_key=anchor.anchor_key,
                    section=anchor.section,
                    line_start=anchor.line_start,
                    line_end=anchor.line_end,
                    quote=anchor.quote,
                    created_at=now,
                )
                for offset, anchor in enumerate(parsed)
            ]
            session.add_all(anchor_rows)
            session.flush()
            return _source_out(row, anchor_rows)

    def list_sources(self, project_id: str) -> SourceSummaryList:
        with self._session() as session:
            if session.get(ProjectRow, project_id) is None:
                raise NotFoundError(_PROJECT, project_id)
            rows = session.scalars(
                select(SourceRow)
                .where(SourceRow.project_id == project_id)
                .order_by(SourceRow.created_at, SourceRow.id)
            ).all()
            counts: dict[str, int] = {}
            if rows:
                counts = {
                    str(source_id): int(count)
                    for source_id, count in session.execute(
                        select(SourceAnchorRow.source_id, func.count())
                        .where(SourceAnchorRow.source_id.in_([row.id for row in rows]))
                        .group_by(SourceAnchorRow.source_id)
                    ).all()
                }
            return SourceSummaryList(items=tuple(_source_summary(row, counts.get(row.id, 0)) for row in rows))

    def get_source(self, source_id: str) -> SourceOut:
        with self._session() as session:
            row = session.get(SourceRow, source_id)
            if row is None:
                raise NotFoundError(_SOURCE, source_id)
            anchors = session.scalars(
                select(SourceAnchorRow)
                .where(SourceAnchorRow.source_id == source_id)
                .order_by(SourceAnchorRow.line_start, SourceAnchorRow.line_end, SourceAnchorRow.id)
            ).all()
            return _source_out(row, anchors)

    def delete_source(self, source_id: str) -> None:
        with self._session() as session:
            row = session.get(SourceRow, source_id)
            if row is None:
                raise NotFoundError(_SOURCE, source_id)
            session.delete(row)


# ---------------------------------------------------------------------- 行 → 契约模型
def _project_out(row: ProjectRow) -> ProjectOut:
    return ProjectOut(
        id=row.id,
        name=row.name,
        description=row.description,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _application_out(row: ApplicationRow) -> ApplicationOut:
    return ApplicationOut(
        id=row.id,
        project_id=row.project_id,
        name=row.name,
        description=row.description,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _environment_out(row: EnvironmentRow) -> EnvironmentOut:
    return EnvironmentOut(
        id=row.id,
        application_id=row.application_id,
        name=row.name,
        base_url=row.base_url,
        kind=row.kind,
        health_status=row.health_status,
        health_detail=_load_json_object(row.health_detail_json),
        health_checked_at=row.health_checked_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _credential_out(row: CredentialRefRow) -> CredentialRefOut:
    return CredentialRefOut(
        id=row.id,
        project_id=row.project_id,
        name=row.name,
        kind=row.kind,
        provider=row.provider,
        secret_ref=row.secret_ref,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _source_summary(row: SourceRow, anchor_count: int) -> SourceSummary:
    return SourceSummary(
        id=row.id,
        project_id=row.project_id,
        kind=row.kind,
        title=row.title,
        content_hash=row.content_hash,
        anchor_count=anchor_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _source_out(row: SourceRow, anchors: Sequence[SourceAnchorRow]) -> SourceOut:
    return SourceOut(
        id=row.id,
        project_id=row.project_id,
        kind=row.kind,
        title=row.title,
        content=row.content,
        content_hash=row.content_hash,
        meta=_load_json_object(row.meta_json),
        anchors=tuple(_anchor_out(anchor) for anchor in anchors),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _anchor_out(row: SourceAnchorRow) -> SourceAnchorOut:
    return SourceAnchorOut(
        id=row.id,
        anchor_key=row.anchor_key,
        section=row.section,
        line_start=row.line_start,
        line_end=row.line_end,
        quote=row.quote,
    )


def _load_json_object(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _credential_locator(secret_ref: str) -> str:
    """从 `keyring:<service>:<key>` 取出 key 部分（兼容历史/缺省形状）。"""
    parts = secret_ref.split(":", 2)
    if len(parts) == 3 and parts[0] == "keyring":
        return parts[2]
    return secret_ref


def _best_effort_delete(vault: KeyringVault, secret_key: str) -> None:
    """删除凭据时尽力清理 keychain 条目；keychain 故障只告警，不让删除请求失败。"""
    try:
        vault.delete_secret(secret_key)
    except SecretStoreError:
        logger.warning(
            "projects.credential_keyring_delete_failed service=%s key=%s",
            vault.service_name,
            secret_key,
        )


__all__ = [
    "HEALTH_CHECK_TIMEOUT_S",
    "ConflictError",
    "ProbeResult",
    "ProjectsService",
    "probe_environment",
]
