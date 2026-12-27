"""CaseSpec 草稿 / 评审 / 版本 diff 领域服务（T3-7 / G3-4）。

对齐 ``docs/contracts/ms3-api-contract.md`` §4 / §4.1 / §1.4：

- 草稿创建：新建 ``case_entity`` + v1 ``case_version``；``spec.version`` 归一为 1、
  ``spec.status`` 归一为 ``draft``；空断言允许保存；``case_id`` 重复 → 409 ``conflict``。
- 草稿保存：最新版本为 ``draft``（且非 ``review_status=approved``）时原地更新，
  version 不变；最新版本为 ``reviewed/active/deprecated`` 或不存在时新增 ``version+1`` 草稿。
  新增版本时旧版本全部标 ``stale=true`` / ``stale_reason="spec_updated_to_v<N>"``，
  并重置下游（关联任务的 ``compile/dry_run/commit`` 阶段 + 编译产物 / dry-run 记录）。
- 不可变：``review_status=approved`` 或 ``status != draft`` 的版本禁止原地修改。
- 评审：仅 ``draft`` 且 ``review_status in (pending, rejected)`` 可评审；先跑空断言守卫
  （``ensure_assertions_ready(spec, GuardStage.REVIEW)``）；approve → approved/reviewed，
  reject → rejected/保持 draft（comment 必填由契约模型校验）；每次追加 ``case_review`` 记录。
- 下游重置：关联任务通过 ``task.goal/source``、阶段 ``input_json/output_json``、
  产物 ``name/meta_json`` 中出现的 ``case_id`` 识别（T3-8 写入阶段 / 产物时请带 ``case_id``）。
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from traceproof.core.contracts.base import canonical_json, content_hash
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.enums import CaseStatus, GuardStage
from traceproof.core.contracts.ms3 import (
    DownstreamResetOut,
    SpecChange,
    SpecDiffResponse,
    SpecDraftCreate,
    SpecDraftUpdate,
    SpecReviewOut,
    SpecReviewRequest,
    SpecReviewResponse,
    SpecSaveResponse,
    SpecVersionList,
    SpecVersionOut,
    SpecVersionSummary,
)
from traceproof.db.base import utcnow
from traceproof.db.models import (
    ArtifactRow,
    CaseEntityRow,
    CaseReviewRow,
    CaseVersionRow,
    ProjectRow,
    StageRow,
    TaskRow,
)
from traceproof.generation.cases_repo import case_lock
from traceproof.generation.guards import ensure_assertions_ready
from traceproof.orchestrator.errors import (
    InvalidInputError,
    InvalidStateError,
    NotFoundError,
    OrchestrationError,
)

if TYPE_CHECKING:
    from traceproof.orchestrator.store import OrchestrationStore

__all__ = [
    "DOWNSTREAM_STAGE_KEYS",
    "ConflictError",
    "SpecDraftService",
    "diff_specs",
]

DOWNSTREAM_STAGE_KEYS: tuple[str, ...] = ("compile", "dry_run", "commit")
_ID_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_ID_CODE_LENGTH = 8

_CASE = "用例"
_CASE_VERSION = "用例版本"
_PROJECT = "项目"

# 失败 / 终态 / 运行中任务不把状态改回 waiting_human（failed 的 error 证据必须保留；
# running 由外层直接跳过重置，避免抢走 worker 的租约）。
_TASK_STATUS_PRESERVE = frozenset({"failed", "cancelled", "archived", "succeeded"})
_TASK_RUNNING = "running"


class ConflictError(OrchestrationError):
    """唯一键冲突（错误信封 ``conflict`` / HTTP 409）。"""

    code = "conflict"
    status_code = 409


def _normalize_spec(spec: CaseSpec, *, version: int, status: CaseStatus) -> CaseSpec:
    """按落库规则归一 ``version`` / ``status``（重新校验，避免绕过契约校验器）。"""
    data = spec.model_dump(mode="json")
    data["version"] = version
    data["status"] = status.value
    return CaseSpec.model_validate(data)


def _dump_spec(spec: CaseSpec) -> str:
    return canonical_json(spec.model_dump(mode="json"))


def _load_spec(spec_json: str) -> CaseSpec:
    return CaseSpec.model_validate_json(spec_json)


def _version_out(row: CaseVersionRow, spec: CaseSpec) -> SpecVersionOut:
    return SpecVersionOut(
        case_id=row.case_id,
        version=row.version,
        status=CaseStatus(row.status),
        review_status=row.review_status,
        stale=bool(row.stale),
        stale_reason=row.stale_reason,
        spec=spec,
        spec_hash=row.spec_hash,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _version_summary(row: CaseVersionRow) -> SpecVersionSummary:
    return SpecVersionSummary(
        case_id=row.case_id,
        version=row.version,
        status=CaseStatus(row.status),
        review_status=row.review_status,
        stale=bool(row.stale),
        stale_reason=row.stale_reason,
        spec_hash=row.spec_hash,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _pointer_token(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


def _diff_values(before: Any, after: Any, path: str, changes: list[SpecChange]) -> None:
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            child = f"{path}/{_pointer_token(str(key))}"
            if key not in before:
                changes.append(SpecChange(path=child, change="added", before=None, after=after[key]))
            elif key not in after:
                changes.append(SpecChange(path=child, change="removed", before=before[key], after=None))
            else:
                _diff_values(before[key], after[key], child, changes)
        return
    if isinstance(before, list) and isinstance(after, list):
        common = min(len(before), len(after))
        for index in range(common):
            _diff_values(before[index], after[index], f"{path}/{index}", changes)
        for index in range(common, len(before)):
            changes.append(
                SpecChange(path=f"{path}/{index}", change="removed", before=before[index], after=None)
            )
        for index in range(common, len(after)):
            changes.append(
                SpecChange(path=f"{path}/{index}", change="added", before=None, after=after[index])
            )
        return
    if type(before) is not type(after) or before != after:
        changes.append(SpecChange(path=path or "/", change="changed", before=before, after=after))


def diff_specs(before: CaseSpec, after: CaseSpec) -> tuple[SpecChange, ...]:
    """两个 CaseSpec 的字段级 diff（RFC 6901 JSON pointer 路径，顺序确定）。"""
    changes: list[SpecChange] = []
    _diff_values(before.model_dump(mode="json"), after.model_dump(mode="json"), "", changes)
    return tuple(changes)


def _mentions_case(raw: str | None, case_id: str) -> bool:
    """文本 / JSON 中是否以完整 token 出现 ``case_id``（避免前缀误伤）。

    左侧边界允许 ``-``（兼容 ``bundle-TC-SAMPLE-01.zip`` 这类产物命名），
    因此 ``TC-X-TC-SAMPLE-01`` 会被视为命中；右侧边界排除 ``-``，
    避免把 ``TC-SAMPLE-01-02`` 误判为 ``TC-SAMPLE-01``。
    """
    if not raw or case_id not in raw:
        return False
    pattern = rf"(?<![A-Za-z0-9_]){re.escape(case_id)}(?![A-Za-z0-9_-])"
    return re.search(pattern, raw) is not None


def _meta_case_id(meta_json: str | None) -> str | None:
    """从产物 meta_json 中读取显式 ``case_id``（无法解析 / 缺失返回 None）。"""
    if not meta_json:
        return None
    try:
        data = json.loads(meta_json)
    except (TypeError, ValueError):
        return None
    if isinstance(data, dict):
        value = data.get("case_id")
        if isinstance(value, str) and value:
            return value
    return None


def _mentions_other_case(
    raw_parts: tuple[str | None, ...], case_id: str, known_case_ids: tuple[str, ...]
) -> bool:
    """文本里是否出现其它已注册用例的 ``case_id``（避免误伤同任务其它 case）。"""
    return any(
        other != case_id and any(_mentions_case(raw, other) for raw in raw_parts) for other in known_case_ids
    )


def _stage_claimed_by_other_case(
    artifacts: list[ArtifactRow],
    stage_id: str,
    case_id: str,
    known_case_ids: tuple[str, ...],
) -> bool:
    """该阶段是否有显式指向其它 case 的产物（meta.case_id 或产物名含其它 case_id）。"""
    for artifact in artifacts:
        if artifact.stage_id != stage_id:
            continue
        meta_case = _meta_case_id(artifact.meta_json)
        if meta_case is not None and meta_case != case_id:
            return True
        if any(other != case_id and _mentions_case(artifact.name, other) for other in known_case_ids):
            return True
    return False


class SpecDraftService:
    """CaseSpec 同步领域服务：FastAPI 同步端点直接调用（短事务，风格同 ProjectsService）。"""

    def __init__(
        self,
        engine: Engine,
        *,
        store: OrchestrationStore | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._store = store
        self._clock = clock or utcnow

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

    def _audit(
        self,
        session: Session,
        *,
        actor: str,
        action: str,
        resource: str,
        now: datetime,
        before: Any = None,
        after: Any = None,
    ) -> None:
        if self._store is None:
            return
        self._store._append_audit(
            session,
            actor=actor,
            action=action,
            resource=resource,
            now=now,
            before=before,
            after=after,
        )

    @staticmethod
    def _require_project(session: Session, project_id: str) -> ProjectRow:
        project = session.get(ProjectRow, project_id)
        if project is None:
            raise NotFoundError(_PROJECT, project_id)
        return project

    @staticmethod
    def _require_entity(session: Session, project_id: str, case_id: str) -> CaseEntityRow:
        entity = session.get(CaseEntityRow, case_id)
        if entity is None or entity.project_id != project_id:
            raise NotFoundError(_CASE, case_id)
        return entity

    @staticmethod
    def _latest_version(session: Session, entity: CaseEntityRow) -> CaseVersionRow | None:
        row = session.scalar(
            select(CaseVersionRow).where(
                CaseVersionRow.case_id == entity.id,
                CaseVersionRow.version == entity.current_version,
            )
        )
        if row is not None:
            return row
        return session.scalar(
            select(CaseVersionRow)
            .where(CaseVersionRow.case_id == entity.id)
            .order_by(CaseVersionRow.version.desc())
            .limit(1)
        )

    # ------------------------------------------------------------------ 草稿创建
    def create_draft(self, project_id: str, payload: SpecDraftCreate) -> SpecVersionOut:
        now = self._now()
        raw = payload.spec
        spec = _normalize_spec(raw, version=1, status=CaseStatus.DRAFT)
        case_id = spec.case_id
        try:
            with self._session() as session:
                self._require_project(session, project_id)
                if payload.task_id is not None:
                    task = session.get(TaskRow, payload.task_id)
                    if task is None or task.project_id != project_id:
                        raise NotFoundError("任务", payload.task_id)
                if session.get(CaseEntityRow, case_id) is not None:
                    raise ConflictError(
                        f"{_CASE}已存在：{case_id}",
                        details={"resource": "case", "key": case_id},
                    )
                entity = CaseEntityRow(
                    id=case_id,
                    project_id=project_id,
                    title=spec.title,
                    priority=spec.priority,
                    scenario_type=spec.scenario_type.value,
                    status=CaseStatus.DRAFT.value,
                    source_task_id=payload.task_id,
                    current_version=1,
                    created_at=now,
                    updated_at=now,
                )
                session.add(entity)
                session.flush()
                version_row = CaseVersionRow(
                    id=self._new_random_id(session, CaseVersionRow.id, "CV"),
                    case_id=case_id,
                    version=1,
                    status=CaseStatus.DRAFT.value,
                    review_status="pending",
                    spec_json=_dump_spec(spec),
                    spec_hash=content_hash(spec),
                    stale=False,
                    stale_reason=None,
                    created_by=payload.actor,
                    created_at=now,
                    updated_at=now,
                )
                session.add(version_row)
                session.flush()
                self._audit(
                    session,
                    actor=payload.actor,
                    action="spec.draft_created",
                    resource=f"case:{case_id}@v1",
                    now=now,
                    after={"version": 1, "spec_hash": version_row.spec_hash, "status": "draft"},
                )
                return _version_out(version_row, spec)
        except IntegrityError as exc:
            raise ConflictError(
                f"{_CASE}已存在：{case_id}",
                details={"resource": "case", "key": case_id},
            ) from exc

    # ------------------------------------------------------------------ 查询
    def list_latest(
        self,
        project_id: str,
        *,
        status: CaseStatus | str | None = None,
        stale: bool | None = None,
    ) -> SpecVersionList:
        status_value: str | None = None
        if status is not None:
            try:
                status_value = CaseStatus(status).value
            except ValueError as exc:
                allowed = ", ".join(item.value for item in CaseStatus)
                raise InvalidInputError(
                    f"未知的用例状态：{status}（允许：{allowed}）",
                    details={"status": str(status), "allowed": [item.value for item in CaseStatus]},
                ) from exc
        with self._session() as session:
            self._require_project(session, project_id)
            entities = session.scalars(
                select(CaseEntityRow)
                .where(CaseEntityRow.project_id == project_id)
                .order_by(CaseEntityRow.created_at, CaseEntityRow.id)
            ).all()
            items: list[SpecVersionSummary] = []
            for entity in entities:
                row = self._latest_version(session, entity)
                if row is None:
                    continue
                if status_value is not None and row.status != status_value:
                    continue
                if stale is not None and bool(row.stale) is not stale:
                    continue
                items.append(_version_summary(row))
            return SpecVersionList(items=tuple(items))

    def list_versions(self, project_id: str, case_id: str) -> SpecVersionList:
        with self._session() as session:
            self._require_project(session, project_id)
            self._require_entity(session, project_id, case_id)
            rows = session.scalars(
                select(CaseVersionRow)
                .where(CaseVersionRow.case_id == case_id)
                .order_by(CaseVersionRow.version)
            ).all()
            return SpecVersionList(items=tuple(_version_summary(row) for row in rows))

    def get_version(self, project_id: str, case_id: str, version: int) -> SpecVersionOut:
        with self._session() as session:
            self._require_project(session, project_id)
            self._require_entity(session, project_id, case_id)
            row = session.scalar(
                select(CaseVersionRow).where(
                    CaseVersionRow.case_id == case_id, CaseVersionRow.version == version
                )
            )
            if row is None:
                raise NotFoundError(_CASE_VERSION, f"{case_id}@v{version}")
            return _version_out(row, _load_spec(row.spec_json))

    # ------------------------------------------------------------------ 草稿保存
    def save_draft(self, project_id: str, case_id: str, payload: SpecDraftUpdate) -> SpecSaveResponse:
        now = self._now()
        if payload.spec.case_id != case_id:
            raise InvalidInputError(
                "spec.case_id 与路径不一致",
                details={"path_case_id": case_id, "spec_case_id": payload.spec.case_id},
            )
        with case_lock(case_id), self._session() as session:
            self._require_project(session, project_id)
            entity = session.get(CaseEntityRow, case_id)
            created_entity = False
            latest: CaseVersionRow | None = None
            new_version = 1
            if entity is None:
                spec = _normalize_spec(payload.spec, version=1, status=CaseStatus.DRAFT)
                entity = CaseEntityRow(
                    id=case_id,
                    project_id=project_id,
                    title=spec.title,
                    priority=spec.priority,
                    scenario_type=spec.scenario_type.value,
                    status=CaseStatus.DRAFT.value,
                    current_version=1,
                    created_at=now,
                    updated_at=now,
                )
                session.add(entity)
                session.flush()
                created_entity = True
            else:
                if entity.project_id != project_id:
                    raise NotFoundError(_CASE, f"{project_id}/{case_id}")
                latest = self._latest_version(session, entity)

            can_update_in_place = (
                not created_entity
                and latest is not None
                and latest.status == CaseStatus.DRAFT.value
                and latest.review_status != "approved"
            )
            if can_update_in_place:
                assert latest is not None
                spec = _normalize_spec(payload.spec, version=latest.version, status=CaseStatus.DRAFT)
                before = {
                    "version": latest.version,
                    "spec_hash": latest.spec_hash,
                    "review_status": latest.review_status,
                }
                latest.spec_json = _dump_spec(spec)
                latest.spec_hash = content_hash(spec)
                latest.status = CaseStatus.DRAFT.value
                latest.review_status = "pending"
                latest.updated_at = now
                version_row = latest
                entity.current_version = latest.version
                entity.status = CaseStatus.DRAFT.value
                entity.title = spec.title
                entity.priority = spec.priority
                entity.scenario_type = spec.scenario_type.value
                entity.updated_at = now
                session.flush()
                self._audit(
                    session,
                    actor=payload.actor,
                    action="spec.draft_saved",
                    resource=f"case:{case_id}@v{latest.version}",
                    now=now,
                    before=before,
                    after={"version": latest.version, "spec_hash": latest.spec_hash, "status": "draft"},
                )
            else:
                if created_entity:
                    new_version = 1
                else:
                    new_version = (latest.version if latest is not None else entity.current_version) + 1
                spec = _normalize_spec(payload.spec, version=new_version, status=CaseStatus.DRAFT)
                previous_versions = session.scalars(
                    select(CaseVersionRow)
                    .where(CaseVersionRow.case_id == case_id)
                    .order_by(CaseVersionRow.version)
                ).all()
                stale_reason = f"spec_updated_to_v{new_version}"
                for old in previous_versions:
                    old.stale = True
                    old.stale_reason = stale_reason
                version_row = CaseVersionRow(
                    id=self._new_random_id(session, CaseVersionRow.id, "CV"),
                    case_id=case_id,
                    version=new_version,
                    status=CaseStatus.DRAFT.value,
                    review_status="pending",
                    spec_json=_dump_spec(spec),
                    spec_hash=content_hash(spec),
                    stale=False,
                    stale_reason=None,
                    created_by=payload.actor,
                    created_at=now,
                    updated_at=now,
                )
                session.add(version_row)
                entity.current_version = new_version
                entity.status = CaseStatus.DRAFT.value
                entity.title = spec.title
                entity.priority = spec.priority
                entity.scenario_type = spec.scenario_type.value
                entity.updated_at = now
                session.flush()
                self._audit(
                    session,
                    actor=payload.actor,
                    action="spec.draft_version_created",
                    resource=f"case:{case_id}@v{new_version}",
                    now=now,
                    before={"version": latest.version if latest is not None else None},
                    after={
                        "version": new_version,
                        "spec_hash": version_row.spec_hash,
                        "status": "draft",
                        "stale_versions": stale_reason,
                    },
                )

            downstream = self._reset_downstream(
                session,
                project_id=project_id,
                case_id=case_id,
                source_task_id=entity.source_task_id,
                target_version=version_row.version,
                actor=payload.actor,
                now=now,
            )
            return SpecSaveResponse(spec_version=_version_out(version_row, spec), downstream=downstream)

    # ------------------------------------------------------------------ 下游重置
    def _reset_downstream(
        self,
        session: Session,
        *,
        project_id: str,
        case_id: str,
        source_task_id: str | None = None,
        target_version: int,
        actor: str,
        now: datetime,
    ) -> DownstreamResetOut:
        tasks = session.scalars(
            select(TaskRow).where(TaskRow.project_id == project_id).order_by(TaskRow.id)
        ).all()
        known_case_ids = tuple(
            session.scalars(select(CaseEntityRow.id).where(CaseEntityRow.project_id == project_id)).all()
        )
        artifacts_marked = 0
        reset_stage_keys: set[str] = set()
        task_status: str | None = None

        for task in tasks:
            # running 任务由 worker 持有租约：重置会与执行交错并触发重新领取，直接跳过。
            if task.status == _TASK_RUNNING:
                continue
            stages = session.scalars(
                select(StageRow).where(StageRow.task_id == task.id).order_by(StageRow.seq)
            ).all()
            artifacts = session.scalars(
                select(ArtifactRow).where(ArtifactRow.task_id == task.id).order_by(ArtifactRow.id)
            ).all()

            downstream_stages = [s for s in stages if s.key in DOWNSTREAM_STAGE_KEYS]
            downstream_stage_ids = {s.id for s in downstream_stages}
            mentioned_stage_ids = {
                s.id
                for s in stages
                if _mentions_case(s.input_json, case_id) or _mentions_case(s.output_json, case_id)
            }
            direct_artifacts = [
                a
                for a in artifacts
                if _mentions_case(a.name, case_id) or _mentions_case(a.meta_json, case_id)
            ]
            direct_ids = {a.id for a in direct_artifacts}
            # 阶段输入/输出提到该 case 时，只把该阶段里“未显式指向其它 case”的产物算作本 case；
            # 阶段里其它 case 的产物（name/meta 含别的 case_id）不能被一并吞掉。
            stage_assoc_artifacts = [
                a
                for a in artifacts
                if a.id not in direct_ids
                and a.stage_id in mentioned_stage_ids
                and not _mentions_other_case((a.name, a.meta_json), case_id, known_case_ids)
                and _meta_case_id(a.meta_json) in (None, case_id)
            ]
            linked_artifact_rows = [*direct_artifacts, *stage_assoc_artifacts]
            linked_stage_ids = set(mentioned_stage_ids)
            linked_stage_ids.update(a.stage_id for a in linked_artifact_rows if a.stage_id is not None)
            fine_grained = bool(mentioned_stage_ids or linked_artifact_rows)
            meta_linked = any(_meta_case_id(a.meta_json) == case_id for a in linked_artifact_rows)
            explicit_linked = source_task_id is not None and task.id == source_task_id
            text_linked = _mentions_case(task.goal, case_id) or _mentions_case(task.source, case_id)
            task_linked = fine_grained or explicit_linked or text_linked
            if not task_linked:
                continue

            # 仅当没有强 case 级关联（阶段输入/输出提及，或产物 meta_json 显式写 case_id），
            # 只能靠 task.goal/source 文本、source_task_id 或仅产物名命中时，才退回整任务
            # 下游重置的旧语义；仍排除显式属于其它 case 的产物/阶段。
            fallback = not (mentioned_stage_ids or meta_linked) and (
                explicit_linked or text_linked or bool(linked_artifact_rows)
            )
            if fallback:
                linked_artifacts = [
                    a
                    for a in artifacts
                    if a.stage_id in downstream_stage_ids
                    and not _mentions_other_case((a.name, a.meta_json), case_id, known_case_ids)
                    and _meta_case_id(a.meta_json) in (None, case_id)
                ]
                candidate_stages = [
                    s
                    for s in downstream_stages
                    if not _mentions_other_case((s.input_json, s.output_json), case_id, known_case_ids)
                    and not _stage_claimed_by_other_case(artifacts, s.id, case_id, known_case_ids)
                ]
            else:
                linked_artifacts = linked_artifact_rows
                candidate_stages = [s for s in downstream_stages if s.id in linked_stage_ids]

            task_changed = False
            task_marked = 0
            stale_artifact_stage_ids: set[str] = set()
            for artifact in linked_artifacts:
                if artifact.status != "stale":
                    artifact.status = "stale"
                    artifacts_marked += 1
                    task_marked += 1
                    task_changed = True
                    if artifact.stage_id is not None:
                        stale_artifact_stage_ids.add(artifact.stage_id)
            # 仅当阶段已有执行痕迹（非 pending / attempt>0 / 残留 error / 非空输出）才需要重置，
            # 或本次有本 case 的产物刚被标 stale（其所属阶段即使 pending 也计入）；
            # 已 stale 产物且阶段无痕迹时不再重复计入 reset_stages。
            stages_to_reset = [
                s
                for s in candidate_stages
                if (
                    s.status != "pending"
                    or s.attempt > 0
                    or s.error_json is not None
                    or s.output_json not in ("{}", "", None)
                    or s.id in stale_artifact_stage_ids
                )
            ]
            if not stages_to_reset and not task_changed:
                continue

            stage_before = {
                stage.key: {
                    "status": stage.status,
                    "attempt": stage.attempt,
                    "error_json": stage.error_json,
                    "output_json": stage.output_json,
                }
                for stage in stages_to_reset
            }
            task_before = {
                "task_id": task.id,
                "status": task.status,
                "error_json": task.error_json,
                "lease_owner": task.lease_owner,
                "lease_until": task.lease_until,
                "stages": stage_before,
            }
            task_reset_stages: list[str] = []
            for stage in stages_to_reset:
                stage.status = "pending"
                stage.attempt = 0
                stage.error_json = None
                stage.started_at = None
                stage.ended_at = None
                stage.output_json = "{}"
                reset_stage_keys.add(stage.key)
                task_reset_stages.append(stage.key)

            # failed / cancelled / archived / succeeded 保留原状态与 error_json 证据（如
            # budget_exceeded），只重置下游阶段/产物；其余非运行态任务回到 waiting_human。
            if task.status not in _TASK_STATUS_PRESERVE:
                task.status = "waiting_human"
                task.error_json = None
                task.lease_owner = None
                task.lease_until = None
                task.updated_at = now
                task_status = "waiting_human"
            self._audit(
                session,
                actor=actor,
                action="spec.downstream_reset",
                resource=f"case:{case_id}@v{target_version}",
                now=now,
                before=task_before,
                after={
                    "task_id": task.id,
                    "status": task.status,
                    "error_json": task.error_json,
                    "lease_owner": task.lease_owner,
                    "lease_until": task.lease_until,
                    "reset_stages": sorted(task_reset_stages, key=DOWNSTREAM_STAGE_KEYS.index),
                    "artifacts_marked_stale": task_marked,
                },
            )

        ordered_stages = tuple(key for key in DOWNSTREAM_STAGE_KEYS if key in reset_stage_keys)
        return DownstreamResetOut(
            reset_stages=ordered_stages,
            artifacts_marked_stale=artifacts_marked,
            task_status=task_status,
        )

    # ------------------------------------------------------------------ 评审
    def review(
        self,
        project_id: str,
        case_id: str,
        version: int,
        payload: SpecReviewRequest,
    ) -> SpecReviewResponse:
        now = self._now()
        with self._session() as session:
            self._require_project(session, project_id)
            entity = self._require_entity(session, project_id, case_id)
            row = session.scalar(
                select(CaseVersionRow).where(
                    CaseVersionRow.case_id == case_id, CaseVersionRow.version == version
                )
            )
            if row is None:
                raise NotFoundError(_CASE_VERSION, f"{case_id}@v{version}")
            if payload.version is not None and payload.version != version:
                raise InvalidInputError(
                    "请求体 version 与路径不一致",
                    details={"path_version": version, "body_version": payload.version},
                )
            if row.status != CaseStatus.DRAFT.value or row.review_status not in (
                "pending",
                "rejected",
            ):
                raise InvalidStateError(
                    f"版本 {case_id}@v{version} 当前不可评审（status={row.status}, "
                    f"review_status={row.review_status}）",
                    details={
                        "case_id": case_id,
                        "version": version,
                        "status": row.status,
                        "review_status": row.review_status,
                    },
                )
            spec = _load_spec(row.spec_json)
            ensure_assertions_ready(spec, GuardStage.REVIEW)
            before = {"status": row.status, "review_status": row.review_status}
            if payload.action == "approve":
                spec = _normalize_spec(spec, version=version, status=CaseStatus.REVIEWED)
                row.spec_json = _dump_spec(spec)
                row.spec_hash = content_hash(spec)
                row.status = CaseStatus.REVIEWED.value
                row.review_status = "approved"
            else:
                row.status = CaseStatus.DRAFT.value
                row.review_status = "rejected"
            row.updated_at = now
            review_row = CaseReviewRow(
                id=self._new_random_id(session, CaseReviewRow.id, "CRV"),
                case_id=case_id,
                version=version,
                action=payload.action,
                comment=payload.comment,
                actor=payload.actor,
                created_at=now,
            )
            session.add(review_row)
            if entity.current_version == version:
                entity.status = row.status
                entity.updated_at = now
            session.flush()
            self._audit(
                session,
                actor=payload.actor,
                action=f"spec.review.{payload.action}",
                resource=f"case:{case_id}@v{version}",
                now=now,
                before=before,
                after={
                    "status": row.status,
                    "review_status": row.review_status,
                    "spec_hash": row.spec_hash,
                    "review_id": review_row.id,
                },
            )
            return SpecReviewResponse(
                spec_version=_version_out(row, spec),
                review=SpecReviewOut(
                    id=review_row.id,
                    case_id=case_id,
                    version=version,
                    action=payload.action,
                    comment=payload.comment,
                    actor=payload.actor,
                    created_at=now,
                ),
            )

    # ------------------------------------------------------------------ 版本 diff
    def diff(
        self,
        project_id: str,
        case_id: str,
        *,
        from_version: int,
        to_version: int,
    ) -> SpecDiffResponse:
        with self._session() as session:
            self._require_project(session, project_id)
            self._require_entity(session, project_id, case_id)
            rows: dict[int, CaseVersionRow] = {}
            for version in (from_version, to_version):
                if version in rows:
                    continue
                row = session.scalar(
                    select(CaseVersionRow).where(
                        CaseVersionRow.case_id == case_id, CaseVersionRow.version == version
                    )
                )
                if row is None:
                    raise NotFoundError(_CASE_VERSION, f"{case_id}@v{version}")
                rows[version] = row
            before_row = rows[from_version]
            after_row = rows[to_version]
            before_spec = _load_spec(before_row.spec_json)
            after_spec = _load_spec(after_row.spec_json)
            return SpecDiffResponse(
                case_id=case_id,
                from_version=from_version,
                to_version=to_version,
                from_hash=before_row.spec_hash,
                to_hash=after_row.spec_hash,
                changes=diff_specs(before_spec, after_spec),
            )
