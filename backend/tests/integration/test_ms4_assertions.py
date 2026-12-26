"""集成：断言模板库 + 定位器注册表（MS4 T4-2 / G4-2）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from traceproof.db.models import CaseEntityRow

pytestmark = pytest.mark.integration

PROJECT = "proj-demo"
CASE = "TC-0142"


@pytest.fixture
def seeded_client(api_client: TestClient) -> TestClient:
    created = api_client.post("/api/projects", json={"id": PROJECT, "name": "结算演示项目"})
    assert created.status_code in (200, 201), created.text
    store = api_client.app.state.store  # type: ignore[attr-defined]
    now = datetime.now(UTC)
    with Session(store.engine) as session:
        session.add(
            CaseEntityRow(
                id=CASE,
                project_id=PROJECT,
                title="提交订单",
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()
    return api_client


def _assertion_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "project_id": PROJECT,
        "name": "提交成功提示",
        "kind": "ui_text",
        "description": "提交订单后展示成功提示",
        "template": {
            "kind": "ui_text",
            "target": "{{target}}",
            "step_key": "s1",
            "comparator": "eq",
            "expected": "{{expected}}",
        },
        "basis": "l1_source",
        "origin_ref": "PRD-142#§3.2 AC-3",
    }
    payload.update(overrides)
    return payload


def test_builtin_templates_catalog_and_validation(seeded_client: TestClient) -> None:
    response = seeded_client.get("/api/assertions/templates")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 4
    assert {item["kind"] for item in items} == {
        "ui_text",
        "ui_state",
        "network",
        "api_json",
    }
    assert {item["category"] for item in items} == {"ui", "network", "api_json"}

    ui_only = seeded_client.get("/api/assertions/templates", params={"category": "ui"})
    assert ui_only.status_code == 200
    assert {item["kind"] for item in ui_only.json()["items"]} == {
        "ui_text",
        "ui_state",
    }
    bad = seeded_client.get("/api/assertions/templates", params={"category": "db"})
    assert bad.status_code == 422


def test_assertion_create_list_get_and_evidence_rules(
    seeded_client: TestClient,
) -> None:
    first = seeded_client.post("/api/assertions", json=_assertion_payload())
    assert first.status_code == 201, first.text
    created = first.json()
    assert created["id"].startswith("AD-")
    assert created["project_id"] == PROJECT
    assert created["status"] == "active"
    assert created["basis"] == "l1_source"
    assert created["origin_ref"] == "PRD-142#§3.2 AC-3"
    assert created["template"]["target"] == "{{target}}"
    assert created["created_at"].endswith("Z")
    assert created["updated_at"].endswith("Z")

    second = seeded_client.post(
        "/api/assertions",
        json=_assertion_payload(
            name="接口返回成功",
            kind="api_json",
            template={
                "kind": "api_json",
                "target": "{{request}}#{{json_path}}",
                "comparator": "eq",
                "expected": "{{expected}}",
            },
            basis="human_confirmed",
            origin_ref="human:qa-zhang",
        ),
    )
    assert second.status_code == 201, second.text
    assert second.json()["kind"] == "api_json"

    listed = seeded_client.get("/api/assertions", params={"project_id": PROJECT})
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] == 2
    assert [item["id"] for item in body["items"]] == [
        created["id"],
        second.json()["id"],
    ]

    by_kind = seeded_client.get("/api/assertions", params={"project_id": PROJECT, "kind": "api_json"})
    assert [item["id"] for item in by_kind.json()["items"]] == [second.json()["id"]]

    fetched = seeded_client.get(f"/api/assertions/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == created

    assert seeded_client.get("/api/assertions/AD-missing").status_code == 404


def test_assertion_post_rejects_bad_inputs_and_duplicates(
    seeded_client: TestClient,
) -> None:
    created = seeded_client.post("/api/assertions", json=_assertion_payload())
    assert created.status_code == 201

    duplicate = seeded_client.post("/api/assertions", json=_assertion_payload())
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"
    assert duplicate.json()["error"]["details"]["existing_id"] == created.json()["id"]

    unknown_field = seeded_client.post(
        "/api/assertions", json={**_assertion_payload(name="x"), "unexpected": 1}
    )
    assert unknown_field.status_code == 422

    no_evidence = seeded_client.post(
        "/api/assertions",
        json=_assertion_payload(name="无据", origin_ref="随便写的来源"),
    )
    assert no_evidence.status_code == 422
    assert no_evidence.json()["error"]["code"] == "validation_error"

    bad_kind = seeded_client.post(
        "/api/assertions",
        json=_assertion_payload(
            name="DB 未支持",
            kind="db",
            template={"kind": "db", "target": "{{target}}"},
            origin_ref="human:qa",
            basis="human_confirmed",
        ),
    )
    assert bad_kind.status_code == 422

    bad_template_kind = seeded_client.post(
        "/api/assertions",
        json=_assertion_payload(
            name="模板不一致",
            template={"kind": "ui_state", "target": "{{target}}"},
            origin_ref="human:qa",
            basis="human_confirmed",
        ),
    )
    assert bad_template_kind.status_code == 422

    missing_project = seeded_client.post(
        "/api/assertions", json=_assertion_payload(project_id="no-such-project")
    )
    assert missing_project.status_code == 404
    assert missing_project.json()["error"]["code"] == "not_found"


def test_locator_create_priorities_dedupe_conflict_and_listing(
    seeded_client: TestClient,
) -> None:
    role = seeded_client.post(
        "/api/locators",
        json={
            "project_id": PROJECT,
            "case_id": CASE,
            "name": "提交订单按钮",
            "strategy": "role",
            "value": 'button[name="提交订单"]',
        },
    )
    assert role.status_code == 201, role.text
    role_body = role.json()
    assert role_body["id"].startswith("LOC-")
    assert role_body["rank"] == 10
    assert role_body["status"] == "active"
    assert role_body["case_id"] == CASE

    testid = seeded_client.post(
        "/api/locators",
        json={
            "project_id": PROJECT,
            "case_id": CASE,
            "name": "成功提示",
            "strategy": "testid",
            "value": "toast-success",
        },
    )
    assert testid.status_code == 201
    assert testid.json()["rank"] == 20

    css = seeded_client.post(
        "/api/locators",
        json={
            "project_id": PROJECT,
            "case_id": CASE,
            "name": "旧样式",
            "strategy": "css",
            "value": "#legacy-submit",
            "rank": 150,
        },
    )
    assert css.status_code == 201
    assert css.json()["rank"] == 150

    reused = seeded_client.post(
        "/api/locators",
        json={
            "project_id": PROJECT,
            "case_id": CASE,
            "name": "换个名字仍复用",
            "strategy": "role",
            "value": 'button[name="提交订单"]',
            "rank": 19,
        },
    )
    assert reused.status_code == 201
    assert reused.json()["id"] == role_body["id"]
    assert reused.json()["name"] == "提交订单按钮"
    assert reused.json()["rank"] == 10

    conflict = seeded_client.post(
        "/api/locators",
        json={
            "project_id": PROJECT,
            "case_id": CASE,
            "name": "提交订单按钮",
            "strategy": "testid",
            "value": "other-submit",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "conflict"
    assert conflict.json()["error"]["details"]["existing_id"] == role_body["id"]

    listed = seeded_client.get("/api/locators", params={"case_id": CASE})
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [
        role_body["id"],
        testid.json()["id"],
        css.json()["id"],
    ]
    assert listed.json()["total"] == 3

    active = seeded_client.get("/api/locators", params={"case_id": CASE, "status": "active"})
    assert active.json()["total"] == 3
    assert seeded_client.get("/api/locators", params={"status": "stale"}).json()["total"] == 0

    single = seeded_client.get(f"/api/locators/{role_body['id']}")
    assert single.status_code == 200
    assert single.json() == role_body
    assert seeded_client.get("/api/locators/LOC-missing").status_code == 404


def test_locator_post_rejects_unknown_case_and_bad_rank(
    seeded_client: TestClient,
) -> None:
    missing_case = seeded_client.post(
        "/api/locators",
        json={
            "project_id": PROJECT,
            "case_id": "TC-9999",
            "name": "不存在用例",
            "strategy": "css",
            "value": "#x",
        },
    )
    assert missing_case.status_code == 404
    assert missing_case.json()["error"]["code"] == "not_found"

    bad_rank = seeded_client.post(
        "/api/locators",
        json={
            "project_id": PROJECT,
            "name": "错误优先级",
            "strategy": "role",
            "value": "button",
            "rank": 50,
        },
    )
    assert bad_rank.status_code == 422

    bad_strategy = seeded_client.post(
        "/api/locators",
        json={
            "project_id": PROJECT,
            "name": "错误策略",
            "strategy": "xpath",
            "value": "//button",
        },
    )
    assert bad_strategy.status_code == 422

    unknown_field = seeded_client.post(
        "/api/locators",
        json={
            "project_id": PROJECT,
            "name": "多字段",
            "strategy": "role",
            "value": "button",
            "unexpected": True,
        },
    )
    assert unknown_field.status_code == 422


def test_locator_static_staleness_check_updates_registry(
    seeded_client: TestClient,
) -> None:
    created = seeded_client.post(
        "/api/locators",
        json={
            "project_id": PROJECT,
            "case_id": CASE,
            "name": "旧样式提交按钮",
            "strategy": "css",
            "value": "#legacy-submit",
        },
    )
    assert created.status_code == 201
    locator_id = created.json()["id"]

    stale = seeded_client.post(
        f"/api/locators/{locator_id}/check",
        json={
            "elements": [
                {"role": "button", "name": "提交订单", "testid": "submit-btn"},
                {"role": "button", "name": "取消", "testid": "cancel-btn"},
            ],
            "hint": "提交",
        },
    )
    assert stale.status_code == 200, stale.text
    stale_body = stale.json()
    assert stale_body["id"] == locator_id
    assert stale_body["status"] == "stale"
    assert stale_body["candidate_replacement"] == 'button[name="提交订单"]'
    assert stale_body["stale_reason"] is not None
    assert 'button[name="提交订单"]' in stale_body["stale_reason"]
    assert stale_body["last_seen_at"] is None

    listed_stale = seeded_client.get("/api/locators", params={"case_id": CASE, "status": "stale"})
    assert [item["id"] for item in listed_stale.json()["items"]] == [locator_id]

    recovered = seeded_client.post(
        f"/api/locators/{locator_id}/check",
        json={"elements": [{"css": ["#legacy-submit"]}]},
    )
    assert recovered.status_code == 200
    recovered_body = recovered.json()
    assert recovered_body["status"] == "active"
    assert recovered_body["candidate_replacement"] is None
    assert recovered_body["stale_reason"] is None
    assert recovered_body["last_seen_at"] is not None

    assert seeded_client.post("/api/locators/LOC-missing/check", json={"elements": []}).status_code == 404
    assert (
        seeded_client.post(
            f"/api/locators/{locator_id}/check",
            json={"elements": [{"unexpected": 1}]},
        ).status_code
        == 422
    )
    assert (
        seeded_client.post(
            f"/api/locators/{locator_id}/check",
            json={"elements": [], "unexpected": True},
        ).status_code
        == 422
    )
