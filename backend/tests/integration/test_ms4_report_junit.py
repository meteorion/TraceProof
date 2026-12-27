"""MS4 报告指标扩展与 JUnit XML 导出集成测试（契约 §3.5）。"""

from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from traceproof.db.models import (
    CaseExecutionRow,
    EvidencePackRow,
    RunRow,
    TaskRow,
    VerdictRow,
)

pytestmark = pytest.mark.integration

T = datetime(2026, 12, 27, 10, 0, 0, tzinfo=UTC)
TASK_ID = "TASK-261227-001"
RUN_ID = "RUN-261227-001"
EVIDENCE_LABELS = {
    "screenshot": "截图",
    "dom_snapshot": "DOM",
    "network": "Network 抓包",
    "db_snapshot": "DB 快照",
    "log": "日志",
}


def _evaluation(kind: str) -> dict[str, Any]:
    return {
        "key": f"eval-{kind}",
        "kind": kind,
        "target": "demo-target",
        "step_key": "step-1",
        "comparator": "eq",
        "expected": "期望值",
        "actual": "实际值",
        "extract": None,
        "status": "matched",
        "reason_code": None,
        "reason": None,
    }


def _add_pack(
    session: Session,
    *,
    case_id: str,
    items: list[dict[str, Any]],
    missing_required: list[str],
    completeness: float,
) -> tuple[str, str]:
    pack_id = f"EP-{case_id}"
    manifest_items = []
    for index, item in enumerate(items):
        kind = str(item["kind"])
        manifest_items.append(
            {
                "key": f"key-{index}",
                "kind": kind,
                "sha256": hashlib.sha256(f"{case_id}-{index}".encode()).hexdigest(),
                "size_bytes": 128,
                "content_type": "image/png" if kind == "screenshot" else "application/json",
                "required": item.get("required", True),
                "truncated": bool(item.get("truncated", False)),
                "redacted": False,
                "step_key": "step-1",
                "label": EVIDENCE_LABELS.get(kind),
            }
        )
    manifest = {
        "id": pack_id,
        "case_id": case_id,
        "case_version": 1,
        "attempt": 1,
        "items": manifest_items,
        "missing_required": list(missing_required),
        "completeness": completeness,
        "captured_at": T.isoformat().replace("+00:00", "Z"),
    }
    manifest_json = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    manifest_hash = hashlib.sha256(manifest_json.encode("utf-8")).hexdigest()
    session.add(
        EvidencePackRow(
            id=pack_id,
            task_id=TASK_ID,
            run_id=RUN_ID,
            case_id=case_id,
            case_version=1,
            attempt=1,
            manifest_hash=manifest_hash,
            manifest_json=manifest_json,
            raw_result_hash=None,
            raw_result_json='{"status": "ok"}',
            completeness=completeness,
            captured_at=T,
            created_at=T,
        )
    )
    session.flush()
    return pack_id, manifest_hash


def _seed_case(
    session: Session,
    *,
    case_id: str,
    outcome: str | None,
    summary: str = "",
    reasons: list[str] | None = None,
    labels: list[str] | None = None,
    flaky: bool = False,
    duration_ms: int | None = None,
    status: str = "completed",
    pack_items: list[dict[str, Any]] | None = None,
    missing_required: list[str] | None = None,
    completeness: float = 1.0,
    evaluation_kind: str | None = None,
) -> None:
    pack_id = f"EP-{case_id}"
    evidence_hash = "0" * 64
    if outcome is not None and pack_items is not None:
        pack_id, evidence_hash = _add_pack(
            session,
            case_id=case_id,
            items=pack_items,
            missing_required=missing_required or [],
            completeness=completeness,
        )

    verdict_id: str | None = None
    if outcome is not None:
        verdict_id = f"VRD-{case_id}"
        verdict = {
            "id": verdict_id,
            "task_id": TASK_ID,
            "run_id": RUN_ID,
            "case_id": case_id,
            "case_version": 1,
            "attempt": 1,
            "outcome": outcome,
            "evidence_pack_id": pack_id,
            "evidence_hash": evidence_hash,
            "engine_version": "test-engine.v0",
            "reason_codes": list(reasons or []),
            "summary": summary,
            "evidence_completeness": completeness,
            "labels": list(labels or []),
            "actor": "engine",
            "created_at": T.isoformat().replace("+00:00", "Z"),
        }
        evaluations = [_evaluation(evaluation_kind)] if evaluation_kind else []
        session.add(
            VerdictRow(
                id=verdict_id,
                task_id=TASK_ID,
                run_id=RUN_ID,
                case_id=case_id,
                case_version=1,
                attempt=1,
                outcome=outcome,
                evidence_pack_id=pack_id,
                evidence_hash=evidence_hash,
                engine_version="test-engine.v0",
                verdict_json=json.dumps(verdict, ensure_ascii=False),
                evaluations_json=json.dumps(evaluations, ensure_ascii=False),
                supersedes_id=None,
                actor="engine",
                created_at=T,
            )
        )
        session.flush()

    session.add(
        CaseExecutionRow(
            id=f"CEX-{case_id}",
            run_id=RUN_ID,
            manifest_id=None,
            task_id=TASK_ID,
            case_id=case_id,
            case_version=1,
            case_version_id=None,
            priority="P1",
            status=status,
            verdict_id=verdict_id,
            flaky=flaky,
            cost_usd=0.0,
            duration_ms=duration_ms,
            created_at=T,
            updated_at=T,
        )
    )
    session.flush()


def _seed_report(api_client: TestClient) -> dict[str, str]:
    store = api_client.app.state.store
    with Session(store.engine) as session, session.begin():
        session.add(
            TaskRow(
                id=TASK_ID,
                type="regression",
                entry=None,
                goal="验证报告指标与 JUnit 导出",
                project_id="demo",
                env="demo",
                status="waiting_human",
                created_by="tester",
                created_at=T,
                updated_at=T,
            )
        )
        session.flush()
        session.add(
            RunRow(
                id=RUN_ID,
                task_id=TASK_ID,
                manifest_id=None,
                env="demo",
                status="completed",
                summary_json=json.dumps(
                    {
                        "total": 6,
                        "passed": 1,
                        "failed": 1,
                        "error": 1,
                        "blocked": 1,
                        "cannot_verify": 1,
                    }
                ),
                cost_usd=0.0,
                created_at=T,
                ended_at=T,
            )
        )
        session.flush()

        _seed_case(
            session,
            case_id="TC-REPORT-PASS",
            outcome="pass",
            summary='通过断言：<ok> & "证据完整"',
            reasons=["all_assertions_matched"],
            labels=["flaky"],
            flaky=True,
            duration_ms=1200,
            pack_items=[
                {"kind": "screenshot", "truncated": False, "required": True},
                {"kind": "dom_snapshot", "truncated": False, "required": False},
            ],
            completeness=1.0,
            evaluation_kind="ui_text",
        )
        _seed_case(
            session,
            case_id="TC-REPORT-FAIL",
            outcome="fail",
            summary='断言失败：期望 <¥169.20> & "实付"',
            reasons=["assertion_mismatch"],
            duration_ms=500,
            pack_items=[{"kind": "network", "truncated": False, "required": True}],
            missing_required=["Network 抓包"],
            completeness=0.5,
            evaluation_kind="network",
        )
        _seed_case(
            session,
            case_id="TC-REPORT-ERROR",
            outcome="error",
            summary='执行异常：<timeout> & "挂起"',
            reasons=["script_error"],
            duration_ms=None,
            pack_items=None,
            completeness=0.0,
            evaluation_kind=None,
        )
        _seed_case(
            session,
            case_id="TC-REPORT-CV",
            outcome="cannot_verify",
            summary="证据不完整：缺 <DB> & 快照",
            reasons=["evidence_incomplete"],
            duration_ms=200,
            pack_items=[{"kind": "db_snapshot", "truncated": True, "required": True}],
            completeness=0.5,
            evaluation_kind="db",
        )
        _seed_case(
            session,
            case_id="TC-REPORT-BLOCKED",
            outcome="blocked",
            summary="依赖环境不可用",
            reasons=["env_unreachable"],
            duration_ms=None,
            pack_items=[{"kind": "log", "truncated": False, "required": True}],
            completeness=1.0,
            evaluation_kind="log",
        )
        _seed_case(
            session,
            case_id="TC-REPORT-PENDING",
            outcome=None,
            status="pending",
            flaky=False,
            duration_ms=None,
        )
    return {"task_id": TASK_ID, "run_id": RUN_ID}


@pytest.fixture
def seeded_report(api_client: TestClient) -> dict[str, str]:
    return _seed_report(api_client)


def _assert_not_found(response: Any) -> None:
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["error"]["code"] == "not_found"
    assert body["error"]["message"]


def test_report_metrics_extensions(api_client: TestClient, seeded_report: dict[str, str]) -> None:
    task_id = seeded_report["task_id"]

    response = api_client.get(f"/api/tasks/{task_id}/report")

    assert response.status_code == 200, response.text
    body = response.json()
    summary = body["summary"]
    assert summary["by_outcome"] == {
        "pass": 1,
        "fail": 1,
        "error": 1,
        "blocked": 1,
        "cannot_verify": 1,
    }
    assert summary["issues"] == 4
    assert summary["effective_pass_rate"] == pytest.approx(0.2)
    assert summary["assertion_evidence"]["required"] == 5
    assert summary["assertion_evidence"]["satisfied"] == 3
    assert summary["assertion_evidence"]["rate"] == pytest.approx(0.6)
    assert set(body["structured_summary"]) == {"stages", "artifacts", "events"}

    assert len(body["runs"]) == 1
    run = body["runs"][0]
    run_summary = run["summary"]
    assert run_summary["total"] == 6
    assert run_summary["passed"] == 1
    assert run_summary["effective_pass_rate"] == pytest.approx(0.2)
    assert run_summary["assertion_evidence"]["required"] == 5
    assert run_summary["assertion_evidence"]["satisfied"] == 3
    assert run_summary["assertion_evidence"]["rate"] == pytest.approx(0.6)

    assert run["verdict"] is None
    assert [item["kind"] for item in run["evaluations"]] == [
        "log",
        "db",
        "network",
        "ui_text",
    ]
    assert [item["kind"] for item in run["evaluations"]] == [
        evaluation["kind"] for case_result in run["case_results"] for evaluation in case_result["evaluations"]
    ]
    for evaluation in run["evaluations"]:
        assert "required_evidence" in evaluation
        assert "evidence_required" in evaluation
        assert "evidence_satisfied" in evaluation

    cases = {item["case_id"]: item for item in run["case_results"]}
    assert set(cases) == {
        "TC-REPORT-PASS",
        "TC-REPORT-FAIL",
        "TC-REPORT-ERROR",
        "TC-REPORT-CV",
        "TC-REPORT-BLOCKED",
        "TC-REPORT-PENDING",
    }

    pass_case = cases["TC-REPORT-PASS"]
    pass_evaluation = pass_case["evaluations"][0]
    assert pass_evaluation["required_evidence"] == [
        {"kind": "screenshot", "label": "截图", "satisfied": True},
        {"kind": "dom_snapshot", "label": "DOM", "satisfied": True},
    ]
    assert pass_evaluation["evidence_required"] == 2
    assert pass_evaluation["evidence_satisfied"] == 2
    history_evaluation = pass_case["verdict_history"][0]["evaluations"][0]
    assert "required_evidence" not in history_evaluation
    assert "evidence_required" not in history_evaluation

    fail_evaluation = cases["TC-REPORT-FAIL"]["evaluations"][0]
    assert fail_evaluation["required_evidence"] == [
        {"kind": "network", "label": "Network 抓包", "satisfied": False}
    ]
    assert fail_evaluation["evidence_required"] == 1
    assert fail_evaluation["evidence_satisfied"] == 0
    assert cases["TC-REPORT-FAIL"]["evidence_pack"]["missing_required"] == ["Network 抓包"]

    assert cases["TC-REPORT-ERROR"]["evaluations"] == []

    cv_case = cases["TC-REPORT-CV"]
    cv_evaluation = cv_case["evaluations"][0]
    assert cv_evaluation["required_evidence"] == [
        {"kind": "db_snapshot", "label": "DB 快照", "satisfied": False}
    ]
    assert cv_evaluation["evidence_required"] == 1
    assert cv_evaluation["evidence_satisfied"] == 0
    assert cv_case["evidence_pack"]["items"][0]["truncated"] is True

    blocked_evaluation = cases["TC-REPORT-BLOCKED"]["evaluations"][0]
    assert blocked_evaluation["required_evidence"] == [{"kind": "log", "label": "日志", "satisfied": True}]
    assert blocked_evaluation["evidence_required"] == 1
    assert blocked_evaluation["evidence_satisfied"] == 1

    pending_case = cases["TC-REPORT-PENDING"]
    assert pending_case["verdict"] is None
    assert pending_case["evaluations"] == []
    assert pending_case["evidence_pack"] is None


def test_report_junit_endpoints(api_client: TestClient, seeded_report: dict[str, str]) -> None:
    task_id = seeded_report["task_id"]
    run_id = seeded_report["run_id"]

    task_response = api_client.get(f"/api/tasks/{task_id}/report/junit")

    assert task_response.status_code == 200, task_response.text
    content_type = task_response.headers["content-type"].lower()
    assert content_type.startswith("application/xml")
    assert "charset=utf-8" in content_type
    assert task_response.headers["content-disposition"] == f'attachment; filename="traceproof-{task_id}.xml"'
    assert "&lt;¥169.20&gt; &amp; &quot;实付&quot;" in task_response.text
    assert "断言失败：期望 <¥169.20>" not in task_response.text

    root = ET.fromstring(task_response.text)
    assert root.tag == "testsuites"
    assert root.attrib == {
        "name": "TraceProof",
        "tests": "6",
        "failures": "1",
        "errors": "1",
        "skipped": "3",
        "time": "1.9",
    }
    suite = root.find("testsuite")
    assert suite is not None
    assert suite.attrib == {
        "name": f"{run_id} · demo",
        "tests": "6",
        "failures": "1",
        "errors": "1",
        "skipped": "3",
        "time": "1.9",
    }
    properties = {prop.attrib["name"]: prop.attrib["value"] for prop in suite.findall("properties/property")}
    assert properties == {
        "traceproof.run": run_id,
        "traceproof.pass": "1",
        "traceproof.fail": "1",
        "traceproof.error": "1",
        "traceproof.cannot_verify": "1",
        "traceproof.blocked": "1",
        "traceproof.flaky_tag": "1",
        "traceproof.effective_pass_rate": "0.2",
        "traceproof.assertion_evidence_rate": "0.6",
    }
    testcases = {case.attrib["name"]: case for case in suite.findall("testcase")}
    assert set(testcases) == {
        "TC-REPORT-PASS",
        "TC-REPORT-FAIL",
        "TC-REPORT-ERROR",
        "TC-REPORT-CV",
        "TC-REPORT-BLOCKED",
        "TC-REPORT-PENDING",
    }
    assert all(case.attrib["classname"] == "traceproof.demo" for case in testcases.values())

    passed = testcases["TC-REPORT-PASS"]
    assert passed.attrib["time"] == "1.2"
    flaky_properties = [
        {"name": prop.attrib["name"], "value": prop.attrib["value"]}
        for prop in passed.findall("properties/property")
    ]
    assert flaky_properties == [{"name": "traceproof.flaky", "value": "true"}]
    assert passed.find("failure") is None
    assert passed.find("error") is None
    assert passed.find("skipped") is None

    failed = testcases["TC-REPORT-FAIL"]
    failure = failed.find("failure")
    assert failure is not None
    assert failure.attrib["type"] == "AssertionFailed"
    assert failure.attrib["message"] == '断言失败：期望 <¥169.20> & "实付"'
    assert failure.text == '断言失败：期望 <¥169.20> & "实付"'

    errored = testcases["TC-REPORT-ERROR"]
    error = errored.find("error")
    assert error is not None
    assert error.attrib["type"] == "ExecutionError"
    assert error.attrib["message"] == '执行异常：<timeout> & "挂起"'
    assert error.text == '执行异常：<timeout> & "挂起"'

    assert testcases["TC-REPORT-CV"].find("skipped").attrib["message"] == (
        "cannot_verify · 证据不完整：缺 <DB> & 快照"
    )
    assert testcases["TC-REPORT-BLOCKED"].find("skipped").attrib["message"] == ("blocked · 依赖环境不可用")
    assert testcases["TC-REPORT-PENDING"].find("skipped").attrib["message"] == ("no_verdict · 尚未产生判定")

    run_response = api_client.get(f"/api/runs/{run_id}/report/junit")
    assert run_response.status_code == 200, run_response.text
    assert run_response.headers["content-disposition"] == f'attachment; filename="traceproof-{run_id}.xml"'
    assert run_response.text == task_response.text

    filtered_response = api_client.get(f"/api/tasks/{task_id}/report/junit", params={"run_id": run_id})
    assert filtered_response.status_code == 200, filtered_response.text
    assert filtered_response.text == task_response.text

    _assert_not_found(api_client.get("/api/runs/RUN-NOT-FOUND/report/junit"))
    _assert_not_found(api_client.get("/api/tasks/TASK-NOT-FOUND/report/junit"))
    _assert_not_found(
        api_client.get(f"/api/tasks/{task_id}/report/junit", params={"run_id": "RUN-NOT-FOUND"})
    )
