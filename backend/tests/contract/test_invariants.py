"""契约 v0 不变量与负向校验（I1 / I2 / I3 / I4 / I5 / I8）。

约定：用样例 JSON 拷贝后改字段，断言 Pydantic 抛出带中文原因的 ValidationError。
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from traceproof.core.contracts import (
    AssertionGuardError,
    AuditRecord,
    Baseline,
    CaseSpec,
    CompiledArtifact,
    Event,
    EvidencePack,
    GuardStage,
    HumanTask,
    RunManifest,
    SetRule,
    Stage,
    Task,
    TestSet,
    Verdict,
    empty_assertion_keys,
    ensure_assertions_ready,
    manifest_digest,
)
from traceproof.core.contracts.schema_export import default_samples_dir


def sample(name: str) -> dict[str, Any]:
    path: Path = default_samples_dir() / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def clone(name: str, **updates: Any) -> dict[str, Any]:
    data = deepcopy(sample(name))
    data.update(updates)
    return data


def assert_invalid(model: type[Any], data: Any, needle: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        model.model_validate(data)
    text = str(excinfo.value)
    assert needle in text, f"期望错误信息包含「{needle}」，实际：{text}"


# ---------------------------------------------------------------- I1：CaseSpec 与四道守卫


def test_draft_empty_assertion_is_saved_but_blocked_by_all_four_guards() -> None:
    spec = CaseSpec.model_validate(sample("case-spec-empty-assertion-draft"))
    assert spec.status.value == "draft"
    assert empty_assertion_keys(spec) == ("a1",)
    assert len(GuardStage) == 4
    for stage in GuardStage:
        with pytest.raises(AssertionGuardError) as excinfo:
            ensure_assertions_ready(spec, stage)
        error = excinfo.value
        assert error.code == "empty_assertion"
        assert error.stage is stage
        assert error.case_id == "TC-0143"
        assert error.missing_assertions == ("a1",)
        assert error.has_assertions is True
        assert "I1" in str(error)


def test_ready_case_passes_guards() -> None:
    spec = CaseSpec.model_validate(sample("case-spec"))
    assert empty_assertion_keys(spec) == ()
    for stage in GuardStage:
        ensure_assertions_ready(spec, stage)


def test_zero_assertion_draft_is_blocked() -> None:
    data = clone("case-spec-empty-assertion-draft", assertions=[])
    spec = CaseSpec.model_validate(data)
    with pytest.raises(AssertionGuardError) as excinfo:
        ensure_assertions_ready(spec, GuardStage.REVIEW)
    assert excinfo.value.has_assertions is False
    assert excinfo.value.missing_assertions == ()
    assert "没有任何断言" in str(excinfo.value)


def test_reviewed_or_active_case_cannot_keep_empty_assertion() -> None:
    base = sample("case-spec-empty-assertion-draft")
    for status in ("reviewed", "active", "deprecated"):
        assert_invalid(CaseSpec, {**base, "status": status}, "不得含空断言")


def test_active_case_requires_at_least_one_assertion() -> None:
    assert_invalid(CaseSpec, clone("case-spec", assertions=[]), "至少要有 1 条断言")


def test_expected_without_basis_is_rejected() -> None:
    data = sample("case-spec")
    data["assertions"][0]["basis"] = None
    assert_invalid(CaseSpec, data, "必须声明依据")


def test_l1_source_basis_requires_citation() -> None:
    data = sample("case-spec")
    data["assertions"][0]["citation"] = None
    assert_invalid(CaseSpec, data, "必须提供 citation")


def test_human_confirmed_basis_requires_confirmed_by() -> None:
    data = sample("case-spec")
    data["assertions"][0]["basis"] = "human_confirmed"
    data["assertions"][0]["citation"] = None
    assert_invalid(CaseSpec, data, "confirmed_by")


def test_human_confirmed_basis_is_valid() -> None:
    data = sample("case-spec")
    data["assertions"][0]["basis"] = "human_confirmed"
    data["assertions"][0]["citation"] = None
    data["assertions"][0]["confirmed_by"] = "meteor"
    spec = CaseSpec.model_validate(data)
    assert spec.assertions[0].confirmed_by == "meteor"


def test_empty_expected_cannot_carry_basis_or_citation() -> None:
    data = sample("case-spec-empty-assertion-draft")
    data["assertions"][0]["basis"] = "human_confirmed"
    data["assertions"][0]["confirmed_by"] = "meteor"
    assert_invalid(CaseSpec, data, "不得填写 basis")


def test_assertion_must_reference_existing_step() -> None:
    data = sample("case-spec")
    data["assertions"][0]["step_key"] = "s9"
    assert_invalid(CaseSpec, data, "不存在的步骤")


def test_duplicate_step_or_assertion_keys_are_rejected() -> None:
    data = sample("case-spec")
    data["steps"][1]["key"] = "s1"
    assert_invalid(CaseSpec, data, "steps.key 不得重复")
    data = sample("case-spec")
    data["assertions"][1]["key"] = "a1"
    assert_invalid(CaseSpec, data, "assertions.key 不得重复")


def test_prd_origin_requires_citation() -> None:
    data = sample("case-spec")
    data["origin"]["citation"] = None
    assert_invalid(CaseSpec, data, "必须带 citation")


def test_case_spec_is_frozen_and_forbids_extra_fields() -> None:
    spec = CaseSpec.model_validate(sample("case-spec"))
    with pytest.raises(ValidationError):
        spec.status = "draft"  # type: ignore[misc]
    assert_invalid(CaseSpec, clone("case-spec", inline_spec={"steps": []}), "Extra inputs")


# ---------------------------------------------------------------- I5：Verdict / EvidencePack


def test_pass_requires_full_evidence_completeness() -> None:
    data = sample("verdict")
    data["outcome"] = "pass"
    data["labels"] = []
    data["reason_codes"] = []
    data["evidence_completeness"] = 0.9
    assert_invalid(Verdict, data, "不得判定 pass")


def test_pass_rejects_evidence_missing_reason() -> None:
    data = sample("verdict")
    data["outcome"] = "pass"
    data["reason_codes"] = ["evidence_missing"]
    assert_invalid(Verdict, data, "evidence_missing")


def test_pass_with_complete_evidence_is_valid() -> None:
    data = sample("verdict")
    data["outcome"] = "pass"
    data["labels"] = []
    data["reason_codes"] = []
    verdict = Verdict.model_validate(data)
    assert verdict.outcome.value == "pass"


def test_flaky_is_label_only_not_outcome() -> None:
    data = sample("verdict")
    data["outcome"] = "flaky"
    assert_invalid(Verdict, data, "Input should be")
    data = sample("verdict")
    data["labels"] = ["unstable"]
    assert_invalid(Verdict, data, "Input should be")
    data = sample("verdict")
    data["labels"] = ["flaky", "flaky"]
    assert_invalid(Verdict, data, "labels 不得重复")


def test_incomplete_evidence_pack_must_explain_missing_items() -> None:
    pack = EvidencePack.model_validate(sample("evidence-pack-incomplete"))
    assert pack.completeness < 1.0
    assert pack.missing_required == ("支付回调响应体",)

    data = sample("evidence-pack")
    data["completeness"] = 0.5
    assert_invalid(EvidencePack, data, "必须说明缺项")


def test_complete_evidence_pack_cannot_have_missing_or_truncated_items() -> None:
    data = sample("evidence-pack-incomplete")
    data["completeness"] = 1.0
    assert_invalid(EvidencePack, data, "completeness 必须 < 1")

    data = sample("evidence-pack-incomplete")
    data["missing_required"] = []
    data["completeness"] = 1.0
    assert_invalid(EvidencePack, data, "截断")

    data = sample("evidence-pack")
    data["items"] = []
    assert_invalid(EvidencePack, data, "至少要有 1 项证据")

    data = sample("evidence-pack")
    data["items"][1]["key"] = "e1"
    assert_invalid(EvidencePack, data, "key 不得重复")


# ---------------------------------------------------------------- 编译产物


def test_compiled_artifact_status_commit_rules() -> None:
    committed = CompiledArtifact.model_validate(sample("compiled-artifact"))
    assert committed.status.value == "committed"
    assert committed.git_commit is not None

    data = sample("compiled-artifact")
    data["git_commit"] = None
    assert_invalid(CompiledArtifact, data, "必须带 git_commit")

    data = sample("compiled-artifact")
    data["status"] = "generated"
    assert_invalid(CompiledArtifact, data, "不得带 git_commit")

    data = sample("compiled-artifact")
    data["status"] = "stale"
    assert CompiledArtifact.model_validate(data).status.value == "stale"

    data = sample("compiled-artifact")
    data["test_path"] = "cases/TC-0142/v2/evil.js"
    assert_invalid(CompiledArtifact, data, "String should match pattern")


# ---------------------------------------------------------------- I3 / I4：清单与基线


def test_manifest_seals_sorted_entries_and_recomputes_hash() -> None:
    manifest = RunManifest.model_validate(sample("run-manifest"))
    assert [entry.case_id for entry in manifest.entries] == ["TC-0142", "TC-0144", "TC-0145"]
    assert [entry.ref for entry in manifest.entries] == ["TC-0142@v2", "TC-0144@v3", "TC-0145@v1"]
    assert manifest.hash == manifest_digest(manifest.set_id, manifest.env, manifest.entries)


def test_manifest_tamper_is_detected() -> None:
    data = sample("run-manifest")
    data["entries"][0]["case_version"] = 9
    assert_invalid(RunManifest, data, "清单 hash 与内容不符")

    data = sample("run-manifest")
    data["hash"] = "0" * 64
    assert_invalid(RunManifest, data, "清单 hash 与内容不符")


def test_manifest_rules_duplicates_order_and_set_mode() -> None:
    data = sample("run-manifest")
    data["entries"][1] = deepcopy(data["entries"][0])
    assert_invalid(RunManifest, data, "不得重复用例")

    data = sample("run-manifest")
    data["entries"].reverse()
    assert_invalid(RunManifest, data, "升序")

    data = sample("run-manifest")
    data["set_id"] = None
    assert_invalid(RunManifest, data, "必须带 set_id")

    data = sample("run-manifest")
    data["entries"] = []
    assert_invalid(RunManifest, data, "at least 1 item")


def test_manifest_seal_canonicalizes_entry_order() -> None:
    manifest = RunManifest.model_validate(sample("run-manifest"))
    rebuilt = RunManifest.seal(
        id=manifest.id,
        env=manifest.env,
        entries=tuple(reversed(manifest.entries)),
        created_at=manifest.created_at,
        mode=manifest.mode,
        set_id=manifest.set_id,
        commit=manifest.commit,
        created_by=manifest.created_by,
    )
    assert rebuilt.hash == manifest.hash
    assert rebuilt.model_dump(mode="json") == manifest.model_dump(mode="json")


def test_baseline_points_only_to_manifest() -> None:
    base = Baseline.model_validate(sample("baseline"))
    assert base.manifest_id == "MAN-261226-001"
    for extra in ("cases", "entries", "case_versions"):
        assert_invalid(Baseline, clone("baseline", **{extra: []}), "Extra inputs")


# ---------------------------------------------------------------- I2：TestSet 集合


def test_static_set_stores_refs_only() -> None:
    test_set = TestSet.model_validate(sample("test-set-static"))
    assert test_set.kind.value == "static"
    assert test_set.rule is None
    assert [ref.case_id for ref in test_set.refs] == ["TC-0142", "TC-0144", "TC-0148"]

    embedded = sample("test-set-static")
    embedded["refs"][0]["spec"] = {"steps": []}
    assert_invalid(TestSet, embedded, "Extra inputs")

    embedded = sample("test-set-static")
    embedded["refs"][1] = deepcopy(embedded["refs"][0])
    assert_invalid(TestSet, embedded, "引用不得重复")


def test_dynamic_set_stores_rules_only() -> None:
    data = sample("test-set")
    data["kind"] = "static"
    assert_invalid(TestSet, data, "不得带 rule")

    data = sample("test-set")
    data["refs"] = [{"case_id": "TC-0142"}]
    assert_invalid(TestSet, data, "不得存静态引用")

    data = sample("test-set")
    data["rule"] = None
    assert_invalid(TestSet, data, "必须带 rule")

    data = sample("test-set")
    data["cases"] = ["TC-0142"]
    assert_invalid(TestSet, data, "Extra inputs")


def test_dynamic_rule_composition_is_validated() -> None:
    test_set = TestSet.model_validate(sample("test-set"))
    assert test_set.rule is not None
    assert test_set.rule.op.value == "diff"

    base = {"op": "filter", "field": "priority", "operator": "in", "values": ["P0", "P1"]}
    assert SetRule.model_validate(base).op.value == "filter"
    assert_invalid(SetRule, {**base, "values": []}, "必须提供 field / operator / values")
    assert_invalid(SetRule, {**base, "operator": "in", "values": []}, "values")
    assert_invalid(SetRule, {**base, "set_id": "smoke"}, "不得带 set_id")

    assert_invalid(SetRule, {"op": "ref"}, "必须提供 set_id")
    assert_invalid(SetRule, {"op": "union", "operands": [{"op": "ref", "set_id": "aa"}]}, "至少需要 2 个")
    assert_invalid(SetRule, {"op": "diff", "include": {"op": "ref", "set_id": "aa"}}, "include 与 exclude")
    assert_invalid(
        SetRule,
        {
            "op": "diff",
            "include": {"op": "ref", "set_id": "aa"},
            "exclude": {"op": "ref", "set_id": "bb"},
            "values": ["x"],
        },
        "不得带 field / operator",
    )


def test_nested_rule_depth_limit() -> None:
    rule: dict[str, Any] = {"op": "ref", "set_id": "leaf"}
    for _ in range(8):
        rule = {"op": "union", "operands": [rule, {"op": "ref", "set_id": "leaf"}]}
    with pytest.raises(ValidationError, match="嵌套超过上限"):
        SetRule.model_validate(rule)


# ---------------------------------------------------------------- Task / Stage / HumanTask


def test_task_state_rules() -> None:
    task = Task.model_validate(sample("task"))
    assert task.status.value == "waiting_human"
    assert task.ended_at is None

    data = sample("task")
    data["status"] = "succeeded"
    assert_invalid(Task, data, "必须有 ended_at")

    data = sample("task")
    data["ended_at"] = "2026-12-26T09:00:00Z"
    assert_invalid(Task, data, "不得有 ended_at")

    data = sample("task")
    data["status"] = "failed"
    data["ended_at"] = "2026-12-26T09:00:00Z"
    assert_invalid(Task, data, "必须带 error")

    data = sample("task")
    data["status"] = "cancelled"
    data["ended_at"] = "2026-12-26T09:00:00Z"
    assert Task.model_validate(data).status.value == "cancelled"


def test_task_entry_matches_type() -> None:
    data = sample("task")
    data["entry"] = "ci_failure"
    assert_invalid(Task, data, "不接受入口")

    data = sample("task")
    data["entry"] = None
    assert_invalid(Task, data, "必须声明入口")

    data = sample("task")
    data["type"] = "regression"
    data["entry"] = None
    for key in ("journey",):
        data.pop(key, None)
    assert Task.model_validate(data).type.value == "regression"

    data = sample("task")
    data["type"] = "unknown"
    assert_invalid(Task, data, "Input should be")


def test_task_budget_cannot_exceed_limit() -> None:
    data = sample("task")
    data["budget"] = {"limit_usd": 1.0, "spent_usd": 1.01}
    assert_invalid(Task, data, "不得超过硬上限")


def test_stage_state_rules() -> None:
    stage = Stage.model_validate(sample("stage"))
    assert stage.status.value == "waiting_human"
    assert stage.attempt == 1

    pending = Stage(
        id="STG-261226-009", task_id="TASK-261226-001", key="compile", name="编译", seq=5, kind="compile"
    )
    assert pending.status.value == "pending"

    data = sample("stage")
    data["status"] = "pending"
    assert_invalid(Stage, data, "不得带 started_at")

    data = sample("stage")
    data["started_at"] = None
    assert_invalid(Stage, data, "必须有 started_at")

    data = sample("stage")
    data["status"] = "done"
    data["ended_at"] = "2026-12-26T09:05:00Z"
    data["attempt"] = 0
    assert_invalid(Stage, data, "attempt 至少为 1")

    data = sample("stage")
    data["status"] = "failed"
    data["ended_at"] = "2026-12-26T09:05:00Z"
    assert_invalid(Stage, data, "必须带 error")

    skipped = Stage(
        id="STG-261226-010",
        task_id="TASK-261226-001",
        key="explore",
        name="探索取证",
        seq=2,
        kind="run",
        status="skipped",
        ended_at="2026-12-26T09:10:00Z",
    )
    assert skipped.attempt == 0


def test_human_task_resolution_rules() -> None:
    human = HumanTask.model_validate(sample("human-task"))
    assert human.status.value == "pending"

    data = sample("human-task")
    data["status"] = "resolved"
    data["decision"] = "approve"
    assert_invalid(HumanTask, data, "resolved_at")

    data = sample("human-task")
    data["status"] = "resolved"
    data["decision"] = "approve"
    data["resolved_at"] = "2026-12-26T09:15:00Z"
    data["resolved_by"] = "meteor"
    assert HumanTask.model_validate(data).decision == "approve"

    data = sample("human-task")
    data["status"] = "resolved"
    data["decision"] = "auto"
    data["resolved_at"] = "2026-12-26T09:15:00Z"
    data["resolved_by"] = "meteor"
    assert_invalid(HumanTask, data, "不在可选项")

    data = sample("human-task")
    data["status"] = "cancelled"
    data["decision"] = "approve"
    assert_invalid(HumanTask, data, "不得带 decision")


# ---------------------------------------------------------------- I8：事件 / 审计哈希链


def test_event_hash_chain_is_verifiable() -> None:
    first = Event.model_validate(sample("event"))
    second = Event.model_validate(sample("event-chained"))
    assert first.prev_hash is None
    assert second.prev_hash == first.hash
    assert second.hash != first.hash

    tampered = clone("event", payload={"type": "generate", "entry": "prd", "project_id": "other"})
    assert_invalid(Event, tampered, "事件 hash 与内容")

    tampered_chain = sample("event-chained")
    tampered_chain["prev_hash"] = "f" * 64
    assert_invalid(Event, tampered_chain, "事件 hash 与内容")

    sealed = Event.seal(
        id="EVT-261226-003",
        type="task.start_requested",
        task_id="TASK-261226-001",
        actor="local",
        payload={},
        prev_hash=second.hash,
        created_at="2026-12-26T09:20:00Z",
    )
    assert sealed.prev_hash == second.hash


def test_audit_record_hash_is_verifiable() -> None:
    record = AuditRecord.model_validate(sample("audit-record"))
    assert record.action == "human.resolve"

    tampered = clone("audit-record", after={"status": "resolved", "decision": "reject"})
    assert_invalid(AuditRecord, tampered, "审计 hash 与内容")

    sealed = AuditRecord.seal(
        id="AUD-261226-002",
        actor="local",
        action="spec.edit",
        resource="case:TC-0142",
        before={"version": 2},
        after={"version": 3},
        evidence_hash=None,
        prev_hash=record.hash,
        timestamp="2026-12-26T09:40:00Z",
    )
    assert sealed.prev_hash == record.hash
