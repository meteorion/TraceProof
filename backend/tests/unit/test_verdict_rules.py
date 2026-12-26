"""G2-3 判定引擎单元测试：规则表五态 + PASS 不变量 + flaky 仅标签。"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.enums import EvidenceKind, VerdictOutcome
from traceproof.core.contracts.evidence import EvidenceItem, EvidencePack
from traceproof.evidence import (
    VERIFIER_ENGINE_VERSION,
    VerdictDecision,
    compute_verdict,
    decide_verdict,
    evaluate_and_judge,
)

_NOW = datetime(2026, 12, 26, 8, 0, 0, tzinfo=UTC)


def _pack(
    *,
    completeness: float = 1.0,
    missing: tuple[str, ...] = (),
    truncated: bool = False,
) -> EvidencePack:
    items = [
        EvidenceItem(
            key="e1",
            kind=EvidenceKind.SCREENSHOT,
            sha256="a" * 64,
            size_bytes=10,
            content_type="image/png",
        ),
        EvidenceItem(
            key="e2",
            kind=EvidenceKind.NETWORK,
            sha256="b" * 64,
            size_bytes=20,
            content_type="application/json",
            truncated=truncated,
        ),
    ]
    if completeness < 1.0 and not missing and not truncated:
        missing = ("Network 抓包",)
    return EvidencePack(
        id="EP-261226-001",
        run_id="RUN-261226-001",
        case_id="TC-SETTLE-01",
        case_version=1,
        attempt=1,
        items=tuple(items),
        missing_required=missing,
        completeness=completeness,
        captured_at=_NOW,
    )


def _matched() -> list[dict]:
    return [
        {
            "key": "a1",
            "kind": "ui_text",
            "status": "matched",
            "reason_code": None,
            "expected": "x",
            "actual": "x",
        },
    ]


def _mismatched() -> list[dict]:
    return [
        {
            "key": "a1",
            "kind": "ui_text",
            "status": "mismatched",
            "reason_code": "assertion_mismatch",
            "expected": "¥169.20",
            "actual": "¥196.20",
        },
    ]


def _unresolved(reason: str = "expected_missing") -> list[dict]:
    return [
        {
            "key": "a1",
            "kind": "ui_text",
            "status": "unresolved",
            "reason_code": reason,
            "expected": None,
            "actual": "x",
        },
    ]


_COMPLETED = {"status": "completed", "error": None}


def test_runner_error_maps_to_error() -> None:
    decision = decide_verdict(
        {"status": "error", "error": {"code": "case_timeout", "message": "超时"}}, _pack(), _matched()
    )
    assert decision.outcome is VerdictOutcome.ERROR
    assert decision.reason_codes == ("case_timeout", "script_error")
    assert "超时" in decision.summary

    script = decide_verdict(
        {"status": "error", "error": {"code": "script_error", "message": ""}}, _pack(), []
    )
    assert script.reason_codes == ("script_error",)
    assert script.outcome is VerdictOutcome.ERROR


def test_runner_blocked_maps_to_blocked() -> None:
    decision = decide_verdict(
        {"status": "blocked", "error": {"code": "login_failed", "message": "登录失败"}}, _pack(), _matched()
    )
    assert decision.outcome is VerdictOutcome.BLOCKED
    assert decision.reason_codes == ("login_failed", "blocked")

    generic = decide_verdict({"status": "blocked", "error": {}}, _pack(), _matched())
    assert generic.reason_codes == ("blocked",)


def test_runner_error_takes_priority_over_assertions_and_evidence() -> None:
    decision = decide_verdict(
        {"status": "error", "error": {"code": "step_failed"}}, _pack(completeness=0.5), _mismatched()
    )
    assert decision.outcome is VerdictOutcome.ERROR


def test_incomplete_runner_status_is_cannot_verify() -> None:
    decision = decide_verdict({"status": "running", "error": None}, _pack(), _matched())
    assert decision.outcome is VerdictOutcome.CANNOT_VERIFY
    assert decision.reason_codes == ("runner_incomplete",)


def test_no_assertions_is_cannot_verify() -> None:
    decision = decide_verdict(_COMPLETED, _pack(), [])
    assert decision.outcome is VerdictOutcome.CANNOT_VERIFY
    assert decision.reason_codes == ("no_assertions",)


def test_unresolved_assertion_is_cannot_verify() -> None:
    decision = decide_verdict(_COMPLETED, _pack(), _unresolved("expected_missing"))
    assert decision.outcome is VerdictOutcome.CANNOT_VERIFY
    assert decision.reason_codes == ("expected_missing",)
    assert "不得判 pass" in decision.summary

    multiple = _unresolved("evidence_missing") + _unresolved("evidence_missing")
    dedup = decide_verdict(_COMPLETED, _pack(), multiple)
    assert dedup.reason_codes == ("evidence_missing",)


def test_unresolved_beats_mismatch_and_incomplete_evidence() -> None:
    evaluations = _mismatched() + _unresolved("expected_missing")
    decision = decide_verdict(_COMPLETED, _pack(completeness=0.5), evaluations)
    assert decision.outcome is VerdictOutcome.CANNOT_VERIFY
    assert decision.reason_codes == ("expected_missing",)


def test_incomplete_evidence_is_cannot_verify_even_when_assertions_matched() -> None:
    decision = decide_verdict(_COMPLETED, _pack(completeness=0.75, missing=("Network 抓包",)), _matched())
    assert decision.outcome is VerdictOutcome.CANNOT_VERIFY
    assert decision.reason_codes == ("evidence_incomplete", "evidence_missing")
    assert "completeness=0.75" in decision.summary

    truncated = decide_verdict(_COMPLETED, _pack(completeness=0.75, missing=(), truncated=True), _matched())
    assert truncated.outcome is VerdictOutcome.CANNOT_VERIFY
    assert "evidence_truncated" in truncated.reason_codes


def test_incomplete_evidence_beats_mismatch() -> None:
    decision = decide_verdict(_COMPLETED, _pack(completeness=0.5), _mismatched())
    assert decision.outcome is VerdictOutcome.CANNOT_VERIFY
    assert decision.reason_codes == ("evidence_incomplete", "evidence_missing")


def test_mismatch_with_complete_evidence_is_fail() -> None:
    decision = decide_verdict(_COMPLETED, _pack(), _mismatched())
    assert decision.outcome is VerdictOutcome.FAIL
    assert decision.reason_codes == ("assertion_mismatch",)
    assert "a1" in decision.summary


def test_all_matched_and_complete_is_pass() -> None:
    decision = decide_verdict(_COMPLETED, _pack(), _matched())
    assert decision.outcome is VerdictOutcome.PASS
    assert decision.reason_codes == ()
    assert "completeness=1.0" in decision.summary


# ---------------------------------------------------------------- compute_verdict / 契约


def test_compute_verdict_binds_evidence_hash_and_flaky_label() -> None:
    pack = _pack()
    verdict = compute_verdict(
        _COMPLETED,
        pack,
        _matched(),
        verdict_id="VRD-261226-001",
        run_id="RUN-261226-001",
        manifest_id="MAN-261226-001",
        labels=("flaky",),
        now=_NOW,
    )
    assert verdict.outcome is VerdictOutcome.PASS
    assert verdict.evidence_hash == content_hash(pack)
    assert verdict.evidence_pack_id == "EP-261226-001"
    assert verdict.evidence_completeness == 1.0
    assert verdict.labels == ("flaky",)  # 独立标签，不改变 outcome 枚举
    assert [item.value for item in VerdictOutcome] == ["pass", "fail", "blocked", "cannot_verify", "error"]
    assert verdict.engine_version == VERIFIER_ENGINE_VERSION


def test_compute_verdict_rejects_forced_pass_on_incomplete_evidence() -> None:
    forced = VerdictDecision(outcome=VerdictOutcome.PASS, reason_codes=(), summary="forced")
    with patch("traceproof.evidence.verdict.decide_verdict", return_value=forced):
        with pytest.raises(RuntimeError, match="不允许 PASS"):
            compute_verdict(
                _COMPLETED,
                _pack(completeness=0.5),
                _matched(),
                verdict_id="VRD-261226-001",
                run_id="RUN-261226-001",
                manifest_id="MAN-261226-001",
                now=_NOW,
            )


def test_compute_verdict_rejects_forced_pass_with_unmatched_assertions() -> None:
    forced = VerdictDecision(outcome=VerdictOutcome.PASS, reason_codes=(), summary="forced")
    with patch("traceproof.evidence.verdict.decide_verdict", return_value=forced):
        with pytest.raises(RuntimeError, match="不允许 PASS"):
            compute_verdict(
                _COMPLETED,
                _pack(),
                _mismatched(),
                verdict_id="VRD-261226-001",
                run_id="RUN-261226-001",
                manifest_id="MAN-261226-001",
                now=_NOW,
            )


def test_evaluate_and_judge_end_to_end() -> None:
    raw_result = {
        "status": "completed",
        "error": None,
        "assertions": [
            {
                "key": "a1",
                "kind": "ui_text",
                "target": "#payable",
                "comparator": "eq",
                "expected": "¥169.20",
                "actual": "¥196.20",
                "resolution": "resolved",
            },
            {
                "key": "a2",
                "kind": "network",
                "target": "POST /api/orders",
                "extractor": None,
                "extract": "status",
                "comparator": "eq",
                "expected": 201,
                "actual": 201,
                "resolution": "resolved",
            },
        ],
    }
    verdict, evaluations = evaluate_and_judge(
        raw_result,
        _pack(),
        verdict_id="VRD-261226-002",
        run_id="RUN-261226-001",
        manifest_id="MAN-261226-001",
        now=_NOW,
    )
    assert verdict.outcome is VerdictOutcome.FAIL
    assert verdict.reason_codes == ("assertion_mismatch",)
    assert [item["status"] for item in evaluations] == ["mismatched", "matched"]
    assert evaluations[0]["expected"] == "¥169.20"
    assert evaluations[0]["actual"] == "¥196.20"
