"""MS5 T5-6 生产执行链真实 Docker 沙箱集成测试。

链路：创建用例与集合 → ``POST /api/runs`` → 启动任务 → 内嵌 worker 经
``RegressionExecutor`` + ``SandboxRunner``（``runner.allow_real_env=true``）
执行真实 Docker 沙箱 job → 容器内 Playwright 执行并回传证据 → 宿主落盘、判定与报告。

不使用 mock 替代 Docker；Docker 不可用时明确失败。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from traceproof.api.app import create_app

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
DEMO_SUT_ENTRY = REPO_ROOT / "examples" / "demo-sut" / "server.py"
IMAGE_TAG = "traceproof-runner:local"
CASE_ID = "TC-SANDBOX-PROD"


# ------------------------------------------------------------------ Docker / demo SUT


def _docker(*args: str, timeout_s: float = 60.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        check=False,
    )


def _docker_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        completed = _docker("version", "--format", "{{.Server.Version}}", timeout_s=10.0)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


@pytest.fixture(scope="module", autouse=True)
def _require_docker() -> None:
    """Docker 不可用时明确失败，绝不静默 skip；本文件是真实 Docker 集成测试，不使用 mock。"""
    if not _docker_ready():
        pytest.fail(
            "需要可用的 Docker 引擎（本文件是真实 Docker 集成测试，不使用 mock，也不允许 skip）；"
            "请先启动 Docker 后再运行。"
        )


@pytest.fixture(scope="module")
def docker_demo_sut() -> Iterator[SimpleNamespace]:
    """在宿主 0.0.0.0 上随机端口启动 demo SUT，并读取真实沙箱镜像 digest。"""
    inspect = _docker("image", "inspect", "--format", "{{.Id}}", IMAGE_TAG, timeout_s=30.0)
    if inspect.returncode != 0:
        pytest.fail(
            f"缺少沙箱镜像 {IMAGE_TAG}；请先执行 "
            f"docker build -f docker/runner.Dockerfile -t {IMAGE_TAG} .；"
            f"详情：{inspect.stderr.strip()}"
        )
    image_digest = inspect.stdout.strip()

    proc = subprocess.Popen(
        [sys.executable, str(DEMO_SUT_ENTRY), "--host", "0.0.0.0", "--port", "0"],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.stdout is not None
    try:
        line = proc.stdout.readline()
        match = re.search(r"http://[^:]+:(\d+)", line)
        if not match:
            proc.terminate()
            _, err = proc.communicate(timeout=10)
            pytest.fail(f"demo SUT 启动失败：stdout={line!r} stderr={err!r}")
        port = int(match.group(1))
        deadline = time.monotonic() + 10.0
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as resp:
                    if resp.status == 200:
                        break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        yield SimpleNamespace(port=port, image_digest=image_digest)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


# ------------------------------------------------------------------ API 客户端 / 用例构造


def _set_defects(base_url: str, enabled: list[str]) -> None:
    request = urllib.request.Request(
        f"{base_url}/__demo/defects",
        data=json.dumps({"enabled": enabled}).encode("utf-8"),
        method="PUT",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200


def _reset_demo(base_url: str) -> None:
    request = urllib.request.Request(
        f"{base_url}/__demo/reset",
        data=b"{}",
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200


@contextmanager
def _sandbox_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base_url: str) -> Iterator[TestClient]:
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(tmp_path / "runs.db"))
    monkeypatch.setenv("TRACEPROOF_EVIDENCE__ROOT", str(tmp_path / "evidence"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__DEMO_BASE_URL", base_url)
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASES_DIR", str(tmp_path / "cases"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASE_TIMEOUT_S", "90")
    monkeypatch.setenv("TRACEPROOF_RUNNER__ALLOW_REAL_ENV", "true")
    monkeypatch.setenv("TRACEPROOF_SANDBOX__EGRESS_ALLOWLIST", "demo-sut,127.0.0.1")
    monkeypatch.delenv("TRACEPROOF_SANDBOX__ENABLED", raising=False)
    monkeypatch.setenv("TRACEPROOF_EXECUTOR", "auto")
    monkeypatch.setenv("TRACEPROOF_WORKER_LEASE_TTL_S", "10")
    with TestClient(create_app()) as client:
        yield client


def _wait(predicate: Any, description: str, timeout: float = 240.0) -> Any:
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(0.1)
    pytest.fail(f"{description} 未在 {timeout}s 内满足；最后结果：{last!r}")


def _wait_run(client: TestClient, run_id: str, statuses: set[str]) -> dict[str, Any]:
    def _probe() -> dict[str, Any] | None:
        response = client.get(f"/api/runs/{run_id}")
        assert response.status_code == 200, response.text
        body = response.json()
        return body if body["status"] in statuses else None

    return _wait(_probe, f"Run {run_id} 进入 {sorted(statuses)}")


def _wait_task(client: TestClient, task_id: str, statuses: set[str]) -> dict[str, Any]:
    def _probe() -> dict[str, Any] | None:
        response = client.get(f"/api/tasks/{task_id}")
        assert response.status_code == 200, response.text
        detail = response.json()
        return detail if detail["task"]["status"] in statuses else None

    return _wait(_probe, f"任务 {task_id} 进入 {sorted(statuses)}")


def _demo_spec(case_id: str) -> dict[str, Any]:
    """可编译为 Runner 用例并在 demo SUT 上执行的 CaseSpec（结算主路径）。"""
    basis = {"basis": "human_confirmed", "confirmed_by": "tester"}
    return {
        "case_id": case_id,
        "version": 1,
        "status": "draft",
        "title": f"沙箱生产链路 {case_id}",
        "priority": "P1",
        "scenario_type": "normal",
        "authority": "L1",
        "origin": {"source_type": "manual", "source_id": "t5-6-test", "note": "沙箱生产链集成测试"},
        "tags": ["sandbox-production"],
        "data": {"account": "buyer@demo.local", "coupon": "CUT30"},
        "steps": [
            {"key": "s1", "action": "goto", "target": "/login"},
            {"key": "s2", "action": "click", "target": "[data-testid='quick-buyer']"},
            {"key": "s3", "action": "wait_selector", "target": "[data-testid='cart-subtotal']"},
            {"key": "s4", "action": "click", "target": "[data-testid='go-checkout']"},
            {"key": "s5", "action": "wait_selector", "target": "[data-testid='payable-amount']"},
            {"key": "s6", "action": "click", "target": "[data-testid='coupon-chip-CUT30']"},
            {"key": "s7", "action": "check", "target": "[data-testid='member-discount']"},
            {
                "key": "s8",
                "action": "wait_text",
                "target": "[data-testid='member-off']",
                "input": {"contains": "-¥"},
            },
            {
                "key": "s9",
                "action": "checkpoint",
                "target": "[data-testid='payable-amount']",
                "input": {"name": "结算页实付金额", "selector": "[data-testid='payable-amount']"},
            },
            {"key": "s10", "action": "click", "target": "[data-testid='submit-order']"},
            {"key": "s11", "action": "wait_selector", "target": "[data-testid='order-id']"},
            {
                "key": "s12",
                "action": "checkpoint",
                "target": "[data-testid='order-payable']",
                "input": {"name": "订单页应付金额", "selector": "[data-testid='order-payable']"},
            },
        ],
        "assertions": [
            {
                "key": "a1",
                "kind": "ui_text",
                "target": "[data-testid='payable-amount']",
                "step_key": "s8",
                "comparator": "eq",
                "expected": "¥169.20",
                **basis,
            },
            {
                "key": "a2",
                "kind": "ui_text",
                "target": "[data-testid='order-payable']",
                "step_key": "s11",
                "comparator": "eq",
                "expected": "¥169.20",
                **basis,
            },
        ],
        "created_at": "2026-12-26T00:00:00Z",
        "created_by": "tester",
    }


def _create_active_case(client: TestClient, case_id: str) -> None:
    created = client.post(
        "/api/cases",
        json={"project_id": "demo", "spec": _demo_spec(case_id), "actor": "alice"},
    )
    assert created.status_code == 201, created.text
    for to_status in ("reviewed", "active"):
        response = client.post(
            f"/api/cases/{case_id}/transitions",
            json={"to_status": to_status, "actor": "local"},
        )
        assert response.status_code == 200, response.text


def _create_static_set(client: TestClient, set_id: str, case_id: str) -> None:
    payload = {
        "id": set_id,
        "name": f"集合 {set_id}",
        "project_id": "demo",
        "kind": "static",
        "refs": [{"case_id": case_id}],
    }
    response = client.post("/api/sets", json=payload)
    assert response.status_code == 201, response.text


# ------------------------------------------------------------------ 生产链路真实沙箱


def test_production_real_env_runs_in_sandbox_and_persists_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    docker_demo_sut: SimpleNamespace,
) -> None:
    base_url = f"http://127.0.0.1:{docker_demo_sut.port}"
    _set_defects(base_url, [])
    _reset_demo(base_url)

    with _sandbox_client(tmp_path, monkeypatch, base_url) as client:
        response = client.post("/api/projects", json={"id": "demo", "name": "Demo Project"})
        assert response.status_code == 201, response.text
        _create_active_case(client, CASE_ID)
        _create_static_set(client, "sandbox-set", CASE_ID)

        created = client.post("/api/runs", json={"set_id": "sandbox-set", "env": "demo"})
        assert created.status_code == 202, created.text
        payload = created.json()
        run_id = payload["run_id"]
        task_id = payload["task_id"]
        assert payload["status"] == "queued"

        started = client.post(f"/api/tasks/{task_id}/start")
        assert started.status_code == 202, started.text

        done = _wait_run(client, run_id, {"completed", "failed"})
        assert done["status"] == "completed", done
        assert done["summary"] == {
            "total": 1,
            "passed": 1,
            "failed": 0,
            "error": 0,
            "blocked": 0,
            "cannot_verify": 0,
            "verdicts": {"pass": 1, "fail": 0, "error": 0, "blocked": 0, "cannot_verify": 0},
            "verdict": "pass",
        }
        case = done["case_executions"][0]
        assert case["status"] == "passed"
        assert len(case["attempts"]) == 1
        attempt = case["attempts"][0]
        assert attempt["evidence_pack_id"].startswith("EP-")

        task_detail = _wait_task(client, task_id, {"waiting_human", "succeeded"})
        completed_events = [
            event
            for event in task_detail["events"]
            if event.get("type") == "run.completed" and event.get("run_id") == run_id
        ]
        assert len(completed_events) == 1
        sandbox = completed_events[0]["payload"].get("sandbox")
        assert isinstance(sandbox, dict), completed_events[0]
        assert sandbox["enabled"] is True
        assert sandbox["job_protocol"] == "traceproof_sandbox_job.v1"
        assert sandbox["image"] == IMAGE_TAG
        assert sandbox["image_digest"] == docker_demo_sut.image_digest
        assert re.fullmatch(r"[0-9a-f]{64}", sandbox["container_id"])
        assert re.fullmatch(r"[0-9a-f]{64}", sandbox["proxy_container_id"])
        assert sandbox["container_id"] != sandbox["proxy_container_id"]
        assert sandbox["exit_code"] == 0
        assert sandbox["timed_out"] is False
        assert sandbox["target_url"] == base_url
        assert "127.0.0.1" in sandbox["allowed_hosts"]
        print(
            "sandbox audit: "
            f"image={sandbox['image']} digest={sandbox['image_digest']} "
            f"container_id={sandbox['container_id']} sandbox_id={sandbox['sandbox_id']} "
            f"container_name={sandbox['container_name']} proxy_container_id={sandbox['proxy_container_id']}"
        )

        report = task_detail.get("report")
        if report is None:
            report_response = client.get(f"/api/tasks/{task_id}/report")
            assert report_response.status_code == 200, report_response.text
            report = report_response.json()
        entry = next(item for item in report["runs"] if item["run_id"] == run_id)
        assert entry["verdict"]["outcome"] == "pass"
        pack = entry["evidence_pack"]
        assert pack["completeness"] == 1.0
        assert pack["missing_required"] == []
        items = pack["items"]
        kinds = {item["kind"] for item in items}
        assert {"screenshot", "dom_snapshot", "network", "trace"} <= kinds

        evidence_root = tmp_path / "evidence"
        blobs: dict[str, bytes] = {}
        for item in items:
            blob_path = evidence_root / item["sha256"]
            assert blob_path.is_file(), item
            data = blob_path.read_bytes()
            assert len(data) == item["size_bytes"] > 0
            blobs[item["kind"]] = data
        assert blobs["screenshot"].startswith(b"\x89PNG\r\n\x1a\n")
        assert blobs["trace"].startswith(b"PK")

        run_report = client.get(f"/api/runs/{run_id}/report")
        assert run_report.status_code == 200, run_report.text
        assert run_report.json()["focus_run_id"] == run_id
