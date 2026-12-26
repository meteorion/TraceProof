"""空断言四道守卫单元测试（T3-7 / G3-4 / I1）。

冻结接口：``traceproof.generation.guards.ensure_assertions_ready(spec, stage)``，
``stage ∈ review / compile / dry_run / commit``（``GuardStage`` 或字符串）。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.enums import GuardStage
from traceproof.generation.guards import EmptyAssertionError, ensure_assertions_ready
from traceproof.orchestrator.errors import InvalidInputError, OrchestrationError


def _fixture_data(fixtures_dir: Path) -> dict[str, Any]:
    return json.loads((fixtures_dir / "sample_spec_draft.json").read_text(encoding="utf-8"))


def _empty_expected_spec(fixtures_dir: Path) -> CaseSpec:
    data = _fixture_data(fixtures_dir)
    assertion = data["assertions"][0]
    data["assertions"] = [
        {
            "key": assertion["key"],
            "kind": assertion["kind"],
            "target": assertion["target"],
            "step_key": assertion["step_key"],
            "comparator": assertion["comparator"],
        }
    ]
    return CaseSpec.model_validate(data)


def _no_assertion_spec(fixtures_dir: Path) -> CaseSpec:
    data = _fixture_data(fixtures_dir)
    data["assertions"] = []
    return CaseSpec.model_validate(data)


def _ready_spec(fixtures_dir: Path) -> CaseSpec:
    return CaseSpec.model_validate(_fixture_data(fixtures_dir))


def test_ensure_assertions_ready_frozen_names():
    import traceproof.generation.guards as guards

    assert "ensure_assertions_ready" in guards.__all__
    assert "EmptyAssertionError" in guards.__all__
    assert issubclass(EmptyAssertionError, OrchestrationError)


@pytest.mark.parametrize("stage", list(GuardStage))
def test_empty_expected_assertion_blocked_in_all_four_guards(fixtures_dir: Path, stage: GuardStage):
    spec = _empty_expected_spec(fixtures_dir)
    with pytest.raises(EmptyAssertionError) as exc_info:
        ensure_assertions_ready(spec, stage)
    error = exc_info.value
    assert isinstance(error, OrchestrationError)
    assert error.code == "empty_assertion"
    assert error.status_code == 422
    assert error.details["stage"] == stage.value
    assert error.details["case_id"] == "TC-SAMPLE-01"
    assert error.details["version"] == 1
    assert error.details["missing_assertions"] == ["a1"]
    assert error.details["has_assertions"] is True
    # 错误消息包含阶段与断言键，便于 CLI / 日志定位
    assert stage.value in error.message
    assert "a1" in error.message
    assert error.stage is stage
    assert error.case_id == "TC-SAMPLE-01"
    assert error.case_version == 1


@pytest.mark.parametrize("stage", ["review", "compile", "dry_run", "commit"])
def test_zero_assertions_blocked_in_all_four_guards(fixtures_dir: Path, stage: str):
    spec = _no_assertion_spec(fixtures_dir)
    with pytest.raises(EmptyAssertionError) as exc_info:
        ensure_assertions_ready(spec, stage)
    error = exc_info.value
    assert error.code == "empty_assertion"
    assert error.status_code == 422
    assert error.details["stage"] == stage
    assert error.details["missing_assertions"] == []
    assert error.details["has_assertions"] is False
    assert "没有任何断言" in error.message


@pytest.mark.parametrize("stage", list(GuardStage))
def test_ready_spec_passes_all_four_guards(fixtures_dir: Path, stage: GuardStage):
    spec = _ready_spec(fixtures_dir)
    assert ensure_assertions_ready(spec, stage) is None


def test_partial_empty_assertion_lists_only_missing_keys(fixtures_dir: Path):
    data = _fixture_data(fixtures_dir)
    data["assertions"].append(
        {
            "key": "a2",
            "kind": "api_json",
            "target": "POST /api/orders",
            "comparator": "eq",
        }
    )
    data["assertions"][0].pop("expected")
    data["assertions"][0].pop("basis")
    data["assertions"][0].pop("citation")
    spec = CaseSpec.model_validate(data)
    with pytest.raises(EmptyAssertionError) as exc_info:
        ensure_assertions_ready(spec, "compile")
    assert exc_info.value.details["missing_assertions"] == ["a1", "a2"]
    assert exc_info.value.details["has_assertions"] is True


def test_guard_details_are_isolated_per_call(fixtures_dir: Path):
    first = copy.deepcopy(_empty_expected_spec(fixtures_dir))
    with pytest.raises(EmptyAssertionError) as exc_info:
        ensure_assertions_ready(first, GuardStage.REVIEW)
    exc_info.value.details["missing_assertions"].append("mutated")
    with pytest.raises(EmptyAssertionError) as second_info:
        ensure_assertions_ready(first, GuardStage.COMMIT)
    assert second_info.value.details["missing_assertions"] == ["a1"]
    assert second_info.value.details["stage"] == "commit"


def test_unknown_stage_is_invalid_input(fixtures_dir: Path):
    spec = _ready_spec(fixtures_dir)
    with pytest.raises(InvalidInputError) as exc_info:
        ensure_assertions_ready(spec, "deploy")
    assert exc_info.value.code == "invalid_input"
    assert exc_info.value.status_code == 422
    assert exc_info.value.details["stage"] == "deploy"
    assert "deploy" in exc_info.value.message
