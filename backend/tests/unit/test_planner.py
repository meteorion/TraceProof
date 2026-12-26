"""G1-3 / G1-4 阶段模板（planner）单元测试。"""

from __future__ import annotations

import re

import pytest

from traceproof.core.contracts.enums import HumanTaskKind, StageKind, TaskStatus, TaskType
from traceproof.orchestrator.planner import (
    STAGE_TEMPLATES,
    confirmation_target,
    ensure_supported,
    stage_human_kind,
    stage_templates_for,
    template_for,
)

STAGE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


def test_phase0_templates_exist_for_supported_types() -> None:
    assert set(STAGE_TEMPLATES) == {TaskType.GENERATE, TaskType.REGRESSION, TaskType.EVAL}
    for task_type, templates in STAGE_TEMPLATES.items():
        keys = [tpl.key for tpl in templates]
        assert len(keys) == len(set(keys)), f"{task_type} 阶段 key 重复"
        assert all(STAGE_KEY_RE.fullmatch(key) for key in keys), keys


def test_generate_stages_follow_orchestration_plan() -> None:
    keys = [tpl.key for tpl in stage_templates_for(TaskType.GENERATE)]
    assert keys == ["intake", "explore", "pre_review", "review", "compile", "dry_run", "commit"]
    review = template_for(TaskType.GENERATE, "review")
    assert review.kind is StageKind.HUMAN
    assert review.human_kind is HumanTaskKind.REVIEW_SPEC
    assert review.human_options == ("approve", "reject")
    assert review.is_human


def test_regression_and_eval_stages() -> None:
    regression = [tpl.key for tpl in stage_templates_for(TaskType.REGRESSION)]
    assert regression == [
        "intake",
        "queue_run",
        "execute",
        "verify",
        "report",
        "human_confirm",
        "baseline",
    ]
    eval_keys = [tpl.key for tpl in stage_templates_for(TaskType.EVAL)]
    assert eval_keys == ["intake", "eval_run", "metrics", "review"]
    assert stage_human_kind("regression", "human_confirm") is HumanTaskKind.CONFIRM_VERDICT
    assert stage_human_kind("eval", "review") is HumanTaskKind.EVAL_REVIEW
    assert stage_human_kind("regression", "execute") is None
    assert stage_human_kind("unknown", "execute") is None


def test_confirmation_targets() -> None:
    assert confirmation_target(TaskType.GENERATE) is TaskStatus.WAITING_HUMAN
    assert confirmation_target(TaskType.REGRESSION) is TaskStatus.PENDING_EXECUTION
    assert confirmation_target(TaskType.EVAL) is TaskStatus.PENDING_EXECUTION


def test_unsupported_task_types_rejected() -> None:
    for task_type in (TaskType.DIAGNOSE, TaskType.RECONCILE, TaskType.EXPLORE):
        with pytest.raises(ValueError, match="Phase 0"):
            ensure_supported(task_type)
        with pytest.raises(ValueError):
            stage_templates_for(task_type)
        with pytest.raises(ValueError):
            confirmation_target(task_type)
    with pytest.raises(KeyError):
        template_for(TaskType.REGRESSION, "nope")
