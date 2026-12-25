"""`CaseSpec` 契约与空断言四道守卫（I1）。

规则：
- draft 允许空断言（expected 留空，步骤 / 定位 / 数据齐全），但不得进入
  reviewed / active / deprecated；非 draft 必须有断言且全部带 expected。
- expected 非空必须声明依据：`l1_source`（带 citation 原文锚点）或
  `human_confirmed`（带 confirmed_by）；不允许无依据的 expected（L3/L4 只进候选）。
- 评审 / 编译 / dry-run / 入库 四个后继动作统一经 `ensure_assertions_ready` 校验。
"""

from __future__ import annotations

from typing import Any

from pydantic import Field, model_validator

from traceproof.core.contracts.base import (
    CaseId,
    CasePriority,
    CaseVersion,
    Citation,
    ContractModel,
    UtcDatetime,
)
from traceproof.core.contracts.enums import (
    AssertionKind,
    AuthorityLevel,
    CaseStatus,
    Comparator,
    ExpectedBasis,
    GuardStage,
    ScenarioType,
    SourceType,
)

STEP_KEY_PATTERN = r"^s\d+$"
ASSERTION_KEY_PATTERN = r"^a\d+$"


class CaseOrigin(ContractModel):
    """用例来源：来源类型 + 可选来源 ID + 原文锚点。PRD 来源必须带 citation。"""

    source_type: SourceType
    source_id: str | None = Field(default=None, max_length=120, description="如 PRD-142 / PR-88 / CI#1471")
    citation: Citation | None = None
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _prd_needs_citation(self) -> CaseOrigin:
        if self.source_type is SourceType.PRD and self.citation is None:
            raise ValueError("PRD 来源的用例必须带 citation（章节 / 行号 / 原句锚点）")
        return self


class CaseStep(ContractModel):
    """一个操作步骤：意图 + 目标（路由 / 定位意图）+ 输入数据。"""

    key: str = Field(pattern=STEP_KEY_PATTERN, description="步骤键，如 s1")
    action: str = Field(min_length=1, max_length=500, description="动作意图（自然语言）")
    target: str | None = Field(default=None, max_length=500, description="路由 / 定位意图，不锁死选择器")
    input: dict[str, Any] = Field(default_factory=dict, description="该步骤的输入数据")


class Assertion(ContractModel):
    """一条断言：expected 为空即空断言（仅可在 draft 中存在）。"""

    key: str = Field(pattern=ASSERTION_KEY_PATTERN, description="断言键，如 a1")
    kind: AssertionKind
    target: str = Field(
        min_length=1, max_length=500, description="检查对象，如 结算页.实付金额 / POST /api/orders"
    )
    step_key: str | None = Field(default=None, pattern=STEP_KEY_PATTERN, description="关联步骤键")
    comparator: Comparator = Comparator.EQ
    expected: Any = Field(default=None, description="期望值；None 表示空断言待确认")
    basis: ExpectedBasis | None = Field(
        default=None, description="expected 依据：l1_source / human_confirmed"
    )
    citation: Citation | None = Field(default=None, description="basis=l1_source 时必填")
    confirmed_by: str | None = Field(default=None, max_length=80, description="basis=human_confirmed 时必填")

    @model_validator(mode="after")
    def _expected_basis(self) -> Assertion:
        if self.expected is None:
            if self.basis is not None or self.citation is not None or self.confirmed_by is not None:
                raise ValueError("expected 为空时不得填写 basis / citation / confirmed_by（空断言只留占位）")
            return self
        if self.basis is None:
            raise ValueError(
                "expected 非空时必须声明依据："
                "basis=l1_source（带 citation）或 human_confirmed（带 confirmed_by）"
            )
        if self.basis is ExpectedBasis.L1_SOURCE and self.citation is None:
            raise ValueError("basis=l1_source 时必须提供 citation（章节 / 行号 / 原句）")
        if self.basis is ExpectedBasis.HUMAN_CONFIRMED and not self.confirmed_by:
            raise ValueError("basis=human_confirmed 时必须提供 confirmed_by")
        return self


class CaseSpec(ContractModel):
    """用例规格（一个版本的内容快照）；版本不可变，修订 = 新增 version。"""

    case_id: CaseId
    version: CaseVersion = 1
    status: CaseStatus = CaseStatus.DRAFT
    title: str = Field(min_length=1, max_length=200)
    priority: CasePriority = "P1"
    scenario_type: ScenarioType = ScenarioType.NORMAL
    authority: AuthorityLevel = AuthorityLevel.L1
    origin: CaseOrigin
    tags: tuple[str, ...] = ()
    journey: str | None = Field(default=None, max_length=120, description="所属旅程，如 J1 结算主路径")
    preconditions: tuple[str, ...] = ()
    data: dict[str, Any] = Field(default_factory=dict, description="测试数据模板")
    steps: tuple[CaseStep, ...] = Field(min_length=1)
    assertions: tuple[Assertion, ...] = ()
    notes: str | None = Field(default=None, max_length=2000)
    created_at: UtcDatetime
    created_by: str = Field(default="local", min_length=1, max_length=80)

    @model_validator(mode="after")
    def _consistent(self) -> CaseSpec:
        step_keys = [step.key for step in self.steps]
        if len(set(step_keys)) != len(step_keys):
            raise ValueError("steps.key 不得重复")
        assertion_keys = [item.key for item in self.assertions]
        if len(set(assertion_keys)) != len(assertion_keys):
            raise ValueError("assertions.key 不得重复")
        known_steps = set(step_keys)
        for item in self.assertions:
            if item.step_key is not None and item.step_key not in known_steps:
                raise ValueError(f"断言 {item.key} 引用了不存在的步骤 {item.step_key}")
        if self.status is not CaseStatus.DRAFT:
            if not self.assertions:
                raise ValueError(f"status={self.status.value} 的用例至少要有 1 条断言（I1）")
            empty = [item.key for item in self.assertions if item.expected is None]
            if empty:
                raise ValueError(
                    f"status={self.status.value} 的用例不得含空断言（{', '.join(empty)}）；"
                    "空断言只允许留在 draft（I1）"
                )
        if len(set(self.tags)) != len(self.tags):
            raise ValueError("tags 不得重复")
        return self


def empty_assertion_keys(spec: CaseSpec) -> tuple[str, ...]:
    """返回 expected 为空的断言键；没有断言时返回空元组（用 `has_assertions` 区分）。"""
    return tuple(item.key for item in spec.assertions if item.expected is None)


class AssertionGuardError(ValueError):
    """空断言四道守卫阻断（评审 / 编译 / dry-run / 入库），对应 API 4xx `empty_assertion`。"""

    code = "empty_assertion"

    def __init__(self, stage: GuardStage, spec: CaseSpec) -> None:
        self.stage = stage
        self.case_id = spec.case_id
        self.case_version = spec.version
        self.missing_assertions = empty_assertion_keys(spec)
        self.has_assertions = bool(spec.assertions)
        if self.has_assertions:
            detail = f"断言 {', '.join(self.missing_assertions)} 缺少 expected"
        else:
            detail = "没有任何断言"
        super().__init__(
            f"{stage.value} 被阻断：用例 {self.case_id}@v{self.case_version} {detail}"
            "（I1：空断言草稿不得评审 / 编译 / dry-run / 入库）"
        )


def ensure_assertions_ready(spec: CaseSpec, stage: GuardStage) -> None:
    """四道守卫的统一入口：空断言（含零断言）直接抛 `AssertionGuardError`。"""
    if not spec.assertions or any(item.expected is None for item in spec.assertions):
        raise AssertionGuardError(stage, spec)
