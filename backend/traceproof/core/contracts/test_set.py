"""`TestSet` 契约（I2）：测试集是集合，只存引用（静态）或规则（动态），不复制用例。

- 静态集：`refs` 只含 `case_id`，不得内嵌任何用例内容；
- 动态集：`rule` 为递归规则树（filter / ref / union / diff），运行时求值；
- 用例新版本自动体现在所有集合当前视图，无需升级集合。
"""

from __future__ import annotations

from pydantic import Field, model_validator

from traceproof.core.contracts.base import CaseId, ContractModel, ProjectId, SetId, UtcDatetime
from traceproof.core.contracts.enums import (
    RuleOp,
    SetField,
    SetOperator,
    TestSetKind,
    TestSetStatus,
)

MAX_RULE_DEPTH = 8


class TestSetRef(ContractModel):
    """静态集成员：只存用例实体引用（不含版本 / 断言 / 步骤副本）。"""

    case_id: CaseId


class SetRule(ContractModel):
    """集合求值规则（递归）：

    - `filter`: `field operator values`（如 `priority in ["P0","P1"]`、`status eq "active"`）；
    - `ref`: 引用另一个集合（嵌套）；
    - `union`: `operands` ≥ 2 个规则的并集；
    - `diff`: `include` 减去 `exclude`。
    """

    op: RuleOp
    field: SetField | None = None
    operator: SetOperator | None = None
    values: tuple[str, ...] = ()
    set_id: SetId | None = None
    operands: tuple[SetRule, ...] = ()
    include: SetRule | None = None
    exclude: SetRule | None = None

    @model_validator(mode="after")
    def _valid_shape(self) -> SetRule:
        if self.op is RuleOp.FILTER:
            if self.field is None or self.operator is None or not self.values:
                raise ValueError("filter 规则必须提供 field / operator / values")
            if (
                self.set_id is not None
                or self.operands
                or self.include is not None
                or self.exclude is not None
            ):
                raise ValueError("filter 规则不得带 set_id / operands / include / exclude")
            if self.operator in (SetOperator.IN, SetOperator.NOT_IN) and len(self.values) < 1:
                raise ValueError("in / not_in 需要至少 1 个取值")
        elif self.op is RuleOp.REF:
            if self.set_id is None:
                raise ValueError("ref 规则必须提供 set_id")
            if (
                self.field is not None
                or self.operator is not None
                or self.values
                or self.operands
                or self.include is not None
                or self.exclude is not None
            ):
                raise ValueError("ref 规则不得带 field / operator / values / operands / include / exclude")
        elif self.op is RuleOp.UNION:
            if len(self.operands) < 2:
                raise ValueError("union 规则至少需要 2 个 operands")
            if (
                self.field is not None
                or self.operator is not None
                or self.values
                or self.set_id is not None
                or self.include is not None
                or self.exclude is not None
            ):
                raise ValueError("union 规则不得带 field / operator / values / set_id / include / exclude")
        else:  # DIFF
            if self.include is None or self.exclude is None:
                raise ValueError("diff 规则必须同时提供 include 与 exclude")
            if (
                self.field is not None
                or self.operator is not None
                or self.values
                or self.set_id is not None
                or self.operands
            ):
                raise ValueError("diff 规则不得带 field / operator / values / set_id / operands")
        if rule_depth(self) > MAX_RULE_DEPTH:
            raise ValueError(f"规则嵌套超过上限 {MAX_RULE_DEPTH} 层")
        return self


def rule_depth(rule: SetRule) -> int:
    """规则树深度（叶子 filter / ref 为 1）。"""
    if rule.op is RuleOp.UNION:
        return 1 + max(rule_depth(child) for child in rule.operands)
    if rule.op is RuleOp.DIFF:
        assert rule.include is not None and rule.exclude is not None
        return 1 + max(rule_depth(rule.include), rule_depth(rule.exclude))
    return 1


class TestSet(ContractModel):
    """测试集（集合）：静态存引用，动态存规则；两者互斥。"""

    __test__ = False  # 防止 pytest 把契约模型误当测试类收集

    id: SetId
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    project_id: ProjectId
    kind: TestSetKind
    status: TestSetStatus = TestSetStatus.DRAFT
    refs: tuple[TestSetRef, ...] = Field(default=(), description="静态集成员引用（只存 case_id）")
    rule: SetRule | None = Field(default=None, description="动态集规则（运行时求值）")
    created_at: UtcDatetime
    updated_at: UtcDatetime
    updated_by: str = Field(default="local", min_length=1, max_length=80)

    @model_validator(mode="after")
    def _kind_consistent(self) -> TestSet:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at 不得早于 created_at")
        if self.kind is TestSetKind.STATIC:
            if self.rule is not None:
                raise ValueError("静态集不得带 rule（kind=dynamic 才能存规则）")
            if not self.refs:
                raise ValueError("静态集至少要有 1 条 case_id 引用")
            ids = [ref.case_id for ref in self.refs]
            if len(set(ids)) != len(ids):
                raise ValueError("静态集引用不得重复")
        else:
            if self.refs:
                raise ValueError("动态集只存规则，不得存静态引用")
            if self.rule is None:
                raise ValueError("动态集必须带 rule（规则在运行时求值）")
        return self
