"""T4-9 MS4 门禁集成：集合引用反查 / 受影响集合 / 删除与废弃契约。

- 引用反查：一个用例被 N 个集合引用，``GET /api/cases/{id}/sets`` 返回全部 N 个。
- 受影响集合：``SetsService.list_case_sets`` 与 ``SetsService.sets_referencing_set``
  （集合删除 / 归档前的受影响查询实现；契约未提供用例 / 集合删除端点）。
- 删除 / 废弃：``DELETE /api/sets/{id}`` 不存在（405）；``PATCH`` 归档可用；
  归档集合不出现在运行选择列表（``docs/contracts/ms4-api-contract.md:186``），
  且按错误表（:399）归档集合执行返回 409 ``invalid_state``。
"""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from traceproof.api.app import create_app
from traceproof.assets.sets import SetsService

pytestmark = pytest.mark.integration


# ------------------------------------------------------------------ 客户端 / 演示 SUT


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
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(tmp_path / "gate-sets.db"))
    monkeypatch.setenv("TRACEPROOF_EVIDENCE__ROOT", str(tmp_path / "evidence"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__DEMO_BASE_URL", base_url)
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASES_DIR", str(tmp_path / "cases"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASE_TIMEOUT_S", "90")
    monkeypatch.setenv("TRACEPROOF_EXECUTOR", "auto")
    monkeypatch.setenv("TRACEPROOF_WORKER_LEASE_TTL_S", "10")
    with TestClient(create_app()) as client:
        yield client


# ------------------------------------------------------------------ 用例 / 集合构造


def _demo_spec(case_id: str, *, priority: str = "P1") -> dict[str, Any]:
    basis = {"basis": "human_confirmed", "confirmed_by": "tester"}
    return {
        "case_id": case_id,
        "version": 1,
        "status": "draft",
        "title": f"集合门禁用例 {case_id}",
        "priority": priority,
        "scenario_type": "normal",
        "authority": "L1",
        "origin": {"source_type": "manual", "source_id": "t4-9-gate", "note": "集合门禁"},
        "tags": ["gate-sets"],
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


def _setup_project(client: TestClient) -> None:
    response = client.post("/api/projects", json={"id": "demo", "name": "Demo Project"})
    assert response.status_code == 201, response.text


def _transition(client: TestClient, case_id: str, to_status: str) -> None:
    response = client.post(
        f"/api/cases/{case_id}/transitions",
        json={"to_status": to_status, "actor": "local"},
    )
    assert response.status_code == 200, response.text


def _create_active_case(client: TestClient, case_id: str, *, priority: str = "P1") -> None:
    created = client.post(
        "/api/cases",
        json={"project_id": "demo", "spec": _demo_spec(case_id, priority=priority), "actor": "alice"},
    )
    assert created.status_code == 201, created.text
    _transition(client, case_id, "reviewed")
    _transition(client, case_id, "active")


def _filter(field: str, operator: str, values: list[str]) -> dict[str, Any]:
    return {"op": "filter", "field": field, "operator": operator, "values": values}


def _ref(set_id: str) -> dict[str, Any]:
    return {"op": "ref", "set_id": set_id}


def _union(*operands: dict[str, Any]) -> dict[str, Any]:
    return {"op": "union", "operands": list(operands)}


def _diff(include: dict[str, Any], exclude: dict[str, Any]) -> dict[str, Any]:
    return {"op": "diff", "include": include, "exclude": exclude}


def _static(client: TestClient, set_id: str, *case_ids: str) -> None:
    payload = {
        "id": set_id,
        "name": f"集合 {set_id}",
        "project_id": "demo",
        "kind": "static",
        "refs": [{"case_id": case_id} for case_id in case_ids],
    }
    response = client.post("/api/sets", json=payload)
    assert response.status_code == 201, response.text


def _dynamic(client: TestClient, set_id: str, rule: dict[str, Any]) -> None:
    payload = {
        "id": set_id,
        "name": f"集合 {set_id}",
        "project_id": "demo",
        "kind": "dynamic",
        "rule": rule,
    }
    response = client.post("/api/sets", json=payload)
    assert response.status_code == 201, response.text


def _service(client: TestClient) -> SetsService:
    store = client.app.state.store
    service: SetsService = SetsService(store.engine, store=store)
    return service


# ------------------------------------------------------------------ 引用反查 / 受影响集合


def test_case_reverse_lookup_counts_all_referencing_sets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    target = "TC-GATE-REF"
    other = "TC-GATE-REF-OTHER"
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, target, priority="P1")
        _create_active_case(client, other, priority="P2")

        # 静态集合：3 个直接引用 target，1 个引用 other，1 个作为动态嵌套基底
        _static(client, "gate-ref-1", target)
        _static(client, "gate-ref-2", target)
        _static(client, "gate-ref-3", target)
        _static(client, "gate-ref-other", other)
        _static(client, "gate-ref-base", target)

        # 动态集合：a 并引用 base + P1 过滤；b 差 a；c 并 b + ref gate-ref-1
        _dynamic(client, "gate-dyn-a", _union(_ref("gate-ref-base"), _filter("priority", "in", ["P1"])))
        _dynamic(client, "gate-dyn-b", _diff(_ref("gate-dyn-a"), _filter("priority", "in", ["P9"])))
        _dynamic(client, "gate-dyn-c", _union(_ref("gate-dyn-b"), _ref("gate-ref-1")))

        resp = client.get(f"/api/cases/{target}/sets")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["case_id"] == target
        ids = [item["id"] for item in body["sets"]]
        expected = [
            "gate-dyn-a",
            "gate-dyn-b",
            "gate-dyn-c",
            "gate-ref-1",
            "gate-ref-2",
            "gate-ref-3",
            "gate-ref-base",
        ]
        assert ids == expected  # 被 7 个集合引用，按 id 升序
        assert len(body["sets"]) == 7
        for item in body["sets"]:
            assert set(item) == {"id", "name", "kind", "status"}
            assert item["status"] == "draft"
        kinds = {item["id"]: item["kind"] for item in body["sets"]}
        assert kinds["gate-ref-1"] == "static"
        assert kinds["gate-dyn-a"] == "dynamic"

        other_resp = client.get(f"/api/cases/{other}/sets")
        assert other_resp.status_code == 200, other_resp.text
        assert [item["id"] for item in other_resp.json()["sets"]] == ["gate-ref-other"]

        service = _service(client)
        service_refs = service.list_case_sets(target)
        assert [item.id for item in service_refs.sets] == expected
        assert [item.id for item in service.list_case_sets(other).sets] == ["gate-ref-other"]


def test_affected_sets_transitive_query_before_delete_or_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, "TC-GATE-AFFECT-A")
        _static(client, "gate-affect-base", "TC-GATE-AFFECT-A")
        _dynamic(
            client,
            "gate-affect-d1",
            _union(_ref("gate-affect-base"), _filter("priority", "in", ["P1"])),
        )
        _dynamic(
            client,
            "gate-affect-d2",
            _diff(_ref("gate-affect-d1"), _filter("priority", "in", ["P9"])),
        )
        _dynamic(
            client,
            "gate-affect-d3",
            _union(_ref("gate-affect-d2"), _ref("gate-affect-base")),
        )

        service = _service(client)
        # 直接与传递引用都计入受影响集合，结果升序、不含自身
        assert service.sets_referencing_set("gate-affect-base") == (
            "gate-affect-d1",
            "gate-affect-d2",
            "gate-affect-d3",
        )
        assert service.sets_referencing_set("gate-affect-d1") == (
            "gate-affect-d2",
            "gate-affect-d3",
        )
        assert service.sets_referencing_set("gate-affect-d2") == ("gate-affect-d3",)
        assert service.sets_referencing_set("gate-affect-d3") == ()

        reverse = client.get("/api/cases/TC-GATE-AFFECT-A/sets")
        assert reverse.status_code == 200, reverse.text
        assert [item["id"] for item in reverse.json()["sets"]] == [
            "gate-affect-base",
            "gate-affect-d1",
            "gate-affect-d2",
            "gate-affect-d3",
        ]


# ------------------------------------------------------------------ 删除 / 归档契约


def test_delete_set_endpoint_absent_and_archive_still_returns_affected_sets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, "TC-GATE-DEL-A")
        _static(client, "gate-del-parent", "TC-GATE-DEL-A")
        _dynamic(
            client,
            "gate-del-dep",
            _union(_ref("gate-del-parent"), _filter("priority", "in", ["P1"])),
        )
        _dynamic(
            client,
            "gate-del-dep2",
            _diff(_ref("gate-del-dep"), _filter("priority", "in", ["P9"])),
        )

        service = _service(client)
        assert service.sets_referencing_set("gate-del-parent") == (
            "gate-del-dep",
            "gate-del-dep2",
        )

        # 契约未提供集合删除端点：DELETE 不被允许（405），不会绕过受影响集合保护
        deleted = client.delete("/api/sets/gate-del-parent")
        assert deleted.status_code == 405, deleted.text
        deleted_dep = client.delete("/api/sets/gate-del-dep")
        assert deleted_dep.status_code == 405, deleted_dep.text

        still_listed = client.get("/api/sets", params={"project_id": "demo"})
        assert still_listed.status_code == 200, still_listed.text
        by_id = {item["id"]: item for item in still_listed.json()["items"]}
        assert by_id["gate-del-parent"]["status"] == "draft"
        resolved = client.get("/api/sets/gate-del-parent/resolve")
        assert resolved.status_code == 200, resolved.text
        assert [member["case_id"] for member in resolved.json()["members"]] == ["TC-GATE-DEL-A"]

        # 归档（废弃）前可通过受影响集合查询得到引用方；PATCH 不带提示/拒绝字段
        archived = client.patch("/api/sets/gate-del-parent", json={"status": "archived"})
        assert archived.status_code == 200, archived.text
        archived_body = archived.json()
        assert archived_body["id"] == "gate-del-parent"
        assert archived_body["status"] == "archived"
        assert "affected" not in archived_body
        assert "dependents" not in archived_body
        assert "warnings" not in archived_body

        # 归档后集合仍可查询，受影响集合查询仍可复用
        assert service.sets_referencing_set("gate-del-parent") == (
            "gate-del-dep",
            "gate-del-dep2",
        )
        listed = client.get("/api/sets", params={"status": "archived"})
        assert listed.status_code == 200, listed.text
        assert [item["id"] for item in listed.json()["items"]] == ["gate-del-parent"]

        # 反查结果包含已归档集合（契约：归档集合仍可查询）
        reverse = client.get("/api/cases/TC-GATE-DEL-A/sets")
        assert reverse.status_code == 200, reverse.text
        assert [item["id"] for item in reverse.json()["sets"]] == [
            "gate-del-dep",
            "gate-del-dep2",
            "gate-del-parent",
        ]


def test_archived_set_run_is_rejected_with_invalid_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    _reset_demo(demo_sut_url)
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        _setup_project(client)
        _create_active_case(client, "TC-GATE-ARCH-A")
        _static(client, "gate-archived-set", "TC-GATE-ARCH-A")
        archived = client.patch("/api/sets/gate-archived-set", json={"status": "archived"})
        assert archived.status_code == 200, archived.text
        assert archived.json()["status"] == "archived"

        response = client.post("/api/runs", json={"set_id": "gate-archived-set", "env": "demo"})
        assert response.status_code == 409, (
            f"归档集合执行应 409 invalid_state，实际 {response.status_code}: {response.text}"
        )
        error = response.json()["error"]
        assert error["code"] == "invalid_state"
