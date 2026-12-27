"""MS4 报告指标与 JUnit XML 纯函数单测。"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

import pytest

from traceproof.reporting import (
    annotate_evaluation,
    annotate_evaluations,
    assertion_evidence_requirements,
    build_junit_xml,
    effective_pass_rate,
    summarize_assertion_evidence,
)


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("ui_text", [("screenshot", "截图"), ("dom_snapshot", "DOM")]),
        ("ui_state", [("screenshot", "截图"), ("dom_snapshot", "DOM")]),
        ("network", [("network", "Network 抓包")]),
        ("api_json", [("network", "Network 抓包")]),
        ("db", [("db_snapshot", "DB 快照")]),
        ("log", [("log", "日志")]),
        ("visual", [("screenshot", "截图")]),
        ("unknown_kind", []),
        (None, []),
    ],
)
def test_assertion_evidence_requirements(kind: str | None, expected: list[tuple[str, str]]) -> None:
    assert assertion_evidence_requirements(kind) == [
        {"kind": item_kind, "label": label} for item_kind, label in expected
    ]


def test_annotate_evaluation_marks_truncated_and_missing_pack() -> None:
    evaluation = {"key": "eval-1", "kind": "ui_text", "status": "matched"}
    pack = {
        "items": [
            {"kind": "screenshot", "truncated": False, "required": True},
            {"kind": "dom_snapshot", "truncated": True, "required": True},
        ],
        "missing_required": [],
    }

    annotated = annotate_evaluation(evaluation, pack)

    assert annotated["required_evidence"] == [
        {"kind": "screenshot", "label": "截图", "satisfied": True},
        {"kind": "dom_snapshot", "label": "DOM", "satisfied": False},
    ]
    assert annotated["evidence_required"] == 2
    assert annotated["evidence_satisfied"] == 1
    assert "required_evidence" not in evaluation

    missing_pack = annotate_evaluation({"kind": "visual"}, None)
    assert missing_pack["required_evidence"] == [{"kind": "screenshot", "label": "截图", "satisfied": False}]
    assert missing_pack["evidence_required"] == 1
    assert missing_pack["evidence_satisfied"] == 0


def test_annotate_evaluation_satisfaction_rules() -> None:
    non_required_item = {
        "items": [{"kind": "screenshot", "truncated": False, "required": False}],
        "missing_required": [],
    }
    optional_annotated = annotate_evaluation({"kind": "visual"}, non_required_item)
    assert optional_annotated["required_evidence"][0]["satisfied"] is True

    for missing in ("network", "Network 抓包"):
        pack = {
            "items": [{"kind": "network", "truncated": False, "required": True}],
            "missing_required": [missing],
        }
        annotated = annotate_evaluation({"kind": "api_json"}, pack)
        assert annotated["required_evidence"] == [
            {"kind": "network", "label": "Network 抓包", "satisfied": False}
        ]
        assert annotated["evidence_satisfied"] == 0

    truncated_pack = {
        "items": [{"kind": "db_snapshot", "truncated": True, "required": True}],
        "missing_required": [],
    }
    assert annotate_evaluation({"kind": "db"}, truncated_pack)["evidence_satisfied"] == 0

    mixed_pack = {
        "items": [
            {"kind": "log", "truncated": True},
            {"kind": "log", "truncated": False},
        ],
        "missing_required": [],
    }
    assert annotate_evaluation({"kind": "log"}, mixed_pack)["evidence_satisfied"] == 1

    unknown = annotate_evaluation({"kind": "unknown_kind"}, non_required_item)
    assert unknown["required_evidence"] == []
    assert unknown["evidence_required"] == 0
    assert unknown["evidence_satisfied"] == 0


@pytest.mark.parametrize(
    ("by_outcome", "expected"),
    [
        (
            {"pass": 2, "fail": 1, "error": 1, "cannot_verify": 1, "blocked": 1},
            2 / 6,
        ),
        ({"pass": 0, "fail": 1, "error": 0, "cannot_verify": 0, "blocked": 0}, 0.0),
        ({"pass": 1, "fail": 1, "error": 0, "cannot_verify": 0, "blocked": 0}, 0.5),
        ({"pass": 1, "fail": 1, "unknown": 99}, 0.5),
        ({"pass": 0, "fail": 0, "error": 0, "cannot_verify": 0, "blocked": 0}, None),
        ({}, None),
        (None, None),
    ],
)
def test_effective_pass_rate(by_outcome: dict[str, int] | None, expected: float | None) -> None:
    rate = effective_pass_rate(by_outcome)
    if expected is None:
        assert rate is None
    else:
        assert rate == pytest.approx(expected)


def test_summarize_assertion_evidence() -> None:
    pack_full = {
        "items": [
            {"kind": "screenshot", "truncated": False},
            {"kind": "dom_snapshot", "truncated": False},
        ],
        "missing_required": [],
    }
    pack_partial = {
        "items": [{"kind": "log", "truncated": False}],
        "missing_required": ["DB 快照"],
    }
    evals = [
        annotate_evaluation({"kind": "ui_state"}, pack_full),
        annotate_evaluation({"kind": "db"}, pack_partial),
        {"kind": "log", "status": "matched"},
    ]

    summary = summarize_assertion_evidence(evals)

    assert summary["required"] == 3
    assert summary["satisfied"] == 2
    assert summary["rate"] == pytest.approx(2 / 3)
    assert summarize_assertion_evidence([]) == {"required": 0, "satisfied": 0, "rate": None}
    assert annotate_evaluations({"not": "a list"}, pack_full) == []


def _annotated(kind: str, pack: dict[str, Any] | None, status: str = "matched") -> dict[str, Any]:
    return annotate_evaluation({"key": f"eval-{kind}", "kind": kind, "status": status}, pack)


def _case(
    case_id: str,
    outcome: str | None,
    *,
    flaky: bool = False,
    summary: str = "",
    reasons: list[str] | None = None,
    labels: list[str] | None = None,
    duration_ms: int | None = 0,
    evaluations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    verdict = None
    if outcome is not None:
        verdict = {
            "id": f"VRD-{case_id}",
            "case_id": case_id,
            "outcome": outcome,
            "summary": summary,
            "reason_codes": reasons or [],
            "labels": labels or [],
        }
    return {
        "case_id": case_id,
        "flaky": flaky,
        "duration_ms": duration_ms,
        "verdict": verdict,
        "evaluations": evaluations or [],
    }


def _five_state_report() -> dict[str, Any]:
    ui_pack = {
        "items": [
            {"kind": "screenshot", "truncated": False, "required": True},
            {"kind": "dom_snapshot", "truncated": False, "required": False},
        ],
        "missing_required": [],
    }
    network_pack = {
        "items": [{"kind": "network", "truncated": False}],
        "missing_required": ["Network 抓包"],
    }
    db_pack = {
        "items": [{"kind": "db_snapshot", "truncated": True}],
        "missing_required": [],
    }
    log_pack = {
        "items": [{"kind": "log", "truncated": False}],
        "missing_required": [],
    }
    cases = [
        _case(
            "TC-PASS",
            "pass",
            flaky=True,
            labels=["flaky"],
            summary='通过 <ok> & "fine"',
            duration_ms=1200,
            evaluations=[_annotated("ui_text", ui_pack)],
        ),
        _case(
            "TC-FAIL",
            "fail",
            summary='断言失败：期望 <¥169.20> & "实付"',
            reasons=["assertion_mismatch"],
            duration_ms=500,
            evaluations=[_annotated("network", network_pack, "mismatched")],
        ),
        _case(
            "TC-ERROR",
            "error",
            summary='执行异常: <timeout> & "hang"',
            reasons=["script_error"],
            duration_ms=None,
        ),
        _case(
            "TC-CV",
            "cannot_verify",
            summary="证据不完整：<缺 DB> & 快照",
            reasons=["evidence_incomplete"],
            evaluations=[_annotated("db", db_pack, "unresolved")],
        ),
        _case(
            "TC-BLOCKED",
            "blocked",
            summary="依赖服务不可用",
            reasons=["env_unreachable"],
            evaluations=[_annotated("log", log_pack)],
        ),
    ]
    return {"runs": [{"run_id": "RUN-1", "env": "demo", "case_results": cases}]}


def test_build_junit_xml_five_states_counts_properties_and_escaping() -> None:
    report = _five_state_report()

    xml = build_junit_xml(report)
    root = ET.fromstring(xml)

    assert root.tag == "testsuites"
    assert root.attrib == {
        "name": "TraceProof",
        "tests": "5",
        "failures": "1",
        "errors": "1",
        "skipped": "2",
        "time": "1.7",
    }
    suite = root.find("testsuite")
    assert suite is not None
    assert suite.attrib == {
        "name": "RUN-1 · demo",
        "tests": "5",
        "failures": "1",
        "errors": "1",
        "skipped": "2",
        "time": "1.7",
    }
    props = {prop.attrib["name"]: prop.attrib["value"] for prop in suite.findall("properties/property")}
    assert props == {
        "traceproof.run": "RUN-1",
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
    assert set(testcases) == {"TC-PASS", "TC-FAIL", "TC-ERROR", "TC-CV", "TC-BLOCKED"}
    assert all(case.attrib["classname"] == "traceproof.demo" for case in testcases.values())

    passed = testcases["TC-PASS"]
    assert passed.attrib["time"] == "1.2"
    assert passed.find("properties/property").attrib == {
        "name": "traceproof.flaky",
        "value": "true",
    }
    assert passed.find("failure") is None
    assert passed.find("error") is None
    assert passed.find("skipped") is None

    failed = testcases["TC-FAIL"]
    assert failed.attrib["time"] == "0.5"
    failure = failed.find("failure")
    assert failure is not None
    assert failure.attrib["type"] == "AssertionFailed"
    assert failure.attrib["message"] == '断言失败：期望 <¥169.20> & "实付"'
    assert failure.text == '断言失败：期望 <¥169.20> & "实付"'

    errored = testcases["TC-ERROR"]
    assert errored.attrib["time"] == "0"
    error = errored.find("error")
    assert error is not None
    assert error.attrib["type"] == "ExecutionError"
    assert error.attrib["message"] == '执行异常: <timeout> & "hang"'
    assert error.text == '执行异常: <timeout> & "hang"'

    cannot_verify = testcases["TC-CV"]
    assert cannot_verify.find("skipped").attrib["message"] == ("cannot_verify · 证据不完整：<缺 DB> & 快照")
    assert testcases["TC-BLOCKED"].find("skipped").attrib["message"] == ("blocked · 依赖服务不可用")

    assert "&lt;¥169.20&gt; &amp; &quot;实付&quot;" in xml
    assert "断言失败：期望 <¥169.20>" not in xml


def test_build_junit_xml_missing_verdict_flaky_labels_and_run_filter() -> None:
    pending_run = {
        "run_id": "RUN-A",
        "env": "prod",
        "case_results": [_case("TC-PENDING", None)],
    }
    flaky_run = {
        "run_id": "RUN-B",
        "env": "staging",
        "case_results": [
            _case(
                "TC-LABEL-FLAKY",
                "pass",
                flaky=False,
                labels=["flaky"],
                evaluations=[{"kind": "unknown_kind"}],
            )
        ],
    }
    report = {"runs": [pending_run, flaky_run]}

    pending_root = ET.fromstring(build_junit_xml(report, run_id="RUN-A"))
    assert pending_root.attrib["tests"] == "1"
    assert pending_root.attrib["skipped"] == "1"
    pending_suite = pending_root.find("testsuite")
    assert pending_suite is not None
    assert pending_suite.attrib["name"] == "RUN-A · prod"
    pending_props = {
        prop.attrib["name"]: prop.attrib["value"] for prop in pending_suite.findall("properties/property")
    }
    assert pending_props["traceproof.pass"] == "0"
    assert pending_props["traceproof.effective_pass_rate"] == "null"
    assert pending_props["traceproof.assertion_evidence_rate"] == "null"
    pending_case = pending_suite.find("testcase")
    assert pending_case is not None
    assert pending_case.find("skipped").attrib["message"] == "no_verdict · 尚未产生判定"

    flaky_root = ET.fromstring(build_junit_xml(report, run_id="RUN-B"))
    flaky_suite = flaky_root.find("testsuite")
    assert flaky_suite is not None
    flaky_props = {
        prop.attrib["name"]: prop.attrib["value"] for prop in flaky_suite.findall("properties/property")
    }
    assert flaky_props["traceproof.flaky_tag"] == "1"
    assert flaky_props["traceproof.effective_pass_rate"] == "1"
    assert flaky_props["traceproof.assertion_evidence_rate"] == "null"
    flaky_case = flaky_suite.find("testcase")
    assert flaky_case is not None
    assert flaky_case.find("properties/property").attrib == {
        "name": "traceproof.flaky",
        "value": "true",
    }
    assert flaky_case.find("failure") is None
    assert flaky_case.find("skipped") is None

    empty_root = ET.fromstring(build_junit_xml(report, run_id="RUN-NOPE"))
    assert empty_root.attrib["tests"] == "0"
    assert empty_root.find("testsuite") is None


def test_build_junit_xml_reason_fallbacks_and_illegal_control_chars() -> None:
    cases = [
        _case("TC-FAIL", "fail", reasons=["assertion_a", "assertion_b"]),
        _case("TC-ERROR", "error"),
        _case("TC-CV", "cannot_verify"),
        _case("TC-BLOCKED", "blocked", reasons=["blocked_reason"]),
        _case("TC-UNKNOWN", "mystery", summary="bad\x00<msg>"),
    ]
    report = {"runs": [{"run_id": "RUN-R", "env": None, "case_results": cases}]}

    root = ET.fromstring(build_junit_xml(report))
    suite = root.find("testsuite")
    assert suite is not None
    assert suite.attrib["name"] == "RUN-R · unknown"
    testcases = {case.attrib["name"]: case for case in suite.findall("testcase")}
    assert all(case.attrib["classname"] == "traceproof.unknown" for case in testcases.values())
    assert testcases["TC-FAIL"].find("failure").attrib["message"] == "assertion_a, assertion_b"
    assert testcases["TC-ERROR"].find("error").attrib["message"] == "执行异常"
    assert testcases["TC-CV"].find("skipped").attrib["message"] == "cannot_verify · 无法验证"
    assert testcases["TC-BLOCKED"].find("skipped").attrib["message"] == "blocked · blocked_reason"
    assert testcases["TC-UNKNOWN"].find("skipped").attrib["message"] == "mystery · bad<msg>"
    assert suite.attrib["skipped"] == "3"
