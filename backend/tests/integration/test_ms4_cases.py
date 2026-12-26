"""用例库 HTTP 集成测试（T4-1 / G4-1 / G4-6 反查，MS4 Wave 4.1）。

全部走 ``api_client``（临时 DB + lifespan 自动迁移），不写共享 ``data/``。
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from traceproof.db.models import (
    CaseReviewRow,
    CaseVersionRow,
)
from traceproof.db.models import TestSetRefRow as SetRefRow
from traceproof.db.models import TestSetRow as SetRow

BASE = "/api/cases"


# ------------------------------------------------------------------ 辅助
def _spec_data(fixtures_dir: Path, case_id: str = "TC-SAMPLE-01") -> dict[str, Any]:
    data = json.loads((fixtures_dir / "sample_spec_draft.json").read_text(encoding="utf-8"))
    data["case_id"] = case_id
    return data


def _spec(fixtures_dir: Path, case_id: str = "TC-SAMPLE-01", **overrides: Any) -> dict[str, Any]:
    data = _spec_data(fixtures_dir, case_id)
    data.update(overrides)
    return data


def _placeholder_spec(fixtures_dir: Path, case_id: str = "TC-EMPTY-01") -> dict[str, Any]:
    """空断言占位草稿：断言存在但 expected 留空。"""
    data = _spec_data(fixtures_dir, case_id)
    data["assertions"] = [{"key": "a1", "kind": "ui_text", "target": "结算页.实付金额", "step_key": "s3"}]
    return data


def _assert_error(resp: Any, status_code: int, code: str | tuple[str, ...]) -> dict[str, Any]:
    assert resp.status_code == status_code, resp.text
    body = resp.json()
    assert "error" in body, body
    error = body["error"]
    allowed = (code,) if isinstance(code, str) else code
    assert error["code"] in allowed, error
    assert error["message"]
    return error


def _create(
    client: TestClient,
    spec: dict[str, Any],
    *,
    project_id: str = "demo",
    actor: str = "alice",
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"project_id": project_id, "spec": spec, "actor": actor, **extra}
    resp = client.post(BASE, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _append_version(
    client: TestClient, case_id: str, spec: dict[str, Any], *, actor: str = "bob", **extra: Any
) -> Any:
    payload: dict[str, Any] = {"spec": spec, "actor": actor, **extra}
    return client.post(f"{BASE}/{case_id}/versions", json=payload)


def _transition(
    client: TestClient, case_id: str, to_status: str, *, actor: str = "local", **extra: Any
) -> Any:
    payload: dict[str, Any] = {"to_status": to_status, "actor": actor, **extra}
    return client.post(f"{BASE}/{case_id}/transitions", json=payload)


def _transition_ok(
    client: TestClient, case_id: str, to_status: str, *, actor: str = "local", **extra: Any
) -> dict[str, Any]:
    resp = _transition(client, case_id, to_status, actor=actor, **extra)
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture
def demo_project(api_client: TestClient) -> str:
    resp = api_client.post("/api/projects", json={"id": "demo", "name": "Demo Project"})
    assert resp.status_code == 201, resp.text
    return "demo"


# ------------------------------------------------------------------ 创建 / 详情
def test_create_and_get_case(api_client: TestClient, fixtures_dir: Path, demo_project: str) -> None:
    spec = _spec(fixtures_dir)
    created = _create(
        api_client,
        spec,
        actor="alice",
        owner="qa@demo.local",
        source_task_id=None,
    )
    case = created["case"]
    assert case["id"] == "TC-SAMPLE-01"
    assert case["project_id"] == "demo"
    assert case["title"] == spec["title"]
    assert case["priority"] == "P1"
    assert case["scenario_type"] == "normal"
    assert case["status"] == "draft"
    assert case["tags"] == ["settlement", "coupon"]
    assert case["owner"] == "qa@demo.local"
    assert case["journey"] == "J1 结算主路径"
    assert case["source_task_id"] is None
    assert case["current_version"] == 1
    assert case["created_at"].endswith("Z")
    assert case["updated_at"].endswith("Z")

    assert len(created["versions"]) == 1
    summary = created["versions"][0]
    assert summary["case_id"] == "TC-SAMPLE-01"
    assert summary["version"] == 1
    assert summary["status"] == "draft"
    assert summary["review_status"] == "pending"
    assert summary["stale"] is False
    assert summary["stale_reason"] is None
    assert len(summary["spec_hash"]) == 64
    assert "spec" not in summary

    current = created["current_version"]
    assert current["version"] == 1
    assert current["spec"]["case_id"] == "TC-SAMPLE-01"
    assert current["spec"]["version"] == 1
    assert current["spec"]["status"] == "draft"
    assert current["spec"]["title"] == spec["title"]
    assert current["spec_hash"] == summary["spec_hash"]
    assert current["created_by"] == "alice"

    fetched = api_client.get(f"{BASE}/TC-SAMPLE-01")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json() == created

    missing = api_client.get(f"{BASE}/TC-UNKNOWN-99")
    _assert_error(missing, 404, "not_found")

    duplicate = api_client.post(BASE, json={"project_id": "demo", "spec": spec, "actor": "alice"})
    _assert_error(duplicate, 409, "conflict")

    unknown_project = api_client.post(
        BASE,
        json={"project_id": "nope", "spec": _spec(fixtures_dir, "TC-NOPROJ-01")},
    )
    _assert_error(unknown_project, 404, "not_found")


def test_create_rejects_empty_assertion_and_placeholder_spec(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    placeholder = _placeholder_spec(fixtures_dir)
    blocked = api_client.post(BASE, json={"project_id": "demo", "spec": placeholder})
    error = _assert_error(blocked, 422, "empty_assertion")
    assert error["details"]["stage"] == "review"

    no_assertions = _spec(fixtures_dir, "TC-NOASSERT-01", assertions=[])
    no_assertions_resp = api_client.post(BASE, json={"project_id": "demo", "spec": no_assertions})
    no_assertions_error = _assert_error(no_assertions_resp, 422, "empty_assertion")
    assert no_assertions_error["details"]["stage"] == "review"

    # 被守卫拒绝后不得留下实体 / 版本
    assert api_client.get(f"{BASE}/TC-EMPTY-01").status_code == 404
    assert api_client.get(f"{BASE}/TC-NOASSERT-01").status_code == 404

    # 无依据 expected 的 spec 由 CaseSpec 契约校验拒绝（422 validation_error）
    invalid_expected = _spec(fixtures_dir, "TC-NOBASIS-01")
    invalid_expected["assertions"] = [
        {"key": "a1", "kind": "ui_text", "target": "结算页.实付金额", "expected": "¥169.20"}
    ]
    bad = api_client.post(BASE, json={"project_id": "demo", "spec": invalid_expected})
    _assert_error(bad, 422, "validation_error")


# ------------------------------------------------------------------ 版本追加（不可变）
def test_append_version_is_contiguous_immutable_and_marks_old_stale(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    spec_v1 = _spec(
        fixtures_dir,
        "TC-VER-01",
        title="v1 标题",
        priority="P2",
        tags=["alpha"],
        steps=[
            {"key": "s1", "action": "打开登录页", "target": "/login", "input": {}},
            {"key": "s2", "action": "打开结算页", "target": "/checkout", "input": {}},
        ],
    )
    # a1 引用 s3 不在 steps 中会校验失败，改为引用 s2 / 无 step_key
    spec_v1["assertions"] = [
        {
            "key": "a1",
            "kind": "ui_text",
            "target": "结算页.实付金额",
            "step_key": "s2",
            "expected": "¥169.20",
            "basis": "l1_source",
            "citation": spec_v1["origin"]["citation"],
        }
    ]
    created = _create(api_client, spec_v1)
    v1_hash = created["current_version"]["spec_hash"]

    # 客户端传入的 version / status 被归一（v2 / draft）；旧版本标 stale
    spec_v2 = _spec(
        fixtures_dir,
        "TC-VER-01",
        version=9,
        status="active",
        title="v2 标题",
        priority="P0",
        tags=["alpha", "beta"],
        steps=[
            {"key": "s1", "action": "打开登录页", "target": "/login", "input": {}},
            {"key": "s2", "action": "打开结算页（新版）", "target": "/checkout", "input": {}},
        ],
        assertions=[
            {
                "key": "a1",
                "kind": "ui_text",
                "target": "结算页.实付金额",
                "step_key": "s2",
                "expected": "¥169.20",
                "basis": "l1_source",
                "citation": spec_v1["origin"]["citation"],
            }
        ],
    )
    resp = _append_version(api_client, "TC-VER-01", spec_v2, actor="bob", expected_version=1)
    assert resp.status_code == 201, resp.text
    saved = resp.json()
    assert saved["version"]["version"] == 2
    assert saved["version"]["status"] == "draft"
    assert saved["version"]["review_status"] == "pending"
    assert saved["version"]["spec"]["version"] == 2
    assert saved["version"]["spec"]["status"] == "draft"
    assert saved["version"]["spec"]["title"] == "v2 标题"
    assert saved["version"]["created_by"] == "bob"
    assert saved["case"]["current_version"] == 2
    assert saved["case"]["title"] == "v2 标题"
    assert saved["case"]["priority"] == "P0"
    assert saved["case"]["tags"] == ["alpha", "beta"]
    assert "reset_stages" in saved["downstream"]
    assert "artifacts_marked_stale" in saved["downstream"]
    v2_hash = saved["version"]["spec_hash"]

    detail = api_client.get(f"{BASE}/TC-VER-01").json()
    versions = detail["versions"]
    assert [item["version"] for item in versions] == [1, 2]
    assert versions[0]["stale"] is True
    assert versions[0]["stale_reason"] == "spec_updated_to_v2"
    assert versions[0]["spec_hash"] == v1_hash
    assert versions[1]["stale"] is False
    assert versions[1]["stale_reason"] is None
    assert versions[1]["spec_hash"] == v2_hash
    assert detail["current_version"]["version"] == 2
    assert detail["current_version"]["spec"]["title"] == "v2 标题"

    # 旧版本内容不可回写（v1 的 spec_json / spec_hash 保持原样）
    with Session(api_client.app.state.store.engine) as session:
        v1_row = session.scalar(
            select(CaseVersionRow).where(CaseVersionRow.case_id == "TC-VER-01", CaseVersionRow.version == 1)
        )
        assert v1_row is not None
        assert v1_row.spec_hash == v1_hash
        v1_spec = json.loads(v1_row.spec_json)
        assert v1_spec["title"] == "v1 标题"
        assert v1_spec["priority"] == "P2"
        assert v1_spec["version"] == 1
        assert v1_spec["status"] == "draft"

    # expected_version 过期 → 409 conflict，且不产生新版本
    stale_expect = _append_version(api_client, "TC-VER-01", spec_v2, expected_version=1)
    _assert_error(stale_expect, 409, "conflict")
    assert len(api_client.get(f"{BASE}/TC-VER-01").json()["versions"]) == 2

    # 匹配当前最新版本 → v3（版本号连续递增）
    v3 = _append_version(api_client, "TC-VER-01", spec_v2, expected_version=2)
    assert v3.status_code == 201, v3.text
    assert v3.json()["version"]["version"] == 3
    detail3 = api_client.get(f"{BASE}/TC-VER-01").json()
    assert [item["version"] for item in detail3["versions"]] == [1, 2, 3]
    assert detail3["versions"][1]["stale"] is True
    assert detail3["versions"][1]["stale_reason"] == "spec_updated_to_v3"

    # spec.case_id 与路径不一致 → 422；未知用例 → 404；空断言新版本 → 422 empty_assertion
    mismatch = _append_version(api_client, "TC-VER-01", _spec(fixtures_dir, "TC-OTHER-01"))
    _assert_error(mismatch, 422, "invalid_input")
    unknown = _append_version(api_client, "TC-NOPE-01", spec_v2)
    _assert_error(unknown, 404, "not_found")
    empty_version = _append_version(api_client, "TC-VER-01", _placeholder_spec(fixtures_dir, "TC-VER-01"))
    empty_error = _assert_error(empty_version, 422, "empty_assertion")
    assert empty_error["details"]["stage"] == "review"
    assert len(api_client.get(f"{BASE}/TC-VER-01").json()["versions"]) == 3


def test_append_version_rejected_for_deprecated_case(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    spec = _spec(fixtures_dir, "TC-DEP-01")
    _create(api_client, spec)
    _transition_ok(api_client, "TC-DEP-01", "reviewed")
    deprecated = _transition_ok(api_client, "TC-DEP-01", "deprecated")
    assert deprecated["case"]["status"] == "deprecated"

    resp = _append_version(api_client, "TC-DEP-01", spec)
    _assert_error(resp, 409, "invalid_state")
    assert api_client.get(f"{BASE}/TC-DEP-01").json()["case"]["current_version"] == 1


# ------------------------------------------------------------------ 状态机 / 评审记录
def test_state_machine_transitions_and_case_review_records(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    spec = _spec(fixtures_dir, "TC-SM-01")
    _create(api_client, spec)

    for illegal in ("active", "deprecated"):
        resp = _transition(api_client, "TC-SM-01", illegal)
        error = _assert_error(resp, 409, "invalid_state")
        assert error["details"]["from_status"] == "draft"
        assert error["details"]["to_status"] == illegal

    reviewed = _transition_ok(api_client, "TC-SM-01", "reviewed", actor="carol", comment="评审通过")
    assert reviewed["case"]["status"] == "reviewed"
    assert reviewed["version"]["status"] == "reviewed"
    assert reviewed["version"]["review_status"] == "approved"
    assert reviewed["version"]["spec"]["status"] == "reviewed"
    assert reviewed["case"]["current_version"] == 1
    review = reviewed["review"]
    assert review["id"].startswith("CRV-")
    assert review["case_id"] == "TC-SM-01"
    assert review["version"] == 1
    assert review["action"] == "approve"
    assert review["actor"] == "carol"
    assert review["comment"] == "评审通过"
    assert review["created_at"].endswith("Z")

    # 已 reviewed 且 approved 的版本不能重复评审
    again = _transition(api_client, "TC-SM-01", "reviewed", actor="carol")
    _assert_error(again, 409, "invalid_state")

    active = _transition_ok(api_client, "TC-SM-01", "active", actor="dave")
    assert active["case"]["status"] == "active"
    assert active["version"]["status"] == "active"
    assert active["version"]["review_status"] == "approved"
    assert active["version"]["spec"]["status"] == "active"
    assert active["review"]["action"] == "activate"
    assert active["review"]["actor"] == "dave"
    assert active["review"]["comment"] is None

    # 回退 / 直接重复激活均非法
    for illegal in ("reviewed", "draft"):
        _assert_error(_transition(api_client, "TC-SM-01", illegal), 409, "invalid_state")
    _assert_error(_transition(api_client, "TC-SM-01", "active"), 409, "invalid_state")

    deprecated = _transition_ok(api_client, "TC-SM-01", "deprecated", actor="eve")
    assert deprecated["case"]["status"] == "deprecated"
    assert deprecated["version"]["status"] == "deprecated"
    assert deprecated["version"]["spec"]["status"] == "deprecated"
    assert deprecated["review"]["action"] == "deprecate"
    assert deprecated["review"]["actor"] == "eve"

    # deprecated 为终态；状态迁移不追加新版本
    for illegal in ("draft", "reviewed", "active", "deprecated"):
        _assert_error(_transition(api_client, "TC-SM-01", illegal), 409, "invalid_state")
    detail = api_client.get(f"{BASE}/TC-SM-01").json()
    assert [item["version"] for item in detail["versions"]] == [1]
    assert detail["current_version"]["version"] == 1

    with Session(api_client.app.state.store.engine) as session:
        rows = list(
            session.scalars(
                select(CaseReviewRow)
                .where(CaseReviewRow.case_id == "TC-SM-01")
                .order_by(CaseReviewRow.created_at, CaseReviewRow.id)
            ).all()
        )
        assert [row.action for row in rows] == ["approve", "activate", "deprecate"]
        assert [row.actor for row in rows] == ["carol", "dave", "eve"]
        assert [row.version for row in rows] == [1, 1, 1]
        assert rows[0].comment == "评审通过"


def test_reviewed_can_deprecate_directly(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    spec = _spec(fixtures_dir, "TC-SM-02")
    _create(api_client, spec)
    _transition_ok(api_client, "TC-SM-02", "reviewed")
    deprecated = _transition_ok(api_client, "TC-SM-02", "deprecated")
    assert deprecated["case"]["status"] == "deprecated"
    assert deprecated["version"]["status"] == "deprecated"
    assert deprecated["version"]["review_status"] == "approved"
    assert deprecated["review"]["action"] == "deprecate"


# ------------------------------------------------------------------ 旧草稿兼容 / 空断言守卫
def test_legacy_spec_draft_case_is_readable_and_guard_blocks_review(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    # MS3 spec_draft 创建的实体未写 tags_json / journey：读取时以最新版本 spec 兜底
    draft_resp = api_client.post(
        "/api/projects/demo/specs",
        json={"spec": _spec(fixtures_dir, "TC-LEGACY-01"), "actor": "alice"},
    )
    assert draft_resp.status_code == 201, draft_resp.text
    fetched = api_client.get(f"{BASE}/TC-LEGACY-01")
    assert fetched.status_code == 200, fetched.text
    body = fetched.json()
    assert body["case"]["status"] == "draft"
    assert body["case"]["tags"] == ["settlement", "coupon"]
    assert body["case"]["journey"] == "J1 结算主路径"
    assert body["case"]["owner"] is None
    assert body["case"]["current_version"] == 1
    assert body["current_version"]["spec"]["title"] == _spec_data(fixtures_dir)["title"]

    in_list = api_client.get(BASE, params={"project_id": "demo"}).json()
    assert [item["id"] for item in in_list["items"]] == ["TC-LEGACY-01"]
    assert in_list["items"][0]["tags"] == ["settlement", "coupon"]
    assert in_list["items"][0]["journey"] == "J1 结算主路径"

    # 空断言草稿：MS3 允许保存（draft），但进入 reviewed 被空断言守卫阻断
    draft_empty = api_client.post(
        "/api/projects/demo/specs",
        json={"spec": _placeholder_spec(fixtures_dir, "TC-LEGACY-02"), "actor": "alice"},
    )
    assert draft_empty.status_code == 201, draft_empty.text
    blocked = _transition(api_client, "TC-LEGACY-02", "reviewed")
    error = _assert_error(blocked, 422, "empty_assertion")
    assert error["details"]["stage"] == "review"
    assert api_client.get(f"{BASE}/TC-LEGACY-02").json()["case"]["status"] == "draft"


# ------------------------------------------------------------------ 搜索 / 筛选 / 分页
def _seed_filter_cases(api_client: TestClient, fixtures_dir: Path) -> None:
    cases: list[tuple[str, dict[str, Any], str]] = [
        (
            "TC-FILTER-01",
            {
                "title": "结算主路径：优惠券叠加 + 余额支付",
                "priority": "P0",
                "tags": ["settlement", "coupon"],
                "journey": "J1 结算主路径",
            },
            "active",
        ),
        (
            "TC-FILTER-02",
            {
                "title": "退款流程：原路退回",
                "priority": "P1",
                "tags": ["settlement"],
                "journey": "J2 退款",
            },
            "reviewed",
        ),
        (
            "TC-FILTER-03",
            {
                "title": "个人资料：头像上传",
                "priority": "P2",
                "tags": ["profile"],
                "journey": "J3 资料",
            },
            "draft",
        ),
        (
            "TC-FILTER-04",
            {
                "title": "废弃：老版本入口",
                "priority": "P3",
                "tags": [],
                "journey": None,
            },
            "deprecated",
        ),
    ]
    for case_id, overrides, final_status in cases:
        owner = {
            "TC-FILTER-01": "qa@demo.local",
            "TC-FILTER-02": "dev@demo.local",
            "TC-FILTER-03": "qa@demo.local",
            "TC-FILTER-04": None,
        }[case_id]
        _create(api_client, _spec(fixtures_dir, case_id, **overrides), owner=owner)
        if final_status == "reviewed":
            _transition_ok(api_client, case_id, "reviewed")
        elif final_status == "deprecated":
            _transition_ok(api_client, case_id, "reviewed")
            _transition_ok(api_client, case_id, "deprecated")
        elif final_status == "active":
            _transition_ok(api_client, case_id, "reviewed")
            _transition_ok(api_client, case_id, "active")


def _ids(resp: Any) -> list[str]:
    assert resp.status_code == 200, resp.text
    return [item["id"] for item in resp.json()["items"]]


def test_list_filter_search_and_pagination(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    _seed_filter_cases(api_client, fixtures_dir)

    all_resp = api_client.get(BASE, params={"project_id": "demo"})
    assert all_resp.status_code == 200, all_resp.text
    body = all_resp.json()
    assert body["total"] == 4
    assert [item["id"] for item in body["items"]] == [
        "TC-FILTER-01",
        "TC-FILTER-02",
        "TC-FILTER-03",
        "TC-FILTER-04",
    ]
    first = body["items"][0]
    assert first["tags"] == ["settlement", "coupon"]
    assert first["owner"] == "qa@demo.local"
    assert first["journey"] == "J1 结算主路径"
    assert first["status"] == "active"
    assert first["current_version"] == 1

    assert _ids(api_client.get(BASE, params={"project_id": "demo", "status": "active"})) == ["TC-FILTER-01"]
    assert _ids(api_client.get(BASE, params={"project_id": "demo", "status": "reviewed"})) == ["TC-FILTER-02"]
    assert _ids(api_client.get(BASE, params={"project_id": "demo", "status": "draft"})) == ["TC-FILTER-03"]
    assert _ids(api_client.get(BASE, params={"project_id": "demo", "status": "deprecated"})) == [
        "TC-FILTER-04"
    ]

    assert _ids(api_client.get(BASE, params={"priority": "P1"})) == ["TC-FILTER-02"]
    assert _ids(api_client.get(BASE, params={"tag": "settlement"})) == [
        "TC-FILTER-01",
        "TC-FILTER-02",
    ]
    assert _ids(api_client.get(BASE, params={"owner": "qa@demo.local"})) == [
        "TC-FILTER-01",
        "TC-FILTER-03",
    ]
    assert _ids(api_client.get(BASE, params={"journey": "J2 退款"})) == ["TC-FILTER-02"]

    # q 全文匹配：标题 / 标签 / 负责人 / 旅程 / ID
    assert _ids(api_client.get(BASE, params={"q": "退款"})) == ["TC-FILTER-02"]
    assert _ids(api_client.get(BASE, params={"q": "profile"})) == ["TC-FILTER-03"]
    assert _ids(api_client.get(BASE, params={"q": "qa@demo.local"})) == [
        "TC-FILTER-01",
        "TC-FILTER-03",
    ]
    assert _ids(api_client.get(BASE, params={"q": "J3"})) == ["TC-FILTER-03"]
    assert _ids(api_client.get(BASE, params={"q": "filter-04"})) == ["TC-FILTER-04"]
    assert _ids(api_client.get(BASE, params={"q": "不匹配的关键词"})) == []

    # 组合条件：tag + status
    assert _ids(api_client.get(BASE, params={"tag": "settlement", "status": "active"})) == ["TC-FILTER-01"]

    # 分页
    paged = api_client.get(BASE, params={"project_id": "demo", "limit": 2, "offset": 1}).json()
    assert [item["id"] for item in paged["items"]] == ["TC-FILTER-02", "TC-FILTER-03"]
    assert paged["total"] == 4
    tail = api_client.get(BASE, params={"project_id": "demo", "limit": 2, "offset": 3}).json()
    assert [item["id"] for item in tail["items"]] == ["TC-FILTER-04"]
    assert tail["total"] == 4

    # 无命中 / 未知项目
    empty = api_client.get(BASE, params={"tag": "no-such-tag"}).json()
    assert empty == {"items": [], "total": 0}
    no_project = api_client.get(BASE, params={"project_id": "nope"}).json()
    assert no_project == {"items": [], "total": 0}

    # 项目隔离
    other = api_client.post("/api/projects", json={"id": "other", "name": "Other"})
    assert other.status_code == 201, other.text
    _create(api_client, _spec(fixtures_dir, "TC-OTHER-01"), project_id="other")
    assert _ids(api_client.get(BASE, params={"project_id": "other"})) == ["TC-OTHER-01"]
    assert api_client.get(BASE, params={"project_id": "demo"}).json()["total"] == 4

    # 参数校验
    _assert_error(api_client.get(BASE, params={"status": "bogus"}), 422, "validation_error")
    _assert_error(
        api_client.get(BASE, params={"priority": "P9"}),
        422,
        ("invalid_input", "validation_error"),
    )
    _assert_error(api_client.get(BASE, params={"limit": 0}), 422, "validation_error")
    _assert_error(api_client.get(BASE, params={"offset": -1}), 422, "validation_error")


# ------------------------------------------------------------------ 版本 diff
def test_diff_endpoint_structured_and_field_changes(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    spec_v1 = _spec(fixtures_dir, "TC-DIFF-01")
    created = _create(api_client, spec_v1)
    v1_hash = created["current_version"]["spec_hash"]

    spec_v2 = copy.deepcopy(spec_v1)
    spec_v2.update(
        {
            "title": "示例：会员使用 CUT30 券后按 8 折结算",
            "priority": "P0",
            "tags": ["settlement", "new-tag"],
            "journey": "J2 会员权益",
            "notes": "改版说明",
            "data": {"account": "buyer@demo.local", "coupon": "CUT30", "extra": True},
            "steps": [
                {"key": "s1", "action": "打开登录页", "target": "/login", "input": {}},
                {"key": "s3", "action": "选择 CUT30 券并确认", "target": "CUT30", "input": {}},
                {"key": "s4", "action": "提交订单", "target": "submit", "input": {}},
            ],
            "assertions": [
                {
                    "key": "a1",
                    "kind": "ui_text",
                    "target": "结算页.实付金额",
                    "step_key": "s3",
                    "expected": "¥150.40",
                    "basis": "l1_source",
                    "citation": spec_v1["origin"]["citation"],
                },
                {
                    "key": "a2",
                    "kind": "api_json",
                    "target": "POST /api/orders",
                    "expected": {"status": "ok"},
                    "basis": "human_confirmed",
                    "confirmed_by": "qa@demo.local",
                },
            ],
        }
    )
    appended = _append_version(api_client, "TC-DIFF-01", spec_v2)
    assert appended.status_code == 201, appended.text
    v2_hash = appended.json()["version"]["spec_hash"]
    assert v2_hash != v1_hash

    resp = api_client.get(f"{BASE}/TC-DIFF-01/diff", params={"from_version": 1, "to_version": 2})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["case_id"] == "TC-DIFF-01"
    assert body["from_version"] == 1
    assert body["to_version"] == 2
    assert body["from_hash"] == v1_hash
    assert body["to_hash"] == v2_hash

    paths = {change["path"] for change in body["changes"]}
    assert "/title" in paths
    assert "/priority" in paths
    assert "/steps/1/key" in paths or "/steps/1/action" in paths
    assert "/assertions/0/expected" in paths or any(path.startswith("/assertions/0/") for path in paths)
    assert "/assertions/1" in paths
    assert any(path.startswith("/tags") for path in paths)

    structured = body["structured"]
    assert structured["title"]["changed"] is True
    assert structured["title"]["before"] == spec_v1["title"]
    assert structured["title"]["after"] == spec_v2["title"]
    assert structured["priority"]["changed"] is True
    assert structured["priority"]["before"] == "P1"
    assert structured["priority"]["after"] == "P0"
    assert structured["scenario_type"]["changed"] is False
    assert structured["authority"]["changed"] is False
    assert structured["journey"]["changed"] is True
    assert structured["notes"]["changed"] is True
    assert structured["preconditions"]["changed"] is False
    assert structured["data"]["changed"] is True
    assert structured["tags"]["before"] == ["settlement", "coupon"]
    assert structured["tags"]["after"] == ["settlement", "new-tag"]
    assert structured["tags"]["added"] == ["new-tag"]
    assert structured["tags"]["removed"] == ["coupon"]
    assert structured["steps"]["added"] == ["s4"]
    assert structured["steps"]["removed"] == ["s2"]
    assert structured["steps"]["changed"] == ["s3"]
    assert structured["assertions"]["added"] == ["a2"]
    assert structured["assertions"]["removed"] == []
    assert structured["assertions"]["changed"] == ["a1"]

    # 同版本 diff：无变更
    same = api_client.get(f"{BASE}/TC-DIFF-01/diff", params={"from_version": 2, "to_version": 2}).json()
    assert same["changes"] == []
    assert same["structured"]["title"]["changed"] is False
    assert same["structured"]["steps"] == {"added": [], "removed": [], "changed": []}

    # 缺失版本 → 404；缺参数 / 非法版本 → 422；未知用例 → 404
    _assert_error(
        api_client.get(f"{BASE}/TC-DIFF-01/diff", params={"from_version": 1, "to_version": 9}),
        404,
        "not_found",
    )
    _assert_error(
        api_client.get(f"{BASE}/TC-DIFF-01/diff", params={"from_version": 1}),
        422,
        "validation_error",
    )
    _assert_error(
        api_client.get(f"{BASE}/TC-DIFF-01/diff", params={"from_version": 0, "to_version": 2}),
        422,
        "validation_error",
    )
    _assert_error(
        api_client.get(f"{BASE}/TC-NOPE-01/diff", params={"from_version": 1, "to_version": 2}),
        404,
        "not_found",
    )


# ------------------------------------------------------------------ 引用反查
def test_case_sets_reverse_lookup(api_client: TestClient, fixtures_dir: Path, demo_project: str) -> None:
    _create(api_client, _spec(fixtures_dir, "TC-REF-01"))
    _create(api_client, _spec(fixtures_dir, "TC-REF-02"))
    other = api_client.post("/api/projects", json={"id": "other", "name": "Other"})
    assert other.status_code == 201, other.text
    _create(api_client, _spec(fixtures_dir, "TC-REF-03"), project_id="other")

    now = datetime.now(UTC)
    with Session(api_client.app.state.store.engine) as session, session.begin():
        session.add_all(
            [
                SetRow(
                    id="smoke",
                    project_id="demo",
                    name="冒烟集合",
                    kind="static",
                    status="enabled",
                    created_at=now,
                    updated_at=now,
                ),
                SetRow(
                    id="regression",
                    project_id="demo",
                    name="回归集合",
                    kind="static",
                    status="draft",
                    created_at=now,
                    updated_at=now,
                ),
                SetRow(
                    id="archived-set",
                    project_id="demo",
                    name="归档集合",
                    kind="static",
                    status="archived",
                    created_at=now,
                    updated_at=now,
                ),
                SetRow(
                    id="dynamic-smoke",
                    project_id="demo",
                    name="动态冒烟",
                    kind="dynamic",
                    status="enabled",
                    created_at=now,
                    updated_at=now,
                ),
                SetRow(
                    id="other-set",
                    project_id="other",
                    name="其它项目集合",
                    kind="static",
                    status="enabled",
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.flush()
        session.add_all(
            [
                SetRefRow(set_id="smoke", case_id="TC-REF-01", created_at=now),
                SetRefRow(set_id="regression", case_id="TC-REF-01", created_at=now),
                SetRefRow(set_id="regression", case_id="TC-REF-02", created_at=now),
                SetRefRow(set_id="archived-set", case_id="TC-REF-02", created_at=now),
                SetRefRow(set_id="other-set", case_id="TC-REF-03", created_at=now),
            ]
        )

    resp = api_client.get(f"{BASE}/TC-REF-01/sets")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["case_id"] == "TC-REF-01"
    assert body["sets"] == [
        {"id": "regression", "name": "回归集合", "kind": "static", "status": "draft"},
        {"id": "smoke", "name": "冒烟集合", "kind": "static", "status": "enabled"},
    ]

    other_body = api_client.get(f"{BASE}/TC-REF-02/sets").json()
    assert [item["id"] for item in other_body["sets"]] == ["archived-set", "regression"]
    assert other_body["sets"][0]["status"] == "archived"

    third = api_client.get(f"{BASE}/TC-REF-03/sets").json()
    assert [item["id"] for item in third["sets"]] == ["other-set"]

    # 动态集规则引用不读 test_set_ref，本反查接口不返回（已知限制，由 T4-6 求值补足）
    no_refs = _create(api_client, _spec(fixtures_dir, "TC-REF-04"))
    assert no_refs["case"]["id"] == "TC-REF-04"
    assert api_client.get(f"{BASE}/TC-REF-04/sets").json() == {
        "case_id": "TC-REF-04",
        "sets": [],
    }

    _assert_error(api_client.get(f"{BASE}/TC-NONE-01/sets"), 404, "not_found")
