"""用例库领域服务与纯函数（T4-1 / G4-1）。

对齐 ``docs/contracts/ms4-api-contract.md`` §3.1 与 ``docs/plan/multi-agent-execution-plan.md`` T4-1：

- 实体 + 不可变版本：``case_entity`` 保存检索字段（标题 / 优先级 / 场景类型 / 状态 / 标签 /
  负责人 / 旅程 / ``source_task_id`` / ``current_version``），``case_version`` 只追加不回写；
  新版本号 = 当前最大版本 + 1（连续递增），旧版本统一标 ``stale=true``。
- 状态机：``draft → reviewed → active → deprecated``；``reviewed → deprecated`` 直接弃用，
  ``active → deprecated``，``deprecated`` 为终态。每次迁移追加一条 ``case_review``
  （``approve`` / ``activate`` / ``deprecate``）并写审计；迁移同时把版本的 ``spec.status``
  同步为新状态（与 ``spec_draft`` 的评审 / 入库一致）。
- 守卫：创建 / 追加版本 / 评审通过时都先跑 ``ensure_assertions_ready(spec, GuardStage.REVIEW)``
  （空断言草稿不得进入用例库可执行资产）；不改变 MS3 ``spec_draft`` 行为（草稿仍允许空断言）。
- 复用：``SpecDraftService`` 的 ``session`` / ``_new_random_id`` / ``_audit`` / ``_reset_downstream``，
  以及 ``diff_specs``、``_normalize_spec``、``_dump_spec``、``_load_spec``、``_version_out``、
  ``_version_summary``；不复制 / 不修改 ``generation/spec_draft.py``。
- 兼容旧数据：MS3 ``spec_draft`` 创建的 ``case_entity`` 未写 ``tags_json`` / ``journey`` /
  ``owner``；读取时以最新版本 ``spec`` 的 ``tags`` / ``journey`` 兜底（``owner`` 缺省为 ``None``）。
- 弃用语义（供 T4-6 ``sets.py`` 复用的纯函数）：``evaluate_member(kind, status)`` 返回
  ``(included, executable)``：静态集保留 ``deprecated`` 成员但 ``executable=false``；
  动态集求值中 ``deprecated`` 用例不出现（``included=false``）；仅 ``active`` 可执行。
- 版本 diff：``diff_case_specs`` 为纯函数结构化差异（标题 / 优先级 / 场景类型 / 权限级别 /
  旅程 / 备注 / 前置条件 / 数据 / 标签 / 步骤 / 断言）；``GET /api/cases/{case_id}/diff`` 同时
  返回 MS3 ``diff_specs`` 的字段级 JSON Pointer 变更与 ``structured``。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from traceproof.core.contracts.base import (
    CaseId,
    CasePriority,
    CaseVersion,
    ContractModel,
    ProjectId,
    SetId,
    Sha256,
    TaskId,
    UtcDatetime,
    canonical_json,
    content_hash,
)
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.enums import (
    CaseStatus,
    GuardStage,
    ScenarioType,
    TestSetKind,
    TestSetStatus,
)
from traceproof.core.contracts.ms3 import (
    DownstreamResetOut,
    SpecChange,
    SpecVersionOut,
    SpecVersionSummary,
)
from traceproof.db.base import utcnow
from traceproof.db.models import (
    CaseEntityRow,
    CaseReviewRow,
    CaseVersionRow,
    ProjectRow,
    TaskRow,
    TestSetRefRow,
    TestSetRow,
)
from traceproof.generation.cases_repo import case_lock
from traceproof.generation.guards import ensure_assertions_ready
from traceproof.generation.spec_draft import (
    ConflictError,
    SpecDraftService,
    _dump_spec,
    _load_spec,
    _normalize_spec,
    _version_out,
    _version_summary,
    diff_specs,
)
from traceproof.orchestrator.errors import InvalidInputError, InvalidStateError, NotFoundError

if TYPE_CHECKING:
    from traceproof.orchestrator.store import OrchestrationStore

__all__ = [
    "CASE_STATUS_TRANSITIONS",
    "CaseCreateInput",
    "CaseDetailOut",
    "CaseDiffOut",
    "CaseLibraryService",
    "CaseListOut",
    "CaseOut",
    "CaseReviewOut",
    "CaseSaveOut",
    "CaseSetRefOut",
    "CaseSetsOut",
    "CaseStructuredDiff",
    "CaseTransitionInput",
    "CaseTransitionOut",
    "CaseVersionCreate",
    "FieldDiff",
    "KeyedItemsDiff",
    "TagsDiff",
    "diff_case_specs",
    "dynamic_member_eligible",
    "evaluate_member",
    "is_executable_status",
    "static_member_executable",
    "tags_from_json",
    "tags_to_json",
]

_CASE = "用例"
_CASE_VERSION = "用例版本"
_PROJECT = "项目"
_TASK = "任务"
_MAX_CASE_VERSION = 9999
_PRIORITY_VALUES = frozenset({"P0", "P1", "P2", "P3"})

#: 用例状态机：仅允许以下定向迁移（`deprecated` 为终态）。
CASE_STATUS_TRANSITIONS: Mapping[CaseStatus, tuple[CaseStatus, ...]] = {
    CaseStatus.DRAFT: (CaseStatus.REVIEWED,),
    CaseStatus.REVIEWED: (CaseStatus.ACTIVE, CaseStatus.DEPRECATED),
    CaseStatus.ACTIVE: (CaseStatus.DEPRECATED,),
    CaseStatus.DEPRECATED: (),
}


# ------------------------------------------------------------------ 契约模型（响应 / 输入扩展）
class CaseOut(ContractModel):
    """用例实体（`case_entity` 视图）。"""

    id: CaseId
    project_id: ProjectId
    title: str = Field(min_length=1, max_length=200)
    priority: CasePriority
    scenario_type: ScenarioType
    status: CaseStatus
    tags: tuple[str, ...] = ()
    owner: str | None = None
    journey: str | None = None
    source_task_id: TaskId | None = None
    current_version: CaseVersion
    created_at: UtcDatetime
    updated_at: UtcDatetime


class CaseListOut(ContractModel):
    items: tuple[CaseOut, ...] = ()
    total: int = Field(ge=0)


class CaseSetRefOut(ContractModel):
    id: SetId
    name: str = Field(min_length=1, max_length=80)
    kind: TestSetKind
    status: TestSetStatus


class CaseSetsOut(ContractModel):
    case_id: CaseId
    sets: tuple[CaseSetRefOut, ...] = ()


class CaseDetailOut(ContractModel):
    """`GET /api/cases/{case_id}`：用例实体 + 版本摘要（升序）+ 当前版本全量（含 spec）。"""

    case: CaseOut
    versions: tuple[SpecVersionSummary, ...] = ()
    current_version: SpecVersionOut


class CaseCreateInput(ContractModel):
    """`POST /api/cases`（契约扩展）：创建用例实体 + v1 版本。"""

    project_id: ProjectId
    spec: CaseSpec
    actor: str = Field(default="local", min_length=1, max_length=80)
    owner: str | None = Field(default=None, max_length=80)
    source_task_id: TaskId | None = None


class CaseVersionCreate(ContractModel):
    """`POST /api/cases/{case_id}/versions`（契约扩展）：追加不可变版本。"""

    spec: CaseSpec
    actor: str = Field(default="local", min_length=1, max_length=80)
    owner: str | None = Field(default=None, max_length=80)
    expected_version: int | None = Field(default=None, ge=1, le=_MAX_CASE_VERSION)


class CaseSaveOut(ContractModel):
    case: CaseOut
    version: SpecVersionOut
    downstream: DownstreamResetOut


class CaseTransitionInput(ContractModel):
    """`POST /api/cases/{case_id}/transitions`（契约扩展）：状态机迁移。"""

    to_status: CaseStatus
    actor: str = Field(default="local", min_length=1, max_length=80)
    comment: str | None = Field(default=None, max_length=2000)


class CaseReviewOut(ContractModel):
    """状态迁移追加的 `case_review` 记录。"""

    id: str
    case_id: CaseId
    version: int = Field(ge=1, le=_MAX_CASE_VERSION)
    action: str
    comment: str | None = None
    actor: str
    created_at: UtcDatetime


class CaseTransitionOut(ContractModel):
    case: CaseOut
    version: SpecVersionOut
    review: CaseReviewOut


class FieldDiff(ContractModel):
    changed: bool
    before: Any = None
    after: Any = None


class TagsDiff(ContractModel):
    before: tuple[str, ...] = ()
    after: tuple[str, ...] = ()
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


class KeyedItemsDiff(ContractModel):
    """按 key（步骤 `sN` / 断言 `aN`）比较的差异；顺序变化由 `changes` 的字段级 diff 披露。"""

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()


class CaseStructuredDiff(ContractModel):
    title: FieldDiff
    priority: FieldDiff
    scenario_type: FieldDiff
    authority: FieldDiff
    journey: FieldDiff
    notes: FieldDiff
    preconditions: FieldDiff
    data: FieldDiff
    tags: TagsDiff
    steps: KeyedItemsDiff
    assertions: KeyedItemsDiff


class CaseDiffOut(ContractModel):
    """`GET /api/cases/{case_id}/diff`（契约扩展）。"""

    case_id: CaseId
    from_version: CaseVersion
    to_version: CaseVersion
    from_hash: Sha256
    to_hash: Sha256
    changes: tuple[SpecChange, ...] = ()
    structured: CaseStructuredDiff


# ------------------------------------------------------------------ 标签 JSON <-> tags 数组
def tags_to_json(tags: Iterable[str]) -> str:
    """``tags`` 数组 → ``case_entity.tags_json``（去空白、去重、顺序保留、canonical JSON）。"""
    normalized: list[str] = []
    for raw in tags:
        tag = str(raw).strip()
        if tag and tag not in normalized:
            normalized.append(tag)
    return canonical_json(normalized)


def tags_from_json(raw: str | None) -> tuple[str, ...]:
    """``case_entity.tags_json`` → ``tags`` 数组（容错：空 / 非数组 / 非字符串元素忽略）。"""
    if not raw:
        return ()
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return ()
    if not isinstance(data, list):
        return ()
    tags: list[str] = []
    for item in data:
        if not isinstance(item, str):
            continue
        tag = item.strip()
        if tag and tag not in tags:
            tags.append(tag)
    return tuple(tags)


# ------------------------------------------------------------------ 弃用语义（供集合求值复用）
def _coerce_status(status: CaseStatus | str) -> CaseStatus:
    if isinstance(status, CaseStatus):
        return status
    try:
        return CaseStatus(status)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in CaseStatus)
        raise ValueError(f"未知的用例状态：{status}（允许：{allowed}）") from exc


def _coerce_kind(kind: TestSetKind | str) -> TestSetKind:
    if isinstance(kind, TestSetKind):
        return kind
    try:
        return TestSetKind(kind)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in TestSetKind)
        raise ValueError(f"未知的集合类型：{kind}（允许：{allowed}）") from exc


def is_executable_status(status: CaseStatus | str) -> bool:
    """仅 ``active`` 用例可执行（``reviewed`` / ``draft`` / ``deprecated`` 均不可执行）。"""
    return _coerce_status(status) is CaseStatus.ACTIVE


def dynamic_member_eligible(status: CaseStatus | str) -> bool:
    """动态集求值：``deprecated`` 用例从结果中消失（返回 False），其余状态参与求值。"""
    return _coerce_status(status) is not CaseStatus.DEPRECATED


def static_member_executable(status: CaseStatus | str) -> bool:
    """静态集成员：``deprecated`` 成员保留在结果中但标记 ``executable=false``。"""
    return is_executable_status(status)


def evaluate_member(kind: TestSetKind | str, status: CaseStatus | str) -> tuple[bool, bool]:
    """集合成员求值纯函数：返回 ``(included, executable)``。

    - 静态集（``static``）：``deprecated`` 成员保留（``included=True``）但 ``executable=False``；
      非 ``deprecated`` 成员保留，``executable`` 仅 ``active`` 为 ``True``。
    - 动态集（``dynamic``）：``deprecated`` 用例不出现（``included=False``、``executable=False``）；
      其余成员保留，``executable`` 仅 ``active`` 为 ``True``。

    约定给 T4-6 ``sets.py``：求值前按 ``kind`` 调本函数得到 ``(included, executable)``，
    ``included=False`` 的成员直接不进入结果，``included=True`` 的成员输出成员行并带
    ``executable`` 字段。
    """

    set_kind = _coerce_kind(kind)
    case_status = _coerce_status(status)
    executable = case_status is CaseStatus.ACTIVE
    if set_kind is TestSetKind.DYNAMIC:
        return (case_status is not CaseStatus.DEPRECATED, executable)
    return (True, executable)


# ------------------------------------------------------------------ 版本结构化 diff（纯函数）
def _field_diff(before: Mapping[str, Any], after: Mapping[str, Any], key: str) -> FieldDiff:
    old = before.get(key)
    new = after.get(key)
    return FieldDiff(changed=old != new, before=old, after=new)


def _keyed_items_diff(before_items: Iterable[Any], after_items: Iterable[Any]) -> KeyedItemsDiff:
    before_map = {item.key: item.model_dump(mode="json") for item in before_items}
    after_map = {item.key: item.model_dump(mode="json") for item in after_items}
    added = tuple(key for key in after_map if key not in before_map)
    removed = tuple(key for key in before_map if key not in after_map)
    changed = tuple(key for key in before_map if key in after_map and before_map[key] != after_map[key])
    return KeyedItemsDiff(added=added, removed=removed, changed=changed)


def diff_case_specs(before: CaseSpec, after: CaseSpec) -> CaseStructuredDiff:
    """两个 ``CaseSpec`` 的结构化差异（标题 / 优先级 / 标签 / 步骤 / 断言等）。"""
    before_data = before.model_dump(mode="json")
    after_data = after.model_dump(mode="json")
    before_tags = tuple(before.tags)
    after_tags = tuple(after.tags)
    tags = TagsDiff(
        before=before_tags,
        after=after_tags,
        added=tuple(tag for tag in after_tags if tag not in before_tags),
        removed=tuple(tag for tag in before_tags if tag not in after_tags),
    )
    return CaseStructuredDiff(
        title=_field_diff(before_data, after_data, "title"),
        priority=_field_diff(before_data, after_data, "priority"),
        scenario_type=_field_diff(before_data, after_data, "scenario_type"),
        authority=_field_diff(before_data, after_data, "authority"),
        journey=_field_diff(before_data, after_data, "journey"),
        notes=_field_diff(before_data, after_data, "notes"),
        preconditions=_field_diff(before_data, after_data, "preconditions"),
        data=_field_diff(before_data, after_data, "data"),
        tags=tags,
        steps=_keyed_items_diff(before.steps, after.steps),
        assertions=_keyed_items_diff(before.assertions, after.assertions),
    )


# ------------------------------------------------------------------ 领域服务
class CaseLibraryService:
    """用例库同步领域服务：FastAPI 同步端点直接调用（短事务，风格同 ``SpecDraftService``）。"""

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
        self._drafts = SpecDraftService(engine, store=store, clock=self._clock)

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

    # ------------------------------------------------------------------ 查询辅助
    @staticmethod
    def _version_row(session: Session, entity: CaseEntityRow, version: int) -> CaseVersionRow:
        row = session.scalar(
            select(CaseVersionRow).where(
                CaseVersionRow.case_id == entity.id,
                CaseVersionRow.version == version,
            )
        )
        if row is None:
            raise NotFoundError(_CASE_VERSION, f"{entity.id}@v{version}")
        return row

    @staticmethod
    def _latest_row(session: Session, entity: CaseEntityRow) -> CaseVersionRow | None:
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

    @classmethod
    def _fallback_spec(cls, session: Session, entity: CaseEntityRow) -> CaseSpec | None:
        row = cls._latest_row(session, entity)
        if row is None:
            return None
        return _load_spec(row.spec_json)

    @classmethod
    def _case_out(
        cls,
        session: Session,
        entity: CaseEntityRow,
        *,
        spec: CaseSpec | None = None,
    ) -> CaseOut:
        tags = tags_from_json(entity.tags_json)
        journey = entity.journey
        source = spec
        if source is None and (not tags or journey is None):
            source = cls._fallback_spec(session, entity)
        if source is not None:
            if not tags:
                tags = tuple(source.tags)
            if journey is None:
                journey = source.journey
        return CaseOut(
            id=entity.id,
            project_id=entity.project_id,
            title=entity.title,
            priority=entity.priority,
            scenario_type=ScenarioType(entity.scenario_type),
            status=CaseStatus(entity.status),
            tags=tags,
            owner=entity.owner,
            journey=journey,
            source_task_id=entity.source_task_id,
            current_version=entity.current_version,
            created_at=entity.created_at,
            updated_at=entity.updated_at,
        )

    @staticmethod
    def _sync_entity(entity: CaseEntityRow, spec: CaseSpec) -> None:
        entity.title = spec.title
        entity.priority = spec.priority
        entity.scenario_type = spec.scenario_type.value
        entity.tags_json = tags_to_json(spec.tags)
        entity.journey = spec.journey

    def _detail(self, session: Session, entity: CaseEntityRow) -> CaseDetailOut:
        rows = list(
            session.scalars(
                select(CaseVersionRow)
                .where(CaseVersionRow.case_id == entity.id)
                .order_by(CaseVersionRow.version)
            ).all()
        )
        current = next((row for row in rows if row.version == entity.current_version), None)
        if current is None:
            current = rows[-1] if rows else None
        if current is None:
            raise NotFoundError(_CASE_VERSION, f"{entity.id}@v{entity.current_version}")
        current_spec = _load_spec(current.spec_json)
        return CaseDetailOut(
            case=self._case_out(session, entity, spec=current_spec),
            versions=tuple(_version_summary(row) for row in rows),
            current_version=_version_out(current, current_spec),
        )

    # ------------------------------------------------------------------ 搜索 / 筛选
    def list_cases(
        self,
        *,
        project_id: str | None = None,
        status: CaseStatus | str | None = None,
        priority: str | None = None,
        tag: str | None = None,
        owner: str | None = None,
        journey: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> CaseListOut:
        status_filter: CaseStatus | None = None
        if status is not None:
            try:
                status_filter = CaseStatus(status)
            except ValueError as exc:
                allowed = ", ".join(item.value for item in CaseStatus)
                raise InvalidInputError(
                    f"未知的用例状态：{status}（允许：{allowed}）",
                    details={"status": str(status), "allowed": [item.value for item in CaseStatus]},
                ) from exc
        priority_filter = priority.strip() if isinstance(priority, str) else None
        if priority_filter is not None and priority_filter not in _PRIORITY_VALUES:
            raise InvalidInputError(
                f"未知的优先级：{priority}（允许：P0 / P1 / P2 / P3）",
                details={"priority": str(priority), "allowed": sorted(_PRIORITY_VALUES)},
            )
        if limit < 1 or limit > 200:
            raise InvalidInputError("limit 必须在 1..200 之间", details={"limit": limit})
        if offset < 0:
            raise InvalidInputError("offset 不得为负", details={"offset": offset})
        tag_filter = tag.strip() if tag and tag.strip() else None
        owner_filter = owner.strip() if owner and owner.strip() else None
        journey_filter = journey.strip() if journey and journey.strip() else None
        needle = q.strip().casefold() if q and q.strip() else None

        with self._session() as session:
            stmt = select(CaseEntityRow)
            if project_id is not None:
                stmt = stmt.where(CaseEntityRow.project_id == project_id)
            if status_filter is not None:
                stmt = stmt.where(CaseEntityRow.status == status_filter.value)
            if priority_filter:
                stmt = stmt.where(CaseEntityRow.priority == priority_filter)
            rows = list(session.scalars(stmt.order_by(CaseEntityRow.priority, CaseEntityRow.id)).all())
            filtered: list[CaseOut] = []
            for entity in rows:
                item = self._case_out(session, entity)
                if status_filter is not None and item.status is not status_filter:
                    continue
                if tag_filter is not None and tag_filter not in item.tags:
                    continue
                if owner_filter is not None and item.owner != owner_filter:
                    continue
                if journey_filter is not None and item.journey != journey_filter:
                    continue
                if needle is not None:
                    haystack = (
                        item.id,
                        item.title,
                        item.owner or "",
                        item.journey or "",
                        *item.tags,
                    )
                    if not any(needle in value.casefold() for value in haystack):
                        continue
                filtered.append(item)
        page = filtered[offset : offset + limit]
        return CaseListOut(items=tuple(page), total=len(filtered))

    # ------------------------------------------------------------------ 详情 / 引用反查
    def get_case(self, case_id: str) -> CaseDetailOut:
        with self._session() as session:
            entity = session.get(CaseEntityRow, case_id)
            if entity is None:
                raise NotFoundError(_CASE, case_id)
            return self._detail(session, entity)

    def list_case_sets(self, case_id: str) -> CaseSetsOut:
        """反查引用该用例的集合（读 ``test_set_ref``）。动态集规则里按 tag / 条件的隐式引用需
        T4-6 规则求值后补充；本接口只返回显式 ``test_set_ref`` 引用（含 archived 集，带状态）。"""
        with self._session() as session:
            entity = session.get(CaseEntityRow, case_id)
            if entity is None:
                raise NotFoundError(_CASE, case_id)
            rows = list(
                session.scalars(
                    select(TestSetRow)
                    .join(TestSetRefRow, TestSetRefRow.set_id == TestSetRow.id)
                    .where(TestSetRefRow.case_id == case_id)
                    .order_by(TestSetRow.id)
                ).all()
            )
        return CaseSetsOut(
            case_id=case_id,
            sets=tuple(
                CaseSetRefOut(
                    id=row.id,
                    name=row.name,
                    kind=TestSetKind(row.kind),
                    status=TestSetStatus(row.status),
                )
                for row in rows
            ),
        )

    # ------------------------------------------------------------------ 创建
    def create_case(self, payload: CaseCreateInput) -> CaseDetailOut:
        now = self._now()
        spec = _normalize_spec(payload.spec, version=1, status=CaseStatus.DRAFT)
        ensure_assertions_ready(spec, GuardStage.REVIEW)
        case_id = spec.case_id
        try:
            with self._session() as session:
                project = session.get(ProjectRow, payload.project_id)
                if project is None:
                    raise NotFoundError(_PROJECT, payload.project_id)
                if payload.source_task_id is not None:
                    task = session.get(TaskRow, payload.source_task_id)
                    if task is None or task.project_id != payload.project_id:
                        raise NotFoundError(_TASK, payload.source_task_id)
                if session.get(CaseEntityRow, case_id) is not None:
                    raise ConflictError(
                        f"{_CASE}已存在：{case_id}",
                        details={"resource": "case", "key": case_id},
                    )
                entity = CaseEntityRow(
                    id=case_id,
                    project_id=payload.project_id,
                    title=spec.title,
                    priority=spec.priority,
                    scenario_type=spec.scenario_type.value,
                    status=CaseStatus.DRAFT.value,
                    source_task_id=payload.source_task_id,
                    tags_json=tags_to_json(spec.tags),
                    owner=payload.owner,
                    journey=spec.journey,
                    current_version=1,
                    created_at=now,
                    updated_at=now,
                )
                session.add(entity)
                session.flush()
                row = CaseVersionRow(
                    id=self._drafts._new_random_id(session, CaseVersionRow.id, "CV"),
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
                session.add(row)
                session.flush()
                self._audit(
                    session,
                    actor=payload.actor,
                    action="case.created",
                    resource=f"case:{case_id}@v1",
                    now=now,
                    after={
                        "version": 1,
                        "status": CaseStatus.DRAFT.value,
                        "review_status": "pending",
                        "spec_hash": row.spec_hash,
                        "tags": list(spec.tags),
                        "source_task_id": payload.source_task_id,
                    },
                )
                return self._detail(session, entity)
        except IntegrityError as exc:
            raise ConflictError(
                f"{_CASE}已存在：{case_id}",
                details={"resource": "case", "key": case_id},
            ) from exc

    # ------------------------------------------------------------------ 追加版本（不可变）
    def save_case_version(self, case_id: str, payload: CaseVersionCreate) -> CaseSaveOut:
        now = self._now()
        try:
            with case_lock(case_id), self._session() as session:
                entity = session.get(CaseEntityRow, case_id)
                if entity is None:
                    raise NotFoundError(_CASE, case_id)
                if entity.status == CaseStatus.DEPRECATED.value:
                    raise InvalidStateError(
                        f"用例已弃用，不可再追加版本：{case_id}",
                        details={"case_id": case_id, "status": entity.status},
                    )
                if payload.spec.case_id != case_id:
                    raise InvalidInputError(
                        f"spec.case_id 与路径不一致：{payload.spec.case_id} != {case_id}",
                        details={"path_case_id": case_id, "spec_case_id": payload.spec.case_id},
                    )
                latest = session.scalar(
                    select(CaseVersionRow)
                    .where(CaseVersionRow.case_id == case_id)
                    .order_by(CaseVersionRow.version.desc())
                    .limit(1)
                )
                latest_version = latest.version if latest is not None else 0
                if (
                    payload.expected_version is not None
                    and latest is not None
                    and payload.expected_version != latest_version
                ):
                    raise ConflictError(
                        f"版本冲突：期望 v{payload.expected_version}，当前最新 v{latest_version}",
                        details={
                            "case_id": case_id,
                            "expected_version": payload.expected_version,
                            "current_version": latest_version,
                        },
                    )
                new_version = latest_version + 1
                if new_version > _MAX_CASE_VERSION:
                    raise InvalidStateError(
                        f"用例版本号已达上限（v{_MAX_CASE_VERSION}）：{case_id}",
                        details={"case_id": case_id, "current_version": latest_version},
                    )
                spec = _normalize_spec(payload.spec, version=new_version, status=CaseStatus.DRAFT)
                ensure_assertions_ready(spec, GuardStage.REVIEW)
                stale_reason = f"spec_updated_to_v{new_version}"
                previous = list(
                    session.scalars(
                        select(CaseVersionRow)
                        .where(CaseVersionRow.case_id == case_id)
                        .order_by(CaseVersionRow.version)
                    ).all()
                )
                for old in previous:
                    old.stale = True
                    old.stale_reason = stale_reason
                row = CaseVersionRow(
                    id=self._drafts._new_random_id(session, CaseVersionRow.id, "CV"),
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
                session.add(row)
                session.flush()
                entity.current_version = new_version
                entity.status = CaseStatus.DRAFT.value
                self._sync_entity(entity, spec)
                if payload.owner is not None:
                    entity.owner = payload.owner
                entity.updated_at = now
                downstream = self._drafts._reset_downstream(
                    session,
                    project_id=entity.project_id,
                    case_id=case_id,
                    source_task_id=entity.source_task_id,
                    target_version=new_version,
                    actor=payload.actor,
                    now=now,
                )
                self._audit(
                    session,
                    actor=payload.actor,
                    action="case.version_appended",
                    resource=f"case:{case_id}@v{new_version}",
                    now=now,
                    before={"version": latest_version} if latest is not None else None,
                    after={
                        "version": new_version,
                        "status": CaseStatus.DRAFT.value,
                        "review_status": "pending",
                        "spec_hash": row.spec_hash,
                        "tags": list(spec.tags),
                        "stale_versions": stale_reason,
                    },
                )
                return CaseSaveOut(
                    case=self._case_out(session, entity, spec=spec),
                    version=_version_out(row, spec),
                    downstream=downstream,
                )
        except IntegrityError as exc:
            raise ConflictError(
                f"{_CASE}版本写入冲突：{case_id}",
                details={"resource": "case_version", "case_id": case_id},
            ) from exc

    # ------------------------------------------------------------------ 状态机迁移
    def transition_case(self, case_id: str, payload: CaseTransitionInput) -> CaseTransitionOut:
        now = self._now()
        target = CaseStatus(payload.to_status)
        with case_lock(case_id), self._session() as session:
            entity = session.get(CaseEntityRow, case_id)
            if entity is None:
                raise NotFoundError(_CASE, case_id)
            current = CaseStatus(entity.status)
            allowed = CASE_STATUS_TRANSITIONS[current]
            if target not in allowed:
                raise InvalidStateError(
                    f"用例状态不允许从 {current.value} 迁移到 {target.value}：{case_id}",
                    details={
                        "case_id": case_id,
                        "from_status": current.value,
                        "to_status": target.value,
                        "allowed": [item.value for item in allowed],
                    },
                )
            row = self._latest_row(session, entity)
            if row is None:
                raise NotFoundError(_CASE_VERSION, f"{case_id}@v{entity.current_version}")
            spec = _load_spec(row.spec_json)
            if target is CaseStatus.REVIEWED:
                if row.status != CaseStatus.DRAFT.value or row.review_status not in (
                    "pending",
                    "rejected",
                ):
                    raise InvalidStateError(
                        f"用例版本 {case_id}@v{row.version} 当前不可评审"
                        f"（status={row.status}, review_status={row.review_status}）",
                        details={
                            "case_id": case_id,
                            "version": row.version,
                            "status": row.status,
                            "review_status": row.review_status,
                        },
                    )
                ensure_assertions_ready(spec, GuardStage.REVIEW)
                spec = _normalize_spec(spec, version=row.version, status=CaseStatus.REVIEWED)
                row.status = CaseStatus.REVIEWED.value
                row.review_status = "approved"
                review_action = "approve"
            elif target is CaseStatus.ACTIVE:
                if row.status != CaseStatus.REVIEWED.value or row.review_status != "approved":
                    raise InvalidStateError(
                        f"用例版本 {case_id}@v{row.version} 尚未通过评审，不可激活"
                        f"（status={row.status}, review_status={row.review_status}）",
                        details={
                            "case_id": case_id,
                            "version": row.version,
                            "status": row.status,
                            "review_status": row.review_status,
                        },
                    )
                spec = _normalize_spec(spec, version=row.version, status=CaseStatus.ACTIVE)
                row.status = CaseStatus.ACTIVE.value
                review_action = "activate"
            else:  # CaseStatus.DEPRECATED
                spec = _normalize_spec(spec, version=row.version, status=CaseStatus.DEPRECATED)
                row.status = CaseStatus.DEPRECATED.value
                review_action = "deprecate"
            row.spec_json = _dump_spec(spec)
            row.spec_hash = content_hash(spec)
            row.updated_at = now
            entity.status = target.value
            entity.current_version = row.version
            self._sync_entity(entity, spec)
            entity.updated_at = now
            review = CaseReviewRow(
                id=self._drafts._new_random_id(session, CaseReviewRow.id, "CRV"),
                case_id=case_id,
                version=row.version,
                action=review_action,
                comment=payload.comment,
                actor=payload.actor,
                created_at=now,
            )
            session.add(review)
            session.flush()
            self._audit(
                session,
                actor=payload.actor,
                action=f"case.transition.{review_action}",
                resource=f"case:{case_id}@v{row.version}",
                now=now,
                before={
                    "status": current.value,
                    "review_status": "pending" if target is CaseStatus.REVIEWED else current.value,
                    "review_action": review_action,
                },
                after={
                    "version": row.version,
                    "status": target.value,
                    "spec_hash": row.spec_hash,
                    "action": review_action,
                    "comment": payload.comment,
                },
            )
            return CaseTransitionOut(
                case=self._case_out(session, entity, spec=spec),
                version=_version_out(row, spec),
                review=CaseReviewOut(
                    id=review.id,
                    case_id=review.case_id,
                    version=review.version,
                    action=review.action,
                    comment=review.comment,
                    actor=review.actor,
                    created_at=review.created_at,
                ),
            )

    # ------------------------------------------------------------------ 版本 diff
    def diff_case(self, case_id: str, *, from_version: int, to_version: int) -> CaseDiffOut:
        with self._session() as session:
            entity = session.get(CaseEntityRow, case_id)
            if entity is None:
                raise NotFoundError(_CASE, case_id)
            before_row = self._version_row(session, entity, from_version)
            after_row = self._version_row(session, entity, to_version)
            before_spec = _load_spec(before_row.spec_json)
            after_spec = _load_spec(after_row.spec_json)
            return CaseDiffOut(
                case_id=case_id,
                from_version=from_version,
                to_version=to_version,
                from_hash=before_row.spec_hash,
                to_hash=after_row.spec_hash,
                changes=diff_specs(before_spec, after_spec),
                structured=diff_case_specs(before_spec, after_spec),
            )
