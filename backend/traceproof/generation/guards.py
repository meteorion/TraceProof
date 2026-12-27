"""空断言四道守卫（G3-4 / I1）：评审 / 编译 / dry-run / 入库统一入口。

冻结接口（T3-8 编译器 / dry-run / 入库直接导入，请勿改签名）::

    from traceproof.generation.guards import ensure_assertions_ready
    ensure_assertions_ready(spec, GuardStage.COMPILE)  # 也可传 "compile" / "dry_run" / "commit" / "review"

空断言（包括零断言）抛 :class:`EmptyAssertionError`（``OrchestrationError`` 子类）：

- ``code="empty_assertion"``，HTTP 422；
- ``details`` 含 ``stage``（``review`` / ``compile`` / ``dry_run`` / ``commit``）、
  ``case_id``、``version``、``missing_assertions``（缺 expected 的断言键列表）、
  ``has_assertions``（是否至少有一条断言）。

规则来源：``docs/contracts/ms3-api-contract.md`` §0 / §1.4 与 ``core/contracts/case_spec.py``。
"""

from __future__ import annotations

from typing import Any

from traceproof.core.contracts.case_spec import CaseSpec, empty_assertion_keys
from traceproof.core.contracts.enums import GuardStage
from traceproof.orchestrator.errors import InvalidInputError, OrchestrationError

__all__ = ["EmptyAssertionError", "ensure_assertions_ready"]


class EmptyAssertionError(OrchestrationError):
    """空断言（含零断言）被四道守卫之一阻断，对应 API 422 ``empty_assertion``。"""

    code = "empty_assertion"
    status_code = 422

    def __init__(self, spec: CaseSpec, stage: GuardStage) -> None:
        self.stage = stage
        self.case_id = spec.case_id
        self.case_version = spec.version
        self.missing_assertions = empty_assertion_keys(spec)
        self.has_assertions = bool(spec.assertions)
        if self.has_assertions:
            detail = f"断言 {', '.join(self.missing_assertions)} 缺少 expected"
        else:
            detail = "没有任何断言"
        message = (
            f"{stage.value} 被阻断：用例 {self.case_id}@v{self.case_version} {detail}"
            "（I1：空断言草稿不得评审 / 编译 / dry-run / 入库）"
        )
        details: dict[str, Any] = {
            "stage": stage.value,
            "case_id": self.case_id,
            "version": self.case_version,
            "missing_assertions": list(self.missing_assertions),
            "has_assertions": self.has_assertions,
        }
        super().__init__(message, code="empty_assertion", details=details, status_code=422)


def _coerce_stage(stage: GuardStage | str) -> GuardStage:
    if isinstance(stage, GuardStage):
        return stage
    try:
        return GuardStage(str(stage))
    except ValueError as exc:
        allowed = ", ".join(item.value for item in GuardStage)
        raise InvalidInputError(
            f"未知的守卫阶段：{stage}（允许：{allowed}）",
            details={"stage": str(stage), "allowed": [item.value for item in GuardStage]},
        ) from exc


def ensure_assertions_ready(spec: CaseSpec, stage: GuardStage | str) -> None:
    """空断言四道守卫：空断言 / 零断言直接抛 ``EmptyAssertionError``，通过返回 ``None``。"""
    guard_stage = _coerce_stage(stage)
    if not spec.assertions or empty_assertion_keys(spec):
        raise EmptyAssertionError(spec, guard_stage)
