"""MS3 V4 集成：真实链路（任务 → 拆解 → 草稿 → 评审 → 编译 → dry-run → 改草稿）
触发按 case 收敛的下游重置。

不手工 seed 生产用的 stage/artifact，所有下游记录都来自公开 API/服务。
"""

from __future__ import annotations

import copy
import json
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.fixtures.fake_gateway import FakeModelGateway
from traceproof.api.app import create_app
from traceproof.db.models import ArtifactRow, StageRow, TaskRow

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
PRD_PATH = REPO_ROOT / "examples" / "prd" / "settlement.md"
CASE_ID = "TC-V4-RESET"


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
def _client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    base_url: str,
    repo_path: Path,
) -> Iterator[TestClient]:
    db_path = tmp_path / "v4-reset-chain.db"
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(db_path))
    monkeypatch.setenv("TRACEPROOF_EVIDENCE__ROOT", str(tmp_path / "evidence"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__DEMO_BASE_URL", base_url)
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASES_DIR", str(tmp_path / "cases"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASE_TIMEOUT_S", "90")
    monkeypatch.setenv("TRACEPROOF_DRY_RUN__ATTEMPTS", "1")
    with TestClient(create_app()) as client:
        client.app.state.cases_repo_path = str(repo_path)
        yield client


def _anchor_at(anchors: list[dict], line_start: int) -> dict:
    matches = [anchor for anchor in anchors if anchor.get("line_start") == line_start]
    assert len(matches) == 1, f"期望第 {line_start} 行唯一锚点，实际 {matches}"
    return matches[0]


def test_v4_downstream_reset_through_public_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    repo = tmp_path / "cases-repo"
    with _client(tmp_path, monkeypatch, demo_sut_url, repo) as client:
        project = client.post("/api/projects", json={"id": "demo", "name": "Demo"})
        assert project.status_code == 201, project.text
        source_resp = client.post(
            "/api/projects/demo/sources",
            json={
                "kind": "prd",
                "title": "结算与支付（示例）",
                "content": PRD_PATH.read_text(encoding="utf-8"),
            },
        )
        assert source_resp.status_code == 201, source_resp.text
        source = source_resp.json()
        anchor = _anchor_at(source["anchors"], 37)

        task_resp = client.post(
            "/api/tasks",
            json={
                "type": "generate",
                "entry": "prd",
                "project_id": "demo",
                "env": "test",
                "goal": f"生成结算用例（目标 {CASE_ID}）",
                "source": source["id"],
            },
        )
        assert task_resp.status_code == 201, task_resp.text
        task = task_resp.json()
        assert task["status"] == "waiting_human"
        task_id = task["task_id"]

        gateway = FakeModelGateway(
            [
                {
                    "candidates": [
                        {
                            "title": "小计低于 ¥200 时 CUT30 不可用并提示未达到使用门槛",
                            "preconditions": ["买家已登录", "购物车有可结算商品"],
                            "steps": [
                                {"action": "打开结算页", "target": "/checkout", "input": {}},
                                {"action": "减少商品数量", "target": "qty-minus-SKU-001", "input": {}},
                                {"action": "使用 CUT30 券", "target": "CUT30", "input": {}},
                            ],
                            "data": {"coupon": "CUT30"},
                            "suggested_expected": "未达到使用门槛",
                            "expected_basis": "l1_source",
                            "anchor_key": anchor["anchor_key"],
                            "quote": anchor["quote"],
                            "ac_refs": ["AC-1"],
                        }
                    ]
                }
            ]
        )
        client.app.state.model_gateway = gateway
        decomposed = client.post(
            "/api/generate/decompose",
            json={
                "project_id": "demo",
                "source_id": source["id"],
                "task_id": task_id,
            },
        )
        assert decomposed.status_code == 200, decomposed.text
        body = decomposed.json()
        assert body["task_id"] == task_id
        assert len(body["candidates"]) == 1
        assert len(body["confirmation_points"]) == 1
        candidate = body["candidates"][0]

        for point in body["confirmation_points"]:
            resolved = client.post(
                f"/api/confirmation-points/{point['id']}/resolve",
                json={"action": "adopt", "actor": "tester"},
            )
            assert resolved.status_code == 200, resolved.text
            assert resolved.json()["candidate"]["status"] == "adopted"

        spec = {
            "case_id": CASE_ID,
            "version": 1,
            "status": "draft",
            "title": candidate["title"],
            "priority": "P1",
            "scenario_type": "normal",
            "authority": "L1",
            "origin": {
                "source_type": "prd",
                "source_id": source["id"],
                "citation": candidate["citation"],
            },
            "tags": ["settlement"],
            "journey": "J1 结算主路径",
            "preconditions": ["买家已登录"],
            "data": {"coupon": "CUT30"},
            "steps": [
                {"key": "s1", "action": "goto", "target": "/login", "input": {}},
                {"key": "s2", "action": "click", "target": "[data-testid='quick-buyer']", "input": {}},
                {
                    "key": "s3",
                    "action": "wait_selector",
                    "target": "[data-testid='cart-subtotal']",
                    "input": {},
                },
                {
                    "key": "s4",
                    "action": "click",
                    "target": "[data-testid='qty-minus-SKU-001']",
                    "input": {},
                },
                {"key": "s5", "action": "click", "target": "[data-testid='go-checkout']", "input": {}},
                {
                    "key": "s6",
                    "action": "wait_selector",
                    "target": "[data-testid='payable-amount']",
                    "input": {},
                },
                {
                    "key": "s7",
                    "action": "fill",
                    "target": "[data-testid='coupon-code']",
                    "input": {"value": "CUT30"},
                },
                {"key": "s8", "action": "click", "target": "[data-testid='apply-coupon']", "input": {}},
                {
                    "key": "s9",
                    "action": "wait_text",
                    "target": "[data-testid='coupon-hint']",
                    "input": {"contains": "未达到使用门槛"},
                },
            ],
            "assertions": [
                {
                    "key": "a1",
                    "kind": "ui_text",
                    "target": "[data-testid='coupon-hint']",
                    "step_key": "s9",
                    "comparator": "eq",
                    "expected": "未达到使用门槛",
                    "basis": "l1_source",
                    "citation": candidate["citation"],
                }
            ],
            "created_at": "2026-12-26T00:00:00Z",
            "created_by": "tester",
        }
        created = client.post(
            "/api/projects/demo/specs",
            json={"spec": spec, "actor": "tester", "task_id": task_id},
        )
        assert created.status_code == 201, created.text
        base = f"/api/projects/demo/specs/{CASE_ID}/versions/1"
        reviewed = client.post(f"{base}/review", json={"action": "approve", "actor": "reviewer"})
        assert reviewed.status_code == 200, reviewed.text

        _reset_demo(demo_sut_url)
        compiled = client.post(f"{base}/compile", json={})
        assert compiled.status_code == 200, compiled.text
        assert compiled.json()["status"] == "compiled", compiled.text
        dry = client.post(f"{base}/dry-run", json={})
        assert dry.status_code == 200, dry.text
        assert dry.json()["status"] == "passed", dry.text

        modified = copy.deepcopy(spec)
        modified["notes"] = "v2：调整说明后需重置下游"
        saved = client.put(
            f"/api/projects/demo/specs/{CASE_ID}/draft",
            json={"spec": modified, "actor": "tester"},
        )
        assert saved.status_code == 200, saved.text
        saved_body = saved.json()
        assert saved_body["spec_version"]["version"] == 2
        downstream = saved_body["downstream"]
        assert downstream["reset_stages"] == ["compile", "dry_run"]
        assert downstream["artifacts_marked_stale"] >= 2
        assert downstream["task_status"] == "waiting_human"

        detail = client.get(f"/api/tasks/{task_id}")
        assert detail.status_code == 200, detail.text
        detail_body = detail.json()
        assert detail_body["task"]["status"] == "waiting_human"
        stages_by_key = {stage["key"]: stage for stage in detail_body["stages"]}
        for key in ("compile", "dry_run"):
            stage = stages_by_key[key]
            assert stage["status"] == "pending"
            assert stage["attempt"] == 0
            assert stage["error"] is None

        store = client.app.state.store
        with Session(store.engine) as session:
            task_row = session.get(TaskRow, task_id)
            assert task_row is not None and task_row.status == "waiting_human"
            stage_rows = {
                row.key: row for row in session.scalars(select(StageRow).where(StageRow.task_id == task_id))
            }
            for key in ("compile", "dry_run"):
                assert stage_rows[key].status == "pending"
                assert stage_rows[key].attempt == 0
                assert stage_rows[key].error_json is None
            artifacts = list(session.scalars(select(ArtifactRow).where(ArtifactRow.task_id == task_id)))
            assert {artifact.kind for artifact in artifacts} == {"compile", "dry_run"}
            assert all(artifact.status == "stale" for artifact in artifacts)
    _reset_demo(demo_sut_url)
