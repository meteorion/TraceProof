"""沙箱 job 协议单元测试（MS5 T5-6）。

不启动 Docker：验证容器内 runner 的请求/响应序列化、stdout 解析、路径安全校验与
证据落盘 + ``evidence_dir`` 重映射。真实 Docker 容器链路由
``tests/integration/test_sandbox_production.py`` 覆盖。
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from traceproof_runner import CaseDefinition, CaseStep, ManifestEntry, sandbox_job
from traceproof_runner.batch import (
    AttemptResult,
    CaseExecutionResult,
    RunExecutionResult,
)
from traceproof_runner.sandbox_job import (
    DEFAULT_CONTAINER_OUT_DIR,
    SANDBOX_JOB_PROTOCOL,
    SandboxJobError,
    SandboxJobOutput,
    build_cases_job_payload,
    build_manifest_job_payload,
    materialize_job_output,
    parse_job_output,
    run_job_payload,
)


def _case(case_id: str = "TC-JOB-01") -> CaseDefinition:
    return CaseDefinition(
        case_id=case_id,
        title=f"用例 {case_id}",
        steps=(CaseStep(key="s1", action="goto", target="/login"),),
        assertions=(),
        case_version=1,
        env="demo",
    )


def _run_result(
    evidence_dir: str = f"{DEFAULT_CONTAINER_OUT_DIR}/001_TC-JOB-01_v1/attempt-1",
) -> RunExecutionResult:
    attempt = AttemptResult(
        attempt_no=1,
        trigger="initial",
        status="completed",
        outcome="pass",
        transient_error=False,
        error_code=None,
        duration_ms=12,
        started_at="2026-12-27T00:00:00Z",
        ended_at="2026-12-27T00:00:01Z",
        evidence_dir=evidence_dir,
        raw_result={"status": "completed", "case_id": "TC-JOB-01", "attempt": 1},
    )
    execution = CaseExecutionResult(
        case_id="TC-JOB-01",
        case_version=1,
        status="pass",
        attempts=[attempt],
        priority="p0",
        duration_ms=12,
        final_attempt_no=1,
    )
    return RunExecutionResult(
        status="completed",
        env="demo",
        parallel=2,
        case_timeout_s=30.0,
        max_retries=1,
        duration_ms=20,
        case_executions=[execution],
        manifest_id="MAN-1",
        run_id="RUN-1",
    )


def test_manifest_job_roundtrip_and_materialize(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    collected: dict[str, bytes] = {}

    async def fake_execute_manifest(entries: Any, cases: Any, **kwargs: Any) -> RunExecutionResult:
        seen["entries"] = entries
        seen["cases"] = cases
        seen["kwargs"] = kwargs
        assert kwargs["out_dir"] == Path(DEFAULT_CONTAINER_OUT_DIR)
        collected["001_TC-JOB-01_v1/attempt-1/raw_result.json"] = json.dumps(
            {"status": "completed", "case_id": "TC-JOB-01"}
        ).encode("utf-8")
        collected["001_TC-JOB-01_v1/attempt-1/screenshot.png"] = b"\x89PNG\r\n\x1a\nfake"
        return _run_result()

    monkeypatch.setattr(sandbox_job, "execute_manifest", fake_execute_manifest)
    monkeypatch.setattr(sandbox_job, "collect_evidence_files", lambda root: dict(collected))
    payload = build_manifest_job_payload(
        entries=[ManifestEntry("TC-JOB-01", 1, "p0")],
        cases=[_case()],
        base_url="http://demo-sut:8790",
        out_dir=DEFAULT_CONTAINER_OUT_DIR,
        env="demo",
        parallel=2,
        case_timeout_s=30.0,
        max_retries=1,
        run_id="RUN-1",
        manifest_id="MAN-1",
        missing_case_policy="record",
    )
    assert payload["protocol"] == SANDBOX_JOB_PROTOCOL
    assert payload["entries"] == [{"case_id": "TC-JOB-01", "case_version": 1, "priority": "p0"}]
    assert payload["cases"][0]["case_id"] == "TC-JOB-01"

    response = run_job_payload(payload)
    assert response["protocol"] == SANDBOX_JOB_PROTOCOL
    assert response["mode"] == "manifest"
    assert response["out_dir"] == DEFAULT_CONTAINER_OUT_DIR
    assert set(response["files"]) == {
        "001_TC-JOB-01_v1/attempt-1/raw_result.json",
        "001_TC-JOB-01_v1/attempt-1/screenshot.png",
    }
    assert base64.b64decode(response["files"]["001_TC-JOB-01_v1/attempt-1/screenshot.png"]) == (
        b"\x89PNG\r\n\x1a\nfake"
    )
    assert response["run_result"]["run_id"] == "RUN-1"
    assert seen["kwargs"]["out_dir"] == Path(DEFAULT_CONTAINER_OUT_DIR)
    assert seen["kwargs"]["missing_case_policy"] == "record"

    stdout = "some runner log line\n" + json.dumps(response, ensure_ascii=False) + "\n"
    parsed = parse_job_output(stdout)
    assert parsed.mode == "manifest"
    assert parsed.container_out_dir == DEFAULT_CONTAINER_OUT_DIR
    assert parsed.run_result is not None
    assert parsed.raw_results is None
    assert parsed.run_result.case_executions[0].attempts[0].evidence_dir == (
        f"{DEFAULT_CONTAINER_OUT_DIR}/001_TC-JOB-01_v1/attempt-1"
    )

    local_root = tmp_path / "local-out"
    materialized = materialize_job_output(parsed, local_root)
    assert materialized.local_root == local_root
    assert materialized.files == (
        "001_TC-JOB-01_v1/attempt-1/raw_result.json",
        "001_TC-JOB-01_v1/attempt-1/screenshot.png",
    )
    mapped = materialized.run_result.case_executions[0].attempts[0].evidence_dir
    assert mapped == str(local_root / "001_TC-JOB-01_v1" / "attempt-1")
    assert (
        (local_root / "001_TC-JOB-01_v1" / "attempt-1" / "screenshot.png").read_bytes().startswith(b"\x89PNG")
    )
    assert json.loads(
        (local_root / "001_TC-JOB-01_v1" / "attempt-1" / "raw_result.json").read_text(encoding="utf-8")
    ) == {"status": "completed", "case_id": "TC-JOB-01"}


def test_cases_job_roundtrip_materializes_raw_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    collected: dict[str, bytes] = {}

    async def fake_run_cases(cases: Any, **kwargs: Any) -> list[dict[str, Any]]:
        assert kwargs["out_dir"] == Path(DEFAULT_CONTAINER_OUT_DIR)
        collected["TC-JOB-09/dom.html"] = b"<html>ok</html>"
        return [{"case_id": "TC-JOB-09", "status": "completed", "attempt": kwargs["attempt"]}]

    monkeypatch.setattr(sandbox_job, "run_cases", fake_run_cases)
    monkeypatch.setattr(sandbox_job, "collect_evidence_files", lambda root: dict(collected))
    payload = build_cases_job_payload(
        cases=[_case("TC-JOB-09")],
        base_url="http://demo-sut:8790",
        out_dir=DEFAULT_CONTAINER_OUT_DIR,
        env="demo",
        attempt=2,
        run_id="RUN-2",
    )
    response = run_job_payload(payload)
    assert response["mode"] == "cases"
    assert response["run_result"] is None
    assert response["raw_results"] == [{"case_id": "TC-JOB-09", "status": "completed", "attempt": 2}]
    parsed = parse_job_output(json.dumps(response))
    assert parsed.run_result is None
    assert parsed.raw_results == ({"case_id": "TC-JOB-09", "status": "completed", "attempt": 2},)
    materialized = materialize_job_output(parsed, tmp_path / "out")
    assert materialized.run_result is None
    assert materialized.raw_results == ({"case_id": "TC-JOB-09", "status": "completed", "attempt": 2},)
    assert (tmp_path / "out" / "TC-JOB-09" / "dom.html").read_text(encoding="utf-8") == "<html>ok</html>"


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda p: p.update({"protocol": "other"}), "不支持的 job 协议"),
        (lambda p: p.update({"mode": "unknown"}), "不支持的 job.mode"),
        (lambda p: p.update({"out_dir": "relative/path"}), "绝对路径"),
        (lambda p: p.update({"out_dir": "/tmp/../etc"}), "不得包含"),
        (lambda p: p.update({"base_url": ""}), "base_url"),
        (lambda p: p.update({"cases": []}), "cases"),
        (lambda p: p.update({"parallel": 0}), "parallel"),
        (lambda p: p.update({"case_timeout_s": 0}), "case_timeout_s"),
        (lambda p: p.update({"max_retries": -1}), "max_retries"),
        (lambda p: p.update({"missing_case_policy": "ignore"}), "missing_case_policy"),
        (lambda p: p.update({"entries": []}), "entries"),
    ],
)
def test_run_job_payload_rejects_invalid_job(tmp_path: Path, mutate: Any, match: str) -> None:
    payload = build_manifest_job_payload(
        entries=[ManifestEntry("TC-JOB-01", 1)],
        cases=[_case()],
        base_url="http://demo-sut:8790",
        out_dir=DEFAULT_CONTAINER_OUT_DIR,
    )
    mutate(payload)
    with pytest.raises(SandboxJobError, match=match):
        run_job_payload(payload)


def test_parse_job_output_rejects_missing_or_malformed_envelope() -> None:
    with pytest.raises(SandboxJobError, match="缺少 job 协议 JSON"):
        parse_job_output("no json here\n")
    with pytest.raises(SandboxJobError, match="mode 非法"):
        parse_job_output(json.dumps({"protocol": SANDBOX_JOB_PROTOCOL, "mode": "x"}))
    invalid_b64 = {
        "protocol": SANDBOX_JOB_PROTOCOL,
        "mode": "manifest",
        "out_dir": DEFAULT_CONTAINER_OUT_DIR,
        "files": {"a.txt": "not base64!!"},
        "run_result": _run_result().to_dict(),
    }
    with pytest.raises(SandboxJobError, match="base64 非法"):
        parse_job_output(json.dumps(invalid_b64))


@pytest.mark.parametrize(
    "bad_key",
    ["../evil.txt", "/etc/passwd", "a\\b.txt", "", "a//b.txt", "./a.txt"],
)
def test_parse_job_output_rejects_unsafe_relative_paths(bad_key: str) -> None:
    envelope = {
        "protocol": SANDBOX_JOB_PROTOCOL,
        "mode": "cases",
        "out_dir": DEFAULT_CONTAINER_OUT_DIR,
        "files": {bad_key: base64.b64encode(b"x").decode("ascii")},
        "raw_results": [],
    }
    with pytest.raises(SandboxJobError, match="相对路径非法"):
        parse_job_output(json.dumps(envelope))


def test_materialize_rejects_evidence_dir_outside_container_out_dir(tmp_path: Path) -> None:
    output = SandboxJobOutput(
        mode="manifest",
        container_out_dir=DEFAULT_CONTAINER_OUT_DIR,
        run_result=_run_result("/etc/TC-JOB-01_v1/attempt-1"),
        raw_results=None,
        files={},
    )
    with pytest.raises(SandboxJobError, match="不在容器 out_dir"):
        materialize_job_output(output, tmp_path)


def test_sandbox_job_module_cli_reports_errors_on_stderr_with_nonzero_exit() -> None:
    env = {**os.environ, "PYTHONUTF8": "1"}
    proc = subprocess.run(
        [sys.executable, "-m", "traceproof_runner.sandbox_job"],
        input=json.dumps({"protocol": "bad"}).encode("utf-8"),
        capture_output=True,
        timeout=60,
        env=env,
    )
    assert proc.returncode == 2
    assert b"SandboxJobError" in proc.stderr
    empty = subprocess.run(
        [sys.executable, "-m", "traceproof_runner.sandbox_job"],
        input=b"",
        capture_output=True,
        timeout=60,
        env=env,
    )
    assert empty.returncode == 2
    assert "stdin 为空" in empty.stderr.decode("utf-8")
