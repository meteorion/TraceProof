"""CaseSpec 草稿 / 版本 / 评审 / diff HTTP 契约测试（T3-7 / G3-4）。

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

from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.db.models import (
    ArtifactRow,
    CaseEntityRow,
    CaseReviewRow,
    StageRow,
    TaskRow,
)

CASE_ID = "TC-SAMPLE-01"
BASE = "/api/projects/demo/specs"


# ------------------------------------------------------------------ 辅助


def _spec_data(fixtures_dir: Path) -> dict[str, Any]:
    return json.loads((fixtures_dir / "sample_spec_draft.json").read_text(encoding="utf-8"))


def _placeholder_data(fixtures_dir: Path, case_id: str = CASE_ID) -> dict[str, Any]:
    """空断言占位草稿：断言存在但 expected 留空。"""
    data = _spec_data(fixtures_dir)
    data["case_id"] = case_id
    data["assertions"] = [
        {
            "key": "a1",
            "kind": "ui_text",
            "target": "结算页.实付金额",
            "step_key": "s3",
        }
    ]
    return data


def _assert_error(resp: Any, status_code: int, code: str) -> dict[str, Any]:
    assert resp.status_code == status_code, resp.text
    body = resp.json()
    assert "error" in body, body
    error = body["error"]
    assert error["code"] == code, error
    assert error["message"]
    return error


@pytest.fixture
def demo_project(api_client: TestClient) -> str:
    resp = api_client.post("/api/projects", json={"id": "demo", "name": "Demo Project"})
    assert resp.status_code == 201, resp.text
    return "demo"


def _create(client: TestClient, spec: dict[str, Any], *, actor: str = "alice") -> Any:
    return client.post(BASE, json={"spec": spec, "actor": actor})


def _put_draft(client: TestClient, case_id: str, spec: dict[str, Any], *, actor: str = "alice") -> Any:
    return client.put(f"{BASE}/{case_id}/draft", json={"spec": spec, "actor": actor})


def _review(client: TestClient, case_id: str, version: int, payload: dict[str, Any]) -> Any:
    return client.post(f"{BASE}/{case_id}/versions/{version}/review", json=payload)


# ------------------------------------------------------------------ 草稿创建 / 查询


def test_create_spec_draft_normalizes_and_queries(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    data = _spec_data(fixtures_dir)
    data["version"] = 7
    data["status"] = "reviewed"  # 有断言可构造；服务归一为 draft / version=1
    resp = _create(api_client, data, actor="alice")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["case_id"] == CASE_ID
    assert body["version"] == 1
    assert body["status"] == "draft"
    assert body["review_status"] == "pending"
    assert body["stale"] is False
    assert body["stale_reason"] is None
    assert body["spec"]["version"] == 1
    assert body["spec"]["status"] == "draft"
    assert body["created_by"] == "alice"
    assert body["spec_hash"] == content_hash(CaseSpec.model_validate(body["spec"]))

    # 版本列表（升序摘要）与完整版本
    versions = api_client.get(f"{BASE}/{CASE_ID}/versions")
    assert versions.status_code == 200
    items = versions.json()["items"]
    assert [item["version"] for item in items] == [1]
    assert "spec" not in items[0]
    assert items[0]["status"] == "draft" and items[0]["review_status"] == "pending"
    assert items[0]["spec_hash"] == body["spec_hash"]

    detail = api_client.get(f"{BASE}/{CASE_ID}/versions/1")
    assert detail.status_code == 200
    assert detail.json()["spec"] == body["spec"]
    assert detail.json()["spec_hash"] == body["spec_hash"]

    # 每用例最新版本摘要 + 过滤
    latest = api_client.get(BASE)
    assert latest.status_code == 200
    assert [item["case_id"] for item in latest.json()["items"]] == [CASE_ID]
    assert latest.json()["items"][0]["version"] == 1
    assert [i["case_id"] for i in api_client.get(BASE, params={"status": "draft"}).json()["items"]] == [
        CASE_ID
    ]
    assert api_client.get(BASE, params={"status": "reviewed"}).json()["items"] == []
    assert [i["case_id"] for i in api_client.get(BASE, params={"stale": "false"}).json()["items"]] == [
        CASE_ID
    ]
    assert api_client.get(BASE, params={"stale": "true"}).json()["items"] == []
    _assert_error(api_client.get(BASE, params={"status": "bogus"}), 422, "validation_error")

    # DB 实体同步
    store = api_client.app.state.store
    with Session(store.engine) as session:
        entity = session.get(CaseEntityRow, CASE_ID)
        assert entity is not None
        assert entity.project_id == "demo"
        assert entity.status == "draft" and entity.current_version == 1
        assert entity.title == body["spec"]["title"]

    # case_id 重复 → 409 conflict
    dup = _create(api_client, data, actor="bob")
    err = _assert_error(dup, 409, "conflict")
    assert err["details"] == {"resource": "case", "key": CASE_ID}

    # 项目 / 用例 / 版本不存在 → 404 not_found
    other = api_client.post("/api/projects", json={"id": "other", "name": "Other"})
    assert other.status_code == 201, other.text
    _assert_error(
        api_client.post("/api/projects/nope/specs", json={"spec": data, "actor": "alice"}),
        404,
        "not_found",
    )
    _assert_error(api_client.get("/api/projects/nope/specs"), 404, "not_found")
    _assert_error(api_client.get(f"{BASE}/TC-NOPE-01/versions"), 404, "not_found")
    _assert_error(api_client.get(f"{BASE}/{CASE_ID}/versions/9"), 404, "not_found")
    # 跨项目隔离：demo 的用例在 other 下不可见
    _assert_error(api_client.get(f"/api/projects/other/specs/{CASE_ID}/versions"), 404, "not_found")
    _assert_error(api_client.get(f"/api/projects/other/specs/{CASE_ID}/versions/1"), 404, "not_found")
    assert api_client.get("/api/projects/other/specs").json()["items"] == []


def test_create_rejects_invalid_spec_payload(api_client: TestClient, demo_project: str, fixtures_dir: Path):
    data = _spec_data(fixtures_dir)
    data["steps"] = []
    _assert_error(_create(api_client, data), 422, "validation_error")

    # 非 draft 且空断言：契约模型拒绝（空断言只能留 draft）
    bad = _spec_data(fixtures_dir)
    bad["case_id"] = "TC-SAMPLE-03"
    bad["status"] = "reviewed"
    bad["assertions"] = []
    _assert_error(_create(api_client, bad), 422, "validation_error")


# ------------------------------------------------------------------ 空断言草稿


def test_empty_assertion_draft_saves_but_review_is_blocked(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    store = api_client.app.state.store

    # 1) 占位空断言草稿可以保存
    created = _create(api_client, _placeholder_data(fixtures_dir), actor="alice")
    assert created.status_code == 201, created.text
    assertions = created.json()["spec"]["assertions"]
    assert len(assertions) == 1
    assert assertions[0]["key"] == "a1" and assertions[0]["expected"] is None
    assert created.json()["status"] == "draft"

    # 评审（第一道守卫）阻断，返回 422 empty_assertion，details.stage=review
    blocked = _review(api_client, CASE_ID, 1, {"action": "approve", "actor": "alice"})
    err = _assert_error(blocked, 422, "empty_assertion")
    assert err["details"] == {
        "stage": "review",
        "case_id": CASE_ID,
        "version": 1,
        "missing_assertions": ["a1"],
        "has_assertions": True,
    }
    # 阻断后状态不变、无 review 记录
    detail = api_client.get(f"{BASE}/{CASE_ID}/versions/1").json()
    assert detail["status"] == "draft" and detail["review_status"] == "pending"
    with Session(store.engine) as session:
        rows = session.scalars(select(CaseReviewRow).where(CaseReviewRow.case_id == CASE_ID)).all()
        assert rows == []

    # 2) 零断言草稿也可以保存；评审阻断 details.has_assertions=False
    zero = _spec_data(fixtures_dir)
    zero["case_id"] = "TC-SAMPLE-02"
    zero["assertions"] = []
    zero_created = _create(api_client, zero, actor="alice")
    assert zero_created.status_code == 201, zero_created.text
    assert zero_created.json()["spec"]["assertions"] == []
    zero_blocked = _review(api_client, "TC-SAMPLE-02", 1, {"action": "approve"})
    zero_details = _assert_error(zero_blocked, 422, "empty_assertion")["details"]
    assert zero_details["stage"] == "review"
    assert zero_details["missing_assertions"] == []
    assert zero_details["has_assertions"] is False

    # 3) 补齐 expected 后（最新为 draft → 原地更新 v1）评审通过
    filled = _spec_data(fixtures_dir)
    saved = _put_draft(api_client, CASE_ID, filled, actor="alice")
    assert saved.status_code == 200, saved.text
    saved_body = saved.json()
    assert saved_body["spec_version"]["version"] == 1
    assert saved_body["downstream"] == {
        "reset_stages": [],
        "artifacts_marked_stale": 0,
        "task_status": None,
    }
    approved = _review(api_client, CASE_ID, 1, {"action": "approve", "actor": "alice"})
    assert approved.status_code == 200, approved.text
    ab = approved.json()
    assert ab["spec_version"]["status"] == "reviewed"
    assert ab["spec_version"]["review_status"] == "approved"
    assert ab["spec_version"]["spec"]["status"] == "reviewed"


# ------------------------------------------------------------------ 评审生命周期 / 不可变


def test_review_reject_approve_and_immutability(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    created = _create(api_client, _spec_data(fixtures_dir), actor="alice")
    assert created.status_code == 201, created.text
    store = api_client.app.state.store

    # reject 必填 comment（契约模型校验 → 422 validation_error）
    _assert_error(
        _review(api_client, CASE_ID, 1, {"action": "reject", "actor": "bob"}),
        422,
        "validation_error",
    )
    _assert_error(
        _review(api_client, CASE_ID, 1, {"action": "reject", "comment": "   ", "actor": "bob"}),
        422,
        "validation_error",
    )
    # 版本不存在 → 404
    _assert_error(_review(api_client, CASE_ID, 99, {"action": "approve"}), 404, "not_found")

    # reject：保持 draft，review_status=rejected，追加 CaseReview 记录
    rejected = _review(
        api_client, CASE_ID, 1, {"action": "reject", "comment": "缺少异常分支", "actor": "bob"}
    )
    assert rejected.status_code == 200, rejected.text
    rb = rejected.json()
    assert rb["spec_version"]["status"] == "draft"
    assert rb["spec_version"]["review_status"] == "rejected"
    assert rb["review"]["id"].startswith("CRV-")
    assert rb["review"]["action"] == "reject"
    assert rb["review"]["comment"] == "缺少异常分支"
    assert rb["review"]["actor"] == "bob"
    assert rb["review"]["case_id"] == CASE_ID
    assert rb["review"]["version"] == 1

    # rejected 可再次评审：approve → reviewed / approved
    approved = _review(api_client, CASE_ID, 1, {"action": "approve", "actor": "carol"})
    assert approved.status_code == 200, approved.text
    ab = approved.json()
    assert ab["spec_version"]["status"] == "reviewed"
    assert ab["spec_version"]["review_status"] == "approved"
    assert ab["spec_version"]["spec"]["status"] == "reviewed"
    approved_spec = ab["spec_version"]["spec"]
    approved_hash = ab["spec_version"]["spec_hash"]
    assert approved_hash == content_hash(CaseSpec.model_validate(approved_spec))
    assert ab["review"]["id"] != rb["review"]["id"]
    assert ab["review"]["action"] == "approve"

    with Session(store.engine) as session:
        rows = session.scalars(
            select(CaseReviewRow)
            .where(CaseReviewRow.case_id == CASE_ID)
            .order_by(CaseReviewRow.created_at, CaseReviewRow.id)
        ).all()
        assert [row.action for row in rows] == ["reject", "approve"]
        assert rows[0].comment == "缺少异常分支"
        assert rows[1].actor == "carol"
        entity = session.get(CaseEntityRow, CASE_ID)
        assert entity is not None
        assert entity.status == "reviewed" and entity.current_version == 1

    # 不可变：approved / 非 draft 版本禁止再评审、禁止原地修改
    _assert_error(_review(api_client, CASE_ID, 1, {"action": "approve"}), 409, "invalid_state")
    _assert_error(
        _review(api_client, CASE_ID, 1, {"action": "reject", "comment": "after approve"}),
        409,
        "invalid_state",
    )

    # 保存草稿 → 新版本 v2；v1 保持 approved 内容与 hash，只追加 stale 标记
    modified = _spec_data(fixtures_dir)
    modified["title"] = "修订标题：CUT30 券后按 9 折结算（补充异常分支）"
    saved = _put_draft(api_client, CASE_ID, modified, actor="alice")
    assert saved.status_code == 200, saved.text
    sb = saved.json()
    assert sb["spec_version"]["version"] == 2
    assert sb["spec_version"]["status"] == "draft"
    assert sb["spec_version"]["review_status"] == "pending"
    assert sb["spec_version"]["stale"] is False
    assert sb["spec_version"]["stale_reason"] is None
    assert sb["spec_version"]["spec"]["version"] == 2
    assert sb["spec_version"]["spec"]["status"] == "draft"
    assert sb["downstream"] == {
        "reset_stages": [],
        "artifacts_marked_stale": 0,
        "task_status": None,
    }
    old = api_client.get(f"{BASE}/{CASE_ID}/versions/1").json()
    assert old["status"] == "reviewed"
    assert old["review_status"] == "approved"
    assert old["stale"] is True
    assert old["stale_reason"] == "spec_updated_to_v2"
    assert old["spec"] == approved_spec
    assert old["spec_hash"] == approved_hash
    with Session(store.engine) as session:
        entity = session.get(CaseEntityRow, CASE_ID)
        assert entity is not None
        assert entity.status == "draft" and entity.current_version == 2

    # 最新版本为 draft → 原地更新，version 仍为 2；v1 的 stale_reason 保持 v2
    inplace = _spec_data(fixtures_dir)
    inplace["title"] = "原地修订"
    resp2 = _put_draft(api_client, CASE_ID, inplace, actor="dave")
    assert resp2.status_code == 200, resp2.text
    sb2 = resp2.json()
    assert sb2["spec_version"]["version"] == 2
    assert sb2["spec_version"]["spec"]["title"] == "原地修订"
    assert sb2["spec_version"]["status"] == "draft"
    assert sb2["spec_version"]["review_status"] == "pending"
    assert sb2["spec_version"]["stale"] is False
    assert api_client.get(f"{BASE}/{CASE_ID}/versions/2").json()["spec"]["title"] == "原地修订"
    assert [i["version"] for i in api_client.get(f"{BASE}/{CASE_ID}/versions").json()["items"]] == [
        1,
        2,
    ]
    assert api_client.get(f"{BASE}/{CASE_ID}/versions/1").json()["stale_reason"] == "spec_updated_to_v2"

    # rejected 的最新草稿原地保存后 review_status 回到 pending
    rj = _review(api_client, CASE_ID, 2, {"action": "reject", "comment": "再改", "actor": "bob"})
    assert rj.status_code == 200, rj.text
    assert rj.json()["spec_version"]["review_status"] == "rejected"
    again = _put_draft(api_client, CASE_ID, inplace, actor="dave")
    assert again.status_code == 200, again.text
    assert again.json()["spec_version"]["version"] == 2
    assert again.json()["spec_version"]["review_status"] == "pending"

    # v2 审核通过后再保存 → v3；所有旧版本 stale=true 且 stale_reason 指向 v3
    assert _review(api_client, CASE_ID, 2, {"action": "approve", "actor": "carol"}).status_code == 200
    v3_data = _spec_data(fixtures_dir)
    v3_data["notes"] = "v3 修订"
    v3 = _put_draft(api_client, CASE_ID, v3_data, actor="erin")
    assert v3.status_code == 200, v3.text
    assert v3.json()["spec_version"]["version"] == 3
    for version in (1, 2, 3):
        row = api_client.get(f"{BASE}/{CASE_ID}/versions/{version}").json()
        if version < 3:
            assert row["stale"] is True
            assert row["stale_reason"] == "spec_updated_to_v3"
        else:
            assert row["stale"] is False
            assert row["stale_reason"] is None

    # 路径 case_id 与请求体 case_id 不一致 → 422 invalid_input
    mismatch = _spec_data(fixtures_dir)
    mismatch["case_id"] = "TC-OTHER-01"
    err = _assert_error(_put_draft(api_client, CASE_ID, mismatch, actor="erin"), 422, "invalid_input")
    assert err["details"] == {"path_case_id": CASE_ID, "spec_case_id": "TC-OTHER-01"}

    # 请求体 version 与路径版本不一致 → 422 invalid_input
    err = _assert_error(
        _review(api_client, CASE_ID, 3, {"action": "approve", "version": 2}), 422, "invalid_input"
    )
    assert err["details"] == {"path_version": 3, "body_version": 2}

    # 版本 3 仍为 draft，可正常通过评审
    ok3 = _review(api_client, CASE_ID, 3, {"action": "approve", "version": 3, "actor": "carol"})
    assert ok3.status_code == 200, ok3.text
    assert ok3.json()["spec_version"]["status"] == "reviewed"
    assert ok3.json()["spec_version"]["review_status"] == "approved"


def test_put_draft_creates_missing_case_as_v1(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    data = _spec_data(fixtures_dir)
    data["case_id"] = "TC-NEW-01"
    data["version"] = 9
    data["status"] = "reviewed"
    resp = _put_draft(api_client, "TC-NEW-01", data, actor="alice")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["spec_version"]["version"] == 1
    assert body["spec_version"]["status"] == "draft"
    assert body["spec_version"]["review_status"] == "pending"
    assert body["spec_version"]["spec"]["version"] == 1
    assert body["spec_version"]["spec"]["status"] == "draft"
    assert body["spec_version"]["created_by"] == "alice"
    assert body["spec_version"]["spec_hash"] == content_hash(
        CaseSpec.model_validate(body["spec_version"]["spec"])
    )
    assert body["downstream"] == {
        "reset_stages": [],
        "artifacts_marked_stale": 0,
        "task_status": None,
    }
    versions = api_client.get(f"{BASE}/TC-NEW-01/versions").json()["items"]
    assert [item["version"] for item in versions] == [1]

    _assert_error(
        api_client.put("/api/projects/nope/specs/TC-NEW-01/draft", json={"spec": data, "actor": "alice"}),
        404,
        "not_found",
    )


# ------------------------------------------------------------------ 下游重置


def _seed_downstream_task(
    store: Any,
    *,
    task_id: str,
    case_id: str,
    artifact_id: str,
    artifact_name: str,
    stage_output: dict[str, Any],
    now: datetime,
) -> None:
    """把 task 塑造成“已执行过 compile/dry_run、带编译产物”的状态。"""
    with Session(store.engine) as session, session.begin():
        trow = session.get(TaskRow, task_id)
        assert trow is not None
        trow.status = "done"
        trow.error_json = '{"code":"previous_failure"}'
        trow.lease_owner = "worker-1"
        trow.lease_until = 123.0
        trow.updated_at = now
        stages = {
            row.key: row for row in session.scalars(select(StageRow).where(StageRow.task_id == task_id))
        }
        assert {"compile", "dry_run", "commit"} <= set(stages)
        compile_row = stages["compile"]
        compile_row.status = "done"
        compile_row.attempt = 1
        compile_row.error_json = '{"code":"compile_old"}'
        compile_row.started_at = now
        compile_row.ended_at = now
        compile_row.input_json = json.dumps(stage_output.get("input", {"case_id": case_id}))
        compile_row.output_json = json.dumps(stage_output.get("output", {"case_id": case_id}))
        dry_row = stages["dry_run"]
        dry_row.status = "done"
        dry_row.attempt = 2
        dry_row.output_json = json.dumps({"case_id": case_id, "passed": True})
        session.add(
            ArtifactRow(
                id=artifact_id,
                task_id=task_id,
                stage_id=compile_row.id,
                kind="compile_bundle",
                name=artifact_name,
                sha256=None,
                status="active",
                meta_json=json.dumps({"case_id": case_id}),
                created_at=now,
            )
        )
        session.flush()


def test_downstream_reset_on_new_version(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    created = _create(api_client, _spec_data(fixtures_dir), actor="alice")
    assert created.status_code == 201, created.text
    assert _review(api_client, CASE_ID, 1, {"action": "approve", "actor": "carol"}).status_code == 200

    store = api_client.app.state.store
    linked = store.create_task(
        task_type="generate",
        entry="prd",
        env="test",
        project_id="demo",
        goal="为 TC-SAMPLE-01 生成回归脚本",
        actor="tester",
    )
    other = store.create_task(
        task_type="generate",
        entry="prd",
        env="test",
        project_id="demo",
        goal="为 TC-OTHER-01 生成回归脚本",
        actor="tester",
    )
    now = datetime.now(UTC)
    _seed_downstream_task(
        store,
        task_id=linked.task.id,
        case_id=CASE_ID,
        artifact_id="ART-TC-SAMPLE-01",
        artifact_name="TC-SAMPLE-01.bundle.json",
        stage_output={},
        now=now,
    )
    _seed_downstream_task(
        store,
        task_id=other.task.id,
        case_id="TC-OTHER-01",
        artifact_id="ART-TC-OTHER-01",
        artifact_name="TC-OTHER-01.bundle.json",
        stage_output={},
        now=now,
    )

    modified = _spec_data(fixtures_dir)
    modified["notes"] = "触发下游重置"
    saved = _put_draft(api_client, CASE_ID, modified, actor="alice")
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["spec_version"]["version"] == 2
    downstream = body["downstream"]
    # commit 本就 pending / 无痕迹 → 不计入 reset_stages
    assert downstream["reset_stages"] == ["compile", "dry_run"]
    assert downstream["artifacts_marked_stale"] == 1
    assert downstream["task_status"] == "waiting_human"

    with Session(store.engine) as session:
        linked_task = session.get(TaskRow, linked.task.id)
        assert linked_task is not None
        assert linked_task.status == "waiting_human"
        assert linked_task.error_json is None
        assert linked_task.lease_owner is None
        assert linked_task.lease_until is None
        stages = {
            row.key: row
            for row in session.scalars(select(StageRow).where(StageRow.task_id == linked.task.id))
        }
        for key in ("compile", "dry_run"):
            row = stages[key]
            assert row.status == "pending"
            assert row.attempt == 0
            assert row.error_json is None
            assert row.output_json == "{}"
            assert row.started_at is None and row.ended_at is None
        # 阶段输入保留（case_id 关联仍可追溯）
        assert stages["compile"].input_json == json.dumps({"case_id": CASE_ID})
        assert stages["commit"].status == "pending" and stages["commit"].attempt == 0
        artifact = session.get(ArtifactRow, "ART-TC-SAMPLE-01")
        assert artifact is not None and artifact.status == "stale"

        # 无关任务 / 产物不受影响
        other_task = session.get(TaskRow, other.task.id)
        assert other_task is not None
        assert other_task.status == "done"
        assert other_task.error_json == '{"code":"previous_failure"}'
        assert other_task.lease_owner == "worker-1"
        other_stages = {
            row.key: row for row in session.scalars(select(StageRow).where(StageRow.task_id == other.task.id))
        }
        assert other_stages["compile"].status == "done"
        assert other_stages["compile"].attempt == 1
        other_artifact = session.get(ArtifactRow, "ART-TC-OTHER-01")
        assert other_artifact is not None and other_artifact.status == "active"

    # 已重置为准入态后，再次保存草稿（原地 v2）不应重复报重置
    again = _put_draft(api_client, CASE_ID, modified, actor="alice")
    assert again.status_code == 200, again.text
    assert again.json()["spec_version"]["version"] == 2
    assert again.json()["downstream"] == {
        "reset_stages": [],
        "artifacts_marked_stale": 0,
        "task_status": None,
    }


def test_downstream_reset_links_task_via_artifact_name_only(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    created = _create(api_client, _spec_data(fixtures_dir), actor="alice")
    assert created.status_code == 201, created.text
    assert _review(api_client, CASE_ID, 1, {"action": "approve"}).status_code == 200
    store = api_client.app.state.store
    result = store.create_task(
        task_type="generate",
        entry="prd",
        env="test",
        project_id="demo",
        goal="通用生成任务（goal 不含用例号）",
        actor="tester",
    )
    now = datetime.now(UTC)
    _seed_downstream_task(
        store,
        task_id=result.task.id,
        case_id=CASE_ID,
        artifact_id="ART-BY-NAME",
        artifact_name="bundle-TC-SAMPLE-01.zip",
        stage_output={"input": {}, "output": {"bundle": "bundle-TC-SAMPLE-01.zip"}},
        now=now,
    )
    # 抹掉阶段输入 / 输出里的 case_id，仅靠产物名关联
    with Session(store.engine) as session, session.begin():
        compile_row = session.scalar(
            select(StageRow).where(StageRow.task_id == result.task.id, StageRow.key == "compile")
        )
        assert compile_row is not None
        compile_row.input_json = "{}"
        compile_row.output_json = "{}"
        dry_row = session.scalar(
            select(StageRow).where(StageRow.task_id == result.task.id, StageRow.key == "dry_run")
        )
        assert dry_row is not None
        dry_row.output_json = "{}"
        artifact = session.get(ArtifactRow, "ART-BY-NAME")
        assert artifact is not None
        artifact.meta_json = "{}"

    saved = _put_draft(api_client, CASE_ID, _spec_data(fixtures_dir), actor="alice")
    assert saved.status_code == 200, saved.text
    downstream = saved.json()["downstream"]
    # compile 与 dry_run 都已有执行痕迹 → 一并重置；commit 本就 pending 不计入
    assert downstream["reset_stages"] == ["compile", "dry_run"]
    assert downstream["artifacts_marked_stale"] == 1
    assert downstream["task_status"] == "waiting_human"
    with Session(store.engine) as session:
        artifact = session.get(ArtifactRow, "ART-BY-NAME")
        assert artifact is not None and artifact.status == "stale"
        row = session.scalar(
            select(StageRow).where(StageRow.task_id == result.task.id, StageRow.key == "compile")
        )
        assert row is not None and row.status == "pending" and row.attempt == 0


def test_downstream_reset_no_linked_work_reports_empty(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    created = _create(api_client, _spec_data(fixtures_dir), actor="alice")
    assert created.status_code == 201, created.text
    assert _review(api_client, CASE_ID, 1, {"action": "approve"}).status_code == 200
    saved = _put_draft(api_client, CASE_ID, _spec_data(fixtures_dir), actor="alice")
    assert saved.status_code == 200, saved.text
    assert saved.json()["downstream"] == {
        "reset_stages": [],
        "artifacts_marked_stale": 0,
        "task_status": None,
    }


# ------------------------------------------------------------------ 版本 diff


def test_spec_diff_between_versions(api_client: TestClient, demo_project: str, fixtures_dir: Path) -> None:
    v1 = _spec_data(fixtures_dir)
    v1["data"]["a/b"] = 1
    v1["data"]["c~d"] = 2
    created = _create(api_client, v1, actor="alice")
    assert created.status_code == 201, created.text
    approved = _review(api_client, CASE_ID, 1, {"action": "approve"})
    assert approved.status_code == 200, approved.text
    h1 = approved.json()["spec_version"]["spec_hash"]

    v2 = copy.deepcopy(v1)
    v2["title"] = "修订标题"
    v2["priority"] = "P0"
    v2["assertions"][0]["expected"] = "¥168.20"
    v2["tags"].append("regression")
    v2["data"].pop("coupon")
    v2["data"]["a/b"] = 2
    v2["data"]["c~d"] = 3
    v2["notes"] = None
    v2["steps"].append({"key": "s4", "action": "提交订单", "target": "/checkout/submit", "input": {}})
    saved = _put_draft(api_client, CASE_ID, v2, actor="alice")
    assert saved.status_code == 200, saved.text
    h2 = saved.json()["spec_version"]["spec_hash"]

    resp = api_client.get(f"{BASE}/{CASE_ID}/diff", params={"from_version": 1, "to_version": 2})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["case_id"] == CASE_ID
    assert body["from_version"] == 1 and body["to_version"] == 2
    assert body["from_hash"] == h1 and body["to_hash"] == h2
    assert all(change["path"].startswith("/") for change in body["changes"])
    changes = {change["path"]: change for change in body["changes"]}
    assert len(changes) == len(body["changes"])

    assert changes["/title"] == {
        "path": "/title",
        "change": "changed",
        "before": v1["title"],
        "after": "修订标题",
    }
    assert changes["/priority"] == {
        "path": "/priority",
        "change": "changed",
        "before": "P1",
        "after": "P0",
    }
    assert changes["/status"] == {
        "path": "/status",
        "change": "changed",
        "before": "reviewed",
        "after": "draft",
    }
    assert changes["/version"] == {
        "path": "/version",
        "change": "changed",
        "before": 1,
        "after": 2,
    }
    assert changes["/assertions/0/expected"]["before"] == "¥169.20"
    assert changes["/assertions/0/expected"]["after"] == "¥168.20"
    assert changes["/tags/2"] == {
        "path": "/tags/2",
        "change": "added",
        "before": None,
        "after": "regression",
    }
    assert changes["/data/coupon"] == {
        "path": "/data/coupon",
        "change": "removed",
        "before": "CUT30",
        "after": None,
    }
    assert changes["/data/a~1b"] == {
        "path": "/data/a~1b",
        "change": "changed",
        "before": 1,
        "after": 2,
    }
    assert changes["/data/c~0d"] == {
        "path": "/data/c~0d",
        "change": "changed",
        "before": 2,
        "after": 3,
    }
    assert changes["/notes"] == {
        "path": "/notes",
        "change": "changed",
        "before": v1["notes"],
        "after": None,
    }
    assert changes["/steps/3"]["change"] == "added"
    assert changes["/steps/3"]["before"] is None
    assert changes["/steps/3"]["after"]["key"] == "s4"
    # 未改动的字段不产生 diff
    assert "/case_id" not in changes
    assert "/assertions/0/target" not in changes

    # 同版本 diff 为空
    same = api_client.get(f"{BASE}/{CASE_ID}/diff", params={"from_version": 2, "to_version": 2})
    assert same.status_code == 200
    assert same.json()["changes"] == []
    assert same.json()["from_hash"] == h2 and same.json()["to_hash"] == h2

    # 反向 diff（2 → 1）方向正确
    back = api_client.get(f"{BASE}/{CASE_ID}/diff", params={"from_version": 2, "to_version": 1})
    assert back.status_code == 200
    back_changes = {change["path"]: change for change in back.json()["changes"]}
    assert back.json()["from_hash"] == h2 and back.json()["to_hash"] == h1
    assert back_changes["/title"]["before"] == "修订标题"
    assert back_changes["/title"]["after"] == v1["title"]
    assert back_changes["/data/coupon"] == {
        "path": "/data/coupon",
        "change": "added",
        "before": None,
        "after": "CUT30",
    }
    assert back_changes["/data/a~1b"]["before"] == 2
    assert back_changes["/data/a~1b"]["after"] == 1
    assert back_changes["/tags/2"] == {
        "path": "/tags/2",
        "change": "removed",
        "before": "regression",
        "after": None,
    }
    assert back_changes["/steps/3"]["change"] == "removed"
    assert back_changes["/assertions/0/expected"]["before"] == "¥168.20"
    assert back_changes["/assertions/0/expected"]["after"] == "¥169.20"

    # 错误：版本不存在 404；缺少/非法参数 422；项目不存在 404
    _assert_error(
        api_client.get(f"{BASE}/{CASE_ID}/diff", params={"from_version": 1, "to_version": 99}),
        404,
        "not_found",
    )
    _assert_error(
        api_client.get(f"{BASE}/{CASE_ID}/diff", params={"from_version": 99, "to_version": 1}),
        404,
        "not_found",
    )
    _assert_error(
        api_client.get(f"{BASE}/TC-NOPE-01/diff", params={"from_version": 1, "to_version": 2}),
        404,
        "not_found",
    )
    _assert_error(
        api_client.get(f"{BASE}/{CASE_ID}/diff", params={"from_version": 1}),
        422,
        "validation_error",
    )
    _assert_error(
        api_client.get(f"{BASE}/{CASE_ID}/diff", params={"from_version": 0, "to_version": 1}),
        422,
        "validation_error",
    )
    _assert_error(
        api_client.get(
            "/api/projects/nope/specs/TC-SAMPLE-01/diff",
            params={"from_version": 1, "to_version": 2},
        ),
        404,
        "not_found",
    )


def test_put_case_owned_by_other_project_is_404(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    other = api_client.post("/api/projects", json={"id": "other-proj", "name": "Other"})
    assert other.status_code in (200, 201), other.text
    created = _create(api_client, _spec_data(fixtures_dir), actor="alice")
    assert created.status_code == 201, created.text
    resp = api_client.put(
        f"/api/projects/other-proj/specs/{CASE_ID}/draft",
        json={"spec": _spec_data(fixtures_dir), "actor": "alice"},
    )
    _assert_error(resp, 404, "not_found")


# ------------------------------------------------- V4 任务关联 / case 粒度重置 / 任务状态保留


def _create_generate_task(
    store: Any,
    *,
    goal: str = "通用生成任务（goal 不含用例号）",
    status: str = "done",
    error_json: str | None = None,
    lease_owner: str | None = "worker-1",
    lease_until: float = 123.0,
) -> str:
    result = store.create_task(
        task_type="generate",
        entry="prd",
        env="test",
        project_id="demo",
        goal=goal,
        actor="tester",
    )
    task_id = result.task.id
    with Session(store.engine) as session, session.begin():
        row = session.get(TaskRow, task_id)
        assert row is not None
        row.status = status
        row.error_json = error_json
        row.lease_owner = lease_owner
        row.lease_until = lease_until
        row.updated_at = datetime.now(UTC)
    return task_id


def _seed_artifact_on_stage(
    store: Any,
    *,
    task_id: str,
    stage_key: str,
    artifact_id: str,
    case_id: str,
    run_stage: bool = True,
) -> None:
    now = datetime.now(UTC)
    with Session(store.engine) as session, session.begin():
        stage = session.scalar(select(StageRow).where(StageRow.task_id == task_id, StageRow.key == stage_key))
        assert stage is not None
        if run_stage:
            stage.status = "done"
            stage.attempt = 1
            stage.error_json = '{"code":"old"}'
            stage.started_at = now
            stage.ended_at = now
        session.add(
            ArtifactRow(
                id=artifact_id,
                task_id=task_id,
                stage_id=stage.id,
                kind="compile_bundle" if stage_key == "compile" else "dry_run",
                name=f"{case_id}-{stage_key}.bundle.json",
                sha256=None,
                status="active",
                meta_json=json.dumps({"case_id": case_id}),
                created_at=now,
            )
        )
        session.flush()


def test_create_spec_draft_with_task_id_links_source_task(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    store = api_client.app.state.store
    task_id = _create_generate_task(store)
    resp = api_client.post(
        BASE, json={"spec": _spec_data(fixtures_dir), "actor": "alice", "task_id": task_id}
    )
    assert resp.status_code == 201, resp.text
    with Session(store.engine) as session:
        entity = session.get(CaseEntityRow, CASE_ID)
        assert entity is not None and entity.source_task_id == task_id


def test_create_spec_draft_unknown_task_id_is_not_found(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    resp = api_client.post(
        BASE,
        json={"spec": _spec_data(fixtures_dir), "actor": "alice", "task_id": "TASK-261226-999"},
    )
    _assert_error(resp, 404, "not_found")
    store = api_client.app.state.store
    with Session(store.engine) as session:
        assert session.get(CaseEntityRow, CASE_ID) is None


def test_downstream_reset_via_source_task_id_only(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    store = api_client.app.state.store
    task_id = _create_generate_task(store)
    created = api_client.post(
        BASE, json={"spec": _spec_data(fixtures_dir), "actor": "alice", "task_id": task_id}
    )
    assert created.status_code == 201, created.text
    assert _review(api_client, CASE_ID, 1, {"action": "approve"}).status_code == 200
    # 仅靠 source_task_id 关联：阶段输出为空、产物 meta 无 case_id。
    _seed_artifact_on_stage(
        store, task_id=task_id, stage_key="compile", artifact_id="ART-SRC-ONLY", case_id=CASE_ID
    )
    with Session(store.engine) as session, session.begin():
        artifact = session.get(ArtifactRow, "ART-SRC-ONLY")
        assert artifact is not None
        artifact.meta_json = "{}"
        artifact.name = "bundle-without-case.zip"
        stage = session.scalar(select(StageRow).where(StageRow.task_id == task_id, StageRow.key == "compile"))
        assert stage is not None
        stage.input_json = "{}"
        stage.output_json = "{}"

    modified = _spec_data(fixtures_dir)
    modified["notes"] = "v2"
    saved = _put_draft(api_client, CASE_ID, modified, actor="alice")
    assert saved.status_code == 200, saved.text
    assert saved.json()["spec_version"]["version"] == 2
    downstream = saved.json()["downstream"]
    assert downstream["reset_stages"] == ["compile"]
    assert downstream["artifacts_marked_stale"] == 1
    assert downstream["task_status"] == "waiting_human"
    with Session(store.engine) as session:
        artifact = session.get(ArtifactRow, "ART-SRC-ONLY")
        assert artifact is not None and artifact.status == "stale"


def test_downstream_reset_same_task_resets_only_case_owned_artifacts_and_stages(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    store = api_client.app.state.store
    task_id = _create_generate_task(store)
    other_case = "TC-SAMPLE-02"
    created = api_client.post(
        BASE, json={"spec": _spec_data(fixtures_dir), "actor": "alice", "task_id": task_id}
    )
    assert created.status_code == 201, created.text
    other_spec = _spec_data(fixtures_dir)
    other_spec["case_id"] = other_case
    other_created = api_client.post(BASE, json={"spec": other_spec, "actor": "alice", "task_id": task_id})
    assert other_created.status_code == 201, other_created.text
    assert _review(api_client, CASE_ID, 1, {"action": "approve"}).status_code == 200

    # A 仅在 compile 有产物；dry_run 阶段独占属于 B → A 保存时 dry_run 不得被重置。
    _seed_artifact_on_stage(
        store, task_id=task_id, stage_key="compile", artifact_id="ART-A-COMPILE", case_id=CASE_ID
    )
    _seed_artifact_on_stage(
        store, task_id=task_id, stage_key="dry_run", artifact_id="ART-B-DRY", case_id=other_case
    )
    with Session(store.engine) as session, session.begin():
        for key in ("compile", "dry_run"):
            stage = session.scalar(select(StageRow).where(StageRow.task_id == task_id, StageRow.key == key))
            assert stage is not None
            stage.input_json = "{}"
            stage.output_json = "{}"

    modified = _spec_data(fixtures_dir)
    modified["notes"] = "v2"
    saved = _put_draft(api_client, CASE_ID, modified, actor="alice")
    assert saved.status_code == 200, saved.text
    downstream = saved.json()["downstream"]
    assert downstream["reset_stages"] == ["compile"]
    assert downstream["artifacts_marked_stale"] == 1
    assert downstream["task_status"] == "waiting_human"
    with Session(store.engine) as session:
        a_artifact = session.get(ArtifactRow, "ART-A-COMPILE")
        b_artifact = session.get(ArtifactRow, "ART-B-DRY")
        assert a_artifact is not None and a_artifact.status == "stale"
        assert b_artifact is not None and b_artifact.status == "active"
        dry_stage = session.scalar(
            select(StageRow).where(StageRow.task_id == task_id, StageRow.key == "dry_run")
        )
        assert dry_stage is not None
        assert dry_stage.status == "done" and dry_stage.attempt == 1


def test_downstream_reset_same_task_keeps_other_case_artifacts_active(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    store = api_client.app.state.store
    task_id = _create_generate_task(store)
    other_case = "TC-SAMPLE-02"
    created = api_client.post(
        BASE, json={"spec": _spec_data(fixtures_dir), "actor": "alice", "task_id": task_id}
    )
    assert created.status_code == 201, created.text
    other_spec = _spec_data(fixtures_dir)
    other_spec["case_id"] = other_case
    assert (
        api_client.post(BASE, json={"spec": other_spec, "actor": "alice", "task_id": task_id}).status_code
        == 201
    )
    assert _review(api_client, CASE_ID, 1, {"action": "approve"}).status_code == 200

    for case_id, prefix in ((CASE_ID, "ART-A"), (other_case, "ART-B")):
        for key in ("compile", "dry_run"):
            _seed_artifact_on_stage(
                store,
                task_id=task_id,
                stage_key=key,
                artifact_id=f"{prefix}-{key}",
                case_id=case_id,
            )
    with Session(store.engine) as session, session.begin():
        for key in ("compile", "dry_run"):
            stage = session.scalar(select(StageRow).where(StageRow.task_id == task_id, StageRow.key == key))
            assert stage is not None
            stage.input_json = "{}"
            stage.output_json = "{}"

    modified = _spec_data(fixtures_dir)
    modified["notes"] = "v2"
    saved = _put_draft(api_client, CASE_ID, modified, actor="alice")
    assert saved.status_code == 200, saved.text
    downstream = saved.json()["downstream"]
    assert downstream["reset_stages"] == ["compile", "dry_run"]
    assert downstream["artifacts_marked_stale"] == 2
    with Session(store.engine) as session:
        for prefix, expected in (("ART-A", "stale"), ("ART-B", "active")):
            for key in ("compile", "dry_run"):
                artifact = session.get(ArtifactRow, f"{prefix}-{key}")
                assert artifact is not None and artifact.status == expected


def test_downstream_reset_preserves_failed_task_error(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    store = api_client.app.state.store
    budget_error = json.dumps({"code": "budget_exceeded", "details": {"blocked": True, "limit_type": "task"}})
    task_id = _create_generate_task(store, status="failed", error_json=budget_error)
    created = api_client.post(
        BASE, json={"spec": _spec_data(fixtures_dir), "actor": "alice", "task_id": task_id}
    )
    assert created.status_code == 201, created.text
    assert _review(api_client, CASE_ID, 1, {"action": "approve"}).status_code == 200
    _seed_artifact_on_stage(
        store, task_id=task_id, stage_key="compile", artifact_id="ART-FAILED", case_id=CASE_ID
    )

    modified = _spec_data(fixtures_dir)
    modified["notes"] = "v2"
    saved = _put_draft(api_client, CASE_ID, modified, actor="alice")
    assert saved.status_code == 200, saved.text
    downstream = saved.json()["downstream"]
    assert downstream["reset_stages"] == ["compile"]
    assert downstream["artifacts_marked_stale"] == 1
    assert downstream["task_status"] is None
    with Session(store.engine) as session:
        task = session.get(TaskRow, task_id)
        assert task is not None
        assert task.status == "failed"
        assert task.error_json == budget_error
        assert task.lease_owner == "worker-1"
        assert task.lease_until == 123.0
        artifact = session.get(ArtifactRow, "ART-FAILED")
        assert artifact is not None and artifact.status == "stale"
        stage = session.scalar(select(StageRow).where(StageRow.task_id == task_id, StageRow.key == "compile"))
        assert stage is not None and stage.status == "pending" and stage.attempt == 0


def test_downstream_reset_skips_running_task(
    api_client: TestClient, demo_project: str, fixtures_dir: Path
) -> None:
    store = api_client.app.state.store
    task_id = _create_generate_task(store, status="running", lease_until=9_999_999_999.0)
    created = api_client.post(
        BASE, json={"spec": _spec_data(fixtures_dir), "actor": "alice", "task_id": task_id}
    )
    assert created.status_code == 201, created.text
    assert _review(api_client, CASE_ID, 1, {"action": "approve"}).status_code == 200
    _seed_artifact_on_stage(
        store, task_id=task_id, stage_key="compile", artifact_id="ART-RUNNING", case_id=CASE_ID
    )
    with Session(store.engine) as session:
        row = session.get(TaskRow, task_id)
        assert row is not None and row.status == "running"

    modified = _spec_data(fixtures_dir)
    modified["notes"] = "v2"
    saved = _put_draft(api_client, CASE_ID, modified, actor="alice")
    assert saved.status_code == 200, saved.text
    downstream = saved.json()["downstream"]
    assert downstream["reset_stages"] == []
    assert downstream["artifacts_marked_stale"] == 0
    assert downstream["task_status"] is None
    with Session(store.engine) as session:
        task = session.get(TaskRow, task_id)
        assert task is not None
        assert task.status == "running"
        assert task.lease_owner == "worker-1"
        assert task.lease_until == 9_999_999_999.0
        artifact = session.get(ArtifactRow, "ART-RUNNING")
        assert artifact is not None and artifact.status == "active"
        stage = session.scalar(select(StageRow).where(StageRow.task_id == task_id, StageRow.key == "compile"))
        assert stage is not None and stage.status == "done" and stage.attempt == 1
