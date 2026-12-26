"""定位器注册表（MS4 T4-2 / G4-2）：优先级、稳定复用与静态失效检查。

优先级固定为 `role(rank 10) → testid(rank 20) → css(rank 100)`：
- `strategy_priority(strategy)` 返回默认 rank；
- `validate_rank(strategy, rank)` / `normalize_rank(strategy, rank)` 约束显式 rank
  必须落在对应策略的优先级带内（role 1..19、testid 20..99、css 100..999），
  不能用 rank 颠倒策略优先级。

纯函数（无 I/O、可单测）：
- `evaluate_locator_staleness(locator, elements, hint=...)`：输入定位器快照与候选页面
  元素集合。有元素匹配 → `status="active"`；无匹配 → `status="stale"`，并确定性给出
  `stale_reason` 与 `candidate_replacement`。
- `evaluate_locators_staleness(locators, elements, hints=...)`：批量判断哪些定位器失效。
- 候选替换建议优先级严格为 `role → testid → css`；优先用显式 `hint`，否则用定位器
  `name` 在元素的 `name` / `text` / `testid` 中做确定性匹配（完全相等 > 包含 > 被包含，
  同分取靠前元素）；没有任何线索且快照仅 1 个元素时建议该元素；否则不给候选。

服务 `LocatorRegistryService`：
- 登记：同一范围（优先 `case_id`，否则 `project_id`，否则全局）内相同
  `strategy + value` 复用既有行（返回原 id，不改字段）；同名但不同定义 → 409 conflict。
- 静态检查经 `check_locator` 把结果落库：失效标 `stale` 并写 `candidate_replacement` /
  `stale_reason`；重新匹配上则恢复 `active`、清空失效字段并刷新 `last_seen_at`。
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, ValidationError, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from traceproof.core.contracts.base import (
    CaseId,
    ContractModel,
    ProjectId,
    UtcDatetime,
)
from traceproof.db.base import utcnow
from traceproof.db.models import CaseEntityRow, LocatorRow, ProjectRow
from traceproof.orchestrator.errors import (
    InvalidInputError,
    InvalidStateError,
    NotFoundError,
    OrchestrationError,
)

LocatorStrategy = Literal["role", "testid", "css"]
LocatorStatus = Literal["active", "stale"]

STRATEGY_PRIORITY: dict[str, int] = {"role": 10, "testid": 20, "css": 100}
_RANK_BANDS: dict[str, tuple[int, int]] = {
    "role": (1, 19),
    "testid": (20, 99),
    "css": (100, 999),
}
_ID_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_ID_LOOP_LIMIT = 64
_ROLE_VALUE_RE = re.compile(
    r"(?P<role>[A-Za-z][A-Za-z0-9_-]*)(?:\[name=(?P<quote>[\"'])(?P<name>.*)(?P=quote)\])?"
)


class LocatorConflictError(OrchestrationError):
    """定位器注册冲突（同名不同定义）。"""

    code = "conflict"
    status_code = 409


def _normalize_ws(value: str) -> str:
    return " ".join(value.split())


def _require_strategy(strategy: str) -> str:
    if strategy not in STRATEGY_PRIORITY:
        raise ValueError(f"未知的定位策略：{strategy!r}（可选 {list(STRATEGY_PRIORITY)}）")
    return strategy


def strategy_priority(strategy: str) -> int:
    """策略默认优先级值：role=10、testid=20、css=100。"""

    return STRATEGY_PRIORITY[_require_strategy(strategy)]


def validate_rank(strategy: str, rank: int) -> int:
    """校验显式 rank 在策略优先级带内并返回整数 rank。"""

    strategy_value = _require_strategy(strategy)
    if isinstance(rank, bool) or not isinstance(rank, int):
        raise ValueError(f"rank 必须是整数，收到 {rank!r}")
    low, high = _RANK_BANDS[strategy_value]
    if not low <= rank <= high:
        raise ValueError(
            f"strategy={strategy_value} 的 rank 必须在 {low}..{high}（保持 role → testid → css 优先级；"
            f"默认 {STRATEGY_PRIORITY[strategy_value]}），收到 {rank}"
        )
    return rank


def normalize_rank(strategy: str, rank: int | None = None) -> int:
    """缺省 rank 落到策略默认值；显式 rank 必须通过优先级带校验。"""

    if rank is None:
        return strategy_priority(strategy)
    return validate_rank(strategy, rank)


def _parse_role_value(value: str) -> tuple[str, str | None]:
    text = value.strip()
    match = _ROLE_VALUE_RE.fullmatch(text)
    if match is None:
        raise ValueError(f'role 定位器格式应为 <role> 或 <role>[name="..."]，收到 {value!r}')
    role = match.group("role").lower()
    name = match.group("name")
    if name is not None:
        name = _normalize_ws(name)
        if not name:
            raise ValueError(f"role 定位器的 name 不能为空：{value!r}")
    return role, name


def _role_locator(role: str, name: str | None) -> str | None:
    role_text = _normalize_ws(role).lower()
    if not role_text:
        return None
    name_text = _normalize_ws(name) if name else ""
    if not name_text:
        return role_text
    if '"' not in name_text:
        return f'{role_text}[name="{name_text}"]'
    if "'" not in name_text:
        return f"{role_text}[name='{name_text}']"
    # 名称同时含单双引号时无法用当前 role[name=...] 语法无损表达，退化为纯 role。
    return role_text


class PageElement(ContractModel):
    """候选页面元素（失效检查快照的一项）。"""

    role: str | None = Field(default=None, max_length=80)
    name: str | None = Field(default=None, max_length=200)
    testid: str | None = Field(default=None, max_length=120)
    css: tuple[str, ...] = ()
    text: str | None = Field(default=None, max_length=500)

    @field_validator("css")
    @classmethod
    def _css_items(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        normalized: list[str] = []
        for item in value:
            selector = item.strip()
            if not selector:
                raise ValueError("css 选择器不能为空")
            if len(selector) > 300:
                raise ValueError("单个 css 选择器长度不能超过 300")
            normalized.append(selector)
        return tuple(normalized)


class LocatorCreate(ContractModel):
    """`POST /api/locators` 请求体（契约 §3.2）。"""

    project_id: ProjectId | None = None
    case_id: CaseId | None = None
    name: str = Field(min_length=1, max_length=120)
    strategy: LocatorStrategy
    value: str = Field(min_length=1, max_length=500)
    rank: int | None = Field(default=None, ge=1, le=999)

    @model_validator(mode="before")
    @classmethod
    def _normalize_rank_input(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("rank") is not None:
            strategy = data.get("strategy")
            if strategy in STRATEGY_PRIORITY:
                data = {**data, "rank": validate_rank(strategy, data["rank"])}
        return data

    @model_validator(mode="after")
    def _validate_value(self) -> LocatorCreate:
        if self.strategy == "role":
            _parse_role_value(self.value)
        return self


class LocatorOut(ContractModel):
    """`locator` 表的完整输出对象。"""

    id: str
    project_id: str | None
    case_id: str | None
    name: str
    strategy: LocatorStrategy
    value: str
    rank: int
    status: LocatorStatus
    candidate_replacement: str | None
    stale_reason: str | None
    last_seen_at: UtcDatetime | None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class LocatorList(ContractModel):
    items: tuple[LocatorOut, ...]
    total: int


class LocatorCheckRequest(ContractModel):
    """`POST /api/locators/{locator_id}/check` 请求体。"""

    elements: tuple[PageElement, ...] = ()
    hint: str | None = Field(default=None, max_length=200)


class StalenessResult(ContractModel):
    """单个定位器的静态失效检查结果。"""

    locator_id: str | None
    strategy: LocatorStrategy
    value: str
    matched: bool
    status: LocatorStatus
    candidate_replacement: str | None
    stale_reason: str | None
    matched_index: int | None = Field(default=None, ge=0)


def _coerce_element(element: PageElement | Mapping[str, Any]) -> PageElement:
    if isinstance(element, PageElement):
        return element
    try:
        return PageElement.model_validate(element)
    except ValidationError as exc:
        raise ValueError(f"候选页面元素非法：{exc}") from exc


def _element_matches(strategy: str, value: str, element: PageElement) -> bool:
    if strategy == "role":
        role, name = _parse_role_value(value)
        element_role = _normalize_ws(element.role or "").lower()
        if element_role != role:
            return False
        if name is None:
            return True
        element_name = _normalize_ws(element.name or "")
        return element_name == name
    if strategy == "testid":
        return (element.testid or "").strip() == value.strip()
    if strategy == "css":
        wanted = _normalize_ws(value)
        return any(_normalize_ws(selector) == wanted for selector in element.css)
    raise ValueError(f"未知的定位策略：{strategy!r}")


def _hint_score(element: PageElement, hint_norm: str) -> int | None:
    scores: list[int] = []
    for raw in (element.name, element.text, element.testid):
        haystack = _normalize_ws(raw or "").casefold()
        if not haystack:
            continue
        if haystack == hint_norm:
            scores.append(0)
        elif hint_norm in haystack:
            scores.append(1)
        elif haystack in hint_norm:
            scores.append(2)
    return min(scores) if scores else None


def _element_locator(element: PageElement) -> str | None:
    role_locator = _role_locator(element.role or "", element.name)
    if role_locator is not None:
        return role_locator
    testid = (element.testid or "").strip()
    if testid:
        return f"testid={testid}"
    for selector in element.css:
        normalized = _normalize_ws(selector)
        if normalized:
            return f"css={normalized}"
    return None


def _suggest_replacement(
    elements: Sequence[PageElement],
    hint: str | None,
) -> str | None:
    if not elements:
        return None
    hint_norm = _normalize_ws(hint or "").casefold()
    chosen: PageElement | None = None
    if hint_norm:
        best: tuple[int, int, PageElement] | None = None
        for index, element in enumerate(elements):
            score = _hint_score(element, hint_norm)
            if score is None:
                continue
            candidate = (score, index, element)
            if best is None or candidate[:2] < best[:2]:
                best = candidate
        if best is not None:
            chosen = best[2]
    if chosen is None:
        if len(elements) != 1:
            return None
        chosen = elements[0]
    return _element_locator(chosen)


def _stale_reason(
    strategy: str,
    value: str,
    element_count: int,
    replacement: str | None,
) -> str:
    base = f"候选快照（{element_count} 个页面元素）中不存在匹配 {strategy}={value} 的元素"
    if replacement is None:
        return f"{base}；快照中没有可用候选替换元素"
    return f"{base}；建议替换为 {replacement}"


def _locator_fields(
    locator: LocatorOut | Mapping[str, Any],
) -> tuple[str | None, str, str]:
    if isinstance(locator, LocatorOut):
        return locator.id, locator.strategy, locator.value
    strategy = locator.get("strategy")
    value = locator.get("value")
    if not isinstance(strategy, str) or strategy not in STRATEGY_PRIORITY:
        raise ValueError(f"定位器快照的 strategy 非法：{strategy!r}")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("定位器快照的 value 不能为空")
    locator_id = locator.get("id")
    return (str(locator_id) if locator_id is not None else None), strategy, value.strip()


def _locator_hint(locator: LocatorOut | Mapping[str, Any]) -> str | None:
    if isinstance(locator, LocatorOut):
        return locator.name
    name = locator.get("name")
    return name if isinstance(name, str) else None


def evaluate_locator_staleness(
    locator: LocatorOut | Mapping[str, Any],
    elements: Iterable[PageElement | Mapping[str, Any]],
    *,
    hint: str | None = None,
) -> StalenessResult:
    """对单个定位器执行静态失效检查（确定性纯函数）。"""

    locator_id, strategy, value = _locator_fields(locator)
    if strategy == "role":
        _parse_role_value(value)
    element_list = tuple(_coerce_element(element) for element in elements)
    matched_index = next(
        (index for index, element in enumerate(element_list) if _element_matches(strategy, value, element)),
        None,
    )
    if matched_index is not None:
        return StalenessResult(
            locator_id=locator_id,
            strategy=strategy,  # type: ignore[arg-type]
            value=value,
            matched=True,
            status="active",
            candidate_replacement=None,
            stale_reason=None,
            matched_index=matched_index,
        )
    effective_hint = hint if hint is not None else _locator_hint(locator)
    replacement = _suggest_replacement(element_list, effective_hint)
    return StalenessResult(
        locator_id=locator_id,
        strategy=strategy,  # type: ignore[arg-type]
        value=value,
        matched=False,
        status="stale",
        candidate_replacement=replacement,
        stale_reason=_stale_reason(strategy, value, len(element_list), replacement),
        matched_index=None,
    )


def evaluate_locators_staleness(
    locators: Iterable[LocatorOut | Mapping[str, Any]],
    elements: Iterable[PageElement | Mapping[str, Any]],
    *,
    hints: Mapping[str, str] | None = None,
) -> tuple[StalenessResult, ...]:
    """批量判断哪些定位器失效；输出顺序与输入定位器一致。"""

    element_list = tuple(_coerce_element(element) for element in elements)
    results: list[StalenessResult] = []
    for locator in locators:
        locator_id, _, _ = _locator_fields(locator)
        hint = hints.get(locator_id) if hints is not None and locator_id is not None else None
        results.append(evaluate_locator_staleness(locator, element_list, hint=hint))
    return tuple(results)


def _new_random_id(session: Session, column: Any, prefix: str) -> str:
    for _ in range(_ID_LOOP_LIMIT):
        candidate = f"{prefix}-{''.join(secrets.choice(_ID_ALPHABET) for _ in range(8))}"
        exists = session.scalar(select(column).where(column == candidate))
        if exists is None:
            return candidate
    raise InvalidStateError("无法生成唯一 ID，请重试")


def _locator_out(row: LocatorRow) -> LocatorOut:
    try:
        return LocatorOut(
            id=row.id,
            project_id=row.project_id,
            case_id=row.case_id,
            name=row.name,
            strategy=row.strategy,
            value=row.value,
            rank=row.rank,
            status=row.status,
            candidate_replacement=row.candidate_replacement,
            stale_reason=row.stale_reason,
            last_seen_at=row.last_seen_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
    except (TypeError, ValueError) as exc:
        raise InvalidStateError(f"定位器 {row.id} 存储数据损坏：{exc}") from exc


def _scope_conditions(
    *,
    project_id: str | None,
    case_id: str | None,
) -> list[Any]:
    if case_id is not None:
        return [LocatorRow.case_id == case_id]
    if project_id is not None:
        return [LocatorRow.case_id.is_(None), LocatorRow.project_id == project_id]
    return [LocatorRow.case_id.is_(None), LocatorRow.project_id.is_(None)]


class LocatorRegistryService:
    """`locator` 表服务（登记 / 列表 / 读取 / 静态失效检查）。"""

    def __init__(
        self,
        engine: Engine,
        *,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._engine = engine
        self._clock = clock

    @contextmanager
    def _session(self) -> Any:
        with Session(self._engine, expire_on_commit=False) as session:
            with session.begin():
                yield session

    def create_locator(self, payload: LocatorCreate) -> LocatorOut:
        now = self._clock()
        rank = normalize_rank(payload.strategy, payload.rank)
        with self._session() as session:
            project_id = payload.project_id
            if payload.case_id is not None:
                case = session.get(CaseEntityRow, payload.case_id)
                if case is None:
                    raise NotFoundError("用例", payload.case_id)
                if project_id is None:
                    project_id = case.project_id
                elif case.project_id != project_id:
                    raise InvalidInputError(
                        f"用例 {payload.case_id} 不属于项目 {project_id}",
                        details={
                            "case_id": payload.case_id,
                            "project_id": project_id,
                            "case_project_id": case.project_id,
                        },
                    )
            if project_id is not None and session.get(ProjectRow, project_id) is None:
                raise NotFoundError("项目", project_id)

            scope = _scope_conditions(project_id=project_id, case_id=payload.case_id)
            existing = session.scalars(
                select(LocatorRow)
                .where(
                    LocatorRow.strategy == payload.strategy,
                    LocatorRow.value == payload.value,
                    *scope,
                )
                .order_by(LocatorRow.created_at, LocatorRow.id)
            ).first()
            if existing is not None:
                # 稳定复用：重复登记返回原记录，不改 id / rank / status。
                return _locator_out(existing)

            duplicate_name = session.scalar(
                select(LocatorRow.id).where(LocatorRow.name == payload.name, *scope)
            )
            if duplicate_name is not None:
                raise LocatorConflictError(
                    f"当前范围内已存在同名定位器：{payload.name}",
                    details={
                        "field": "name",
                        "value": payload.name,
                        "existing_id": duplicate_name,
                    },
                )

            row = LocatorRow(
                id=_new_random_id(session, LocatorRow.id, "LOC"),
                project_id=project_id,
                case_id=payload.case_id,
                name=payload.name,
                strategy=payload.strategy,
                value=payload.value,
                rank=rank,
                status="active",
                candidate_replacement=None,
                stale_reason=None,
                last_seen_at=None,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            return _locator_out(row)

    def list_locators(
        self,
        *,
        case_id: str | None = None,
        status: str | None = None,
    ) -> LocatorList:
        stmt = select(LocatorRow)
        if case_id is not None:
            stmt = stmt.where(LocatorRow.case_id == case_id)
        if status is not None:
            stmt = stmt.where(LocatorRow.status == status)
        stmt = stmt.order_by(LocatorRow.rank, LocatorRow.created_at, LocatorRow.id)
        with self._session() as session:
            rows = session.scalars(stmt).all()
            items = tuple(_locator_out(row) for row in rows)
        return LocatorList(items=items, total=len(items))

    def get_locator(self, locator_id: str) -> LocatorOut:
        with self._session() as session:
            row = session.get(LocatorRow, locator_id)
            if row is None:
                raise NotFoundError("定位器", locator_id)
            return _locator_out(row)

    def check_locator(
        self,
        locator_id: str,
        elements: Sequence[PageElement | Mapping[str, Any]],
        *,
        hint: str | None = None,
    ) -> LocatorOut:
        now = self._clock()
        with self._session() as session:
            row = session.get(LocatorRow, locator_id)
            if row is None:
                raise NotFoundError("定位器", locator_id)
            snapshot = {
                "id": row.id,
                "name": row.name,
                "strategy": row.strategy,
                "value": row.value,
            }
            try:
                result = evaluate_locator_staleness(snapshot, elements, hint=hint)
            except ValueError as exc:
                raise InvalidStateError(f"定位器 {row.id} 存储数据非法：{exc}") from exc
            if result.status == "stale":
                row.status = "stale"
                row.candidate_replacement = result.candidate_replacement
                row.stale_reason = result.stale_reason
            else:
                row.status = "active"
                row.candidate_replacement = None
                row.stale_reason = None
                row.last_seen_at = now
            row.updated_at = now
            session.flush()
            return _locator_out(row)


__all__ = [
    "STRATEGY_PRIORITY",
    "LocatorCheckRequest",
    "LocatorConflictError",
    "LocatorCreate",
    "LocatorList",
    "LocatorOut",
    "LocatorRegistryService",
    "LocatorStatus",
    "LocatorStrategy",
    "PageElement",
    "StalenessResult",
    "evaluate_locator_staleness",
    "evaluate_locators_staleness",
    "normalize_rank",
    "strategy_priority",
    "validate_rank",
]
