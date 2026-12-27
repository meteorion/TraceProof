"""候选卡 / 确认点 / 候选池领域服务（T3-6 / G3-3）。

契约依据 `docs/contracts/ms3-api-contract.md` §1.3 与 §3、`docs/plan/multi-agent-execution-plan.md` T3-6：

- 候选卡状态机：`proposed`（待确认）→ `adopted`（采用入池）/ `merged`（并入 `merged_into_id`）
  / `ignored`（忽略）；`merged` 保留记录但不作为池成员，`ignored` 不可批量采用。
- `dedupe_key`：确定性去重键 = sha256(canonical_json({"title": 规范化标题, "steps": 规范化步骤}))。
- 候选池：只取 `adopted`（`include_merged=true` 时附加 `merged` 记录）；同 `dedupe_key` 合并，
  代表卡取最高权威级（L1 > L2 > L3 > L4）、同级取最早创建，权威级取组内最高。
- 确认点：每个 `proposed` 候选默认一个 `open` 确认点（options = adopt / merge / ignore / edit）；
  resolve 每次动作追加 `CandidateDecision`（只增不改）；已 resolved 再调 → 409 `invalid_state`。
- 批量采用：仅跳过非 `proposed`（`already_decided`）、重复 `dedupe_key` 且均未确认（`conflict`）、
  多匹配（`multi_match`）、改过 expected（`expected_edited`）、已忽略（`ignored`）；
  已覆盖场景（同 dedupe_key 已有 adopted/merged 候选）按执行计划 T3-6「只建议补断言」处理，
  不自动入池，按 `conflict` 跳过；部分跳过仍返回 200，不整体回滚。
- 所有写操作走短事务（`db/engine.py` 统一 `BEGIN IMMEDIATE`）；模型调用不在此模块内。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from traceproof.core.contracts.base import Citation, canonical_json, sha256_hex
from traceproof.core.contracts.enums import (
    AuthorityLevel,
    ExpectedBasis,
    ScenarioType,
    SourceType,
)
from traceproof.core.contracts.ms3 import (
    BatchAdoptRequest,
    BatchAdoptResponse,
    BatchAdoptSkipped,
    CandidateDecisionOut,
    CandidateEdit,
    CandidateList,
    CandidateOut,
    CandidatePoolOut,
    CandidateStatus,
    CandidateStep,
    ConfirmationAction,
    ConfirmationPointList,
    ConfirmationPointOut,
    ConfirmationResolveRequest,
    ConfirmationResolveResponse,
)
from traceproof.db.base import utcnow
from traceproof.db.models import (
    CandidateDecisionRow,
    CandidateRow,
    ConfirmationPointRow,
    ProjectRow,
    SourceAnchorRow,
    SourceRow,
    TaskRow,
)
from traceproof.generation.sources import parse_anchors
from traceproof.orchestrator.errors import (
    InvalidInputError,
    InvalidStateError,
    NotFoundError,
)

DEFAULT_CONFIRMATION_OPTIONS: tuple[ConfirmationAction, ...] = ("adopt", "merge", "ignore", "edit")
_DEFAULT_CONFIRMATION_PROMPT = "确认候选「{title}」如何处理：adopt / merge / ignore / edit"
_AUTHORITY_RANK: dict[AuthorityLevel, int] = {
    AuthorityLevel.L1: 1,
    AuthorityLevel.L2: 2,
    AuthorityLevel.L3: 3,
    AuthorityLevel.L4: 4,
}
_CONFIRMATION_ACTIONS: tuple[str, ...] = ("adopt", "merge", "ignore", "edit")
_COVERED_STATUSES: tuple[str, ...] = ("adopted", "merged")
_SEQUENCE_WIDTH = 6

_CANDIDATE_ID_PREFIX = "CND"
_CONFIRMATION_POINT_ID_PREFIX = "CPT"
_DECISION_ID_PREFIX = "CND-DEC"


# ---------------------------------------------------------------- 纯函数：规范化 / 去重 / 权威级
def normalize_text(text: str | None) -> str:
    """去重用的文本规范化：折叠空白 + casefold。"""
    return " ".join(str(text or "").split()).casefold()


def normalize_step(step: CandidateStep | dict[str, Any]) -> dict[str, Any]:
    """把步骤规范成确定性的 dict（用于去重键哈希）。"""
    if isinstance(step, CandidateStep):
        action, target, data = step.action, step.target, step.input
    else:
        action = str(step.get("action", ""))
        raw_target = step.get("target")
        target = None if raw_target is None else str(raw_target)
        raw_input = step.get("input")
        data = raw_input if isinstance(raw_input, dict) else {}
    normalized_target = normalize_text(target) if target else None
    return {
        "action": normalize_text(action),
        "target": normalized_target,
        "input": data,
    }


def compute_dedupe_key(title: str, steps: Sequence[CandidateStep | dict[str, Any]]) -> str:
    """确定性去重键：规范化标题 + 步骤序列的 sha256。"""
    payload = {
        "title": normalize_text(title),
        "steps": [normalize_step(step) for step in steps],
    }
    return sha256_hex(canonical_json(payload))


def is_blank_expected(value: Any) -> bool:
    """suggested_expected 是否视为「无依据 / 空」：None 或纯空白字符串。"""
    if value is None:
        return True
    return isinstance(value, str) and not value.strip()


def authority_rank(level: AuthorityLevel | str) -> int:
    """权威级排序键：L1 最高（1）→ L4 最低（4）；未知值视为最低。"""
    try:
        parsed = AuthorityLevel(str(level))
    except ValueError:
        return len(_AUTHORITY_RANK) + 1
    return _AUTHORITY_RANK[parsed]


def higher_authority(first: AuthorityLevel | str, second: AuthorityLevel | str) -> AuthorityLevel:
    """返回两者中更高的权威级（L1 > L2 > L3 > L4）。"""
    first_level = AuthorityLevel(str(first)) if authority_rank(first) <= 4 else AuthorityLevel.L4
    second_level = AuthorityLevel(str(second)) if authority_rank(second) <= 4 else AuthorityLevel.L4
    return first_level if authority_rank(first_level) <= authority_rank(second_level) else second_level


def source_type_for_kind(kind: str | None) -> SourceType:
    """来源 kind → 引用 SourceType：PRD / 听写外的入口均按 PRD 处理（不宣称探索/故障）。"""
    if kind == SourceType.DICTATION.value:
        return SourceType.DICTATION
    return SourceType.PRD


# ---------------------------------------------------------------- 序列化辅助
def _dumps(value: Any) -> str:
    return canonical_json(value)


def _loads(text: str | None, default: Any) -> Any:
    if text is None:
        return default
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return default


def _load_object(text: str | None) -> dict[str, Any]:
    value = _loads(text, {})
    return value if isinstance(value, dict) else {}


def _load_list(text: str | None) -> list[Any]:
    value = _loads(text, [])
    return value if isinstance(value, list) else []


def _load_steps(text: str | None) -> tuple[CandidateStep, ...]:
    steps: list[CandidateStep] = []
    for raw in _load_list(text):
        try:
            steps.append(CandidateStep.model_validate(raw))
        except ValidationError:
            continue
    return tuple(steps)


def _level(value: str | None, default: AuthorityLevel) -> AuthorityLevel:
    try:
        return AuthorityLevel(str(value))
    except ValueError:
        return default


def _scenario(value: str | None) -> ScenarioType:
    try:
        return ScenarioType(str(value))
    except ValueError:
        return ScenarioType.NORMAL


def _source_type(value: str | None) -> SourceType:
    try:
        return SourceType(str(value))
    except ValueError:
        return SourceType.PRD


def _status(value: str) -> CandidateStatus:
    if value in ("proposed", "adopted", "merged", "ignored"):
        return value  # type: ignore[return-value]
    return "proposed"


def _load_citation(text: str | None) -> Citation | None:
    if not text:
        return None
    raw = _loads(text, None)
    if not isinstance(raw, dict):
        return None
    try:
        return Citation.model_validate(raw)
    except ValidationError:
        return None


def _next_sequence(session: Session, column: Any, prefix: str) -> int:
    last = session.scalar(select(column).where(column.like(f"{prefix}-%")).order_by(column.desc()).limit(1))
    if last is not None:
        tail = str(last).rsplit("-", 1)[-1]
        if tail.isdigit():
            return int(tail) + 1
    return 1


def _format_sequence(prefix: str, number: int) -> str:
    return f"{prefix}-{number:0{_SEQUENCE_WIDTH}d}"


# ---------------------------------------------------------------- 行 → 契约模型
def candidate_out(row: CandidateRow) -> CandidateOut:
    """DB 行 → `CandidateOut`。"""
    expected = _loads(row.expected_json, None) if row.expected_json is not None else None
    basis: ExpectedBasis | None
    if row.expected_basis:
        try:
            basis = ExpectedBasis(row.expected_basis)
        except ValueError:
            basis = None
    else:
        basis = None
    return CandidateOut(
        id=row.id,
        project_id=row.project_id,
        task_id=row.task_id,
        source_id=row.source_id,
        origin_anchor_id=row.origin_anchor_id,
        title=row.title,
        scenario_type=_scenario(row.scenario_type),
        authority_level=_level(row.authority_level, AuthorityLevel.L3),
        preconditions=tuple(str(item) for item in _load_list(row.preconditions_json)),
        steps=_load_steps(row.steps_json),
        data=_load_object(row.data_json),
        suggested_expected=expected,
        expected_basis=basis,
        citation=_load_citation(row.citation_json),
        source_type=_source_type(row.source_type),
        status=_status(row.status),
        dedupe_key=row.dedupe_key,
        merged_into_id=row.merged_into_id,
        meta=_load_object(row.meta_json),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def confirmation_point_out(row: ConfirmationPointRow) -> ConfirmationPointOut:
    """DB 行 → `ConfirmationPointOut`。"""
    options: list[ConfirmationAction] = []
    for option in _load_list(row.options_json):
        if option in _CONFIRMATION_ACTIONS:
            options.append(option)  # type: ignore[arg-type]
    status = row.status if row.status in ("open", "resolved") else "open"
    action: ConfirmationAction | None = (
        row.action if row.action in _CONFIRMATION_ACTIONS else None  # type: ignore[assignment]
    )
    return ConfirmationPointOut(
        id=row.id,
        task_id=row.task_id,
        project_id=row.project_id,
        candidate_id=row.candidate_id,
        kind=row.kind,
        prompt=row.prompt,
        options=tuple(options) if options else DEFAULT_CONFIRMATION_OPTIONS,
        status=status,  # type: ignore[arg-type]
        action=action,
        actor=row.actor,
        comment=row.comment,
        merged_into_id=row.merged_into_id,
        resolved_at=row.resolved_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def candidate_decision_out(row: CandidateDecisionRow) -> CandidateDecisionOut:
    """DB 行 → `CandidateDecisionOut`。"""
    return CandidateDecisionOut(
        id=row.id,
        candidate_id=row.candidate_id,
        confirmation_point_id=row.confirmation_point_id,
        task_id=row.task_id,
        action=row.action,  # type: ignore[arg-type]
        actor=row.actor,
        comment=row.comment,
        merge_target_id=row.merge_target_id,
        edited=_loads(row.edited_json, None) if row.edited_json is not None else None,
        created_at=row.created_at,
    )


# ---------------------------------------------------------------- 输入上下文 / 草稿
@dataclass(frozen=True)
class SourceAnchorView:
    """拆解使用的锚点视图（来自 `source_anchor` 行或正文兜底解析）。"""

    anchor_id: str | None
    anchor_key: str
    section: str | None
    line_start: int | None
    line_end: int | None
    quote: str


@dataclass(frozen=True)
class SourceContext:
    """拆解上下文：来源正文、锚点与归属校验结果。"""

    project_id: str
    source_id: str
    source_kind: str
    source_title: str
    content: str
    source_type: SourceType
    task_id: str | None
    anchors: tuple[SourceAnchorView, ...]

    def anchor_by_key(self, anchor_key: str) -> SourceAnchorView | None:
        for anchor in self.anchors:
            if anchor.anchor_key == anchor_key:
                return anchor
        return None


@dataclass(frozen=True)
class CandidateDraft:
    """待写入数据库的候选卡（由 `generation/decompose.py` 归一后产出）。"""

    title: str
    scenario_type: ScenarioType
    authority_level: AuthorityLevel
    preconditions: tuple[str, ...]
    steps: tuple[CandidateStep, ...]
    data: dict[str, Any]
    suggested_expected: Any
    expected_basis: ExpectedBasis | None
    citation: Citation | None
    source_type: SourceType
    origin_anchor_id: str | None
    dedupe_key: str
    meta: dict[str, Any]


def _ensure_task(session: Session, task_id: str, project_id: str) -> None:
    task = session.get(TaskRow, task_id)
    if task is None:
        raise NotFoundError("task", task_id)
    if task.project_id != project_id:
        raise InvalidInputError(
            f"任务不属于项目 {project_id}：{task_id}",
            details={
                "task_id": task_id,
                "project_id": project_id,
                "reason": "task_project_mismatch",
            },
        )


def _insert_decision(
    session: Session,
    *,
    candidate: CandidateRow,
    point: ConfirmationPointRow | None,
    action: ConfirmationAction,
    actor: str,
    comment: str | None,
    merge_target_id: str | None,
    edited: dict[str, Any] | None,
    now: datetime,
) -> CandidateDecisionRow:
    sequence = _next_sequence(session, CandidateDecisionRow.id, _DECISION_ID_PREFIX)
    row = CandidateDecisionRow(
        id=_format_sequence(_DECISION_ID_PREFIX, sequence),
        candidate_id=candidate.id,
        confirmation_point_id=None if point is None else point.id,
        task_id=candidate.task_id,
        action=action,
        actor=actor,
        comment=comment,
        merge_target_id=merge_target_id,
        edited_json=None if edited is None else _dumps(edited),
        created_at=now,
    )
    session.add(row)
    session.flush()
    return row


def _meta_string_list(meta: dict[str, Any], key: str) -> set[str]:
    raw = meta.get(key)
    if not isinstance(raw, list):
        return set()
    return {str(item) for item in raw if item is not None and str(item).strip()}


def _batch_skip_reason(
    row: CandidateRow,
    group: Sequence[CandidateRow],
    initial_proposed: set[str],
) -> str | None:
    """批量采用跳过原因；返回 None 表示可入池。"""
    meta = _load_object(row.meta_json)
    if row.status == "ignored":
        return "ignored"
    if meta.get("expected_edited"):
        return "expected_edited"
    if row.status != "proposed":
        return "already_decided"
    others = [other for other in group if other.id != row.id and other.status != "ignored"]
    others_meta = [_load_object(other.meta_json) for other in others]
    if meta.get("multi_match") or any(other_meta.get("multi_match") for other_meta in others_meta):
        return "multi_match"
    anchor_ids = _meta_string_list(meta, "matched_anchor_ids")
    ac_refs = _meta_string_list(meta, "ac_refs")
    for other_meta in others_meta:
        anchor_ids |= _meta_string_list(other_meta, "matched_anchor_ids")
        ac_refs |= _meta_string_list(other_meta, "ac_refs")
    if len(anchor_ids) > 1 or len(ac_refs) > 1:
        return "multi_match"
    source_pairs = {(row.source_id, row.origin_anchor_id)}
    source_pairs.update((other.source_id, other.origin_anchor_id) for other in others)
    if len(source_pairs) > 1:
        return "multi_match"
    # 已覆盖场景只建议补断言：同 dedupe_key 已有 adopted/merged 候选时不自动入池。
    if meta.get("covered_scenario") or any(other.status in _COVERED_STATUSES for other in others):
        return "conflict"
    if any(other.id in initial_proposed for other in others):
        return "conflict"
    return None


class CandidateService:
    """候选 / 确认点 / 决策的同步领域服务。"""

    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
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

    # ------------------------------------------------------------------ 拆解上下文
    def load_source_context(
        self,
        project_id: str,
        source_id: str,
        *,
        task_id: str | None = None,
    ) -> SourceContext:
        """校验并加载拆解上下文：来源不存在 → 404；正文为空 → 422；任务归属校验。"""
        with self._session() as session:
            if session.get(ProjectRow, project_id) is None:
                raise NotFoundError("project", project_id)
            source = session.get(SourceRow, source_id)
            if source is None or source.project_id != project_id:
                raise NotFoundError("source", source_id)
            if task_id is not None:
                _ensure_task(session, task_id, project_id)
            if not (source.content or "").strip():
                raise InvalidInputError(
                    f"来源正文为空，无法拆解：{source_id}",
                    details={"source_id": source_id, "reason": "empty_content"},
                )
            anchor_rows = session.scalars(
                select(SourceAnchorRow)
                .where(SourceAnchorRow.source_id == source_id)
                .order_by(SourceAnchorRow.line_start, SourceAnchorRow.line_end, SourceAnchorRow.id)
            ).all()
            anchors = tuple(
                SourceAnchorView(
                    anchor_id=row.id,
                    anchor_key=row.anchor_key,
                    section=row.section,
                    line_start=row.line_start,
                    line_end=row.line_end,
                    quote=row.quote,
                )
                for row in anchor_rows
            )
            if not anchors:
                # 兜底：历史数据 / 直接写库的来源可能没有锚点行，按正文现场解析。
                anchors = tuple(
                    SourceAnchorView(
                        anchor_id=None,
                        anchor_key=parsed.anchor_key,
                        section=parsed.section,
                        line_start=parsed.line_start,
                        line_end=parsed.line_end,
                        quote=parsed.quote,
                    )
                    for parsed in parse_anchors(source.content)
                )
            return SourceContext(
                project_id=project_id,
                source_id=source.id,
                source_kind=source.kind,
                source_title=source.title,
                content=source.content,
                source_type=source_type_for_kind(source.kind),
                task_id=task_id,
                anchors=anchors,
            )

    # ------------------------------------------------------------------ 拆解落库
    def create_proposed(
        self,
        project_id: str,
        *,
        task_id: str | None,
        source_id: str,
        drafts: Sequence[CandidateDraft],
    ) -> tuple[tuple[CandidateOut, ...], tuple[ConfirmationPointOut, ...]]:
        """持久化拆解草稿：每张候选一个 open 确认点；已覆盖场景只标记「补断言建议」。"""
        now = self._now()
        with self._session() as session:
            if session.get(ProjectRow, project_id) is None:
                raise NotFoundError("project", project_id)
            source = session.get(SourceRow, source_id)
            if source is None or source.project_id != project_id:
                raise NotFoundError("source", source_id)
            if task_id is not None:
                _ensure_task(session, task_id, project_id)
            dedupe_keys = {draft.dedupe_key for draft in drafts if draft.dedupe_key}
            covered: dict[str, list[str]] = {}
            if dedupe_keys:
                covered_rows = session.scalars(
                    select(CandidateRow)
                    .where(
                        CandidateRow.project_id == project_id,
                        CandidateRow.dedupe_key.in_(dedupe_keys),
                        CandidateRow.status.in_(_COVERED_STATUSES),
                    )
                    .order_by(CandidateRow.created_at, CandidateRow.id)
                ).all()
                for row in covered_rows:
                    covered.setdefault(row.dedupe_key, []).append(row.id)
            candidate_rows: list[CandidateRow] = []
            point_rows: list[ConfirmationPointRow] = []
            candidate_sequence = _next_sequence(session, CandidateRow.id, _CANDIDATE_ID_PREFIX)
            point_sequence = _next_sequence(session, ConfirmationPointRow.id, _CONFIRMATION_POINT_ID_PREFIX)
            for offset, draft in enumerate(drafts):
                meta = dict(draft.meta)
                covered_by = covered.get(draft.dedupe_key)
                if covered_by:
                    meta["covered_scenario"] = True
                    meta["covered_by"] = list(covered_by)
                    meta["suggestion"] = "add_assertion"
                candidate_id = _format_sequence(_CANDIDATE_ID_PREFIX, candidate_sequence + offset)
                candidate_row = CandidateRow(
                    id=candidate_id,
                    project_id=project_id,
                    task_id=task_id,
                    source_id=source_id,
                    origin_anchor_id=draft.origin_anchor_id,
                    title=draft.title,
                    scenario_type=draft.scenario_type.value,
                    authority_level=draft.authority_level.value,
                    preconditions_json=_dumps(list(draft.preconditions)),
                    steps_json=_dumps([step.model_dump(mode="json") for step in draft.steps]),
                    data_json=_dumps(draft.data),
                    expected_json=(
                        None
                        if is_blank_expected(draft.suggested_expected)
                        else _dumps(draft.suggested_expected)
                    ),
                    expected_basis=(None if draft.expected_basis is None else draft.expected_basis.value),
                    citation_json=(
                        None if draft.citation is None else _dumps(draft.citation.model_dump(mode="json"))
                    ),
                    source_type=draft.source_type.value,
                    status="proposed",
                    dedupe_key=draft.dedupe_key,
                    meta_json=_dumps(meta),
                    created_at=now,
                    updated_at=now,
                )
                session.add(candidate_row)
                point_id = _format_sequence(_CONFIRMATION_POINT_ID_PREFIX, point_sequence + offset)
                point_row = ConfirmationPointRow(
                    id=point_id,
                    task_id=task_id,
                    project_id=project_id,
                    candidate_id=candidate_id,
                    kind="candidate_review",
                    prompt=_DEFAULT_CONFIRMATION_PROMPT.format(title=draft.title),
                    options_json=_dumps(list(DEFAULT_CONFIRMATION_OPTIONS)),
                    status="open",
                    created_at=now,
                    updated_at=now,
                )
                session.add(point_row)
                session.flush()
                candidate_rows.append(candidate_row)
                point_rows.append(point_row)
            return (
                tuple(candidate_out(row) for row in candidate_rows),
                tuple(confirmation_point_out(row) for row in point_rows),
            )

    # ------------------------------------------------------------------ 查询
    def list_candidates(
        self,
        project_id: str,
        *,
        task_id: str | None = None,
        source_id: str | None = None,
        status: CandidateStatus | None = None,
    ) -> CandidateList:
        with self._session() as session:
            if session.get(ProjectRow, project_id) is None:
                raise NotFoundError("project", project_id)
            statement = select(CandidateRow).where(CandidateRow.project_id == project_id)
            if task_id:
                statement = statement.where(CandidateRow.task_id == task_id)
            if source_id:
                statement = statement.where(CandidateRow.source_id == source_id)
            if status:
                statement = statement.where(CandidateRow.status == status)
            rows = session.scalars(statement.order_by(CandidateRow.created_at, CandidateRow.id)).all()
            return CandidateList(items=tuple(candidate_out(row) for row in rows))

    def get_candidate(self, candidate_id: str) -> CandidateOut:
        with self._session() as session:
            row = session.get(CandidateRow, candidate_id)
            if row is None:
                raise NotFoundError("candidate", candidate_id)
            return candidate_out(row)

    def candidate_pool(self, project_id: str, *, include_merged: bool = False) -> CandidatePoolOut:
        """候选池：adopted 成员按 dedupe_key 合并，保留最高权威级、同级最早创建。"""
        with self._session() as session:
            if session.get(ProjectRow, project_id) is None:
                raise NotFoundError("project", project_id)
            rows = list(
                session.scalars(
                    select(CandidateRow)
                    .where(CandidateRow.project_id == project_id)
                    .order_by(CandidateRow.created_at, CandidateRow.id)
                ).all()
            )
            groups: dict[str, list[CandidateRow]] = {}
            for row in rows:
                if row.status not in _COVERED_STATUSES:
                    continue
                key = row.dedupe_key or f"__id__:{row.id}"
                groups.setdefault(key, []).append(row)
            items: list[CandidateOut] = []
            for members in groups.values():
                pool_members = [member for member in members if member.status == "adopted"]
                if not pool_members:
                    continue
                representative = min(
                    pool_members,
                    key=lambda item: (
                        authority_rank(item.authority_level),
                        item.created_at,
                        item.id,
                    ),
                )
                best_authority = min((item.authority_level for item in members), key=authority_rank)
                out = candidate_out(representative)
                if authority_rank(best_authority) < authority_rank(out.authority_level):
                    out = out.model_copy(
                        update={"authority_level": _level(best_authority, AuthorityLevel.L1)}
                    )
                items.append(out)
            if include_merged:
                items.extend(candidate_out(row) for row in rows if row.status == "merged")
            items.sort(key=lambda item: (item.created_at, item.id))
            return CandidatePoolOut(items=tuple(items))

    def list_confirmation_points(
        self,
        project_id: str,
        *,
        status: str | None = None,
        task_id: str | None = None,
    ) -> ConfirmationPointList:
        with self._session() as session:
            if session.get(ProjectRow, project_id) is None:
                raise NotFoundError("project", project_id)
            statement = select(ConfirmationPointRow).where(ConfirmationPointRow.project_id == project_id)
            if status:
                statement = statement.where(ConfirmationPointRow.status == status)
            if task_id:
                statement = statement.where(ConfirmationPointRow.task_id == task_id)
            rows = session.scalars(
                statement.order_by(ConfirmationPointRow.created_at, ConfirmationPointRow.id)
            ).all()
            return ConfirmationPointList(items=tuple(confirmation_point_out(row) for row in rows))

    def get_confirmation_point(self, point_id: str) -> ConfirmationPointOut:
        with self._session() as session:
            row = session.get(ConfirmationPointRow, point_id)
            if row is None:
                raise NotFoundError("confirmation_point", point_id)
            return confirmation_point_out(row)

    # ------------------------------------------------------------------ 确认动作
    def resolve_confirmation_point(
        self, point_id: str, payload: ConfirmationResolveRequest
    ) -> ConfirmationResolveResponse:
        """确认点动作：adopt / merge / ignore / edit；每次动作追加 `CandidateDecision`。"""
        now = self._now()
        with self._session() as session:
            point = session.get(ConfirmationPointRow, point_id)
            if point is None:
                raise NotFoundError("confirmation_point", point_id)
            if point.status != "open":
                raise InvalidStateError(
                    f"确认点已关闭：{point.id}（status={point.status}）",
                    details={"confirmation_point_id": point.id, "status": point.status},
                )
            options = [str(option) for option in _load_list(point.options_json)]
            if payload.action not in options:
                raise InvalidInputError(
                    f"确认点不支持该动作：{payload.action}",
                    details={"confirmation_point_id": point.id, "options": options},
                )
            candidate = session.get(CandidateRow, point.candidate_id)
            if candidate is None:
                raise NotFoundError("candidate", point.candidate_id)
            merge_target_id: str | None = None
            edited_changes: dict[str, Any] | None = None
            if payload.action == "adopt":
                candidate.status = "adopted"
                candidate.merged_into_id = None
            elif payload.action == "ignore":
                candidate.status = "ignored"
                candidate.merged_into_id = None
            elif payload.action == "merge":
                if not payload.merged_into_id:
                    raise InvalidInputError(
                        "action=merge 时必须提供 merged_into_id",
                        details={"confirmation_point_id": point.id, "reason": "missing_target"},
                    )
                target = session.get(CandidateRow, payload.merged_into_id)
                if target is None:
                    raise NotFoundError("candidate", payload.merged_into_id)
                _validate_merge_target(candidate, target, point.project_id)
                candidate.status = "merged"
                candidate.merged_into_id = target.id
                target.authority_level = higher_authority(
                    target.authority_level, candidate.authority_level
                ).value
                target.updated_at = now
                merge_target_id = target.id
            elif payload.action == "edit":
                if payload.edited is None:
                    raise InvalidInputError(
                        "action=edit 时必须提供 edited",
                        details={"confirmation_point_id": point.id, "reason": "missing_edited"},
                    )
                edited_changes = _apply_edit(candidate, payload.edited)
            candidate.updated_at = now
            point.status = "resolved"
            point.action = payload.action
            point.actor = payload.actor
            point.comment = payload.comment
            point.merged_into_id = merge_target_id
            point.resolved_at = now
            point.updated_at = now
            decision = _insert_decision(
                session,
                candidate=candidate,
                point=point,
                action=payload.action,
                actor=payload.actor,
                comment=payload.comment,
                merge_target_id=merge_target_id,
                edited=edited_changes,
                now=now,
            )
            session.flush()
            return ConfirmationResolveResponse(
                candidate=candidate_out(candidate),
                decision=candidate_decision_out(decision),
            )

    # ------------------------------------------------------------------ 批量采用
    def batch_adopt(self, project_id: str, payload: BatchAdoptRequest) -> BatchAdoptResponse:
        """整批采用：部分跳过仍返回 200；不关闭仍 open 的确认点。"""
        now = self._now()
        ordered_ids = list(dict.fromkeys(payload.candidate_ids))
        with self._session() as session:
            if session.get(ProjectRow, project_id) is None:
                raise NotFoundError("project", project_id)
            rows = {
                row.id: row
                for row in session.scalars(
                    select(CandidateRow).where(
                        CandidateRow.project_id == project_id,
                        CandidateRow.id.in_(ordered_ids),
                    )
                ).all()
            }
            missing = [candidate_id for candidate_id in ordered_ids if candidate_id not in rows]
            if missing:
                raise NotFoundError("candidate", missing[0])
            dedupe_keys = {row.dedupe_key for row in rows.values() if row.dedupe_key}
            siblings: list[CandidateRow] = []
            if dedupe_keys:
                siblings = list(
                    session.scalars(
                        select(CandidateRow).where(
                            CandidateRow.project_id == project_id,
                            CandidateRow.dedupe_key.in_(dedupe_keys),
                            CandidateRow.status != "ignored",
                        )
                    ).all()
                )
            groups: dict[str, list[CandidateRow]] = {}
            for sibling in siblings:
                groups.setdefault(sibling.dedupe_key, []).append(sibling)
            initial_proposed = {row.id for row in siblings if row.status == "proposed"}
            adopted: list[str] = []
            skipped: list[BatchAdoptSkipped] = []
            for candidate_id in ordered_ids:
                row = rows[candidate_id]
                reason = _batch_skip_reason(row, groups.get(row.dedupe_key, ()), initial_proposed)
                if reason is not None:
                    skipped.append(BatchAdoptSkipped(candidate_id=candidate_id, reason=reason))
                    continue
                row.status = "adopted"
                row.merged_into_id = None
                row.updated_at = now
                _insert_decision(
                    session,
                    candidate=row,
                    point=None,
                    action="adopt",
                    actor=payload.actor,
                    comment=None,
                    merge_target_id=None,
                    edited=None,
                    now=now,
                )
                adopted.append(candidate_id)
            return BatchAdoptResponse(adopted=tuple(adopted), skipped=tuple(skipped))


# ---------------------------------------------------------------- 校验 / 修改辅助
def _validate_merge_target(candidate: CandidateRow, target: CandidateRow, project_id: str) -> None:
    """merge 目标：同项目、非自身、非 ignored、已采用（adopted）。"""
    if target.id == candidate.id:
        raise InvalidInputError(
            "merge 目标不能是候选自身",
            details={"merged_into_id": target.id, "reason": "self"},
        )
    if target.project_id != project_id:
        raise InvalidInputError(
            "merge 目标必须与候选在同一项目",
            details={"merged_into_id": target.id, "reason": "cross_project"},
        )
    if target.status == "ignored":
        raise InvalidInputError(
            "merge 目标不能是已忽略的候选",
            details={"merged_into_id": target.id, "reason": "target_ignored"},
        )
    if target.status != "adopted":
        raise InvalidInputError(
            f"merge 目标必须是已采用候选（当前 status={target.status}）",
            details={
                "merged_into_id": target.id,
                "status": target.status,
                "reason": "target_not_adopted",
            },
        )


def _apply_edit(candidate: CandidateRow, edited: CandidateEdit) -> dict[str, Any]:
    """把 `edited` 显式提供的字段应用到候选卡；返回决策里记录的变更项。"""
    fields = set(edited.model_fields_set)
    if not fields:
        raise InvalidInputError(
            "action=edit 时 edited 不能为空（至少提供一个字段）",
            details={"reason": "empty_edited"},
        )
    changes: dict[str, Any] = {}
    if "title" in fields:
        if edited.title is None:
            raise InvalidInputError("edited.title 不能为 null", details={"field": "title", "reason": "null"})
        candidate.title = edited.title
        changes["title"] = edited.title
    if "scenario_type" in fields:
        if edited.scenario_type is None:
            raise InvalidInputError(
                "edited.scenario_type 不能为 null",
                details={"field": "scenario_type", "reason": "null"},
            )
        candidate.scenario_type = edited.scenario_type.value
        changes["scenario_type"] = edited.scenario_type.value
    if "preconditions" in fields:
        if edited.preconditions is None:
            raise InvalidInputError(
                "edited.preconditions 不能为 null",
                details={"field": "preconditions", "reason": "null"},
            )
        candidate.preconditions_json = _dumps(list(edited.preconditions))
        changes["preconditions"] = list(edited.preconditions)
    if "steps" in fields:
        if edited.steps is None:
            raise InvalidInputError(
                "edited.steps 不能为 null",
                details={"field": "steps", "reason": "null"},
            )
        steps_payload = [step.model_dump(mode="json") for step in edited.steps]
        candidate.steps_json = _dumps(steps_payload)
        changes["steps"] = steps_payload
    if "data" in fields:
        if edited.data is None:
            raise InvalidInputError("edited.data 不能为 null", details={"field": "data", "reason": "null"})
        candidate.data_json = _dumps(edited.data)
        changes["data"] = edited.data
    if "suggested_expected" in fields:
        value = edited.suggested_expected
        if is_blank_expected(value):
            candidate.expected_json = None
            candidate.expected_basis = None
            changes["suggested_expected"] = None
        else:
            candidate.expected_json = _dumps(value)
            candidate.expected_basis = ExpectedBasis.HUMAN_CONFIRMED.value
            changes["suggested_expected"] = value
        meta = _load_object(candidate.meta_json)
        meta["expected_edited"] = True
        candidate.meta_json = _dumps(meta)
    # edit 后一律 adopted；标题 / 步骤变化时重算确定性去重键。
    candidate.status = "adopted"
    candidate.merged_into_id = None
    if "title" in fields or "steps" in fields:
        candidate.dedupe_key = compute_dedupe_key(candidate.title, _load_steps(candidate.steps_json))
    return changes


__all__ = [
    "DEFAULT_CONFIRMATION_OPTIONS",
    "CandidateDraft",
    "CandidateService",
    "SourceAnchorView",
    "SourceContext",
    "authority_rank",
    "candidate_decision_out",
    "candidate_out",
    "compute_dedupe_key",
    "confirmation_point_out",
    "higher_authority",
    "is_blank_expected",
    "normalize_step",
    "normalize_text",
    "source_type_for_kind",
]
