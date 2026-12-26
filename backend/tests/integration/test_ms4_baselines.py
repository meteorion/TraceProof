"""基线 / 清单差异 HTTP 集成测试（T4-7 / G4-4，契约 §3.4）。

全部走 `api_client`（临时 DB + lifespan 自动迁移），不写共享 `data/`。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from traceproof.assets.baselines import BaselineService
from traceproof.assets.manifests import ManifestService
from traceproof.db.base import utcnow
from traceproof.db.models import RunRow

CASE_ID = "TC-SAMPLE-01"
BASE = "/api/baselines"


def _spec(fixtures_dir: Path, case_id: str = CASE_ID) -> dict[str, Any]:
    data = json.loads((fixtures_dir / "sample_spec_draft.json").read_text(encoding="utf-8"))
    data["case_id"] = case_id
    return data


def _setup(api_client: TestClient, fixtures_dir: Path) -> None:
    resp = api_client.post("/api/projects", json={"id": "demo", "name": "Demo Project"})
    assert resp.status_code == 201, resp.text
    resp = api_client.post(
        "/api/cases",
        json={"project_id": "demo", "spec": _spec(fixtures_dir), "actor": "alice"},
    )
    assert resp.status_code == 201, resp.text


def _seed_run(
    api_client: TestClient,
    manifest_id: str,
    *,
    run_id: str = "RUN-261226-001",
    env: str = "test",
) -> None:
    store = api_client.app.state.store
    now = utcnow()
    with Session(store.engine) as session, session.begin():
        session.add(
            RunRow(
                id=run_id,
                task_id=None,
                manifest_id=manifest_id,
                env=env,
                status="completed",
                created_at=now,
            )
        )


def _assert_error(resp: Any, status_code: int, code: str) -> dict[str, Any]:
    assert resp.status_code == status_code, resp.text
    body = resp.json()
    assert "error" in body, body
    assert body["error"]["code"] == code, body
    assert body["error"]["message"]
    return body["error"]


def test_create_and_get_baseline(api_client: TestClient, fixtures_dir: Path) -> None:
    _setup(api_client, fixtures_dir)
    store = api_client.app.state.store
    manifest = ManifestService(store.engine, store=store).create_manifest(env="test", entries=[(CASE_ID, 1)])

    created = api_client.post(
        BASE,
        json={"name": "v1 基线", "manifest_id": manifest.id, "note": "首个基线"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["id"].startswith("BASE-")
    assert body["project_id"] == "demo"
    assert body["name"] == "v1 基线"
    assert body["manifest_id"] == manifest.id
    assert body["note"] == "首个基线"
    assert body["created_by"] == "local"
    assert body["created_at"].endswith("Z")
    assert "entries" not in body

    fetched = api_client.get(f"{BASE}/{body['id']}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json() == body

    missing = api_client.get(f"{BASE}/BASE-261226-999")
    _assert_error(missing, 404, "not_found")


def test_create_baseline_errors(api_client: TestClient, fixtures_dir: Path) -> None:
    _setup(api_client, fixtures_dir)
    store = api_client.app.state.store
    manifest = ManifestService(store.engine, store=store).create_manifest(env="test", entries=[(CASE_ID, 1)])

    missing_manifest = api_client.post(BASE, json={"name": "x", "manifest_id": "MAN-261226-999"})
    _assert_error(missing_manifest, 404, "not_found")

    missing_project = api_client.post(
        BASE,
        json={"name": "x", "manifest_id": manifest.id, "project_id": "nope"},
    )
    _assert_error(missing_project, 404, "not_found")

    invalid = api_client.post(BASE, json={"manifest_id": manifest.id})
    _assert_error(invalid, 422, "validation_error")

    empty_name = api_client.post(BASE, json={"name": "", "manifest_id": manifest.id})
    _assert_error(empty_name, 422, "validation_error")

    bad_manifest_id = api_client.post(BASE, json={"name": "x", "manifest_id": "bad"})
    _assert_error(bad_manifest_id, 422, "validation_error")


def test_run_baseline_diff_without_baseline_is_all_added(api_client: TestClient, fixtures_dir: Path) -> None:
    _setup(api_client, fixtures_dir)
    store = api_client.app.state.store
    manifest = ManifestService(store.engine, store=store).create_manifest(
        env="test", entries=[(CASE_ID, 1), ("TC-OTHER", 2)]
    )
    _seed_run(api_client, manifest.id)

    resp = api_client.get("/api/runs/RUN-261226-001/baseline-diff")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["run_id"] == "RUN-261226-001"
    assert body["manifest_id"] == manifest.id
    assert body["baseline_id"] is None
    assert body["baseline_manifest_id"] is None
    assert body["diff"]["added"] == [
        {"case_id": "TC-OTHER", "case_version": 2},
        {"case_id": CASE_ID, "case_version": 1},
    ]
    assert body["diff"]["removed"] == []
    assert body["diff"]["changed"] == []
    assert body["diff"]["unchanged"] == []


def test_run_baseline_diff_with_baseline(api_client: TestClient, fixtures_dir: Path) -> None:
    _setup(api_client, fixtures_dir)
    store = api_client.app.state.store
    service = ManifestService(store.engine, store=store)
    baseline_manifest = service.create_manifest(
        env="test", entries=[(CASE_ID, 1), ("TC-B02", 2), ("TC-D04", 1)]
    )
    current_manifest = service.create_manifest(
        env="test", entries=[(CASE_ID, 2), ("TC-B02", 2), ("TC-C03", 1)]
    )
    baseline = BaselineService(store.engine, store=store).create_baseline(
        baseline_manifest.id, "v1", project_id="demo"
    )
    _seed_run(api_client, current_manifest.id)

    resp = api_client.get("/api/runs/RUN-261226-001/baseline-diff")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["baseline_id"] == baseline.id
    assert body["baseline_manifest_id"] == baseline_manifest.id
    assert body["manifest_id"] == current_manifest.id
    assert body["diff"]["added"] == [{"case_id": "TC-C03", "case_version": 1}]
    assert body["diff"]["removed"] == [{"case_id": "TC-D04", "case_version": 1}]
    assert body["diff"]["changed"] == [{"case_id": CASE_ID, "baseline_version": 1, "current_version": 2}]
    assert body["diff"]["unchanged"] == [{"case_id": "TC-B02", "case_version": 2}]


def test_run_baseline_diff_unknown_run_is_404(api_client: TestClient) -> None:
    resp = api_client.get("/api/runs/RUN-261226-999/baseline-diff")
    _assert_error(resp, 404, "not_found")


def test_latest_baseline_prefers_newest_for_diff(api_client: TestClient, fixtures_dir: Path) -> None:
    _setup(api_client, fixtures_dir)
    store = api_client.app.state.store
    service = ManifestService(store.engine, store=store)
    first_manifest = service.create_manifest(env="test", entries=[(CASE_ID, 1)])
    second_manifest = service.create_manifest(env="test", entries=[(CASE_ID, 2)])
    current_manifest = service.create_manifest(env="test", entries=[(CASE_ID, 2)])

    baseline_service = BaselineService(store.engine, store=store)
    baseline_service.create_baseline(first_manifest.id, "old", project_id="demo")
    newer = baseline_service.create_baseline(second_manifest.id, "new", project_id="demo")
    _seed_run(api_client, current_manifest.id)

    resp = api_client.get("/api/runs/RUN-261226-001/baseline-diff")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["baseline_id"] == newer.id
    assert body["baseline_manifest_id"] == second_manifest.id
    assert body["diff"]["changed"] == []
    assert body["diff"]["unchanged"] == [{"case_id": CASE_ID, "case_version": 2}]
    assert body["diff"]["added"] == []


def test_baseline_timestamps_are_utc(api_client: TestClient, fixtures_dir: Path) -> None:
    _setup(api_client, fixtures_dir)
    store = api_client.app.state.store
    manifest = ManifestService(store.engine, store=store).create_manifest(env="test", entries=[(CASE_ID, 1)])
    created = api_client.post(BASE, json={"name": "utc", "manifest_id": manifest.id})
    assert created.status_code == 201, created.text
    created_at = datetime.fromisoformat(created.json()["created_at"].replace("Z", "+00:00"))
    assert created_at.tzinfo == UTC
