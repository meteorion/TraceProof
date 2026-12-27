"""T4-9 MS4 集成门禁验收：V5 / V6 / V7 与运行清单留存率。

- V5：同一用例被 2 个集合引用；用例更新到 v2 后两集合当前视图自动生效，历史运行清单 / 报告仍钉 v1。
- V6：按集运行生成清单 → 标记基线 → 变更集合 / 用例后再次运行 → baseline-diff 给出新增 / 缺失 / 版本差异。
- V7：1 个回归任务按集合运行聚合多 Run 的 Verdict / 报告 / 成本，验证 GET /api/tasks/{id}/report。
- 运行清单留存率 100%：运行数 = 清单数，每个 Run 都关联可读且有条目的清单。

全部走临时 SQLite / 证据目录与 demo SUT（随机端口），不占用已有端口、不碰 data/traceproof.db。
"""

from __future__ import annotations

import json
import time
import urllib.request
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from traceproof.api.app import create_app
from traceproof.db.models import ManifestEntryRow, RunManifestRow, RunRow

pytestmark = pytest.mark.integration

PASS_CASE = "TC-GATE-PASS"
FAIL_CASE = "TC-GATE-FAIL"
SUMMARY_KEYS = {
    "total",
    "passed",
    "failed",
    "error",
    "blocked",
    "cannot_verify",
    "verdicts",
    "verdict",
}
OUTCOME_KEYS = {"pass", "fail", "blocked", "cannot_verify", "error"}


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
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(tmp_path / "gate.db"))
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


# ------------------------------------------------------------------ 用例 / 集合 / 运行构造


def _demo_spec(
    case_id: str,
    *,
    version: int = 1,
    expected: str = "¥169.20",
    priority: str = "P1",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    basis = {"basis": "human_confirmed", "confirmed_by": "tester"}
    return {
        "case_id": case_id,
        "version": version,
        "status": "draft",
        "title": f"结算主路径 {case_id}",
        "priority": priority,
        "scenario_type": "normal",
        "authority": "L1",
        "origin": {"source_type": "manual", "source_id": "t4-9-gate", "note": "MS4 门禁验收"},
        "tags": list(tags) if tags is not None else ["run-api"],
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


def _create_active_case(
    client: TestClient,
    case_id: str,
    *,
    expected: str = "¥169.20",
    priority: str = "P1",
    tags: list[str] | None = None,
) -> None:
    created = client.post(
        "/api/cases",
        json={
            "project_id": "demo",
            "spec": _demo_spec(case_id, expected=expected, priority=priority, tags=tags),
            "actor": "alice",
        },
    )
    assert created.status_code == 201, created.text
    _transition(client, case_id, "reviewed")
    _transition(client, case_id, "active")


def _append_version(
    client: TestClient,
    case_id: str,
    *,
    version: int,
    priority: str,
    tags: list[str],
) -> None:
    appended = client.post(
        f"/api/cases/{case_id}/versions",
        json={
            "spec": _demo_spec(case_id, version=version, priority=priority, tags=tags),
            "actor": "bob",
        },
    )
    assert appended.status_code == 201, appended.text
    _transition(client, case_id, "reviewed")
    _transition(client, case_id, "active")
    current = client.get(f"/api/cases/{case_id}")
    assert current.status_code == 200, current.text
    assert current.json()["case"]["current_version"] == version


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


def _create_task(client: TestClient, *, task_type: str = "regression") -> dict[str, Any]:
    response = client.post(
        "/api/tasks",
        json={"type": task_type, "project_id": "demo", "env": "demo"},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _post_run(client: TestClient, payload: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/api/runs", json=payload)
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    assert body["status"] == "queued", body
    return body


def _get_manifest(client: TestClient, manifest_id: str) -> dict[str, Any]:
    response = client.get(f"/api/manifests/{manifest_id}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _versions(manifest: dict[str, Any]) -> list[tuple[str, int]]:
    return [(entry["case_id"], entry["case_version"]) for entry in manifest["entries"]]


def _resolve_members(client: TestClient, set_id: str) -> list[dict[str, Any]]:
    response = client.get(f"/api/sets/{set_id}/resolve")
    assert response.status_code == 200, response.text
    members: list[dict[str, Any]] = response.json()["members"]
    return members


# ------------------------------------------------------------------ V5：集合当前视图 vs 历史清单


def test_v5_sets_follow_current_case_version_while_history_stays_pinned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    case_id = "TC-GATE-V5"
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, case_id, priority="P1", tags=["v1"])
        _create_static_set(client, "v5-set-a", case_id)
        _create_static_set(client, "v5-set-b", case_id)

        # 两个集合的当前视图均解析到 v1
        for set_id in ("v5-set-a", "v5-set-b"):
            members = _resolve_members(client, set_id)
            assert [member["case_id"] for member in members] == [case_id]
            assert members[0]["current_version"] == 1
            assert members[0]["priority"] == "P1"
            assert members[0]["status"] == "active"
            assert members[0]["executable"] is True

        run1 = _post_run(client, {"set_id": "v5-set-a", "env": "demo"})
        manifest1_id = run1["manifest_id"]
        manifest1 = _get_manifest(client, manifest1_id)
        assert manifest1["mode"] == "set"
        assert manifest1["set_id"] == "v5-set-a"
        assert _versions(manifest1) == [(case_id, 1)]
        assert manifest1["entries"][0]["priority"] == "P1"
        hash1 = manifest1["hash"]

        started1 = client.post(f"/api/tasks/{run1['task_id']}/start")
        assert started1.status_code == 202, started1.text
        done1 = _wait_run(client, run1["run_id"], {"completed", "failed"})
        assert done1["status"] == "completed", done1
        assert done1["summary"] == {
            "total": 1,
            "passed": 1,
            "failed": 0,
            "error": 0,
            "blocked": 0,
            "cannot_verify": 0,
            "verdicts": {"pass": 1, "fail": 0, "error": 0, "blocked": 0, "cannot_verify": 0},
            "verdict": "pass",
        }
        assert done1["manifest_id"] == manifest1_id
        assert done1["case_executions"][0]["case_version"] == 1
        assert done1["case_executions"][0]["verdict_id"]

        # 用例升到 v2（priority/tags 同步变化）后，两集合当前视图自动生效
        _append_version(client, case_id, version=2, priority="P0", tags=["v2"])
        for set_id in ("v5-set-a", "v5-set-b"):
            members = _resolve_members(client, set_id)
            assert [member["case_id"] for member in members] == [case_id]
            assert members[0]["current_version"] == 2
            assert members[0]["priority"] == "P0"
            assert members[0]["status"] == "active"
            assert members[0]["executable"] is True

        # 第二个集合再次运行：新清单钉 v2
        run2 = _post_run(client, {"set_id": "v5-set-b", "env": "demo"})
        manifest2 = _get_manifest(client, run2["manifest_id"])
        assert _versions(manifest2) == [(case_id, 2)]
        assert manifest2["entries"][0]["priority"] == "P0"
        assert manifest2["hash"] != hash1
        started2 = client.post(f"/api/tasks/{run2['task_id']}/start")
        assert started2.status_code == 202, started2.text
        done2 = _wait_run(client, run2["run_id"], {"completed", "failed"})
        assert done2["status"] == "completed", done2
        assert done2["manifest_id"] == run2["manifest_id"]
        assert done2["case_executions"][0]["case_version"] == 2

        # 历史运行清单与报告仍钉 v1
        manifest1_after = _get_manifest(client, manifest1_id)
        assert _versions(manifest1_after) == [(case_id, 1)]
        assert manifest1_after["entries"][0]["priority"] == "P1"
        assert manifest1_after["hash"] == hash1

        run1_after = client.get(f"/api/runs/{run1['run_id']}")
        assert run1_after.status_code == 200, run1_after.text
        run1_body = run1_after.json()
        assert run1_body["manifest_id"] == manifest1_id
        assert run1_body["case_executions"][0]["case_version"] == 1
        assert run1_body["status"] == "completed"
        assert run1_body["summary"]["passed"] == 1

        report_resp = client.get(f"/api/runs/{run1['run_id']}/report")
        assert report_resp.status_code == 200, report_resp.text
        report = report_resp.json()
        assert report["focus_run_id"] == run1["run_id"]
        entry = next(item for item in report["runs"] if item["run_id"] == run1["run_id"])
        assert entry["manifest_id"] == manifest1_id
        assert _versions(entry["manifest"]) == [(case_id, 1)]
        assert entry["case_results"][0]["case_version"] == 1
        assert entry["case_results"][0]["verdict"]["outcome"] == "pass"


# ------------------------------------------------------------------ V6：基线标记与差异


def test_v6_baseline_diff_reports_added_removed_and_version_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    case_a = "TC-GATE-V6-A"
    case_b = "TC-GATE-V6-B"
    case_c = "TC-GATE-V6-C"
    case_d = "TC-GATE-V6-D"
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        for case_id in (case_a, case_b, case_c, case_d):
            _create_active_case(client, case_id)
        _create_static_set(client, "v6-set", case_a, case_b, case_d)

        run1 = _post_run(client, {"set_id": "v6-set", "env": "demo"})
        manifest1_id = run1["manifest_id"]
        manifest1 = _get_manifest(client, manifest1_id)
        assert _versions(manifest1) == [(case_a, 1), (case_b, 1), (case_d, 1)]

        baseline_resp = client.post(
            "/api/baselines",
            json={
                "project_id": "demo",
                "name": "v6-baseline",
                "manifest_id": manifest1_id,
                "note": "T4-9 V6 基线",
            },
        )
        assert baseline_resp.status_code == 201, baseline_resp.text
        baseline = baseline_resp.json()
        assert baseline["id"].startswith("BASE-")
        assert baseline["project_id"] == "demo"
        assert baseline["name"] == "v6-baseline"
        assert baseline["manifest_id"] == manifest1_id
        assert baseline["note"] == "T4-9 V6 基线"
        fetched = client.get(f"/api/baselines/{baseline['id']}")
        assert fetched.status_code == 200, fetched.text
        assert fetched.json() == baseline

        # 基线刚标记时：run1 相对基线全部 unchanged
        same_diff_resp = client.get(f"/api/runs/{run1['run_id']}/baseline-diff")
        assert same_diff_resp.status_code == 200, same_diff_resp.text
        same_diff = same_diff_resp.json()
        assert same_diff["run_id"] == run1["run_id"]
        assert same_diff["manifest_id"] == manifest1_id
        assert same_diff["baseline_id"] == baseline["id"]
        assert same_diff["baseline_manifest_id"] == manifest1_id
        assert same_diff["diff"]["added"] == []
        assert same_diff["diff"]["removed"] == []
        assert same_diff["diff"]["changed"] == []
        assert same_diff["diff"]["unchanged"] == [
            {"case_id": case_a, "case_version": 1},
            {"case_id": case_b, "case_version": 1},
            {"case_id": case_d, "case_version": 1},
        ]

        # 变更集合：删除 D、新增 C；变更用例：A 升到 v2
        patched = client.patch(
            "/api/sets/v6-set",
            json={"refs": [{"case_id": case_a}, {"case_id": case_b}, {"case_id": case_c}]},
        )
        assert patched.status_code == 200, patched.text
        _append_version(client, case_a, version=2, priority="P0", tags=["v2"])
        members = _resolve_members(client, "v6-set")
        assert [member["case_id"] for member in members] == [case_a, case_b, case_c]
        assert members[0]["current_version"] == 2

        run2 = _post_run(client, {"set_id": "v6-set", "env": "demo"})
        manifest2_id = run2["manifest_id"]
        manifest2 = _get_manifest(client, manifest2_id)
        assert _versions(manifest2) == [(case_a, 2), (case_b, 1), (case_c, 1)]
        assert manifest2["hash"] != manifest1["hash"]

        diff_resp = client.get(f"/api/runs/{run2['run_id']}/baseline-diff")
        assert diff_resp.status_code == 200, diff_resp.text
        diff_body = diff_resp.json()
        assert diff_body["run_id"] == run2["run_id"]
        assert diff_body["manifest_id"] == manifest2_id
        assert diff_body["baseline_id"] == baseline["id"]
        assert diff_body["baseline_manifest_id"] == manifest1_id
        diff = diff_body["diff"]
        assert diff["added"] == [{"case_id": case_c, "case_version": 1}]
        assert diff["removed"] == [{"case_id": case_d, "case_version": 1}]
        assert diff["changed"] == [{"case_id": case_a, "baseline_version": 1, "current_version": 2}]
        assert diff["unchanged"] == [{"case_id": case_b, "case_version": 1}]

        # 基线清单本身不被修改
        manifest1_after = _get_manifest(client, manifest1_id)
        assert _versions(manifest1_after) == [(case_a, 1), (case_b, 1), (case_d, 1)]
        assert manifest1_after["hash"] == manifest1["hash"]


# ------------------------------------------------------------------ V7：回归任务聚合多 Run


def test_v7_regression_task_aggregates_multi_run_verdicts_report_and_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, PASS_CASE)
        _create_active_case(client, "TC-GATE-V7-PASS")
        _create_active_case(client, FAIL_CASE, expected="¥1.00")

        task = _create_task(client, task_type="regression")
        task_id = task["task_id"]
        assert task["status"] == "pending_execution"

        _create_static_set(client, "v7-set-mixed", PASS_CASE, FAIL_CASE)
        _create_static_set(client, "v7-set-pass", PASS_CASE, "TC-GATE-V7-PASS")
        # 按集合运行并共享同一回归任务：同时覆盖 set_id + task_id 的清单生成路径。
        run1 = _post_run(
            client,
            {"env": "demo", "set_id": "v7-set-mixed", "task_id": task_id},
        )
        run2 = _post_run(
            client,
            {"env": "demo", "set_id": "v7-set-pass", "task_id": task_id},
        )
        assert run1["task_id"] == task_id == run2["task_id"]
        assert run1["run_id"] != run2["run_id"]
        run1_id, run2_id = run1["run_id"], run2["run_id"]

        started = client.post(f"/api/tasks/{task_id}/start")
        assert started.status_code == 202, started.text
        done1 = _wait_run(client, run1_id, {"completed", "failed"})
        done2 = _wait_run(client, run2_id, {"completed", "failed"})
        assert done1["status"] == "completed", done1
        assert done2["status"] == "completed", done2
        assert done1["summary"] == {
            "total": 2,
            "passed": 1,
            "failed": 1,
            "error": 0,
            "blocked": 0,
            "cannot_verify": 0,
            "verdicts": {"pass": 1, "fail": 1, "error": 0, "blocked": 0, "cannot_verify": 0},
            "verdict": None,
        }
        assert done2["summary"] == {
            "total": 2,
            "passed": 2,
            "failed": 0,
            "error": 0,
            "blocked": 0,
            "cannot_verify": 0,
            "verdicts": {"pass": 2, "fail": 0, "error": 0, "blocked": 0, "cannot_verify": 0},
            "verdict": None,
        }
        for done in (done1, done2):
            assert set(done["summary"]) == SUMMARY_KEYS
            summary = done["summary"]
            total = summary["total"]
            states = (
                summary["passed"]
                + summary["failed"]
                + summary["error"]
                + summary["blocked"]
                + summary["cannot_verify"]
            )
            assert total == states

        task_detail = _wait_task(client, task_id, {"waiting_human", "succeeded"})
        report_resp = client.get(f"/api/tasks/{task_id}/report")
        assert report_resp.status_code == 200, report_resp.text
        report = report_resp.json()

        embedded = task_detail.get("report")
        if embedded is not None:
            assert embedded["summary"]["by_outcome"] == report["summary"]["by_outcome"]
            assert embedded["summary"]["total_verdicts"] == report["summary"]["total_verdicts"]
            assert embedded["summary"]["total_runs"] == report["summary"]["total_runs"]

        entries = {entry["run_id"]: entry for entry in report["runs"]}
        assert set(entries) == {run1_id, run2_id}
        for run_id, done, expected_summary in (
            (run1_id, done1, done1["summary"]),
            (run2_id, done2, done2["summary"]),
        ):
            entry = entries[run_id]
            assert entry["status"] == "completed"
            assert entry["env"] == "demo"
            assert entry["manifest_id"] == done["manifest_id"]
            assert entry["manifest"]["id"] == done["manifest_id"]
            assert len(entry["case_results"]) == expected_summary["total"]
            for case_result in entry["case_results"]:
                assert case_result["verdict"] is not None
                assert case_result["verdict"]["outcome"] in OUTCOME_KEYS
            assert entry["cost_usd"] == done["cost_usd"]

        assert entries[run1_id]["verdict"] is None  # 多 Run / 多用例聚合不加顶层 verdict
        run1_outcomes = Counter(item["verdict"]["outcome"] for item in entries[run1_id]["case_results"])
        run2_outcomes = Counter(item["verdict"]["outcome"] for item in entries[run2_id]["case_results"])
        assert run1_outcomes == {"pass": 1, "fail": 1}
        assert run2_outcomes == {"pass": 2}

        summary = report["summary"]
        assert summary["total_runs"] == 2
        assert summary["total_verdicts"] == 4
        assert summary["by_outcome"] == {
            "pass": 3,
            "fail": 1,
            "blocked": 0,
            "cannot_verify": 0,
            "error": 0,
        }
        assert set(summary["by_outcome"]) == OUTCOME_KEYS
        outcomes = summary["by_outcome"]
        assert summary["total_verdicts"] == (
            outcomes["pass"]
            + outcomes["fail"]
            + outcomes["error"]
            + outcomes["cannot_verify"]
            + outcomes["blocked"]
        )
        assert summary["total_cost_usd"] == 0.0
        assert report["total_cost_usd"] == summary["total_cost_usd"]
        assert entries[run1_id]["cost_usd"] == done1["cost_usd"]
        assert entries[run2_id]["cost_usd"] == done2["cost_usd"]

        issues = report.get("issues", [])
        assert len(issues) == 1
        assert issues[0]["case_id"] == FAIL_CASE
        assert issues[0]["run_id"] == run1_id
        assert issues[0]["outcome"] == "fail"

        # 通过真实 RunRow 成本字段验证多 Run 成本聚合：0.5 + 0.25 = 0.75
        costs = {run1_id: 0.5, run2_id: 0.25}
        store = client.app.state.store
        with Session(store.engine) as session, session.begin():
            rows = list(session.scalars(select(RunRow).where(RunRow.id.in_(costs))))
            assert {row.id for row in rows} == set(costs)
            for row in rows:
                row.cost_usd = costs[row.id]

        costed_resp = client.get(f"/api/tasks/{task_id}/report")
        assert costed_resp.status_code == 200, costed_resp.text
        costed = costed_resp.json()
        costed_entries = {entry["run_id"]: entry for entry in costed["runs"]}
        for run_id, expected_cost in costs.items():
            assert costed_entries[run_id]["cost_usd"] == expected_cost
        assert costed["summary"]["total_runs"] == 2
        assert costed["summary"]["total_verdicts"] == 4
        assert costed["summary"]["total_cost_usd"] == 0.75
        assert costed["total_cost_usd"] == 0.75
        assert sum(entry["cost_usd"] for entry in costed["runs"]) == 0.75
        assert sum(costed["summary"]["by_outcome"].values()) == 4

        for run_id, expected_cost in costs.items():
            run_body = client.get(f"/api/runs/{run_id}")
            assert run_body.status_code == 200, run_body.text
            assert run_body.json()["cost_usd"] == expected_cost

        detail_resp = client.get(f"/api/tasks/{task_id}")
        assert detail_resp.status_code == 200, detail_resp.text
        detail = detail_resp.json()
        assert detail["run_summary"]["total_runs"] == 2
        assert detail["run_summary"]["cost_usd"] == 0.75
        assert {run["id"]: run["cost_usd"] for run in detail["runs"]} == costs
        assert detail["run_summary"]["verdicts"] == {
            "pass": 3,
            "fail": 1,
            "error": 0,
            "blocked": 0,
            "cannot_verify": 0,
        }
        task_verdicts = detail["run_summary"]["verdicts"]
        assert sum(task_verdicts.values()) == 4

        filtered_resp = client.get(f"/api/tasks/{task_id}/report", params={"run_id": run1_id})
        assert filtered_resp.status_code == 200, filtered_resp.text
        filtered = filtered_resp.json()
        assert {entry["run_id"] for entry in filtered["runs"]} == {run1_id}
        assert filtered["summary"]["total_runs"] == 1
        assert filtered["summary"]["total_verdicts"] == 2
        assert filtered["summary"]["by_outcome"]["pass"] == 1
        assert filtered["summary"]["by_outcome"]["fail"] == 1
        assert filtered["summary"]["total_cost_usd"] == 0.5


# ------------------------------------------------------------------ 运行清单留存率 100%


def test_manifest_retention_is_100_percent_across_run_creation_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    case1 = "TC-GATE-RET-1"
    case2 = "TC-GATE-RET-2"
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, case1)
        _create_active_case(client, case2)
        _create_static_set(client, "ret-set", case1)

        # 4 种入队方式：按集 / 指定用例 / 重放清单 / 归属回归任务
        by_set = _post_run(client, {"set_id": "ret-set", "env": "demo"})
        by_cases = _post_run(client, {"case_ids": [case2], "env": "demo"})
        by_replay = _post_run(client, {"manifest_id": by_set["manifest_id"], "env": "demo"})
        task = _create_task(client)
        by_task = _post_run(client, {"case_ids": [case1], "env": "demo", "task_id": task["task_id"]})

        manifest_set = _get_manifest(client, by_set["manifest_id"])
        manifest_cases = _get_manifest(client, by_cases["manifest_id"])
        manifest_replay = _get_manifest(client, by_replay["manifest_id"])
        manifest_task = _get_manifest(client, by_task["manifest_id"])
        assert manifest_set["mode"] == "set"
        assert manifest_set["entries"] == [{"case_id": case1, "case_version": 1, "priority": "P1"}]
        assert manifest_cases["mode"] == "cases"
        assert _versions(manifest_cases) == [(case2, 1)]
        assert manifest_replay["mode"] == "replay"
        assert by_replay["manifest_id"] != by_set["manifest_id"]
        assert manifest_replay["entries"] == manifest_set["entries"]
        assert manifest_replay["hash"] == manifest_set["hash"]
        assert manifest_task["mode"] == "cases"
        assert _versions(manifest_task) == [(case1, 1)]

        # 启动按集运行的回归任务，真实执行一次，再核对留存
        started = client.post(f"/api/tasks/{by_set['task_id']}/start")
        assert started.status_code == 202, started.text
        done = _wait_run(client, by_set["run_id"], {"completed", "failed"})
        assert done["status"] == "completed", done
        assert done["summary"]["passed"] == 1

        run_ids = {
            by_set["run_id"],
            by_cases["run_id"],
            by_replay["run_id"],
            by_task["run_id"],
        }
        expected_manifest = {
            by_set["run_id"]: by_set["manifest_id"],
            by_cases["run_id"]: by_cases["manifest_id"],
            by_replay["run_id"]: by_replay["manifest_id"],
            by_task["run_id"]: by_task["manifest_id"],
        }

        # API：每个 Run 都可查到 manifest_id，且清单可读、有条目
        for run_id, manifest_id in expected_manifest.items():
            run_resp = client.get(f"/api/runs/{run_id}")
            assert run_resp.status_code == 200, run_resp.text
            run_body = run_resp.json()
            assert run_body["manifest_id"] == manifest_id
            assert run_body["manifest_id"]
            manifest = client.get(f"/api/manifests/{manifest_id}")
            assert manifest.status_code == 200, manifest.text
            assert manifest.json()["entries"]

        # DB：运行数 vs run_manifest 数 = 1:1，留存率 = 4 / 4 = 1.0
        store = client.app.state.store
        with Session(store.engine) as session:
            runs = list(session.scalars(select(RunRow)))
            manifests = list(session.scalars(select(RunManifestRow)))
            entry_counts = Counter(session.scalars(select(ManifestEntryRow.manifest_id)))
        assert {row.id for row in runs} == run_ids
        assert len(runs) == 4
        assert len(manifests) == 4
        manifest_ids = {row.id for row in manifests}
        assert set(expected_manifest.values()) <= manifest_ids
        assert set(expected_manifest.values()) == manifest_ids
        manifests_with_entries = 0
        for row in runs:
            assert row.manifest_id is not None
            assert row.manifest_id in manifest_ids
            assert entry_counts[row.manifest_id] > 0
            manifests_with_entries += 1
        retention = manifests_with_entries / len(runs)
        assert retention == 1.0
        assert len(manifests) == len(runs)


def test_v7_set_run_under_shared_regression_task_enqueues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, PASS_CASE)
        _create_static_set(client, "v7-set", PASS_CASE)
        task = _create_task(client, task_type="regression")
        task_id = task["task_id"]
        assert task["status"] == "pending_execution"

        run = _post_run(client, {"set_id": "v7-set", "env": "demo", "task_id": task_id})
        assert run["task_id"] == task_id
        assert run["status"] == "queued"
