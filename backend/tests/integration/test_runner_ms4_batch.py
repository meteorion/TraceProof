"""MS4 Wave 4.1（G4-5a）：真实 Runner + demo SUT 的批量执行集成测试。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from traceproof_runner import (
    CaseAssertion,
    CaseDefinition,
    CaseStep,
    ManifestEntry,
    execute_manifest,
    load_case_file,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CASE_FILE = REPO_ROOT / "examples" / "cases" / "TC-SETTLE-01" / "case.json"


def _simple_case(case_id: str) -> CaseDefinition:
    return CaseDefinition(
        case_id=case_id,
        title=f"MS4 批量执行用例 {case_id}",
        steps=(
            CaseStep(key="s1", action="goto", target="/login"),
            CaseStep(key="s2", action="wait_selector", target="[data-testid='quick-buyer']"),
        ),
        assertions=(
            CaseAssertion(
                key="a1",
                kind="ui_state",
                target="[data-testid='quick-buyer']",
                comparator="eq",
                expected=True,
                probe="visible",
            ),
        ),
        case_version=1,
        env="demo",
        timeout_s=45,
    )


def test_execute_manifest_real_runner_replays_pinned_case(demo_sut_url: str, tmp_path: Path) -> None:
    case = load_case_file(CASE_FILE)
    result = asyncio.run(
        execute_manifest(
            [ManifestEntry(case.case_id, case.case_version, "p0")],
            [case],
            base_url=demo_sut_url,
            out_dir=tmp_path,
            env="demo",
            parallel=2,
            case_timeout_s=60,
            max_retries=0,
            flaky_rerun=False,
            run_id="run-ms4-int-1",
            manifest_id="man-ms4-int-1",
        )
    )
    assert result.status == "completed"
    assert result.run_id == "run-ms4-int-1"
    assert result.manifest_id == "man-ms4-int-1"
    assert result.summary == {
        "total": 1,
        "passed": 1,
        "failed": 0,
        "error": 0,
        "blocked": 0,
        "cannot_verify": 0,
    }
    execution = result.case_executions[0]
    assert execution.case_id == "TC-SETTLE-01"
    assert execution.case_version == case.case_version
    assert execution.priority == "p0"
    assert execution.status == "pass"
    assert execution.flaky is False
    assert execution.labels == ()
    assert execution.final_attempt_no == 1
    assert len(execution.attempts) == 1
    attempt = execution.attempts[0]
    assert attempt.attempt_no == 1
    assert attempt.trigger == "initial"
    assert attempt.status == "completed"
    assert attempt.outcome == "pass"
    assert attempt.transient_error is False
    assert attempt.error_code is None
    assert attempt.raw_result["case_id"] == "TC-SETTLE-01"
    assert attempt.raw_result["case_version"] == case.case_version
    assert attempt.raw_result["attempt"] == 1
    assert attempt.raw_result["status"] == "completed"
    evidence_dir = Path(attempt.evidence_dir or "")
    assert evidence_dir.name == "attempt-1"
    assert evidence_dir.parent.name == f"001_{case.case_id}_v{case.case_version}"
    raw_file = evidence_dir / "raw_result.json"
    assert raw_file.exists()
    saved = json.loads(raw_file.read_text(encoding="utf-8"))
    assert saved["status"] == "completed"
    assert saved["assertions"]
    assert all(record.get("resolution") == "resolved" for record in saved["assertions"])
    assert (evidence_dir / "screenshot.png").exists()
    assert (evidence_dir / "dom.html").exists()
    assert execution.duration_ms == sum(item.duration_ms for item in execution.attempts)
    assert execution.duration_ms > 0


def test_execute_manifest_real_runner_parallel_manifest_order(demo_sut_url: str, tmp_path: Path) -> None:
    cases = [_simple_case("TC-MS4-01"), _simple_case("TC-MS4-02")]
    entries = [ManifestEntry("TC-MS4-02", 1), ManifestEntry("TC-MS4-01", 1)]
    result = asyncio.run(
        execute_manifest(
            entries,
            list(reversed(cases)),
            base_url=demo_sut_url,
            out_dir=tmp_path,
            env="demo",
            parallel=2,
            case_timeout_s=60,
            max_retries=0,
            flaky_rerun=False,
        )
    )
    assert [execution.case_id for execution in result.case_executions] == ["TC-MS4-02", "TC-MS4-01"]
    assert [execution.status for execution in result.case_executions] == ["pass", "pass"]
    assert result.summary["passed"] == 2
    evidence_dirs = {execution.attempts[0].evidence_dir for execution in result.case_executions}
    assert len(evidence_dirs) == 2
    for execution in result.case_executions:
        attempt = execution.attempts[0]
        assert attempt.trigger == "initial"
        assert attempt.outcome == "pass"
        assert Path(attempt.evidence_dir or "").joinpath("raw_result.json").exists()
