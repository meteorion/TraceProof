"""候选池 / 确认点 / 批量采用（T3-6 / G3-3）单测。

覆盖：候选列表过滤、候选池去重合并与权威级保留、确认动作全语义
（adopt / merge / ignore / edit）、每次动作追加 CandidateDecision、已 resolved
再调 409 invalid_state、批量采用 partial 200 与全部 skipped 原因。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.fixtures.fake_gateway import FakeModelGateway
from traceproof.db.models import CandidateDecisionRow
from traceproof.generation.candidates import compute_dedupe_key
from traceproof.logging import set_trace_id

PROJECT_ID = "candidates-demo"
PRD_CONTENT = """# 示例需求：会员结算

## R2 会员折扣结算
- 使用 CUT30 券后，实付金额为 ¥169.20。
- 会员自动享受 9 折。

## R3 订单确认
- 提交订单后展示订单号。
"""


@pytest.fixture(autouse=True)
def isolated_trace_id() -> None:
    set_trace_id("-")


@pytest.fixture
def project(api_client) -> dict[str, Any]:
    response = api_client.post(
        "/api/projects",
        json={"id": PROJECT_ID, "name": "候选池项目", "description": "T3-6 candidates"},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def source(api_client, project) -> dict[str, Any]:
    response = api_client.post(
        f"/api/projects/{PROJECT_ID}/sources",
        json={"title": "示例需求", "content": PRD_CONTENT},
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------- 辅助
def _payload(
    title: str = "会员使用 CUT30 券后按 9 折结算",
    *,
    anchor_key: str | None = "R2-1",
    steps: Sequence[dict[str, Any]] | None = None,
    suggested_expected: Any = "¥169.20",
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": title,
        "preconditions": ["买家已登录"],
        "steps": list(
            steps
            if steps is not None
            else [
                {"action": "打开结算页", "target": "/checkout", "input": {}},
                {"action": "使用 CUT30 券", "target": "CUT30", "input": {}},
            ]
        ),
        "data": {"coupon": "CUT30"},
        "suggested_expected": suggested_expected,
        "anchor_key": anchor_key,
        "ac_refs": [] if anchor_key is None else [anchor_key],
    }
    if anchor_key is None:
        payload["expected_basis"] = "l1_source"
    payload.update(extra)
    return payload


def _decompose(api_client, source_id: str, candidates: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """通过 fake gateway 走一次拆解，返回 DecomposeResponse JSON。"""
    api_client.app.state.model_gateway = FakeModelGateway([{"candidates": list(candidates)}])
    response = api_client.post(
        "/api/generate/decompose",
        json={"project_id": PROJECT_ID, "source_id": source_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _resolve(api_client, point_id: str, **body: Any):
    return api_client.post(f"/api/confirmation-points/{point_id}/resolve", json=body)


def _error_code(response) -> str:
    return response.json()["error"]["code"]


# ---------------------------------------------------------------- 查询
def test_candidate_list_filters_and_get(api_client, source) -> None:
    first = _decompose(api_client, source["id"], [_payload()])
    second = _decompose(api_client, source["id"], [_payload("订单页金额一致", anchor_key="R3-1")])
    other_source = api_client.post(
        f"/api/projects/{PROJECT_ID}/sources",
        json={"title": "其他来源", "content": "# 其他\n- 另一条需求。\n"},
    ).json()
    third = _decompose(
        api_client,
        other_source["id"],
        [_payload("其他需求", anchor_key=None, suggested_expected=None)],
    )

    listed = api_client.get(f"/api/projects/{PROJECT_ID}/candidates")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [
        first["candidates"][0]["id"],
        second["candidates"][0]["id"],
        third["candidates"][0]["id"],
    ]

    by_source = api_client.get(
        f"/api/projects/{PROJECT_ID}/candidates", params={"source_id": other_source["id"]}
    )
    assert [item["id"] for item in by_source.json()["items"]] == [third["candidates"][0]["id"]]

    point = first["confirmation_points"][0]["id"]
    assert _resolve(api_client, point, action="adopt").status_code == 200
    adopted = api_client.get(f"/api/projects/{PROJECT_ID}/candidates", params={"status": "adopted"})
    assert [item["id"] for item in adopted.json()["items"]] == [first["candidates"][0]["id"]]
    proposed = api_client.get(f"/api/projects/{PROJECT_ID}/candidates", params={"status": "proposed"})
    assert len(proposed.json()["items"]) == 2

    detail = api_client.get(f"/api/candidates/{first['candidates'][0]['id']}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "adopted"

    missing = api_client.get("/api/candidates/CND-999999")
    assert missing.status_code == 404
    assert _error_code(missing) == "not_found"
    invalid_status = api_client.get(f"/api/projects/{PROJECT_ID}/candidates", params={"status": "bogus"})
    assert invalid_status.status_code == 422
    assert _error_code(invalid_status) == "validation_error"
    unknown_project = api_client.get("/api/projects/nope/candidates")
    assert unknown_project.status_code == 404
    assert _error_code(unknown_project) == "not_found"


def test_confirmation_point_get_and_list(api_client, source) -> None:
    body = _decompose(api_client, source["id"], [_payload(), _payload("订单页金额一致", anchor_key="R3-1")])
    point_id = body["confirmation_points"][0]["id"]
    detail = api_client.get(f"/api/confirmation-points/{point_id}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "open"

    opened = api_client.get(f"/api/projects/{PROJECT_ID}/confirmation-points", params={"status": "open"})
    assert len(opened.json()["items"]) == 2
    assert _resolve(api_client, point_id, action="ignore").status_code == 200
    resolved = api_client.get(
        f"/api/projects/{PROJECT_ID}/confirmation-points", params={"status": "resolved"}
    )
    assert [item["id"] for item in resolved.json()["items"]] == [point_id]
    assert resolved.json()["items"][0]["action"] == "ignore"
    assert resolved.json()["items"][0]["actor"] == "local"

    assert api_client.get("/api/confirmation-points/CPT-999999").status_code == 404


# ---------------------------------------------------------------- 确认动作
def test_adopt_appends_decision_and_enters_pool(api_client, source) -> None:
    body = _decompose(api_client, source["id"], [_payload()])
    candidate_id = body["candidates"][0]["id"]
    point_id = body["confirmation_points"][0]["id"]

    response = _resolve(api_client, point_id, action="adopt", actor="alice", comment="ok")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["candidate"]["status"] == "adopted"
    assert payload["decision"]["action"] == "adopt"
    assert payload["decision"]["actor"] == "alice"
    assert payload["decision"]["comment"] == "ok"
    assert payload["decision"]["confirmation_point_id"] == point_id
    assert payload["decision"]["candidate_id"] == candidate_id

    point = api_client.get(f"/api/confirmation-points/{point_id}").json()
    assert point["status"] == "resolved"
    assert point["action"] == "adopt"
    assert point["actor"] == "alice"
    assert point["resolved_at"] is not None

    pool = api_client.get(f"/api/projects/{PROJECT_ID}/candidate-pool")
    assert [item["id"] for item in pool.json()["items"]] == [candidate_id]

    with Session(api_client.app.state.store.engine) as session:
        decisions = session.scalars(select(CandidateDecisionRow)).all()
        assert len(decisions) == 1

    again = _resolve(api_client, point_id, action="adopt")
    assert again.status_code == 409
    assert _error_code(again) == "invalid_state"
    assert "resolved" in again.json()["error"]["message"]


def test_ignore_excludes_from_pool_and_batch_adopt(api_client, source) -> None:
    body = _decompose(api_client, source["id"], [_payload()])
    candidate_id = body["candidates"][0]["id"]
    point_id = body["confirmation_points"][0]["id"]
    resolved = _resolve(api_client, point_id, action="ignore")
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["candidate"]["status"] == "ignored"
    assert api_client.get(f"/api/projects/{PROJECT_ID}/candidate-pool").json()["items"] == []

    batch = api_client.post(
        f"/api/projects/{PROJECT_ID}/candidate-pool/batch-adopt",
        json={"candidate_ids": [candidate_id]},
    )
    assert batch.status_code == 200, batch.text
    assert batch.json() == {
        "adopted": [],
        "skipped": [{"candidate_id": candidate_id, "reason": "ignored"}],
    }


def test_merge_requires_adopted_same_project_target(api_client, source) -> None:
    body = _decompose(
        api_client,
        source["id"],
        [
            _payload("保留的场景", anchor_key="R2-1"),
            _payload("并入的场景", anchor_key="R2-2", suggested_expected=None),
        ],
    )
    keep, incoming = body["candidates"]
    keep_point = body["confirmation_points"][0]["id"]
    incoming_point = body["confirmation_points"][1]["id"]

    not_adopted = _resolve(api_client, incoming_point, action="merge", merged_into_id=keep["id"])
    assert not_adopted.status_code == 422
    assert _error_code(not_adopted) == "invalid_input"

    self_merge = _resolve(api_client, keep_point, action="merge", merged_into_id=keep["id"])
    assert self_merge.status_code == 422
    assert _error_code(self_merge) == "invalid_input"

    unknown = _resolve(api_client, incoming_point, action="merge", merged_into_id="CND-999999")
    assert unknown.status_code == 404
    assert _error_code(unknown) == "not_found"

    assert _resolve(api_client, keep_point, action="adopt").status_code == 200
    merged = _resolve(api_client, incoming_point, action="merge", merged_into_id=keep["id"])
    assert merged.status_code == 200, merged.text
    payload = merged.json()
    assert payload["candidate"]["status"] == "merged"
    assert payload["candidate"]["merged_into_id"] == keep["id"]
    assert payload["decision"]["merge_target_id"] == keep["id"]
    assert payload["decision"]["action"] == "merge"
    point = api_client.get(f"/api/confirmation-points/{incoming_point}").json()
    assert point["status"] == "resolved"
    assert point["merged_into_id"] == keep["id"]

    pool = api_client.get(f"/api/projects/{PROJECT_ID}/candidate-pool")
    assert [item["id"] for item in pool.json()["items"]] == [keep["id"]]
    with_merged = api_client.get(
        f"/api/projects/{PROJECT_ID}/candidate-pool", params={"include_merged": True}
    )
    assert {item["id"] for item in with_merged.json()["items"]} == {keep["id"], incoming["id"]}


def test_merge_preserves_higher_authority_on_target(api_client, source) -> None:
    low = _decompose(
        api_client,
        source["id"],
        [_payload("同一场景", anchor_key=None, suggested_expected=None)],
    )
    high = _decompose(api_client, source["id"], [_payload("另一场景", anchor_key="R2-1")])
    assert low["candidates"][0]["authority_level"] == "L3"
    assert high["candidates"][0]["authority_level"] == "L1"
    low_point = low["confirmation_points"][0]["id"]
    high_point = high["confirmation_points"][0]["id"]
    assert _resolve(api_client, low_point, action="adopt").status_code == 200
    assert _resolve(api_client, high_point, action="adopt").status_code == 200

    # 把 L3 候选并入 L1 目标：目标保持 L1。
    low_id = low["candidates"][0]["id"]
    high_id = high["candidates"][0]["id"]
    # 两个候选标题不同（dedupe 不同）→ 允许 merge；需要一个新的待确认候选作为被并入方。
    pending = _decompose(
        api_client, source["id"], [_payload("待并入", anchor_key=None, suggested_expected=None)]
    )
    pending_point = pending["confirmation_points"][0]["id"]
    merged = _resolve(api_client, pending_point, action="merge", merged_into_id=low_id)
    assert merged.status_code == 200, merged.text
    assert api_client.get(f"/api/candidates/{low_id}").json()["authority_level"] == "L3"
    assert api_client.get(f"/api/candidates/{high_id}").json()["authority_level"] == "L1"

    # 把 L1 候选并入 L3 目标：目标提升为 L1。
    pending_high = _decompose(api_client, source["id"], [_payload("待入高权威", anchor_key="R2-2")])
    pending_high_point = pending_high["confirmation_points"][0]["id"]
    merged_high = _resolve(api_client, pending_high_point, action="merge", merged_into_id=low_id)
    assert merged_high.status_code == 200, merged_high.text
    assert merged_high.json()["candidate"]["status"] == "merged"
    assert api_client.get(f"/api/candidates/{low_id}").json()["authority_level"] == "L1"


def test_edit_requires_non_empty_fields_and_updates_candidate(api_client, source) -> None:
    body = _decompose(api_client, source["id"], [_payload()])
    candidate_id = body["candidates"][0]["id"]
    point_id = body["confirmation_points"][0]["id"]

    for edited in ({}, {"title": None}, {"steps": None}):
        response = _resolve(api_client, point_id, action="edit", edited=edited)
        assert response.status_code == 422
        assert _error_code(response) == "invalid_input"

    new_steps = [{"action": "重新打开的步骤", "target": "/checkout", "input": {}}]
    edited_payload = {
        "title": "修改后的标题",
        "preconditions": ["新前置"],
        "steps": new_steps,
        "data": {"coupon": "NEW"},
        "scenario_type": "normal",
    }
    response = _resolve(api_client, point_id, action="edit", edited=edited_payload)
    assert response.status_code == 200, response.text
    payload = response.json()
    candidate = payload["candidate"]
    assert candidate["status"] == "adopted"
    assert candidate["title"] == "修改后的标题"
    assert candidate["preconditions"] == ["新前置"]
    assert candidate["steps"] == new_steps
    assert candidate["data"] == {"coupon": "NEW"}
    assert candidate["dedupe_key"] == compute_dedupe_key("修改后的标题", new_steps)
    assert candidate["dedupe_key"] != body["candidates"][0]["dedupe_key"]
    assert payload["decision"]["action"] == "edit"
    assert payload["decision"]["edited"]["title"] == "修改后的标题"
    assert payload["decision"]["edited"]["steps"] == new_steps
    assert candidate["id"] == candidate_id
    pool_items = api_client.get(f"/api/projects/{PROJECT_ID}/candidate-pool").json()["items"]
    assert pool_items[0]["id"] == candidate_id


def test_edit_expected_marks_basis_and_blocks_batch_adopt(api_client, source) -> None:
    body = _decompose(
        api_client, source["id"], [_payload("无依据场景", anchor_key=None, suggested_expected=None)]
    )
    candidate_id = body["candidates"][0]["id"]
    point_id = body["confirmation_points"][0]["id"]
    assert body["candidates"][0]["expected_basis"] is None
    response = _resolve(
        api_client,
        point_id,
        action="edit",
        edited={"suggested_expected": "人工确认的预期"},
    )
    assert response.status_code == 200, response.text
    candidate = response.json()["candidate"]
    assert candidate["suggested_expected"] == "人工确认的预期"
    assert candidate["expected_basis"] == "human_confirmed"
    assert candidate["status"] == "adopted"
    assert candidate["meta"]["expected_edited"] is True

    batch = api_client.post(
        f"/api/projects/{PROJECT_ID}/candidate-pool/batch-adopt",
        json={"candidate_ids": [candidate_id]},
    )
    assert batch.status_code == 200, batch.text
    assert batch.json() == {
        "adopted": [],
        "skipped": [{"candidate_id": candidate_id, "reason": "expected_edited"}],
    }


def test_edit_clearing_expected_sets_null_basis(api_client, source) -> None:
    body = _decompose(api_client, source["id"], [_payload()])
    point_id = body["confirmation_points"][0]["id"]
    assert body["candidates"][0]["expected_basis"] == "l1_source"
    response = _resolve(api_client, point_id, action="edit", edited={"suggested_expected": None})
    assert response.status_code == 200, response.text
    candidate = response.json()["candidate"]
    assert candidate["suggested_expected"] is None
    assert candidate["expected_basis"] is None


def test_resolve_missing_point_and_validation(api_client, project, source) -> None:
    missing = _resolve(api_client, "CPT-999999", action="adopt")
    assert missing.status_code == 404
    assert _error_code(missing) == "not_found"

    body = _decompose(api_client, source["id"], [_payload()])
    point_id = body["confirmation_points"][0]["id"]
    bad_action = _resolve(api_client, point_id, action="nope")
    assert bad_action.status_code == 422
    assert _error_code(bad_action) == "validation_error"

    no_target = _resolve(api_client, point_id, action="merge")
    assert no_target.status_code == 422
    assert _error_code(no_target) == "validation_error"

    no_edited = _resolve(api_client, point_id, action="edit")
    assert no_edited.status_code == 422
    assert _error_code(no_edited) == "validation_error"
    # 未成功的调用不改变确认点状态
    assert api_client.get(f"/api/confirmation-points/{point_id}").json()["status"] == "open"


# ---------------------------------------------------------------- 候选池合并
def test_pool_merges_same_dedupe_key_and_keeps_earliest_on_tie(api_client, source) -> None:
    first = _decompose(api_client, source["id"], [_payload()])
    second = _decompose(api_client, source["id"], [_payload()])
    assert first["candidates"][0]["dedupe_key"] == second["candidates"][0]["dedupe_key"]

    assert _resolve(api_client, first["confirmation_points"][0]["id"], action="adopt").status_code == 200
    assert _resolve(api_client, second["confirmation_points"][0]["id"], action="adopt").status_code == 200

    pool = api_client.get(f"/api/projects/{PROJECT_ID}/candidate-pool")
    items = pool.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == first["candidates"][0]["id"]
    assert items[0]["authority_level"] == "L1"


def test_pool_prefers_higher_authority_over_earlier_creation(api_client, source) -> None:
    low = _decompose(
        api_client, source["id"], [_payload("同一场景", anchor_key=None, suggested_expected=None)]
    )
    high = _decompose(api_client, source["id"], [_payload("同一场景", anchor_key="R2-1")])
    assert low["candidates"][0]["dedupe_key"] == high["candidates"][0]["dedupe_key"]
    assert low["candidates"][0]["authority_level"] == "L3"
    assert high["candidates"][0]["authority_level"] == "L1"

    assert _resolve(api_client, low["confirmation_points"][0]["id"], action="adopt").status_code == 200
    assert _resolve(api_client, high["confirmation_points"][0]["id"], action="adopt").status_code == 200

    items = api_client.get(f"/api/projects/{PROJECT_ID}/candidate-pool").json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == high["candidates"][0]["id"]
    assert items[0]["authority_level"] == "L1"

    # 非 adopted（proposed）不入池，也不进入 include_merged 视图
    proposed = _decompose(api_client, source["id"], [_payload("还没确认", anchor_key="R3-1")])
    pool_ids = {
        item["id"]
        for item in api_client.get(
            f"/api/projects/{PROJECT_ID}/candidate-pool", params={"include_merged": True}
        ).json()["items"]
    }
    assert proposed["candidates"][0]["id"] not in pool_ids

    unknown = api_client.get("/api/projects/nope/candidate-pool")
    assert unknown.status_code == 404
    assert _error_code(unknown) == "not_found"


# ---------------------------------------------------------------- 批量采用
def test_batch_adopt_partial_with_all_skip_reasons(api_client, source) -> None:
    normal = _decompose(api_client, source["id"], [_payload("可采用的场景", anchor_key="R2-1")])
    normal_id = normal["candidates"][0]["id"]
    normal_point = normal["confirmation_points"][0]["id"]

    dup_a = _decompose(
        api_client,
        source["id"],
        [_payload("重复场景", anchor_key="R2-2", suggested_expected=None)],
    )
    dup_b = _decompose(
        api_client,
        source["id"],
        [_payload("重复场景", anchor_key="R2-2", suggested_expected=None)],
    )
    dup_ids = [dup_a["candidates"][0]["id"], dup_b["candidates"][0]["id"]]

    multi = _decompose(
        api_client,
        source["id"],
        [
            _payload("多匹配场景", anchor_key="R2-1"),
            _payload("多匹配场景", anchor_key="R2-2"),
        ],
    )
    multi_ids = [item["id"] for item in multi["candidates"]]
    assert all(item["meta"]["multi_match"] is True for item in multi["candidates"])

    ignored = _decompose(
        api_client,
        source["id"],
        [_payload("忽略场景", anchor_key=None, suggested_expected=None)],
    )
    ignored_id = ignored["candidates"][0]["id"]
    assert _resolve(api_client, ignored["confirmation_points"][0]["id"], action="ignore").status_code == 200

    edited = _decompose(
        api_client,
        source["id"],
        [_payload("改预期场景", anchor_key=None, suggested_expected=None)],
    )
    edited_id = edited["candidates"][0]["id"]
    edit_response = _resolve(
        api_client,
        edited["confirmation_points"][0]["id"],
        action="edit",
        edited={"suggested_expected": "人工预期"},
    )
    assert edit_response.status_code == 200, edit_response.text

    decided = _decompose(api_client, source["id"], [_payload("已采用场景", anchor_key="R3-1")])
    decided_id = decided["candidates"][0]["id"]
    assert _resolve(api_client, decided["confirmation_points"][0]["id"], action="adopt").status_code == 200

    order = [normal_id, *dup_ids, *multi_ids, ignored_id, edited_id, decided_id]
    batch = api_client.post(
        f"/api/projects/{PROJECT_ID}/candidate-pool/batch-adopt",
        json={"candidate_ids": order, "actor": "bob"},
    )
    assert batch.status_code == 200, batch.text
    result = batch.json()
    assert result["adopted"] == [normal_id]
    reasons = {item["candidate_id"]: item["reason"] for item in result["skipped"]}
    assert reasons == {
        dup_ids[0]: "conflict",
        dup_ids[1]: "conflict",
        multi_ids[0]: "multi_match",
        multi_ids[1]: "multi_match",
        ignored_id: "ignored",
        edited_id: "expected_edited",
        decided_id: "already_decided",
    }
    assert len(result["skipped"]) == 7

    # 批量采用不自动关闭仍 open 的确认点
    points = api_client.get(
        f"/api/projects/{PROJECT_ID}/confirmation-points", params={"status": "open"}
    ).json()["items"]
    assert normal_point in {point["id"] for point in points}

    # 批量采用追加 CandidateDecision（确认点为空）
    with Session(api_client.app.state.store.engine) as session:
        decisions = session.scalars(select(CandidateDecisionRow)).all()
        batch_decisions = [row for row in decisions if row.confirmation_point_id is None]
        assert [row.candidate_id for row in batch_decisions] == [normal_id]
        assert batch_decisions[0].action == "adopt"
        assert batch_decisions[0].actor == "bob"

    pool = api_client.get(f"/api/projects/{PROJECT_ID}/candidate-pool").json()["items"]
    assert normal_id in {item["id"] for item in pool}
    assert decided_id in {item["id"] for item in pool}


def test_batch_adopt_unknown_candidate_returns_404_and_writes_nothing(api_client, source) -> None:
    body = _decompose(api_client, source["id"], [_payload()])
    candidate_id = body["candidates"][0]["id"]
    batch = api_client.post(
        f"/api/projects/{PROJECT_ID}/candidate-pool/batch-adopt",
        json={"candidate_ids": [candidate_id, "CND-999999"]},
    )
    assert batch.status_code == 404
    assert _error_code(batch) == "not_found"
    assert api_client.get(f"/api/candidates/{candidate_id}").json()["status"] == "proposed"
    with Session(api_client.app.state.store.engine) as session:
        assert session.scalars(select(CandidateDecisionRow)).all() == []

    empty = api_client.post(
        f"/api/projects/{PROJECT_ID}/candidate-pool/batch-adopt", json={"candidate_ids": []}
    )
    assert empty.status_code == 422
    assert _error_code(empty) == "validation_error"


def test_batch_adopt_covered_scenario_suggests_assertion_only(api_client, source) -> None:
    first = _decompose(api_client, source["id"], [_payload("已覆盖场景")])
    assert _resolve(api_client, first["confirmation_points"][0]["id"], action="adopt").status_code == 200
    second = _decompose(api_client, source["id"], [_payload("已覆盖场景")])
    assert second["candidates"][0]["meta"]["suggestion"] == "add_assertion"
    assert second["candidates"][0]["meta"]["covered_by"] == [first["candidates"][0]["id"]]

    batch = api_client.post(
        f"/api/projects/{PROJECT_ID}/candidate-pool/batch-adopt",
        json={"candidate_ids": [second["candidates"][0]["id"]]},
    )
    assert batch.status_code == 200, batch.text
    assert batch.json()["adopted"] == []
    assert {item["reason"] for item in batch.json()["skipped"]} == {"conflict"}
    pool_ids = {
        item["id"] for item in api_client.get(f"/api/projects/{PROJECT_ID}/candidate-pool").json()["items"]
    }
    assert pool_ids == {first["candidates"][0]["id"]}
