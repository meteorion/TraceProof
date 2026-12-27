"""测试集（集合）领域服务与纯函数（T4-6 / G4-3）。

对齐 ``docs/contracts/ms4-api-contract.md`` §2 / §3.3 / §4
与 ``docs/plan/multi-agent-execution-plan.md`` T4-6：

- 静态集只存 ``test_set_ref`` 引用（不复制用例、不升用例版本）；动态集只存
  ``test_set_rule`` 规则树（``filter`` / ``ref`` / ``union`` / ``diff``），保存时校验形状、
  循环引用与嵌套深度（``set_kind_mismatch`` / ``rule_invalid``，422）。
- 求值是纯函数：输入（集合定义 + 用例当前视图）→ ``{case_id: 来源集合 id 集合}``；同一输入
  永远得到同一结果，成员按 ``case_id`` 字典序输出，``GET /resolve`` 不写库。
- 成员语义复用 ``assets.cases.evaluate_member``：静态集成员按引用存在（缺失引用记 warning），
  ``deprecated`` 保留但 ``executable=false``；动态集 ``deprecated`` 用例不进入结果；仅
  ``active`` 用例可执行。
- 规则 ``ref`` 引用不存在的集合只记 warning（不中断求值）；引用循环、嵌套超过 8 层、被引用
  的动态集缺少规则 → ``422 rule_invalid``。
- 引用反查：除 ``test_set_ref`` 显式引用外，还包含动态规则（含嵌套 ``ref``）求值命中的集合。
- 删除 / 归档保护：``list_case_sets`` 返回受影响集合（引用计数），
  ``sets_referencing_set`` 返回传递引用某集合的动态集合；契约未提供用例 / 集合删除端点，本模块
  不擅自新增端点（与 T4-P0 路由登记保持一致）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import Field, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from traceproof.assets.cases import CaseSetRefOut, CaseSetsOut, evaluate_member, tags_from_json
from traceproof.core.contracts.base import (
    CaseId,
    CasePriority,
    CaseVersion,
    ContractModel,
    ProjectId,
    SetId,
    UtcDatetime,
    canonical_json,
    validation_error_lines,
)
from traceproof.core.contracts.enums import (
    CaseStatus,
    RuleOp,
    SetField,
    SetOperator,
    TestSetKind,
    TestSetStatus,
)
from traceproof.core.contracts.test_set import (
    MAX_RULE_DEPTH,
    SetRule,
    TestSet,
    TestSetRef,
    rule_depth,
)
from traceproof.core.projects import ConflictError
from traceproof.db.base import utcnow
from traceproof.db.models import (
    CaseEntityRow,
    ProjectRow,
    TestSetRefRow,
    TestSetRow,
    TestSetRuleRow,
)
from traceproof.orchestrator.errors import InvalidStateError, NotFoundError, OrchestrationError

if TYPE_CHECKING:
    from traceproof.orchestrator.store import OrchestrationStore

__all__ = [
    "CaseFacts",
    "RuleError",
    "SetCreateInput",
    "SetDefinition",
    "SetListOut",
    "SetMemberOut",
    "SetPatchInput",
    "SetResolveOut",
    "SetsService",
    "evaluate_membership",
    "matches_filter",
    "parse_rule",
    "rule_set_refs",
]

_SET = "集合"
_CASE = "用例"
_PROJECT = "项目"
_DEFAULT_ACTOR = "local"


# ------------------------------------------------------------------ 契约模型（响应 / 输入扩展）
class SetCreateInput(ContractModel):
    """``POST /api/sets`` 请求体（契约扩展）。

    ``refs`` / ``rule`` 用 ``Any`` 承接，由服务按 ``kind`` 做互斥校验：
    静态集带 ``rule`` / 动态集带 ``refs`` → 422 ``set_kind_mismatch``；规则形状错误 →
    422 ``rule_invalid``（避免请求模型直接抛 ``validation_error`` 掩盖契约错误码）。
    """

    id: SetId
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    project_id: ProjectId
    kind: TestSetKind
    status: TestSetStatus = TestSetStatus.DRAFT
    refs: Any = Field(default=None, description="静态集成员引用（只存 case_id）：[{case_id}]")
    rule: Any = Field(default=None, description="动态集规则树（运行时求值）")


class SetPatchInput(ContractModel):
    """``PATCH /api/sets/{set_id}`` 请求体：仅改给出的字段（``model_fields_set``）。"""

    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    status: TestSetStatus | None = None
    refs: Any = Field(default=None, description="静态集完整成员引用列表（替换，不是增量）")
    rule: Any = Field(default=None, description="动态集完整规则树（替换，不是增量）")


class SetListOut(ContractModel):
    items: tuple[TestSet, ...] = ()
    total: int = Field(ge=0)


class SetMemberOut(ContractModel):
    """求值结果成员行（契约 §2）。"""

    case_id: CaseId
    current_version: CaseVersion
    priority: CasePriority
    status: CaseStatus
    executable: bool
    source_sets: tuple[SetId, ...] = ()


class SetResolveOut(ContractModel):
    """``GET /api/sets/{set_id}/resolve`` 响应（契约 §2）。"""

    set_id: SetId
    kind: TestSetKind
    resolved_at: UtcDatetime
    members: tuple[SetMemberOut, ...] = ()
    warnings: tuple[str, ...] = ()


# ------------------------------------------------------------------ 纯函数求值
@dataclass(frozen=True)
class CaseFacts:
    """用例当前视图（求值输入）：只取检索字段与当前版本号，不含 spec 内容。"""

    case_id: str
    current_version: int
    priority: str
    status: str
    scenario_type: str = "normal"
    tags: tuple[str, ...] = ()
    journey: str | None = None


@dataclass(frozen=True)
class SetDefinition:
    """集合求值定义（求值输入）。"""

    id: str
    kind: TestSetKind
    refs: tuple[str, ...] = ()
    rule: SetRule | None = None
    problem: str | None = None


class RuleError(ValueError):
    """规则形状 / 循环 / 嵌套过深 / 缺失依赖；API 层映射为 422 ``rule_invalid``。"""


def parse_rule(raw: Any) -> SetRule:
    """把原始 JSON 解析成规则树；形状 / 深度错误统一转为 :class:`RuleError`。"""

    try:
        return SetRule.model_validate(raw)
    except ValidationError as exc:
        raise RuleError("规则非法：" + "; ".join(validation_error_lines(exc))) from exc


def rule_set_refs(rule: SetRule | None) -> tuple[str, ...]:
    """规则树中直接出现的 ``ref`` 集合 id（去重，先序）。"""

    found: list[str] = []

    def walk(node: SetRule) -> None:
        if node.op is RuleOp.REF:
            if node.set_id is not None and node.set_id not in found:
                found.append(node.set_id)
        elif node.op is RuleOp.UNION:
            for child in node.operands:
                walk(child)
        elif node.op is RuleOp.DIFF:
            if node.include is not None:
                walk(node.include)
            if node.exclude is not None:
                walk(node.exclude)

    if rule is not None:
        walk(rule)
    return tuple(found)


def matches_filter(case: CaseFacts, rule: SetRule) -> bool:
    """单个 ``filter`` 规则是否命中用例（纯函数，语义对齐前端 mock）。

    - ``tag``：``in`` / ``not_in`` 为标签数组是否含任一 / 全不含取值；``eq`` / ``neq`` 要求
      取值恰为 1 个；``contains`` 为任一标签包含任一取值的子串。
    - 标量字段（``priority`` / ``status`` / ``journey`` / ``scenario_type``）：``in`` /
      ``not_in`` 为取值集合成员；``eq`` / ``neq`` 要求取值恰为 1 个；``contains`` 为子串包含。
    """

    if rule.op is not RuleOp.FILTER or rule.field is None or rule.operator is None:
        raise RuleError("matches_filter 只接受 filter 规则")
    values = rule.values
    operator = rule.operator
    if rule.field is SetField.TAG:
        tags = case.tags
        if operator is SetOperator.IN:
            return any(tag in tags for tag in values)
        if operator is SetOperator.NOT_IN:
            return not any(tag in tags for tag in values)
        if operator is SetOperator.EQ:
            return len(values) == 1 and values[0] in tags
        if operator is SetOperator.NEQ:
            return len(values) == 1 and values[0] not in tags
        return any(expected in tag for tag in tags for expected in values)
    if rule.field is SetField.PRIORITY:
        field_value = case.priority
    elif rule.field is SetField.STATUS:
        field_value = case.status
    elif rule.field is SetField.JOURNEY:
        field_value = case.journey or ""
    else:
        field_value = case.scenario_type
    field_value = field_value.strip()
    if operator is SetOperator.IN:
        return field_value in values
    if operator is SetOperator.NOT_IN:
        return field_value not in values
    if operator is SetOperator.EQ:
        return len(values) == 1 and field_value == values[0]
    if operator is SetOperator.NEQ:
        return len(values) == 1 and field_value != values[0]
    return any(expected in field_value for expected in values)


def _sorted_members(members: Mapping[str, frozenset[str]]) -> dict[str, frozenset[str]]:
    return {case_id: members[case_id] for case_id in sorted(members)}


def _evaluate_rule(
    rule: SetRule,
    owner: str,
    sets: Mapping[str, SetDefinition],
    cases: Mapping[str, CaseFacts],
    stack: tuple[str, ...],
    warnings: set[str],
) -> dict[str, frozenset[str]]:
    if rule.op is RuleOp.FILTER:
        return {
            case_id: frozenset({owner}) for case_id in sorted(cases) if matches_filter(cases[case_id], rule)
        }
    if rule.op is RuleOp.REF:
        target = rule.set_id
        if target is None:
            raise RuleError("ref 规则缺少 set_id")
        if target not in sets:
            warnings.add(f"引用的集合不存在：{target}")
            return {}
        return _resolve_members(target, sets, cases, stack, warnings)
    if rule.op is RuleOp.UNION:
        merged: dict[str, set[str]] = {}
        for operand in rule.operands:
            for case_id, sources in _evaluate_rule(operand, owner, sets, cases, stack, warnings).items():
                merged.setdefault(case_id, set()).update(sources)
        return {case_id: frozenset(merged[case_id]) for case_id in sorted(merged)}
    include = rule.include
    exclude = rule.exclude
    if include is None or exclude is None:
        raise RuleError("diff 规则缺少 include / exclude")
    included = _evaluate_rule(include, owner, sets, cases, stack, warnings)
    excluded = _evaluate_rule(exclude, owner, sets, cases, stack, warnings)
    return {case_id: included[case_id] for case_id in sorted(included) if case_id not in excluded}


def _resolve_members(
    set_id: str,
    sets: Mapping[str, SetDefinition],
    cases: Mapping[str, CaseFacts],
    stack: tuple[str, ...],
    warnings: set[str],
) -> dict[str, frozenset[str]]:
    if set_id in stack:
        raise RuleError("规则引用循环：" + " → ".join((*stack, set_id)))
    if len(stack) >= MAX_RULE_DEPTH:
        raise RuleError(f"集合引用嵌套超过 {MAX_RULE_DEPTH} 层：" + " → ".join((*stack, set_id)))
    definition = sets.get(set_id)
    if definition is None:
        raise RuleError(f"集合不存在：{set_id}")
    if definition.problem is not None:
        raise RuleError(definition.problem)
    child_stack = (*stack, set_id)
    if definition.kind is TestSetKind.STATIC:
        members: dict[str, frozenset[str]] = {}
        for case_id in definition.refs:
            if case_id in cases:
                members[case_id] = frozenset({set_id})
            else:
                warnings.add(f"静态集合 {set_id} 引用的用例不存在：{case_id}")
        return _sorted_members(members)
    rule = definition.rule
    if rule is None:
        raise RuleError(f"动态集合 {set_id} 缺少 rule")
    return _sorted_members(_evaluate_rule(rule, set_id, sets, cases, child_stack, warnings))


def evaluate_membership(
    root_set_id: str,
    *,
    sets: Mapping[str, SetDefinition],
    cases: Mapping[str, CaseFacts],
    warnings: set[str] | None = None,
) -> dict[str, frozenset[str]]:
    """纯函数求值：返回 ``{case_id: frozenset(来源集合 id)}``，键按 ``case_id`` 字典序。

    - 来源集合：静态引用记该静态集合；``filter`` 记拥有该规则的动态集合；``ref`` / ``union`` /
      ``diff`` 继承子集合的来源并合并。
    - 不按用例状态做包含过滤（由调用方按根集合的 ``kind`` 调 ``evaluate_member`` 决定
      ``included`` / ``executable``）；静态引用缺失用例、``ref`` 缺失集合写入 ``warnings``。
    - 循环引用、引用嵌套超过 8 层、被引用的动态集合缺少规则或存储数据非法抛出
      :class:`RuleError`。
    """

    collected = warnings if warnings is not None else set()
    members = _resolve_members(root_set_id, sets, cases, (), collected)
    return _sorted_members(members)


# ------------------------------------------------------------------ 错误构造
def _validation_error(message: str, *, loc: str = "body") -> OrchestrationError:
    return OrchestrationError(
        message,
        code="validation_error",
        status_code=422,
        details={"errors": [{"loc": loc, "msg": message, "type": "value_error"}]},
    )


def _rule_invalid(message: str) -> OrchestrationError:
    return OrchestrationError(
        message,
        code="rule_invalid",
        status_code=422,
        details={"errors": [{"loc": "body.rule", "msg": message, "type": "value_error"}]},
    )


def _kind_mismatch(message: str, *, field: str, kind: TestSetKind) -> OrchestrationError:
    return OrchestrationError(
        message,
        code="set_kind_mismatch",
        status_code=422,
        details={"field": field, "kind": kind.value},
    )


def _parse_rule_or_raise(raw: Any) -> SetRule:
    try:
        return parse_rule(raw)
    except RuleError as exc:
        raise _rule_invalid(str(exc)) from exc


def _parse_refs(raw: Any, *, loc: str = "body.refs") -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)) or not raw:
        raise _validation_error("静态集合至少需要 1 条 case_id 引用", loc=loc)
    refs: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        try:
            ref = TestSetRef.model_validate(item)
        except ValidationError as exc:
            message = f"refs[{index}] 非法：" + "; ".join(validation_error_lines(exc))
            raise _validation_error(message, loc=f"{loc}[{index}]") from exc
        if ref.case_id in seen:
            raise ConflictError(
                f"case_id 重复：{ref.case_id}",
                details={"field": "refs", "case_id": ref.case_id},
            )
        seen.add(ref.case_id)
        refs.append(ref.case_id)
    return tuple(refs)


def _carries_refs(raw: Any) -> bool:
    """动态集是否携带了 refs（显式 ``null`` / 空列表视为未携带，与契约示例 ``"refs": []`` 兼容）。"""

    if raw is None:
        return False
    if isinstance(raw, (list, tuple)):
        return len(raw) > 0
    return True


# ------------------------------------------------------------------ 领域服务
class SetsService:
    """集合领域服务：FastAPI 同步端点直接调用（短事务，风格同 ``CaseLibraryService``）。"""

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

    # ------------------------------------------------------------------ 读取辅助
    @staticmethod
    def _case_facts(row: CaseEntityRow) -> CaseFacts:
        return CaseFacts(
            case_id=row.id,
            current_version=row.current_version,
            priority=row.priority,
            status=row.status,
            scenario_type=row.scenario_type,
            tags=tags_from_json(row.tags_json),
            journey=row.journey,
        )

    @classmethod
    def _load_cases(cls, session: Session) -> dict[str, CaseFacts]:
        rows = session.scalars(select(CaseEntityRow).order_by(CaseEntityRow.id)).all()
        return {row.id: cls._case_facts(row) for row in rows}

    @staticmethod
    def _load_definitions(session: Session) -> dict[str, SetDefinition]:
        """读取全部集合定义；存储损坏的集合保留 ``problem``（求值 / 反查时跳过，列表时不输出）。"""

        rows = list(session.scalars(select(TestSetRow).order_by(TestSetRow.id)).all())
        refs_by_set: dict[str, list[str]] = {}
        for set_id, case_id in session.execute(
            select(TestSetRefRow.set_id, TestSetRefRow.case_id).order_by(
                TestSetRefRow.set_id, TestSetRefRow.case_id
            )
        ).all():
            refs_by_set.setdefault(set_id, []).append(case_id)
        rule_rows = {row.set_id: row for row in session.scalars(select(TestSetRuleRow)).all()}
        definitions: dict[str, SetDefinition] = {}
        for row in rows:
            try:
                kind = TestSetKind(row.kind)
            except ValueError:
                definitions[row.id] = SetDefinition(
                    id=row.id,
                    kind=TestSetKind.STATIC,
                    problem=f"集合 {row.id} 存储数据非法：未知集合类型 {row.kind}",
                )
                continue
            if kind is TestSetKind.STATIC:
                definitions[row.id] = SetDefinition(
                    id=row.id, kind=kind, refs=tuple(refs_by_set.get(row.id, ()))
                )
                continue
            rule_row = rule_rows.get(row.id)
            if rule_row is None:
                definitions[row.id] = SetDefinition(
                    id=row.id, kind=kind, problem=f"动态集合 {row.id} 缺少 rule"
                )
                continue
            try:
                rule = SetRule.model_validate_json(rule_row.rule_json)
            except ValueError:
                definitions[row.id] = SetDefinition(
                    id=row.id, kind=kind, problem=f"动态集合 {row.id} 的 rule 非法"
                )
                continue
            definitions[row.id] = SetDefinition(id=row.id, kind=kind, rule=rule)
        return definitions

    @staticmethod
    def _row_refs(session: Session, set_id: str) -> tuple[str, ...]:
        rows = session.scalars(
            select(TestSetRefRow.case_id)
            .where(TestSetRefRow.set_id == set_id)
            .order_by(TestSetRefRow.case_id)
        ).all()
        return tuple(rows)

    @staticmethod
    def _row_rule(session: Session, set_id: str) -> SetRule | None:
        row = session.get(TestSetRuleRow, set_id)
        if row is None:
            return None
        try:
            return SetRule.model_validate_json(row.rule_json)
        except ValueError:
            return None

    @classmethod
    def _set_out(cls, session: Session, row: TestSetRow) -> TestSet | None:
        """行 → ``TestSet`` 契约；行数据不合法（缺规则 / 缺引用 / 未知枚举）时返回 ``None``。"""

        try:
            kind = TestSetKind(row.kind)
            return TestSet(
                id=row.id,
                name=row.name,
                description=row.description,
                project_id=row.project_id,
                kind=kind,
                status=TestSetStatus(row.status),
                refs=tuple(
                    TestSetRef(case_id=case_id)
                    for case_id in (cls._row_refs(session, row.id) if kind is TestSetKind.STATIC else ())
                ),
                rule=cls._row_rule(session, row.id) if kind is TestSetKind.DYNAMIC else None,
                created_at=row.created_at,
                updated_at=row.updated_at,
                updated_by=row.updated_by or _DEFAULT_ACTOR,
            )
        except (ValidationError, ValueError):
            return None

    # ------------------------------------------------------------------ 列表 / 读取
    def list_sets(
        self,
        *,
        project_id: str | None = None,
        kind: TestSetKind | None = None,
        status: TestSetStatus | None = None,
    ) -> SetListOut:
        """``GET /api/sets``：按 ``project_id`` / ``kind`` / ``status`` 过滤；``archived`` 可查询。"""

        with self._session() as session:
            statement = select(TestSetRow).order_by(TestSetRow.created_at, TestSetRow.id)
            if project_id is not None:
                statement = statement.where(TestSetRow.project_id == project_id)
            if kind is not None:
                statement = statement.where(TestSetRow.kind == kind.value)
            if status is not None:
                statement = statement.where(TestSetRow.status == status.value)
            items: list[TestSet] = []
            for row in session.scalars(statement).all():
                item = self._set_out(session, row)
                if item is not None:
                    items.append(item)
        return SetListOut(items=tuple(items), total=len(items))

    def get_set(self, set_id: str) -> TestSet:
        with self._session() as session:
            row = session.get(TestSetRow, set_id)
            if row is None:
                raise NotFoundError(_SET, set_id)
            item = self._set_out(session, row)
            if item is None:
                raise InvalidStateError(f"集合 {set_id} 存储数据非法，无法按契约返回")
            return item

    # ------------------------------------------------------------------ 创建 / 更新
    @staticmethod
    def _ensure_cases_exist(session: Session, case_ids: tuple[str, ...]) -> None:
        if not case_ids:
            return
        existing = set(session.scalars(select(CaseEntityRow.id).where(CaseEntityRow.id.in_(case_ids))).all())
        for case_id in case_ids:
            if case_id not in existing:
                raise _validation_error(f"引用的用例不存在：{case_id}", loc="body.refs")

    @classmethod
    def _validate_rule_graph(cls, session: Session, *, set_id: str, kind: TestSetKind, rule: SetRule) -> None:
        """校验候选动态规则：循环引用 / 嵌套超过 8 层 / 被引用集合缺失规则 → 422 rule_invalid。"""

        definitions = cls._load_definitions(session)
        definitions[set_id] = SetDefinition(id=set_id, kind=kind, rule=rule)
        try:
            _resolve_members(set_id, definitions, {}, (), set())
        except RuleError as exc:
            raise _rule_invalid(str(exc)) from exc

    def create_set(self, payload: SetCreateInput) -> TestSet:
        kind = payload.kind
        refs: tuple[str, ...] = ()
        rule: SetRule | None = None
        if kind is TestSetKind.STATIC:
            if payload.rule is not None:
                raise _kind_mismatch("静态集合只能编辑 refs，不能设置 rule", field="rule", kind=kind)
            refs = _parse_refs(payload.refs)
        else:
            if _carries_refs(payload.refs):
                raise _kind_mismatch("动态集合不能设置 refs，只能编辑 rule", field="refs", kind=kind)
            if payload.rule is None:
                raise _validation_error("动态集合必须提供 rule", loc="body.rule")
            rule = _parse_rule_or_raise(payload.rule)
        now = self._now()
        with self._session() as session:
            if session.get(ProjectRow, payload.project_id) is None:
                raise NotFoundError(_PROJECT, payload.project_id)
            if session.get(TestSetRow, payload.id) is not None:
                raise ConflictError(
                    f"集合 ID 已存在：{payload.id}",
                    details={"resource": "set", "key": payload.id},
                )
            if kind is TestSetKind.STATIC:
                self._ensure_cases_exist(session, refs)
            else:
                assert rule is not None
                self._validate_rule_graph(session, set_id=payload.id, kind=kind, rule=rule)
            row = TestSetRow(
                id=payload.id,
                project_id=payload.project_id,
                name=payload.name,
                description=payload.description,
                kind=kind.value,
                status=payload.status.value,
                created_at=now,
                updated_at=now,
                updated_by=_DEFAULT_ACTOR,
            )
            session.add(row)
            session.flush()
            if kind is TestSetKind.STATIC:
                for case_id in refs:
                    session.add(TestSetRefRow(set_id=payload.id, case_id=case_id, created_at=now))
            else:
                assert rule is not None
                session.add(
                    TestSetRuleRow(
                        set_id=payload.id,
                        rule_json=canonical_json(rule.model_dump(mode="json")),
                        rule_depth=rule_depth(rule),
                        updated_at=now,
                    )
                )
            session.flush()
            created = self._set_out(session, row)
            if created is None:
                raise InvalidStateError(f"集合 {payload.id} 创建后无法按契约读取")
            self._audit(
                session,
                actor=_DEFAULT_ACTOR,
                action="set.created",
                resource=f"set:{payload.id}",
                now=now,
                after=created.model_dump(mode="json"),
            )
            return created

    def patch_set(self, set_id: str, payload: SetPatchInput) -> TestSet:
        """``PATCH /api/sets/{set_id}``：只改 ``name / description / status / refs / rule``。

        修改成员只替换 ``test_set_ref`` 或 ``test_set_rule``，不触碰用例本体与版本号。
        """

        now = self._now()
        fields = payload.model_fields_set
        with self._session() as session:
            row = session.get(TestSetRow, set_id)
            if row is None:
                raise NotFoundError(_SET, set_id)
            try:
                kind = TestSetKind(row.kind)
            except ValueError as exc:
                raise InvalidStateError(f"集合 {set_id} 存储数据非法：未知集合类型 {row.kind}") from exc
            before = self._set_out(session, row)
            if "name" in fields:
                if payload.name is None:
                    raise _validation_error("集合名称不能为空", loc="body.name")
                row.name = payload.name
            if "description" in fields:
                row.description = payload.description
            if "status" in fields:
                if payload.status is None:
                    raise _validation_error("集合状态不能为空", loc="body.status")
                row.status = payload.status.value
            if kind is TestSetKind.STATIC:
                if "rule" in fields and payload.rule is not None:
                    raise _kind_mismatch("静态集合只能编辑 refs，不能设置 rule", field="rule", kind=kind)
                if "refs" in fields:
                    refs = _parse_refs(payload.refs)
                    self._ensure_cases_exist(session, refs)
                    session.execute(delete(TestSetRefRow).where(TestSetRefRow.set_id == set_id))
                    for case_id in refs:
                        session.add(TestSetRefRow(set_id=set_id, case_id=case_id, created_at=now))
                    session.execute(delete(TestSetRuleRow).where(TestSetRuleRow.set_id == set_id))
            else:
                if "refs" in fields and _carries_refs(payload.refs):
                    raise _kind_mismatch("动态集合不能设置 refs，只能编辑 rule", field="refs", kind=kind)
                rule_row = session.get(TestSetRuleRow, set_id)
                stored_rule: SetRule | None = None
                if rule_row is not None:
                    try:
                        stored_rule = SetRule.model_validate_json(rule_row.rule_json)
                    except ValueError:
                        stored_rule = None
                if "rule" in fields:
                    if payload.rule is None:
                        raise _validation_error("动态集合必须提供 rule", loc="body.rule")
                    rule = _parse_rule_or_raise(payload.rule)
                else:
                    rule = stored_rule
                    if rule is None:
                        raise _validation_error("动态集合必须提供 rule", loc="body.rule")
                self._validate_rule_graph(session, set_id=set_id, kind=kind, rule=rule)
                if "rule" in fields:
                    rule_json = canonical_json(rule.model_dump(mode="json"))
                    if rule_row is None:
                        session.add(
                            TestSetRuleRow(
                                set_id=set_id,
                                rule_json=rule_json,
                                rule_depth=rule_depth(rule),
                                updated_at=now,
                            )
                        )
                    else:
                        rule_row.rule_json = rule_json
                        rule_row.rule_depth = rule_depth(rule)
                        rule_row.updated_at = now
            row.updated_at = now
            row.updated_by = _DEFAULT_ACTOR
            session.flush()
            after = self._set_out(session, row)
            if after is None:
                raise InvalidStateError(f"集合 {set_id} 更新后无法按契约读取")
            self._audit(
                session,
                actor=_DEFAULT_ACTOR,
                action="set.updated",
                resource=f"set:{set_id}",
                now=now,
                before=before.model_dump(mode="json") if before is not None else None,
                after=after.model_dump(mode="json"),
            )
            return after

    # ------------------------------------------------------------------ 求值
    def resolve_set(self, set_id: str, session: Session | None = None) -> SetResolveOut:
        """``GET /api/sets/{set_id}/resolve``：纯函数求值当前视图（只读，不写库）。

        可传入调用方已开启的 ``session``，复用同一连接做只读求值，避免在
        SQLite 写事务内另开连接造成嵌套 ``BEGIN IMMEDIATE`` 自锁。
        """
        resolved_at = self._now()
        if session is not None:
            return self._resolve_set_in_session(set_id, session, resolved_at)
        with self._session() as own_session:
            return self._resolve_set_in_session(set_id, own_session, resolved_at)

    def _resolve_set_in_session(self, set_id: str, session: Session, resolved_at: Any) -> SetResolveOut:
        row = session.get(TestSetRow, set_id)
        if row is None:
            raise NotFoundError(_SET, set_id)
        definitions = self._load_definitions(session)
        cases = self._load_cases(session)
        warnings: set[str] = set()
        try:
            membership = evaluate_membership(set_id, sets=definitions, cases=cases, warnings=warnings)
        except RuleError as exc:
            raise _rule_invalid(str(exc)) from exc
        definition = definitions[set_id]
        members: list[SetMemberOut] = []
        for case_id in sorted(membership):
            facts = cases[case_id]
            try:
                included, executable = evaluate_member(definition.kind, facts.status)
            except ValueError as exc:
                raise InvalidStateError(f"用例 {case_id} 的状态非法：{facts.status}") from exc
            if not included:
                continue
            try:
                members.append(
                    SetMemberOut(
                        case_id=case_id,
                        current_version=facts.current_version,
                        priority=facts.priority,
                        status=facts.status,
                        executable=executable,
                        source_sets=tuple(sorted(membership[case_id])),
                    )
                )
            except ValidationError as exc:
                raise InvalidStateError(
                    f"集合 {set_id} 求值结果无法按契约输出：" + "; ".join(validation_error_lines(exc))
                ) from exc
        return SetResolveOut(
            set_id=set_id,
            kind=definition.kind,
            resolved_at=resolved_at,
            members=tuple(members),
            warnings=tuple(sorted(warnings)),
        )

    # ------------------------------------------------------------------ 引用反查 / 受影响集合
    def list_case_sets(self, case_id: str) -> CaseSetsOut:
        """反查引用该用例的集合：静态 ``test_set_ref`` + 动态规则（含嵌套 ``ref``）求值命中。

        结果按集合 id 升序（与 T4-1 已实现反查的既有回归断言一致），含 ``archived`` 集合；
        存储损坏或规则非法的集合跳过，不影响其它集合。
        """

        with self._session() as session:
            entity = session.get(CaseEntityRow, case_id)
            if entity is None:
                raise NotFoundError(_CASE, case_id)
            definitions = self._load_definitions(session)
            cases = self._load_cases(session)
            rows = {row.id: row for row in session.scalars(select(TestSetRow)).all()}
            facts = cases.get(case_id)
            matched: list[CaseSetRefOut] = []
            for set_id in sorted(definitions):
                definition = definitions[set_id]
                try:
                    membership = evaluate_membership(set_id, sets=definitions, cases=cases)
                except RuleError:
                    continue
                if case_id not in membership:
                    continue
                if facts is not None:
                    try:
                        included, _ = evaluate_member(definition.kind, facts.status)
                    except ValueError:
                        included = False
                    if not included:
                        continue
                row = rows.get(set_id)
                if row is None:
                    continue
                try:
                    matched.append(
                        CaseSetRefOut(
                            id=row.id,
                            name=row.name,
                            kind=definition.kind,
                            status=TestSetStatus(row.status),
                        )
                    )
                except (ValidationError, ValueError):
                    continue
        return CaseSetsOut(case_id=case_id, sets=tuple(matched))

    def sets_referencing_set(self, set_id: str) -> tuple[str, ...]:
        """返回传递引用 ``set_id`` 的动态集合 id（升序，不含自身）：归档 / 删除集合前的受影响查询。

        静态集不引用其它集合；动态规则中的直接 / 嵌套 ``ref`` 都计入；存储损坏的集合跳过。
        """

        with self._session() as session:
            definitions = self._load_definitions(session)
        reverse: dict[str, set[str]] = {}
        for definition in definitions.values():
            if definition.problem is not None or definition.rule is None:
                continue
            for target in rule_set_refs(definition.rule):
                reverse.setdefault(target, set()).add(definition.id)
        affected: set[str] = set()
        pending = list(reverse.get(set_id, ()))
        while pending:
            current = pending.pop()
            if current == set_id or current in affected:
                continue
            affected.add(current)
            pending.extend(reverse.get(current, ()))
        return tuple(sorted(affected))
