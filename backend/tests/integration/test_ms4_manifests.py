"""运行清单 HTTP 集成测试（T4-7 / G4-4）。

清单的生成 / 查询 / 历史重放走 `ManifestService`（T4-8 也复用同一接口），
HTTP 侧验证 `GET /api/manifests/{manifest_id}`（MS2 既有路由）与 T4-7 路由不再返回 501。
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from traceproof.assets.manifests import ManifestService, create_manifest_for_cases
from traceproof.core.contracts.manifest import manifest_digest

CASE_ID = "TC-SAMPLE-01"


def _spec(fixtures_dir: Path, case_id: str = CASE_ID) -> dict:
    data = json.loads((fixtures_dir / "sample_spec_draft.json").read_text(encoding="utf-8"))
    data["case_id"] = case_id
    return data


def _setup_project(api_client: TestClient) -> None:
    resp = api_client.post("/api/projects", json={"id": "demo", "name": "Demo Project"})
    assert resp.status_code == 201, resp.text


def _create_case(api_client: TestClient, fixtures_dir: Path, case_id: str = CASE_ID) -> None:
    resp = api_client.post(
        "/api/cases",
        json={"project_id": "demo", "spec": _spec(fixtures_dir, case_id), "actor": "alice"},
    )
    assert resp.status_code == 201, resp.text


def test_create_and_get_manifest_via_http(api_client: TestClient, fixtures_dir: Path) -> None:
    _setup_project(api_client)
    _create_case(api_client, fixtures_dir)
    store = api_client.app.state.store
    manifest = create_manifest_for_cases(store, [CASE_ID], env="test", created_by="alice")
    assert manifest.mode.value == "cases"
    assert manifest.hash == manifest_digest(None, "test", manifest.entries)

    resp = api_client.get(f"/api/manifests/{manifest.id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["id"] == manifest.id
    assert body["env"] == "test"
    assert body["mode"] == "cases"
    assert body["hash"] == manifest.hash
    assert body["entries"] == [{"case_id": CASE_ID, "case_version": 1, "priority": "P1"}]

    service = ManifestService(store.engine, store=store)
    replay = service.replay_manifest(manifest.id)
    assert replay == manifest

    missing = api_client.get("/api/manifests/MAN-261226-999")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_manifest_history_visible_through_service_list(api_client: TestClient, fixtures_dir: Path) -> None:
    _setup_project(api_client)
    _create_case(api_client, fixtures_dir)
    store = api_client.app.state.store
    service = ManifestService(store.engine, store=store)
    first = service.create_manifest(env="test", entries=[(CASE_ID, 1)])
    second = service.create_manifest(manifest_id=first.id)
    listed = service.list_manifests(env="test")
    assert [item.id for item in listed] == [second.id, first.id]
    assert listed[0].mode.value == "replay"
    assert listed[0].entries == first.entries
    assert listed[0].hash == first.hash
