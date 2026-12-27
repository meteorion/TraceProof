"""运行 API / 回归任务编排集成测试（T4-8 / G4-5b，MS4 Wave 4.2）。

链路：创建用例与集合 → ``POST /api/runs`` 生成/重放清单并入队 → 启动任务 →
内嵌 worker 调用 T4-4 ``execute_manifest``（真实 Runner + demo SUT）→
写回 ``case_execution / attempt / evidence_pack / verdict`` → ``GET /api/runs/{id}``
与 MS2 报告聚合。全部走临时 DB / 证据目录，不写共享 ``data/``。
"""

from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from traceproof.api.app import create_app

pytestmark = pytest.mark.integration

PASS_CASE = "TC-RUN-PASS"
FAIL_CASE = "TC-RUN-FAIL"
SUMMARY_KEYS = {"total", "passed", "failed", "error", "blocked", "cannot_verify"}


# ------------------------------------------------------------------ 演示 SUT / 客户端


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
def _client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base_url: str) -> Iterator[TestClient]:
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(tmp_path / "runs.db"))
    monkeypatch.setenv("TRACEPROOF_EVIDENCE__ROOT", str(tmp_path / "evidence"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__DEMO_BASE_URL", base_url)
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASES_DIR", str(tmp_path / "cases"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASE_TIMEOUT_S", "90")
    monkeypatch.setenv("TRACEPROOF_EXECUTOR", "auto")
    monkeypatch.setenv("TRACEPROOF_WORKER_LEASE_TTL_S", "10")
    with TestClient(create_app()) as client:
        yield client


def _wait(predicate: Any, description: str, timeout: float = 120.0) -> Any:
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


def _assert_error(response: Any, status_code: int, code: str | tuple[str, ...]) -> dict[str, Any]:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert "error" in body, body
    error = body["error"]
    allowed = (code,) if isinstance(code, str) else code
    assert error["code"] in allowed, error
    assert error["message"]
    return error


# ------------------------------------------------------------------ 用例 / 集合构造


def _demo_spec(case_id: str, *, version: int = 1, expected: str = "¥169.20") -> dict[str, Any]:
    """可编译为 Runner 用例并在 demo SUT 上执行的 CaseSpec（结算主路径）。"""

    basis = {"basis": "human_confirmed", "confirmed_by": "tester"}
    return {
        "case_id": case_id,
        "version": version,
        "status": "draft",
        "title": f"结算主路径 {case_id}",
        "priority": "P1",
        "scenario_type": "normal",
        "authority": "L1",
        "origin": {"source_type": "manual", "source_id": "t4-8-test", "note": "运行 API 集成测试"},
        "tags": ["run-api"],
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
                "expected": expected,
                **basis,
            },
            {
                "key": "a2",
                "kind": "ui_text",
                "target": "[data-testid='order-payable']",
                "step_key": "s11",
                "comparator": "eq",
                "expected": expected,
                **basis,
            },
        ],
        "created_at": "2026-12-26T00:00:00Z",
        "created_by": "tester",
    }


def _setup_project(client: TestClient) -> None:
    response = client.post("/api/projects", json={"id": "demo", "name": "Demo Project"})
    assert response.status_code == 201, response.text


def _transition(client: TestClient, case_id: str, to_status: str) -> None:
    response = client.post(
        f"/api/cases/{case_id}/transitions",
        json={"to_status": to_status, "actor": "local"},
    )
    assert response.status_code == 200, response.text


def _create_active_case(client: TestClient, case_id: str, *, expected: str = "¥169.20") -> None:
    created = client.post(
        "/api/cases",
        json={"project_id": "demo", "spec": _demo_spec(case_id, expected=expected), "actor": "alice"},
    )
    assert created.status_code == 201, created.text
    _transition(client, case_id, "reviewed")
    _transition(client, case_id, "active")


def _create_static_set(client: TestClient, set_id: str, *case_ids: str) -> None:
    payload = {
        "id": set_id,
        "name": f"集合 {set_id}",
        "project_id": "demo",
        "kind": "static",
        "refs": [{"case_id": case_id} for case_id in case_ids],
    }
    response = client.post("/api/sets", json=payload)
    assert response.status_code == 201, response.text


# ------------------------------------------------------------------ 场景 1：按集运行 + 写回 + 报告


def test_run_from_set_executes_and_writes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, PASS_CASE)
        _create_static_set(client, "run-set", PASS_CASE)

        created = client.post("/api/runs", json={"set_id": "run-set", "env": "demo"})
        assert created.status_code == 202, created.text
        payload = created.json()
        assert payload["status"] == "queued"
        assert payload["run_id"].startswith("RUN-")
        assert payload["manifest_id"].startswith("MAN-")
        assert payload["task_id"].startswith("TASK-")
        assert payload["created_at"].endswith("Z")
        run_id = payload["run_id"]
        task_id = payload["task_id"]

        manifest = client.get(f"/api/manifests/{payload['manifest_id']}")
        assert manifest.status_code == 200, manifest.text
        manifest_body = manifest.json()
        assert manifest_body["mode"] == "set"
        assert manifest_body["entries"] == [{"case_id": PASS_CASE, "case_version": 1, "priority": "P1"}]

        queued = client.get(f"/api/runs/{run_id}")
        assert queued.status_code == 200, queued.text
        queued_body = queued.json()
        assert queued_body["status"] == "queued"
        assert queued_body["task_id"] == task_id
        assert queued_body["manifest_id"] == payload["manifest_id"]
        assert queued_body["env"] == "demo"
        assert set(queued_body) >= {
            "run_id",
            "task_id",
            "manifest_id",
            "env",
            "status",
            "summary",
            "cost_usd",
            "created_at",
            "started_at",
            "ended_at",
            "case_executions",
        }
        assert queued_body["summary"] == {
            "total": 1,
            "passed": 0,
            "failed": 0,
            "error": 0,
            "blocked": 0,
            "cannot_verify": 0,
        }
        pending = queued_body["case_executions"]
        assert len(pending) == 1
        assert pending[0]["case_id"] == PASS_CASE
        assert pending[0]["case_version"] == 1
        assert pending[0]["status"] == "pending"
        assert pending[0]["flaky"] is False
        assert pending[0]["attempts"] == []
        assert pending[0]["verdict_id"] is None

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
        }
        assert done["started_at"] and done["ended_at"]
        assert set(done["summary"]) == SUMMARY_KEYS

        case = done["case_executions"][0]
        assert case["status"] == "pass"
        assert case["flaky"] is False
        assert case["verdict_id"] and case["verdict_id"].startswith("VRD-")
        assert len(case["attempts"]) == 1
        attempt = case["attempts"][0]
        assert attempt["attempt_no"] == 1
        assert attempt["trigger"] == "initial"
        assert attempt["status"] == "completed"
        assert attempt["transient_error"] is False
        assert attempt["evidence_pack_id"] and attempt["evidence_pack_id"].startswith("EP-")
        assert attempt["started_at"] and attempt["ended_at"]

        task_detail = _wait_task(client, task_id, {"waiting_human", "succeeded"})
        report = task_detail.get("report")
        if report is None:
            report_response = client.get(f"/api/tasks/{task_id}/report")
            assert report_response.status_code == 200, report_response.text
            report = report_response.json()
        run_entries = [run for run in report["runs"] if run["run_id"] == run_id]
        assert len(run_entries) == 1
        entry = run_entries[0]
        assert entry["verdict"]["outcome"] == "pass"
        assert entry["verdict"]["id"] == case["verdict_id"]
        assert entry["manifest_id"] == payload["manifest_id"]
        assert entry["evidence_pack"]["items"]
        assert entry["cost_usd"] == done["cost_usd"]

        run_report = client.get(f"/api/runs/{run_id}/report")
        assert run_report.status_code == 200, run_report.text
        assert run_report.json()["focus_run_id"] == run_id


# ------------------------------------------------------------------ 场景 2：历史清单重放钉版本


def test_replay_manifest_pins_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, PASS_CASE)

        first = client.post("/api/runs", json={"case_ids": [PASS_CASE], "env": "demo"})
        assert first.status_code == 202, first.text
        first_manifest_id = first.json()["manifest_id"]
        original_manifest = client.get(f"/api/manifests/{first_manifest_id}").json()
        assert original_manifest["mode"] == "cases"
        assert original_manifest["entries"][0]["case_version"] == 1

        appended = client.post(
            f"/api/cases/{PASS_CASE}/versions",
            json={"spec": _demo_spec(PASS_CASE, version=2), "actor": "bob"},
        )
        assert appended.status_code == 201, appended.text
        _transition(client, PASS_CASE, "reviewed")
        _transition(client, PASS_CASE, "active")
        current = client.get(f"/api/cases/{PASS_CASE}").json()
        assert current["case"]["current_version"] == 2

        replayed = client.post("/api/runs", json={"manifest_id": first_manifest_id, "env": "demo"})
        assert replayed.status_code == 202, replayed.text
        replay_body = replayed.json()
        assert replay_body["manifest_id"] != first_manifest_id
        replay_manifest = client.get(f"/api/manifests/{replay_body['manifest_id']}")
        assert replay_manifest.status_code == 200, replay_manifest.text
        replay = replay_manifest.json()
        assert replay["mode"] == "replay"
        assert replay["entries"] == original_manifest["entries"]
        assert replay["hash"] == original_manifest["hash"]
        assert replay["env"] == original_manifest["env"]
        assert replay["set_id"] == original_manifest["set_id"]

        original_after = client.get(f"/api/manifests/{first_manifest_id}").json()
        assert original_after["entries"] == original_manifest["entries"]
        assert original_after["hash"] == original_manifest["hash"]


# ------------------------------------------------------------------ 场景 3：入参 / env / 任务状态校验


def test_run_request_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str) -> None:
    _set_defects(demo_sut_url, [])
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, PASS_CASE)

        _assert_error(client.post("/api/runs", json={"env": "demo"}), 422, "validation_error")
        _assert_error(client.post("/api/runs", json={"case_ids": [PASS_CASE]}), 422, "validation_error")
        _assert_error(
            client.post(
                "/api/runs",
                json={"env": "demo", "set_id": "run-set", "case_ids": [PASS_CASE]},
            ),
            422,
            "validation_error",
        )
        _assert_error(
            client.post(
                "/api/runs",
                json={"env": "demo", "set_id": "run-set", "manifest_id": "MAN-261226-001"},
            ),
            422,
            "validation_error",
        )
        bad_env = _assert_error(
            client.post("/api/runs", json={"env": "production", "case_ids": [PASS_CASE]}),
            422,
            "validation_error",
        )
        assert bad_env["details"]["field"] == "env"
        assert bad_env["details"]["allowed"] == ["demo"]

        _assert_error(
            client.post("/api/runs", json={"env": "demo", "manifest_id": "MAN-261226-999"}),
            404,
            "not_found",
        )
        _assert_error(
            client.post("/api/runs", json={"env": "demo", "set_id": "missing-set"}),
            404,
            "not_found",
        )
        _assert_error(
            client.post("/api/runs", json={"env": "demo", "case_ids": ["TC-NOPE-01"]}),
            404,
            "not_found",
        )
        _assert_error(client.get("/api/runs/RUN-261226-999"), 404, "not_found")

        # 任务已不在 pending_execution → 409 invalid_state
        task = client.post(
            "/api/tasks",
            json={"type": "regression", "project_id": "demo", "env": "demo", "auto_start": True},
        )
        assert task.status_code == 201, task.text
        task_id = task.json()["task_id"]
        _assert_error(
            client.post(
                "/api/runs",
                json={"env": "demo", "case_ids": [PASS_CASE], "task_id": task_id},
            ),
            409,
            "invalid_state",
        )
        _assert_error(
            client.post(
                "/api/runs",
                json={"env": "demo", "case_ids": [PASS_CASE], "task_id": "TASK-261226-999"},
            ),
            404,
            "not_found",
        )


# ------------------------------------------------------------------ 场景 4：V7 单回归任务聚合多 Run


def test_single_regression_task_aggregates_multiple_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, PASS_CASE)
        _create_active_case(client, FAIL_CASE, expected="¥1.00")

        task = client.post(
            "/api/tasks",
            json={"type": "regression", "project_id": "demo", "env": "demo"},
        )
        assert task.status_code == 201, task.text
        task_id = task.json()["task_id"]
        assert task.json()["status"] == "pending_execution"

        run_pass = client.post(
            "/api/runs",
            json={"env": "demo", "case_ids": [PASS_CASE], "task_id": task_id},
        )
        assert run_pass.status_code == 202, run_pass.text
        run_fail = client.post(
            "/api/runs",
            json={"env": "demo", "case_ids": [FAIL_CASE], "task_id": task_id},
        )
        assert run_fail.status_code == 202, run_fail.text
        pass_id = run_pass.json()["run_id"]
        fail_id = run_fail.json()["run_id"]
        assert pass_id != fail_id
        assert run_pass.json()["task_id"] == task_id
        assert run_fail.json()["task_id"] == task_id

        started = client.post(f"/api/tasks/{task_id}/start")
        assert started.status_code == 202, started.text

        passed = _wait_run(client, pass_id, {"completed", "failed"})
        failed = _wait_run(client, fail_id, {"completed", "failed"})
        assert passed["status"] == "completed", passed
        assert failed["status"] == "completed", failed
        assert passed["summary"]["passed"] == 1
        assert passed["summary"]["failed"] == 0
        assert failed["summary"]["failed"] == 1
        assert failed["summary"]["passed"] == 0
        assert passed["case_executions"][0]["status"] == "pass"
        assert failed["case_executions"][0]["status"] == "fail"
        assert failed["case_executions"][0]["verdict_id"]
        assert passed["manifest_id"] != failed["manifest_id"]

        task_detail = _wait_task(client, task_id, {"waiting_human", "succeeded"})
        report = task_detail.get("report")
        if report is None:
            report_response = client.get(f"/api/tasks/{task_id}/report")
            assert report_response.status_code == 200, report_response.text
            report = report_response.json()

        run_entries = {run["run_id"]: run for run in report["runs"]}
        assert set(run_entries) == {pass_id, fail_id}
        assert run_entries[pass_id]["verdict"]["outcome"] == "pass"
        assert run_entries[fail_id]["verdict"]["outcome"] == "fail"
        assert report["summary"]["total_runs"] == 2
        outcomes = report["summary"]["by_outcome"]
        assert outcomes.get("pass") == 1
        assert outcomes.get("fail") == 1
        # 每个 Run 的成本写入 RunRow，并由报告按 Run 列出
        assert run_entries[pass_id]["cost_usd"] == passed["cost_usd"]
        assert run_entries[fail_id]["cost_usd"] == failed["cost_usd"]

        detail = client.get(f"/api/tasks/{task_id}").json()
        assert {run["id"] for run in detail.get("runs", [])} == {pass_id, fail_id}


# ------------------------------------------------------------------ 场景 5：单 Run 多用例报告聚合


def test_task_report_aggregates_multi_case_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, PASS_CASE)
        _create_active_case(client, FAIL_CASE, expected="¥1.00")
        _create_static_set(client, "mixed-set", PASS_CASE, FAIL_CASE)

        created = client.post("/api/runs", json={"set_id": "mixed-set", "env": "demo"})
        assert created.status_code == 202, created.text
        run_id = created.json()["run_id"]
        task_id = created.json()["task_id"]

        manifest = client.get(f"/api/manifests/{created.json()['manifest_id']}")
        assert manifest.status_code == 200, manifest.text
        assert {entry["case_id"] for entry in manifest.json()["entries"]} == {
            PASS_CASE,
            FAIL_CASE,
        }

        queued = client.get(f"/api/runs/{run_id}")
        assert queued.status_code == 200, queued.text
        assert queued.json()["summary"]["total"] == 2
        assert len(queued.json()["case_executions"]) == 2

        started = client.post(f"/api/tasks/{task_id}/start")
        assert started.status_code == 202, started.text

        done = _wait_run(client, run_id, {"completed", "failed"})
        assert done["status"] == "completed", done
        assert done["summary"] == {
            "total": 2,
            "passed": 1,
            "failed": 1,
            "error": 0,
            "blocked": 0,
            "cannot_verify": 0,
        }
        executions = {item["case_id"]: item for item in done["case_executions"]}
        assert executions[PASS_CASE]["status"] == "pass"
        assert executions[FAIL_CASE]["status"] == "fail"
        assert executions[PASS_CASE]["verdict_id"] != executions[FAIL_CASE]["verdict_id"]

        _wait_task(client, task_id, {"waiting_human", "succeeded"})
        report_response = client.get(f"/api/tasks/{task_id}/report")
        assert report_response.status_code == 200, report_response.text
        report = report_response.json()

        assert len(report["runs"]) == 1
        entry = report["runs"][0]
        assert entry["run_id"] == run_id
        assert entry["verdict"] is None
        case_results = {item["case_id"]: item for item in entry["case_results"]}
        assert set(case_results) == {PASS_CASE, FAIL_CASE}
        assert case_results[PASS_CASE]["status"] == "pass"
        assert case_results[PASS_CASE]["verdict"]["outcome"] == "pass"
        assert case_results[PASS_CASE]["verdict"]["id"] == executions[PASS_CASE]["verdict_id"]
        assert case_results[PASS_CASE]["evidence_pack"]["items"]
        assert case_results[FAIL_CASE]["status"] == "fail"
        assert case_results[FAIL_CASE]["verdict"]["outcome"] == "fail"
        assert case_results[FAIL_CASE]["verdict"]["id"] == executions[FAIL_CASE]["verdict_id"]
        assert case_results[FAIL_CASE]["evidence_pack"]["items"]

        assert report["summary"]["total_runs"] == 1
        assert report["summary"]["by_outcome"]["pass"] == 1
        assert report["summary"]["by_outcome"]["fail"] == 1
        assert report["summary"]["total_verdicts"] == 2
        assert entry["cost_usd"] == done["cost_usd"]
        assert report["summary"]["total_cost_usd"] == done["cost_usd"]
        assert report["total_cost_usd"] == done["cost_usd"]
        issues = report.get("issues", [])
        assert any(issue.get("case_execution_id") == executions[FAIL_CASE]["id"] for issue in issues)

        focus = client.get(f"/api/runs/{run_id}/report")
        assert focus.status_code == 200, focus.text
        assert focus.json()["focus_run_id"] == run_id


# ------------------------------------------------------------------ 场景 6：运行列表（项目 / 状态过滤）


def _create_active_case_in_project(client: TestClient, project_id: str, case_id: str) -> None:
    """在指定项目下创建并激活用例（与 `_create_active_case` 相同的 draft → reviewed → active 链路）。"""

    created = client.post(
        "/api/cases",
        json={"project_id": project_id, "spec": _demo_spec(case_id), "actor": "alice"},
    )
    assert created.status_code == 201, created.text
    _transition(client, case_id, "reviewed")
    _transition(client, case_id, "active")


def test_list_runs_filters_by_project_status_and_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        assert client.post("/api/projects", json={"id": "other", "name": "Other"}).status_code == 201
        _create_active_case_in_project(client, "demo", "TC-LIST-A")
        _create_active_case_in_project(client, "demo", "TC-LIST-B")
        _create_active_case_in_project(client, "other", "TC-LIST-C")

        run_ids: dict[str, str] = {}
        for case_id in ("TC-LIST-A", "TC-LIST-B", "TC-LIST-C"):
            created = client.post("/api/runs", json={"case_ids": [case_id], "env": "demo"})
            assert created.status_code == 202, created.text
            run_ids[case_id] = created.json()["run_id"]
        demo_ids = {run_ids["TC-LIST-A"], run_ids["TC-LIST-B"]}
        other_id = run_ids["TC-LIST-C"]

        listed = client.get("/api/runs")
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert body["total"] == 3
        assert {item["run_id"] for item in body["items"]} == demo_ids | {other_id}
        # 稳定排序：created_at desc, id desc
        keys = [(item["created_at"], item["run_id"]) for item in body["items"]]
        assert keys == sorted(keys, reverse=True)

        limited = client.get("/api/runs", params={"limit": 2})
        assert limited.status_code == 200, limited.text
        assert limited.json()["total"] == 3
        assert [item["run_id"] for item in limited.json()["items"]] == [
            item["run_id"] for item in body["items"][:2]
        ]

        by_project = client.get("/api/runs", params={"project_id": "demo"})
        assert by_project.status_code == 200, by_project.text
        assert by_project.json()["total"] == 2
        assert {item["run_id"] for item in by_project.json()["items"]} == demo_ids

        other_runs = client.get("/api/runs", params={"project_id": "other"})
        assert other_runs.status_code == 200, other_runs.text
        assert [item["run_id"] for item in other_runs.json()["items"]] == [other_id]
        assert other_runs.json()["total"] == 1

        unknown = client.get("/api/runs", params={"project_id": "ghost"})
        assert unknown.status_code == 200, unknown.text
        assert unknown.json() == {"items": [], "total": 0}

        queued = client.get("/api/runs", params={"status": "queued"})
        assert queued.status_code == 200, queued.text
        assert queued.json()["total"] == 3
        assert client.get("/api/runs", params={"status": "completed"}).json() == {"items": [], "total": 0}
        queued_other = client.get("/api/runs", params={"status": "queued", "project_id": "other"})
        assert [item["run_id"] for item in queued_other.json()["items"]] == [other_id]

        invalid = client.get("/api/runs", params={"status": "bogus"})
        error = _assert_error(invalid, 422, "invalid_input")
        assert error["details"]["field"] == "status"

        # 列表项与详情同形（含 case_executions / attempts）
        detail = client.get(f"/api/runs/{run_ids['TC-LIST-A']}")
        assert detail.status_code == 200, detail.text
        item = next(entry for entry in body["items"] if entry["run_id"] == run_ids["TC-LIST-A"])
        assert item == detail.json()
        assert item["case_executions"] and item["case_executions"][0]["case_id"] == "TC-LIST-A"
        assert "attempts" in item["case_executions"][0]


def test_list_tasks_filters_by_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        assert client.post("/api/projects", json={"id": "other", "name": "Other"}).status_code == 201
        demo_task = client.post(
            "/api/tasks", json={"type": "regression", "project_id": "demo", "env": "demo"}
        )
        assert demo_task.status_code == 201, demo_task.text
        other_task = client.post(
            "/api/tasks", json={"type": "regression", "project_id": "other", "env": "demo"}
        )
        assert other_task.status_code == 201, other_task.text
        demo_task_id = demo_task.json()["task_id"]
        other_task_id = other_task.json()["task_id"]

        all_tasks = client.get("/api/tasks")
        assert all_tasks.status_code == 200, all_tasks.text
        assert {task["id"] for task in all_tasks.json()["tasks"]} >= {demo_task_id, other_task_id}

        demo_tasks = client.get("/api/tasks", params={"project_id": "demo"})
        assert demo_tasks.status_code == 200, demo_tasks.text
        demo_ids = {task["id"] for task in demo_tasks.json()["tasks"]}
        assert demo_task_id in demo_ids
        assert other_task_id not in demo_ids
        assert all(task["project_id"] == "demo" for task in demo_tasks.json()["tasks"])
        assert demo_tasks.json()["total"] == len(demo_tasks.json()["tasks"])

        other_tasks = client.get("/api/tasks", params={"project_id": "other"})
        assert other_tasks.status_code == 200, other_tasks.text
        assert [task["id"] for task in other_tasks.json()["tasks"]] == [other_task_id]

        unknown = client.get("/api/tasks", params={"project_id": "ghost"})
        assert unknown.status_code == 200, unknown.text
        assert unknown.json() == {"tasks": [], "total": 0}
