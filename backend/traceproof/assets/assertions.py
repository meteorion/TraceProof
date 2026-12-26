"""断言模板库（MS4 T4-2 / G4-2）：模板校验、实例化与 `assertion_def` 持久化。

纯函数部分（无 I/O）：
- `validate_origin_ref(basis, origin_ref)`：强制「有据」——`l1_source` 必须有原文锚点，
  `human_confirmed` 必须指向人工确认人 / 确认记录。
- `template_placeholders` / `render_template`：按 `{{param}}` 占位符渲染模板并校验
  渲染结果仍满足 `Assertion` 契约字段。
- `instantiate_assertion(definition, ...)`：把库中的模板定义实例化为
  `core.contracts.case_spec.Assertion`，并在 `expected` 非空时补齐有据字段
  （`l1_source` 要求 `citation`；`human_confirmed` 允许从 `origin_ref` 的
  `human:` / `confirm:` 前缀推导 `confirmed_by`）。

服务部分：
- `AssertionLibraryService` 负责 `assertion_def` 表的创建 / 列表 / 读取，
  `POST /api/assertions` 201 返回完整对象；`GET /api/assertions` 支持
  `project_id`、`kind` 筛选。未知字段由 `ContractModel(extra="forbid")` 拒绝。

内置模板目录覆盖 UI / Network / API JSON 三类（`BUILTIN_TEMPLATES`），仅作为
预设起点；入库定义仍需提供 `basis` 与 `origin_ref`。
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, ValidationError, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from traceproof.core.contracts.base import (
    ContractModel,
    ProjectId,
    UtcDatetime,
    canonical_json,
)
from traceproof.core.contracts.case_spec import Assertion, Citation
from traceproof.core.contracts.enums import AssertionKind, Comparator, ExpectedBasis
from traceproof.db.base import utcnow
from traceproof.db.models import AssertionDefRow, ProjectRow
from traceproof.orchestrator.errors import (
    InvalidStateError,
    NotFoundError,
    OrchestrationError,
)

TEMPLATE_KINDS: tuple[AssertionKind, ...] = (
    AssertionKind.UI_TEXT,
    AssertionKind.UI_STATE,
    AssertionKind.NETWORK,
    AssertionKind.API_JSON,
)
_TEMPLATE_KIND_NAMES = str([kind.value for kind in TEMPLATE_KINDS])

TemplateCategory = Literal["ui", "network", "api_json"]

TEMPLATE_CATEGORIES: dict[str, tuple[AssertionKind, ...]] = {
    "ui": (AssertionKind.UI_TEXT, AssertionKind.UI_STATE),
    "network": (AssertionKind.NETWORK,),
    "api_json": (AssertionKind.API_JSON,),
}

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_PARAM_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_KEY_PATTERN = r"^a\d+$"
_STEP_KEY_PATTERN = r"^s\d+$"
_L1_ORIGIN_RE = re.compile(r"([A-Za-z0-9][A-Za-z0-9_.-]{0,79})#(\S(?:.{0,198}\S)?)")
_HUMAN_ORIGIN_RE = re.compile(r"(?:human|confirm):[^\s#]{1,120}")
_MAX_ORIGIN_REF_LENGTH = 300
_MAX_TEMPLATE_TEXT = 500
_ID_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_ID_LOOP_LIMIT = 64


class AssertionConflictError(OrchestrationError):
    """同一项目内资源冲突（同名断言定义 / 定位器）。"""

    code = "conflict"
    status_code = 409


def validate_origin_ref(basis: ExpectedBasis | str, origin_ref: str) -> str:
    """校验「有据」锚点并返回去空白后的值。

    - `l1_source`：必须形如 `<source_id>#<anchor>`（如 `PRD-142#§3.2 AC-3`、`PRD-142#L43`）。
    - `human_confirmed`：必须形如 `human:<确认人>` 或 `confirm:<确认记录>`。
    """

    try:
        basis_value = ExpectedBasis(basis)
    except ValueError as exc:
        raise ValueError(f"未知的 basis：{basis!r}") from exc
    if not isinstance(origin_ref, str):
        raise ValueError("origin_ref 必须是字符串")
    ref = origin_ref.strip()
    if not ref:
        raise ValueError("origin_ref 不能为空")
    if len(ref) > _MAX_ORIGIN_REF_LENGTH:
        raise ValueError(f"origin_ref 长度不能超过 {_MAX_ORIGIN_REF_LENGTH}")
    if basis_value is ExpectedBasis.L1_SOURCE:
        if _L1_ORIGIN_RE.fullmatch(ref) is None:
            raise ValueError(
                "basis=l1_source 的 origin_ref 必须形如 <source_id>#<anchor>（如 PRD-142#§3.2 AC-3）"
            )
    elif _HUMAN_ORIGIN_RE.fullmatch(ref) is None:
        raise ValueError("basis=human_confirmed 的 origin_ref 必须形如 human:<确认人> 或 confirm:<确认记录>")
    return ref


class AssertionTemplate(ContractModel):
    """断言模板（`assertion_def.template_json` 的严格形状）。"""

    kind: AssertionKind | None = None
    target: str = Field(min_length=1, max_length=_MAX_TEMPLATE_TEXT)
    step_key: str | None = Field(default=None, pattern=_STEP_KEY_PATTERN)
    comparator: Comparator = Comparator.EQ
    expected: Any = None

    @field_validator("kind")
    @classmethod
    def _template_kind(cls, value: AssertionKind | None) -> AssertionKind | None:
        if value is not None and value not in TEMPLATE_KINDS:
            raise ValueError(f"断言模板库仅支持 {_TEMPLATE_KIND_NAMES}，收到 {value.value}")
        return value


class RenderedAssertion(ContractModel):
    """模板渲染后的断言字段（尚未附带 basis / citation 等有据信息）。"""

    key: str = Field(default="a1", pattern=_KEY_PATTERN)
    kind: AssertionKind
    target: str = Field(min_length=1, max_length=_MAX_TEMPLATE_TEXT)
    step_key: str | None = Field(default=None, pattern=_STEP_KEY_PATTERN)
    comparator: Comparator = Comparator.EQ
    expected: Any = None


class AssertionCreate(ContractModel):
    """`POST /api/assertions` 请求体（契约 §3.2）。"""

    project_id: ProjectId
    name: str = Field(min_length=1, max_length=120)
    kind: AssertionKind
    description: str | None = Field(default=None, max_length=2000)
    template: AssertionTemplate
    basis: ExpectedBasis
    origin_ref: str = Field(min_length=1, max_length=_MAX_ORIGIN_REF_LENGTH)

    @field_validator("kind")
    @classmethod
    def _kind_supported(cls, value: AssertionKind) -> AssertionKind:
        if value not in TEMPLATE_KINDS:
            raise ValueError(f"断言模板库仅支持 {_TEMPLATE_KIND_NAMES}，收到 {value.value}")
        return value

    @model_validator(mode="after")
    def _validate_consistency(self) -> AssertionCreate:
        if self.template.kind is not None and self.template.kind is not self.kind:
            raise ValueError(f"template.kind={self.template.kind.value} 与 kind={self.kind.value} 不一致")
        validate_origin_ref(self.basis, self.origin_ref)
        return self


class AssertionDefOut(ContractModel):
    """`assertion_def` 的完整输出对象。"""

    id: str
    project_id: str | None
    name: str
    kind: AssertionKind
    description: str | None
    template: AssertionTemplate
    basis: ExpectedBasis
    origin_ref: str
    status: str
    created_by: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class AssertionDefList(ContractModel):
    items: tuple[AssertionDefOut, ...]
    total: int


class BuiltinTemplate(ContractModel):
    slug: str
    category: TemplateCategory
    name: str
    kind: AssertionKind
    description: str
    template: AssertionTemplate


class BuiltinTemplateList(ContractModel):
    items: tuple[BuiltinTemplate, ...]
    total: int


BUILTIN_TEMPLATES: tuple[BuiltinTemplate, ...] = (
    BuiltinTemplate(
        slug="ui-text",
        category="ui",
        name="UI 文本校验",
        kind=AssertionKind.UI_TEXT,
        description="校验页面可见文本或属性值与预期一致；target 写元素定位描述，expected 写期望值。",
        template=AssertionTemplate(
            kind=AssertionKind.UI_TEXT,
            target="{{target}}",
            comparator=Comparator.EQ,
            expected="{{expected}}",
        ),
    ),
    BuiltinTemplate(
        slug="ui-state",
        category="ui",
        name="UI 状态校验",
        kind=AssertionKind.UI_STATE,
        description="校验元素状态（如 enabled / visible / checked）与预期一致。",
        template=AssertionTemplate(
            kind=AssertionKind.UI_STATE,
            target="{{target}}",
            comparator=Comparator.EQ,
            expected="{{expected}}",
        ),
    ),
    BuiltinTemplate(
        slug="network",
        category="network",
        name="Network 响应校验",
        kind=AssertionKind.NETWORK,
        description="校验网络请求的状态码或响应字段值与预期一致。",
        template=AssertionTemplate(
            kind=AssertionKind.NETWORK,
            target="{{request}}",
            comparator=Comparator.EQ,
            expected="{{expected}}",
        ),
    ),
    BuiltinTemplate(
        slug="api-json",
        category="api_json",
        name="API JSON 字段校验",
        kind=AssertionKind.API_JSON,
        description="校验 API JSON 响应中指定 JSON 路径的值与预期一致。",
        template=AssertionTemplate(
            kind=AssertionKind.API_JSON,
            target="{{request}}#{{json_path}}",
            comparator=Comparator.EQ,
            expected="{{expected}}",
        ),
    ),
)


def builtin_templates(category: str | None = None) -> BuiltinTemplateList:
    """返回内置断言模板目录；可按 `ui` / `network` / `api_json` 过滤。"""

    if category is None:
        selected = BUILTIN_TEMPLATES
    else:
        if category not in TEMPLATE_CATEGORIES:
            raise ValueError(f"未知的模板类别：{category!r}（可选 {sorted(TEMPLATE_CATEGORIES)}）")
        selected = tuple(item for item in BUILTIN_TEMPLATES if item.category == category)
    return BuiltinTemplateList(items=selected, total=len(selected))


def _coerce_template(template: AssertionTemplate | Mapping[str, Any] | str) -> AssertionTemplate:
    if isinstance(template, AssertionTemplate):
        return template
    if isinstance(template, str):
        try:
            raw = json.loads(template)
        except json.JSONDecodeError as exc:
            raise ValueError(f"template JSON 解析失败：{exc.msg}") from exc
        template = raw
    if not isinstance(template, Mapping):
        raise ValueError("template 必须是对象或 JSON 对象字符串")
    try:
        return AssertionTemplate.model_validate(template)
    except ValidationError as exc:
        raise ValueError(f"template 校验失败：{exc}") from exc


def _collect_placeholders(value: Any, names: set[str]) -> None:
    if isinstance(value, str):
        names.update(_PLACEHOLDER_RE.findall(value))
    elif isinstance(value, Mapping):
        for item in value.values():
            _collect_placeholders(item, names)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_placeholders(item, names)


def template_placeholders(template: AssertionTemplate | Mapping[str, Any] | str) -> tuple[str, ...]:
    """列出模板 `target` / `expected` 中的全部占位符名（排序去重）。"""

    model = _coerce_template(template)
    names: set[str] = set()
    _collect_placeholders(model.target, names)
    _collect_placeholders(model.expected, names)
    return tuple(sorted(names))


def _render_text(text: str, params: Mapping[str, Any]) -> str:
    return _PLACEHOLDER_RE.sub(lambda match: str(params[match.group(1)]), text)


def _render_value(value: Any, params: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        match = _PLACEHOLDER_RE.fullmatch(value)
        if match is not None:
            return params[match.group(1)]
        return _render_text(value, params)
    if isinstance(value, Mapping):
        return {key: _render_value(item, params) for key, item in value.items()}
    if isinstance(value, list):
        return [_render_value(item, params) for item in value]
    if isinstance(value, tuple):
        return tuple(_render_value(item, params) for item in value)
    return value


def render_template(
    template: AssertionTemplate | Mapping[str, Any] | str,
    params: Mapping[str, Any] | None = None,
    *,
    kind: AssertionKind | str,
    key: str = "a1",
    step_key: str | None = None,
) -> RenderedAssertion:
    """渲染模板并校验结果。

    - `params` 必须与模板占位符集合完全一致（缺少 / 多出均报错）。
    - `expected` 若恰为单个占位符则保留参数原始类型（dict / list / int 等）；
      嵌在文本中则按字符串替换。
    - `kind` 必须与 `template.kind`（若给出）一致。
    """

    model = _coerce_template(template)
    try:
        kind_value = AssertionKind(kind)
    except ValueError as exc:
        raise ValueError(f"未知的断言类型：{kind!r}") from exc
    if kind_value not in TEMPLATE_KINDS:
        raise ValueError(f"断言模板库仅支持 {_TEMPLATE_KIND_NAMES}，收到 {kind_value.value}")
    if model.kind is not None and model.kind is not kind_value:
        raise ValueError(f"template.kind={model.kind.value} 与 kind={kind_value.value} 不一致")

    supplied = dict(params or {})
    for name in supplied:
        if not isinstance(name, str) or _PARAM_NAME_RE.fullmatch(name) is None:
            raise ValueError(f"模板参数名非法：{name!r}")
    placeholders = set(template_placeholders(model))
    missing = sorted(placeholders - supplied.keys())
    extra = sorted(supplied.keys() - placeholders)
    if missing:
        raise ValueError(f"缺少模板参数：{missing}")
    if extra:
        raise ValueError(f"多余模板参数：{extra}")

    rendered_target = _render_text(model.target, supplied).strip()
    if not rendered_target:
        raise ValueError("渲染后的 target 不能为空")
    rendered_expected = _render_value(model.expected, supplied) if model.expected is not None else None
    resolved_step_key = step_key if step_key is not None else model.step_key
    try:
        return RenderedAssertion(
            key=key,
            kind=kind_value,
            target=rendered_target,
            step_key=resolved_step_key,
            comparator=model.comparator,
            expected=rendered_expected,
        )
    except ValidationError as exc:
        raise ValueError(f"渲染结果不符合断言契约：{exc}") from exc


def instantiate_assertion(
    definition: AssertionDefOut | Mapping[str, Any],
    params: Mapping[str, Any] | None = None,
    *,
    key: str = "a1",
    step_key: str | None = None,
    citation: Citation | Mapping[str, Any] | None = None,
    confirmed_by: str | None = None,
) -> Assertion:
    """把断言模板定义实例化为有据的契约 `Assertion`。

    - 定义必须带 `kind` / `template` / `basis` / `origin_ref`，并重新校验 `origin_ref`。
    - `expected` 非空时：`l1_source` 必须提供 `citation`；`human_confirmed` 必须提供
      `confirmed_by`，缺省时从 `origin_ref` 的 `human:` / `confirm:` 前缀推导。
    - `expected` 为空（存在性断言）时不附带 basis / citation / confirmed_by（契约 I1）。
    """

    raw = definition.model_dump(mode="json") if isinstance(definition, AssertionDefOut) else dict(definition)
    try:
        kind_value = AssertionKind(raw["kind"])
        basis_value = ExpectedBasis(raw["basis"])
        origin_ref = validate_origin_ref(basis_value, raw["origin_ref"])
    except KeyError as exc:
        raise ValueError(f"断言定义缺少字段：{exc.args[0]}") from exc
    except (TypeError, ValueError) as exc:
        raise ValueError(f"断言定义字段非法：{exc}") from exc

    rendered = render_template(
        raw["template"],
        params,
        kind=kind_value,
        key=key,
        step_key=step_key,
    )
    record: dict[str, Any] = {
        "key": rendered.key,
        "kind": rendered.kind,
        "target": rendered.target,
        "step_key": rendered.step_key,
        "comparator": rendered.comparator,
        "expected": rendered.expected,
    }

    if rendered.expected is not None:
        record["basis"] = basis_value
        if basis_value is ExpectedBasis.L1_SOURCE:
            if citation is None:
                raise ValueError(f"basis=l1_source 的断言实例化必须提供 citation（origin_ref={origin_ref}）")
            if isinstance(citation, Citation):
                citation_value = citation
            else:
                try:
                    citation_value = Citation.model_validate(citation)
                except ValidationError as exc:
                    raise ValueError(f"citation 不符合契约：{exc}") from exc
            record["citation"] = citation_value
        else:
            resolved_confirmer = confirmed_by.strip() if isinstance(confirmed_by, str) else ""
            if not resolved_confirmer:
                _, separator, tail = origin_ref.partition(":")
                resolved_confirmer = tail.strip() if separator else ""
            if not resolved_confirmer:
                raise ValueError(
                    "basis=human_confirmed 的断言实例化必须提供 confirmed_by "
                    f"或可解析的 origin_ref（{origin_ref}）"
                )
            record["confirmed_by"] = resolved_confirmer

    try:
        return Assertion.model_validate(record)
    except ValidationError as exc:
        raise ValueError(f"实例化后的断言不符合契约：{exc}") from exc


def _new_random_id(session: Session, column: Any, prefix: str) -> str:
    for _ in range(_ID_LOOP_LIMIT):
        candidate = f"{prefix}-{''.join(secrets.choice(_ID_ALPHABET) for _ in range(8))}"
        exists = session.scalar(select(column).where(column == candidate))
        if exists is None:
            return candidate
    raise InvalidStateError("无法生成唯一 ID，请重试")


def _assertion_def_out(row: AssertionDefRow) -> AssertionDefOut:
    try:
        template = AssertionTemplate.model_validate(json.loads(row.template_json))
        return AssertionDefOut(
            id=row.id,
            project_id=row.project_id,
            name=row.name,
            kind=AssertionKind(row.kind),
            description=row.description,
            template=template,
            basis=ExpectedBasis(row.basis),
            origin_ref=row.origin_ref,
            status=row.status,
            created_by=row.created_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
    except (TypeError, ValueError) as exc:
        raise InvalidStateError(f"断言定义 {row.id} 存储数据损坏：{exc}") from exc


class AssertionLibraryService:
    """`assertion_def` 表服务（创建 / 列表 / 读取 / 模板实例化）。"""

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

    def create_assertion(
        self,
        payload: AssertionCreate,
        *,
        created_by: str = "local",
    ) -> AssertionDefOut:
        now = self._clock()
        template_json = canonical_json(payload.template.model_dump(mode="json"))
        with self._session() as session:
            if session.get(ProjectRow, payload.project_id) is None:
                raise NotFoundError("项目", payload.project_id)
            existing_id = session.scalar(
                select(AssertionDefRow.id).where(
                    AssertionDefRow.project_id == payload.project_id,
                    AssertionDefRow.name == payload.name,
                )
            )
            if existing_id is not None:
                raise AssertionConflictError(
                    f"当前项目已存在同名断言定义：{payload.name}",
                    details={
                        "field": "name",
                        "value": payload.name,
                        "existing_id": existing_id,
                    },
                )
            row = AssertionDefRow(
                id=_new_random_id(session, AssertionDefRow.id, "AD"),
                project_id=payload.project_id,
                name=payload.name,
                kind=payload.kind.value,
                description=payload.description,
                template_json=template_json,
                basis=payload.basis.value,
                origin_ref=payload.origin_ref,
                status="active",
                created_by=created_by,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            return _assertion_def_out(row)

    def list_assertions(
        self,
        *,
        project_id: str | None = None,
        kind: AssertionKind | str | None = None,
    ) -> AssertionDefList:
        stmt = select(AssertionDefRow).order_by(AssertionDefRow.created_at, AssertionDefRow.id)
        if project_id is not None:
            stmt = stmt.where(AssertionDefRow.project_id == project_id)
        if kind is not None:
            try:
                kind_value = AssertionKind(kind)
            except ValueError as exc:
                raise ValueError(f"未知的断言类型：{kind!r}") from exc
            stmt = stmt.where(AssertionDefRow.kind == kind_value.value)
        with self._session() as session:
            rows = session.scalars(stmt).all()
            items = tuple(_assertion_def_out(row) for row in rows)
        return AssertionDefList(items=items, total=len(items))

    def get_assertion(self, assertion_id: str) -> AssertionDefOut:
        with self._session() as session:
            row = session.get(AssertionDefRow, assertion_id)
            if row is None:
                raise NotFoundError("断言定义", assertion_id)
            return _assertion_def_out(row)

    def instantiate(
        self,
        assertion_id: str,
        params: Mapping[str, Any] | None = None,
        *,
        key: str = "a1",
        step_key: str | None = None,
        citation: Citation | Mapping[str, Any] | None = None,
        confirmed_by: str | None = None,
    ) -> Assertion:
        definition = self.get_assertion(assertion_id)
        return instantiate_assertion(
            definition,
            params,
            key=key,
            step_key=step_key,
            citation=citation,
            confirmed_by=confirmed_by,
        )


__all__ = [
    "BUILTIN_TEMPLATES",
    "TEMPLATE_CATEGORIES",
    "TEMPLATE_KINDS",
    "AssertionConflictError",
    "AssertionCreate",
    "AssertionDefList",
    "AssertionDefOut",
    "AssertionLibraryService",
    "AssertionTemplate",
    "BuiltinTemplate",
    "BuiltinTemplateList",
    "RenderedAssertion",
    "TemplateCategory",
    "builtin_templates",
    "instantiate_assertion",
    "render_template",
    "template_placeholders",
    "validate_origin_ref",
]
