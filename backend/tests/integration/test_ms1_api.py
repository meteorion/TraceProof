"""MS1 API 集成测试（G1-4 / G1-5）：TestClient 走完整 HTTP → 编排存储 → 内嵌 worker 链路。"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from traceproof.api.app import create_app

pytestmark = pytest.mark.integration

_TASK_BODY = {
    "type": "regression",
    "project_id": "demo",
    "env": "demo",
}


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("TRACEPROOF_WORKER_LEASE_TTL_S", "5")
    # MS1 生命周期用例固定使用假执行器（真实回归执行器由 MS2 V1 集成测试覆盖）
    monkeypatch.setenv("TRACEPROOF_EXECUTOR", "fake")
    with TestClient(create_app()) as test_client:
        yield test_client


def _wait_status(client: TestClient, task_id: str, statuses: set[str], timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    detail: dict = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/api/tasks/{task_id}")
        assert resp.status_code == 200, resp.text
        detail = resp.json()
        if detail["task"]["status"] in statuses:
            return detail
        time.sleep(0.05)
    pytest.fail(
        f"任务 {task_id} 未在 {timeout}s 内进入 {sorted(statuses)}；"
        f"当前 {detail.get('task', {}).get('status')}"
    )


def _assert_envelope(resp, status_code: int, code: str) -> dict:
    assert resp.status_code == status_code, resp.text
    body = resp.json()
    assert body["error"]["code"] == code, body
    assert body["error"]["message"]
    return body


# ---------------------------------------------------------------- 创建 / 幂等 / 错误信封


def test_create_idempotency_key_replays_single_task(client: TestClient) -> None:
    headers = {"Idempotency-Key": "idem-api-001"}
    first = client.post("/api/tasks", json=_TASK_BODY, headers=headers)
    assert first.status_code == 201, first.text
    created = first.json()
    assert created["created"] is True
    assert created["status"] == "pending_execution"
    assert created["idempotency_key"] == "idem-api-001"
    assert [s["key"] for s in created["stages"]] == [
        "intake",
        "queue_run",
        "execute",
        "verify",
        "report",
        "human_confirm",
        "baseline",
    ]
    # 默认不自动执行：无 worker 认领前保持 pending_execution
    task_id = created["task_id"]

    replay = client.post("/api/tasks", json=_TASK_BODY, headers=headers)
    assert replay.status_code == 200, replay.text
    replayed = replay.json()
    assert replayed["created"] is False
    assert replayed["task_id"] == task_id
    assert replayed["status"] == "pending_execution"

    listing = client.get("/api/tasks")
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 1
    assert body["tasks"][0]["id"] == task_id


def test_create_validation_and_not_found_envelopes(client: TestClient) -> None:
    bad_entry = client.post(
        "/api/tasks",
        json={"type": "generate", "entry": "test_set", "project_id": "demo", "env": "demo"},
    )
    body = _assert_envelope(bad_entry, 422, "invalid_input")
    assert any("入口" in str(item) and "test_set" in str(item) for item in body["error"]["details"]["errors"])

    bad_type = client.post("/api/tasks", json={"type": "diagnose", "project_id": "demo", "env": "demo"})
    body = _assert_envelope(bad_type, 422, "validation_error")
    assert any("type" in item["loc"] for item in body["error"]["details"]["errors"])

    unknown_field = client.post("/api/tasks", json={**_TASK_BODY, "unknown": 1})
    _assert_envelope(unknown_field, 422, "validation_error")

    long_key = client.post("/api/tasks", json=_TASK_BODY, headers={"Idempotency-Key": "x" * 129})
    _assert_envelope(long_key, 422, "invalid_input")

    missing = client.get("/api/tasks/TASK-000000-999")
    _assert_envelope(missing, 404, "not_found")

    bad_status = client.get("/api/tasks", params={"status": "nonsense"})
    _assert_envelope(bad_status, 422, "invalid_input")

    missing_human = client.post("/api/human-tasks/HT-000000-999/resolve", json={"decision": "confirm"})
    _assert_envelope(missing_human, 404, "not_found")


# ---------------------------------------------------------------- 完整回归生命周期


def test_regression_lifecycle_via_worker_and_manual_resolve(client: TestClient) -> None:
    created = client.post("/api/tasks", json=_TASK_BODY)
    assert created.status_code == 201
    task_id = created.json()["task_id"]
    assert created.json()["status"] == "pending_execution"

    started = client.post(f"/api/tasks/{task_id}/start")
    assert started.status_code == 202, started.text
    assert started.json() == {"task_id": task_id, "status": "queued"}

    # 已 queued / running 后再次 start → 409 invalid_state
    again = client.post(f"/api/tasks/{task_id}/start")
    _assert_envelope(again, 409, "invalid_state")

    # worker 推进到人工确认节点
    waiting = _wait_status(client, task_id, {"waiting_human"})
    assert waiting["task"]["current_stage"] == "human_confirm"
    by_key = {stage["key"]: stage for stage in waiting["stages"]}
    for key in ("intake", "queue_run", "execute", "verify", "report"):
        assert by_key[key]["status"] == "done", key
    assert by_key["human_confirm"]["status"] == "waiting_human"
    assert by_key["baseline"]["status"] == "pending"

    human_tasks = waiting["human_tasks"]
    assert len(human_tasks) == 1
    human = human_tasks[0]
    assert human["status"] == "pending"
    assert human["kind"] == "confirm_verdict"
    assert human["options"] == ["confirm", "reject"]

    # 未处理人工待办前，Run 聚合已可见（execute 产出 2 条 Run）
    assert waiting["run_summary"]["total_runs"] == 2
    assert waiting["run_summary"]["by_status"] == {"passed": 2}
    assert waiting["run_summary"]["verdicts"] == {"pass": 4, "fail": 0}
    assert waiting["run_summary"]["cost_usd"] == 0.03

    # 非法 decision → 409 invalid_decision；待办仍 pending
    bad_decision = client.post(f"/api/human-tasks/{human['id']}/resolve", json={"decision": "approve"})
    _assert_envelope(bad_decision, 409, "invalid_decision")
    pending = client.get("/api/human-tasks", params={"status": "pending"})
    assert pending.status_code == 200
    assert pending.json()["total"] == 1

    resolved = client.post(
        f"/api/human-tasks/{human['id']}/resolve",
        json={"decision": "confirm", "comment": "人工确认通过"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json() == {
        "human_task_id": human["id"],
        "status": "resolved",
        "decision": "confirm",
        "task_id": task_id,
        "task_status": "queued",
    }

    # 重复处理同一人工待办 → 409 human_task_closed
    duplicate = client.post(f"/api/human-tasks/{human['id']}/resolve", json={"decision": "confirm"})
    _assert_envelope(duplicate, 409, "human_task_closed")

    final = _wait_status(client, task_id, {"succeeded"})
    assert final["task"]["current_stage"] is None
    assert all(stage["status"] == "done" for stage in final["stages"])
    assert final["stages"][5]["output"]["human"]["decision"] == "confirm"
    assert final["run_summary"]["total_runs"] == 2
    assert final["run_summary"]["cost_usd"] == 0.03

    # 事件流：末尾为 task.succeeded，且含人工节点事件
    events_resp = client.get(f"/api/tasks/{task_id}/events")
    assert events_resp.status_code == 200
    events = events_resp.json()["events"]
    types = [event["type"] for event in events]
    assert types[-1] == "task.succeeded"
    assert types.count("human.requested") == 1
    assert types.count("human.resolved") == 1
    assert types.count("run.completed") == 2
    assert len(events) == len(final["events"])

    # 终态任务不能取消
    cancel = client.post(f"/api/tasks/{task_id}/cancel")
    _assert_envelope(cancel, 409, "task_terminal")

    # 按状态过滤
    succeeded = client.get("/api/tasks", params={"status": "succeeded"})
    assert succeeded.status_code == 200
    assert succeeded.json()["total"] == 1
    assert succeeded.json()["tasks"][0]["id"] == task_id


# ---------------------------------------------------------------- generate / cancel


def test_generate_waits_for_human_and_cancel_preserves_records(client: TestClient) -> None:
    created = client.post(
        "/api/tasks",
        json={"type": "generate", "entry": "prd", "project_id": "demo", "env": "demo"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    task_id = body["task_id"]
    assert body["status"] == "waiting_human"
    assert all(stage["status"] == "pending" for stage in body["stages"])

    # generate 任务不通过 start 启动
    start = client.post(f"/api/tasks/{task_id}/start")
    _assert_envelope(start, 409, "invalid_state")

    cancel = client.post(f"/api/tasks/{task_id}/cancel")
    assert cancel.status_code == 202, cancel.text
    assert cancel.json() == {"task_id": task_id, "status": "cancelled"}

    detail = client.get(f"/api/tasks/{task_id}").json()
    assert detail["task"]["status"] == "cancelled"
    assert all(stage["status"] == "cancelled" for stage in detail["stages"])
    cancelled_event = detail["events"][-1]
    assert cancelled_event["type"] == "task.cancelled"
    assert cancelled_event["payload"]["preserved_artifacts"] == 0
    assert sorted(cancelled_event["payload"]["cancelled_stages"]) == sorted(
        [
            "intake",
            "explore",
            "pre_review",
            "review",
            "compile",
            "dry_run",
            "commit",
        ]
    )

    # 已取消任务不能再次取消
    again = client.post(f"/api/tasks/{task_id}/cancel")
    _assert_envelope(again, 409, "task_terminal")
