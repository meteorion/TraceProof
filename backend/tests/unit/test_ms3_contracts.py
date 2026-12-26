"""T3-P0 冻结契约冒烟测试：模型、异常、fixture 可用性。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from traceproof.config import BudgetConfig
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.ms3 import (
    ConfirmationResolveRequest,
    SpecReviewRequest,
)
from traceproof.gateway.contracts import BudgetExceeded


def test_sample_spec_draft_matches_case_spec(fixtures_dir: Path) -> None:
    raw = json.loads((fixtures_dir / "sample_spec_draft.json").read_text(encoding="utf-8"))
    spec = CaseSpec.model_validate(raw)
    assert spec.case_id == "TC-SAMPLE-01"
    assert spec.status == "draft"
    assert len(spec.assertions) == 1


def test_confirmation_request_requires_merge_and_edit_fields() -> None:
    with pytest.raises(ValidationError):
        ConfirmationResolveRequest(action="merge")
    with pytest.raises(ValidationError):
        ConfirmationResolveRequest(action="edit")
    req = ConfirmationResolveRequest(action="edit", edited={"title": "改名"})
    assert req.edited is not None
    assert req.edited.title == "改名"


def test_spec_review_reject_requires_comment() -> None:
    with pytest.raises(ValidationError):
        SpecReviewRequest(action="reject")
    req = SpecReviewRequest(action="reject", comment="期望值缺少依据")
    assert req.comment == "期望值缺少依据"


def test_budget_exceeded_is_orchestration_error_with_details() -> None:
    exc = BudgetExceeded(
        task_id="TASK-1",
        limit_type="task",
        spent_usd=1.01,
        limit_usd=1.0,
    )
    assert exc.code == "budget_exceeded"
    assert exc.status_code == 409
    assert exc.details["limit_type"] == "task"
    assert exc.details["task_id"] == "TASK-1"


def test_fake_gateway_validates_and_records_calls() -> None:
    from tests.fixtures.fake_gateway import FakeModelGateway
    from traceproof.core.contracts.ms3 import ModelMessage

    class Out(BaseModel):
        value: int

    gateway = FakeModelGateway(responses=[{"value": 7}])
    messages = [ModelMessage(role="user", content="请输出整数 7")]
    result = asyncio.run(
        gateway.complete(
            "TASK-1",
            Out,
            messages,
            BudgetConfig(task_usd=1.0, day_usd=10.0),
        )
    )
    assert result.value == 7
    assert len(gateway.calls) == 1
    assert gateway.calls[0].schema_name == "Out"
    assert gateway.calls[0].task_id == "TASK-1"
