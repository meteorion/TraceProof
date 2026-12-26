"""MS3 V2 集成：示例 PRD（settlement.md）两条 AC 的生成全链。

链路：PRD 来源 → 拆解（脚本化模型）→ 候选带原句引用 → 确认采用 →
CaseSpec 草稿 → 评审 → 编译 → dry-run（真实 Runner + demo SUT）→ 入库 active v1。
"""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.fixtures.fake_gateway import FakeModelGateway
from traceproof.api.app import create_app

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
PRD_PATH = REPO_ROOT / "examples" / "prd" / "settlement.md"
CASE_AC1 = "TC-V2-AC1"
CASE_AC3 = "TC-V2-AC3"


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
    db_path = tmp_path / "v2-chain.db"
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


def _anchor_containing(anchors: list[dict], needle: str) -> dict:
    matches = [anchor for anchor in anchors if needle in anchor.get("quote", "")]
    assert len(matches) == 1, f"期望包含 {needle!r} 的唯一锚点，实际 {matches}"
    return matches[0]


def _spec_body(
    case_id: str,
    *,
    source_id: str,
    citation: dict,
    title: str,
    steps: list[dict],
    assertions: list[dict],
) -> dict:
    return {
        "case_id": case_id,
        "version": 1,
        "status": "draft",
        "title": title,
        "priority": "P1",
        "scenario_type": "normal",
        "authority": "L1",
        "origin": {"source_type": "prd", "source_id": source_id, "citation": citation},
        "tags": ["settlement"],
        "journey": "J1 结算主路径",
        "preconditions": ["买家已登录"],
        "data": {"coupon": "CUT30"},
        "steps": steps,
        "assertions": assertions,
        "created_at": "2026-12-26T00:00:00Z",
        "created_by": "tester",
    }


def _run_full_chain(client: TestClient, spec: dict, case_id: str) -> dict:
    created = client.post(
        "/api/projects/demo/specs",
        json={"spec": spec, "actor": "tester"},
    )
    assert created.status_code == 201, created.text
    base = f"/api/projects/demo/specs/{case_id}/versions/1"
    reviewed = client.post(f"{base}/review", json={"action": "approve", "actor": "reviewer"})
    assert reviewed.status_code == 200, reviewed.text
    compiled = client.post(f"{base}/compile", json={})
    assert compiled.status_code == 200, compiled.text
    assert compiled.json()["status"] == "compiled", compiled.text
    dry = client.post(f"{base}/dry-run", json={})
    assert dry.status_code == 200, dry.text
    assert dry.json()["status"] == "passed", dry.text
    committed = client.post(f"{base}/commit", json={"actor": "tester"})
    assert committed.status_code == 200, committed.text
    assert committed.json()["status"] == "active", committed.text
    return committed.json()


def test_v2_prd_two_acs_full_chain_to_active_v1(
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
        anchor_ac1 = _anchor_at(source["anchors"], 37)
        anchor_ac3 = _anchor_containing(source["anchors"], "实付金额 = (218 − 30) × 0.9 = ¥169.20")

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
                            "anchor_key": anchor_ac1["anchor_key"],
                            "quote": anchor_ac1["quote"],
                            "ac_refs": ["AC-1"],
                        },
                        {
                            "title": "会员使用 CUT30 券后按 9 折结算实付 ¥169.20",
                            "preconditions": ["买家已登录", "购物车有可结算商品"],
                            "steps": [
                                {"action": "打开结算页", "target": "/checkout", "input": {}},
                                {"action": "勾选会员折扣", "target": "member-discount", "input": {}},
                                {"action": "使用 CUT30 券", "target": "CUT30", "input": {}},
                                {"action": "提交订单", "target": "submit-order", "input": {}},
                            ],
                            "data": {"coupon": "CUT30"},
                            "suggested_expected": "¥169.20",
                            "expected_basis": "l1_source",
                            "anchor_key": anchor_ac3["anchor_key"],
                            "quote": anchor_ac3["quote"],
                            "ac_refs": ["AC-3"],
                        },
                    ]
                }
            ]
        )
        client.app.state.model_gateway = gateway
        decomposed = client.post(
            "/api/generate/decompose",
            json={"project_id": "demo", "source_id": source["id"]},
        )
        assert decomposed.status_code == 200, decomposed.text
        body = decomposed.json()
        assert len(body["candidates"]) == 2
        assert len(body["confirmation_points"]) == 2
        cand_ac1, cand_ac3 = body["candidates"]
        assert cand_ac1["citation"]["quote"] == anchor_ac1["quote"]
        assert cand_ac3["citation"]["quote"] == anchor_ac3["quote"]
        assert cand_ac1["citation"]["source_id"] == source["id"]
        assert cand_ac1["suggested_expected"] == "未达到使用门槛"
        assert cand_ac3["suggested_expected"] == "¥169.20"

        for point in body["confirmation_points"]:
            resolved = client.post(
                f"/api/confirmation-points/{point['id']}/resolve",
                json={"action": "adopt", "actor": "tester"},
            )
            assert resolved.status_code == 200, resolved.text
            assert resolved.json()["candidate"]["status"] == "adopted"

        pool = client.get("/api/projects/demo/candidate-pool")
        assert pool.status_code == 200, pool.text
        assert len(pool.json()["items"]) == 2

        # AC-1 规格：减少数量后应用 CUT30 → 提示未达到使用门槛
        spec_ac1 = _spec_body(
            CASE_AC1,
            source_id=source["id"],
            citation=cand_ac1["citation"],
            title=cand_ac1["title"],
            steps=[
                {"key": "s1", "action": "goto", "target": "/login", "input": {}},
                {"key": "s2", "action": "click", "target": "[data-testid='quick-buyer']", "input": {}},
                {
                    "key": "s3",
                    "action": "wait_selector",
                    "target": "[data-testid='cart-subtotal']",
                    "input": {},
                },
                {"key": "s4", "action": "click", "target": "[data-testid='qty-minus-SKU-001']", "input": {}},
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
            assertions=[
                {
                    "key": "a1",
                    "kind": "ui_text",
                    "target": "[data-testid='coupon-hint']",
                    "step_key": "s9",
                    "comparator": "eq",
                    "expected": "未达到使用门槛",
                    "basis": "l1_source",
                    "citation": cand_ac1["citation"],
                }
            ],
        )
        # AC-3 规格：会员 9 折 + CUT30 → 结算页与订单页应付金额均为 ¥169.20
        spec_ac3 = _spec_body(
            CASE_AC3,
            source_id=source["id"],
            citation=cand_ac3["citation"],
            title=cand_ac3["title"],
            steps=[
                {"key": "s1", "action": "goto", "target": "/login", "input": {}},
                {"key": "s2", "action": "click", "target": "[data-testid='quick-buyer']", "input": {}},
                {
                    "key": "s3",
                    "action": "wait_selector",
                    "target": "[data-testid='cart-subtotal']",
                    "input": {},
                },
                {"key": "s4", "action": "click", "target": "[data-testid='go-checkout']", "input": {}},
                {
                    "key": "s5",
                    "action": "wait_selector",
                    "target": "[data-testid='payable-amount']",
                    "input": {},
                },
                {"key": "s6", "action": "click", "target": "[data-testid='coupon-chip-CUT30']", "input": {}},
                {"key": "s7", "action": "check", "target": "[data-testid='member-discount']", "input": {}},
                {
                    "key": "s8",
                    "action": "wait_text",
                    "target": "[data-testid='member-off']",
                    "input": {"contains": "-¥"},
                },
                {"key": "s9", "action": "click", "target": "[data-testid='submit-order']", "input": {}},
                {"key": "s10", "action": "wait_selector", "target": "[data-testid='order-id']", "input": {}},
            ],
            assertions=[
                {
                    "key": "a1",
                    "kind": "ui_text",
                    "target": "[data-testid='payable-amount']",
                    "step_key": "s8",
                    "comparator": "eq",
                    "expected": "¥169.20",
                    "basis": "l1_source",
                    "citation": cand_ac3["citation"],
                },
                {
                    "key": "a2",
                    "kind": "ui_text",
                    "target": "[data-testid='order-payable']",
                    "step_key": "s10",
                    "comparator": "eq",
                    "expected": "¥169.20",
                    "basis": "l1_source",
                    "citation": cand_ac3["citation"],
                },
            ],
        )

        _reset_demo(demo_sut_url)
        committed_ac1 = _run_full_chain(client, spec_ac1, CASE_AC1)
        _reset_demo(demo_sut_url)
        committed_ac3 = _run_full_chain(client, spec_ac3, CASE_AC3)
        assert committed_ac1["commit_sha"] != committed_ac3["commit_sha"]

        specs = client.get("/api/projects/demo/specs")
        assert specs.status_code == 200, specs.text
        statuses = {item["case_id"]: item["status"] for item in specs.json()["items"]}
        assert statuses == {CASE_AC1: "active", CASE_AC3: "active"}
    _reset_demo(demo_sut_url)
