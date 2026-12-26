"""测试集（集合）HTTP 集成测试（T4-6 / G4-3，MS4 Wave 4.2）。

全部走 ``api_client``（临时 DB + lifespan 自动迁移），不写共享 ``data/``。
覆盖：集合 CRUD、互斥 / 冲突校验、静态与动态 ``resolve``（按当前最新版本、``case_id``
字典序、``deprecated`` 保留与 ``executable`` 标记、归档集合可查）、``ref`` 层级与 warning、
成员修改不升用例版本、``/api/cases/{id}/sets`` 反查（含动态规则与归档集合）、受影响集合查询。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from traceproof.assets.sets import SetsService
from traceproof.db.models import TestSetRow as SetRow

SETS = "/api/sets"
CASES = "/api/cases"


# ------------------------------------------------------------------ 辅助
def _spec(fixtures_dir: Path, case_id: str, **overrides: Any) -> dict[str, Any]:
    data = json.loads((fixtures_dir / "sample_spec_draft.json").read_text(encoding="utf-8"))
    data["case_id"] = case_id
    data.update(overrides)
    return data


def _assert_error(resp: Any, status_code: int, code: str) -> dict[str, Any]:
    assert resp.status_code == status_code, resp.text
    body = resp.json()
    assert "error" in body, body
    error = body["error"]
    assert error["code"] == code, error
    assert error["message"]
    return error


def _transition(client: TestClient, case_id: str, to_status: str) -> None:
    resp = client.post(f"{CASES}/{case_id}/transitions", json={"to_status": to_status, "actor": "local"})
    assert resp.status_code == 200, resp.text


def _create_case(
    client: TestClient,
    fixtures_dir: Path,
    case_id: str,
    *,
    final_status: str = "active",
    **overrides: Any,
) -> None:
    spec = _spec(fixtures_dir, case_id, **overrides)
    resp = client.post(CASES, json={"project_id": "demo", "spec": spec, "actor": "alice"})
    assert resp.status_code == 201, resp.text
    if final_status in ("reviewed", "active", "deprecated"):
        _transition(client, case_id, "reviewed")
    if final_status == "active":
        _transition(client, case_id, "active")
    if final_status == "deprecated":
        _transition(client, case_id, "deprecated")


def _filter(field: str, operator: str, values: list[str]) -> dict[str, Any]:
    return {"op": "filter", "field": field, "operator": operator, "values": values}


def _ref(set_id: str) -> dict[str, Any]:
    return {"op": "ref", "set_id": set_id}


def _union(*operands: dict[str, Any]) -> dict[str, Any]:
    return {"op": "union", "operands": list(operands)}


def _diff(include: dict[str, Any], exclude: dict[str, Any]) -> dict[str, Any]:
    return {"op": "diff", "include": include, "exclude": exclude}


def _static(set_id: str, *case_ids: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": set_id,
        "name": f"集合 {set_id}",
        "project_id": "demo",
        "kind": "static",
        "refs": [{"case_id": case_id} for case_id in case_ids],
    }
    payload.update(extra)
    return payload


def _dynamic(set_id: str, rule: Any, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": set_id,
        "name": f"集合 {set_id}",
        "project_id": "demo",
        "kind": "dynamic",
        "rule": rule,
    }
    payload.update(extra)
    return payload


def _post_set(client: TestClient, payload: dict[str, Any], expected: int = 201) -> dict[str, Any]:
    resp = client.post(SETS, json=payload)
    assert resp.status_code == expected, resp.text
    return resp.json()


def _patch_set(
    client: TestClient, set_id: str, payload: dict[str, Any], expected: int = 200
) -> dict[str, Any]:
    resp = client.patch(f"{SETS}/{set_id}", json=payload)
    assert resp.status_code == expected, resp.text
    return resp.json()


def _resolve(client: TestClient, set_id: str) -> dict[str, Any]:
    resp = client.get(f"{SETS}/{set_id}/resolve")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _member_ids(client: TestClient, set_id: str) -> list[str]:
    return [member["case_id"] for member in _resolve(client, set_id)["members"]]


def _case_detail(client: TestClient, case_id: str) -> dict[str, Any]:
    resp = client.get(f"{CASES}/{case_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture
def demo_project(api_client: TestClient) -> str:
    resp = api_client.post("/api/projects", json={"id": "demo", "name": "Demo Project"})
    assert resp.status_code == 201, resp.text
    return "demo"


# ------------------------------------------------------------------ 创建 / 列表 / 过滤
def test_create_static_and_dynamic_sets_then_list_and_filter(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    _create_case(api_client, fixtures_dir, "TC-SET-01", priority="P0")
    _create_case(api_client, fixtures_dir, "TC-SET-02", final_status="draft")

    static = _post_set(api_client, _static("smoke-01", "TC-SET-01", description="静态引用"))
    assert static["id"] == "smoke-01"
    assert static["kind"] == "static"
    assert static["status"] == "draft"
    assert static["project_id"] == "demo"
    assert static["refs"] == [{"case_id": "TC-SET-01"}]
    assert static["rule"] is None
    assert static["updated_by"] == "local"

    rule = _filter("priority", "in", ["P0", "P1"])
    dynamic = _post_set(api_client, _dynamic("critical", rule, status="enabled"))
    assert dynamic["kind"] == "dynamic"
    assert dynamic["status"] == "enabled"
    assert dynamic["refs"] == []
    assert dynamic["rule"]["op"] == "filter"
    assert dynamic["rule"]["field"] == "priority"
    assert dynamic["rule"]["values"] == ["P0", "P1"]

    listed = api_client.get(SETS)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 2
    assert {item["id"] for item in body["items"]} == {"smoke-01", "critical"}

    def ids(params: dict[str, str]) -> list[str]:
        resp = api_client.get(SETS, params=params)
        assert resp.status_code == 200, resp.text
        return [item["id"] for item in resp.json()["items"]]

    assert set(ids({"project_id": "demo"})) == {"smoke-01", "critical"}
    assert ids({"project_id": "other"}) == []
    assert ids({"kind": "static"}) == ["smoke-01"]
    assert ids({"kind": "dynamic"}) == ["critical"]
    assert ids({"status": "enabled"}) == ["critical"]
    assert ids({"status": "draft"}) == ["smoke-01"]
    assert ids({"project_id": "demo", "kind": "static", "status": "draft"}) == ["smoke-01"]


def test_create_and_patch_set_error_contract(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    _create_case(api_client, fixtures_dir, "TC-SET-01")
    _create_case(api_client, fixtures_dir, "TC-SET-02")
    priority_rule = _filter("priority", "in", ["P0"])

    # 静态带 rule / 动态带 refs → 422 set_kind_mismatch
    error = _assert_error(
        api_client.post(SETS, json=_static("s1", "TC-SET-01", rule=priority_rule)),
        422,
        "set_kind_mismatch",
    )
    assert error["details"]["field"] == "rule"
    error = _assert_error(
        api_client.post(
            SETS,
            json=_dynamic("d1", priority_rule, refs=[{"case_id": "TC-SET-01"}]),
        ),
        422,
        "set_kind_mismatch",
    )
    assert error["details"]["field"] == "refs"

    # 缺 rule / 缺 refs / 引用缺失用例 / refs 重复 → 422 / 409
    _assert_error(
        api_client.post(SETS, json={"id": "d2", "name": "无规则", "project_id": "demo", "kind": "dynamic"}),
        422,
        "validation_error",
    )
    _assert_error(
        api_client.post(SETS, json={"id": "s2", "name": "缺引用", "project_id": "demo", "kind": "static"}),
        422,
        "validation_error",
    )
    _assert_error(api_client.post(SETS, json=_static("s3")), 422, "validation_error")
    error = _assert_error(api_client.post(SETS, json=_static("s4", "TC-GHOST-01")), 422, "validation_error")
    assert "TC-GHOST-01" in error["message"]
    _assert_error(
        api_client.post(SETS, json=_static("s5", "TC-SET-01", "TC-SET-01")),
        409,
        "conflict",
    )
    _assert_error(
        api_client.post(
            SETS,
            json={
                "id": "s6",
                "name": "坏引用",
                "project_id": "demo",
                "kind": "static",
                "refs": [{"case_id": "bad"}],
            },
        ),
        422,
        "validation_error",
    )

    # 规则形状非法 → 422 rule_invalid
    _assert_error(
        api_client.post(SETS, json=_dynamic("d3", {"op": "union", "operands": []})),
        422,
        "rule_invalid",
    )
    _assert_error(
        api_client.post(SETS, json=_dynamic("d4", "not-a-rule")),
        422,
        "rule_invalid",
    )
    _assert_error(
        api_client.post(SETS, json=_dynamic("self-loop", _ref("self-loop"))),
        422,
        "rule_invalid",
    )

    # 重复 ID → 409 conflict；未知项目 / 集合 / 用例 → 404 not_found；未知 kind → 422
    _post_set(api_client, _static("s7", "TC-SET-01"))
    _assert_error(api_client.post(SETS, json=_static("s7", "TC-SET-02")), 409, "conflict")
    _assert_error(
        api_client.post(SETS, json={**_static("s8", "TC-SET-01"), "project_id": "nope"}),
        404,
        "not_found",
    )
    _assert_error(
        api_client.post(SETS, json={**_static("s9", "TC-SET-01"), "kind": "weird"}),
        422,
        "validation_error",
    )
    _assert_error(api_client.patch(f"{SETS}/ghost-set", json={"name": "x"}), 404, "not_found")
    _assert_error(api_client.get(f"{SETS}/ghost-set/resolve"), 404, "not_found")
    _assert_error(api_client.get(f"{CASES}/TC-GHOST-01/sets"), 404, "not_found")

    # 循环引用：保存时校验（缺目标集合只记 warning，不阻止创建）
    _post_set(api_client, _dynamic("dyn-a", _ref("dyn-b")))
    _post_set(api_client, _dynamic("dyn-b", _filter("priority", "in", ["P0"])))
    _patch_set(api_client, "dyn-a", {"rule": _ref("dyn-b")})
    _post_set(api_client, _dynamic("dyn-c", _ref("dyn-a")))
    _assert_error(
        api_client.patch(f"{SETS}/dyn-b", json={"rule": _ref("dyn-c")}),
        422,
        "rule_invalid",
    )


# ------------------------------------------------------------------ 静态求值 / 归档集合可查
def test_static_resolve_shape_order_executable_and_archived_query(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    _create_case(
        api_client,
        fixtures_dir,
        "TC-SET-01",
        priority="P1",
        tags=["settlement", "coupon"],
        journey="J1 结算主路径",
    )
    _create_case(
        api_client,
        fixtures_dir,
        "TC-SET-02",
        priority="P2",
        tags=["profile"],
        journey=None,
        final_status="draft",
    )
    _create_case(api_client, fixtures_dir, "TC-SET-03", priority="P0", tags=["settlement"])
    _create_case(
        api_client,
        fixtures_dir,
        "TC-SET-04",
        priority="P3",
        tags=[],
        journey=None,
        final_status="deprecated",
    )

    # refs 以乱序提交，读取 / 求值按 case_id 字典序（确定性）
    created = _post_set(api_client, _static("regression", "TC-SET-04", "TC-SET-03", "TC-SET-02", "TC-SET-01"))
    assert created["refs"] == [
        {"case_id": "TC-SET-01"},
        {"case_id": "TC-SET-02"},
        {"case_id": "TC-SET-03"},
        {"case_id": "TC-SET-04"},
    ]

    body = _resolve(api_client, "regression")
    assert body["set_id"] == "regression"
    assert body["kind"] == "static"
    assert body["warnings"] == []
    assert datetime.fromisoformat(body["resolved_at"]).utcoffset() == timedelta(0)
    assert [member["case_id"] for member in body["members"]] == [
        "TC-SET-01",
        "TC-SET-02",
        "TC-SET-03",
        "TC-SET-04",
    ]
    by_id = {member["case_id"]: member for member in body["members"]}
    assert [by_id[case_id]["executable"] for case_id in sorted(by_id)] == [
        True,
        False,
        True,
        False,
    ]
    for member in body["members"]:
        assert set(member) == {
            "case_id",
            "current_version",
            "priority",
            "status",
            "executable",
            "source_sets",
        }
        assert member["current_version"] == 1
        assert member["source_sets"] == ["regression"]
    assert by_id["TC-SET-01"]["priority"] == "P1"
    assert by_id["TC-SET-01"]["status"] == "active"
    assert by_id["TC-SET-02"]["status"] == "draft"
    assert by_id["TC-SET-03"]["priority"] == "P0"
    # deprecated 成员保留，但 executable=false
    assert by_id["TC-SET-04"]["status"] == "deprecated"
    assert by_id["TC-SET-04"]["executable"] is False

    # 归档后仍可查询 / 列表按 status=archived 过滤；求值仍按当前视图
    patched = _patch_set(api_client, "regression", {"status": "archived"})
    assert patched["status"] == "archived"
    listed = api_client.get(SETS, params={"status": "archived"})
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert [item["id"] for item in listed.json()["items"]] == ["regression"]
    archived = api_client.get(f"{SETS}/regression/resolve")
    assert archived.status_code == 200, archived.text
    assert len(archived.json()["members"]) == 4


# ------------------------------------------------------------------ 动态 filter 求值
def test_dynamic_filter_resolve_excludes_deprecated_and_marks_executable(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    _create_case(
        api_client,
        fixtures_dir,
        "TC-FLT-01",
        priority="P0",
        tags=["settlement", "coupon"],
        journey="J1 结算主路径",
        scenario_type="normal",
    )
    _create_case(
        api_client,
        fixtures_dir,
        "TC-FLT-02",
        priority="P1",
        tags=["settlement"],
        journey="J2 退款",
        scenario_type="boundary",
        final_status="reviewed",
    )
    _create_case(
        api_client,
        fixtures_dir,
        "TC-FLT-03",
        priority="P2",
        tags=["profile"],
        journey=None,
        scenario_type="normal",
        final_status="draft",
    )
    _create_case(
        api_client,
        fixtures_dir,
        "TC-FLT-04",
        priority="P0",
        tags=["settlement"],
        journey="J1 结算主路径",
        scenario_type="normal",
        final_status="deprecated",
    )

    _post_set(api_client, _dynamic("high-priority", _filter("priority", "in", ["P0", "P1"])))
    _post_set(api_client, _dynamic("draft-status", _filter("status", "eq", ["draft"])))
    _post_set(api_client, _dynamic("deprecated-status", _filter("status", "eq", ["deprecated"])))
    _post_set(api_client, _dynamic("settle-tag", _filter("tag", "contains", ["settle"])))
    _post_set(api_client, _dynamic("refund-journey", _filter("journey", "contains", ["退款"])))
    _post_set(api_client, _dynamic("boundary-type", _filter("scenario_type", "eq", ["boundary"])))
    _post_set(api_client, _dynamic("not-p0", _filter("priority", "not_in", ["P0"])))
    _post_set(api_client, _dynamic("p0-eq", _filter("priority", "eq", ["P0"])))

    assert _member_ids(api_client, "high-priority") == ["TC-FLT-01", "TC-FLT-02"]
    assert _member_ids(api_client, "draft-status") == ["TC-FLT-03"]
    assert _member_ids(api_client, "deprecated-status") == []
    assert _member_ids(api_client, "settle-tag") == ["TC-FLT-01", "TC-FLT-02"]
    assert _member_ids(api_client, "refund-journey") == ["TC-FLT-02"]
    assert _member_ids(api_client, "boundary-type") == ["TC-FLT-02"]
    assert _member_ids(api_client, "not-p0") == ["TC-FLT-02", "TC-FLT-03"]
    assert _member_ids(api_client, "p0-eq") == ["TC-FLT-01"]

    high = _resolve(api_client, "high-priority")
    assert high["kind"] == "dynamic"
    assert high["warnings"] == []
    flags = {member["case_id"]: member["executable"] for member in high["members"]}
    assert flags == {"TC-FLT-01": True, "TC-FLT-02": False}
    draft = _resolve(api_client, "draft-status")["members"]
    assert draft[0]["status"] == "draft"
    assert draft[0]["executable"] is False


# ------------------------------------------------------------------ 并 / 差 / 嵌套 / warning
def test_dynamic_union_diff_nested_ref_and_warnings(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    _create_case(api_client, fixtures_dir, "TC-SET-01", priority="P0", final_status="active")
    _create_case(api_client, fixtures_dir, "TC-SET-02", priority="P1", final_status="active")
    _create_case(api_client, fixtures_dir, "TC-SET-03", priority="P2", final_status="active")

    _post_set(api_client, _static("smoke", "TC-SET-01", "TC-SET-02"))
    _post_set(api_client, _static("legacy", "TC-SET-02", "TC-SET-03"))
    _post_set(api_client, _dynamic("combined", _union(_ref("smoke"), _ref("legacy"))))
    _post_set(
        api_client,
        _dynamic(
            "smoke-current",
            _diff(_ref("smoke"), _filter("priority", "eq", ["P1"])),
        ),
    )
    _post_set(api_client, _dynamic("outer", _ref("combined")))
    _post_set(api_client, _dynamic("outer2", _ref("outer")))
    _post_set(api_client, _dynamic("missing-ref", _ref("ghost-set")))
    _post_set(api_client, _dynamic("all-excluded", _diff(_ref("smoke"), _ref("combined"))))
    _post_set(api_client, _dynamic("no-hit", _filter("priority", "eq", ["P3"])))

    combined = _resolve(api_client, "combined")
    assert combined["warnings"] == []
    assert [member["case_id"] for member in combined["members"]] == [
        "TC-SET-01",
        "TC-SET-02",
        "TC-SET-03",
    ]
    assert combined["members"][0]["source_sets"] == ["smoke"]
    assert combined["members"][1]["source_sets"] == ["legacy", "smoke"]
    assert combined["members"][2]["source_sets"] == ["legacy"]

    outer = _resolve(api_client, "outer")
    assert outer["members"] == combined["members"]
    assert _resolve(api_client, "outer2")["members"] == combined["members"]

    assert _member_ids(api_client, "smoke-current") == ["TC-SET-01"]
    assert _resolve(api_client, "smoke-current")["members"][0]["source_sets"] == ["smoke"]
    assert _member_ids(api_client, "all-excluded") == []
    assert _resolve(api_client, "no-hit")["warnings"] == []
    assert _member_ids(api_client, "no-hit") == []

    missing = _resolve(api_client, "missing-ref")
    assert missing["members"] == []
    assert missing["warnings"] == ["引用的集合不存在：ghost-set"]


# ------------------------------------------------------------------ PATCH：不升用例版本
def test_patch_members_and_metadata_without_bumping_case_version(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    _create_case(api_client, fixtures_dir, "TC-SET-01")
    _create_case(api_client, fixtures_dir, "TC-SET-02")
    _post_set(api_client, _static("regression", "TC-SET-01"))

    before = _case_detail(api_client, "TC-SET-01")
    assert before["current_version"]["version"] == 1
    assert len(before["versions"]) == 1

    patched = _patch_set(
        api_client,
        "regression",
        {"refs": [{"case_id": "TC-SET-01"}, {"case_id": "TC-SET-02"}]},
    )
    assert patched["refs"] == [{"case_id": "TC-SET-01"}, {"case_id": "TC-SET-02"}]
    assert _member_ids(api_client, "regression") == ["TC-SET-01", "TC-SET-02"]

    after = _case_detail(api_client, "TC-SET-01")
    assert after["current_version"]["version"] == before["current_version"]["version"] == 1
    assert len(after["versions"]) == len(before["versions"]) == 1
    assert after["versions"] == before["versions"]

    # 元数据：name / description / status；description 显式 null 清空
    patched = _patch_set(
        api_client,
        "regression",
        {"name": "回归集合 v2", "description": "更新描述", "status": "enabled"},
    )
    assert patched["name"] == "回归集合 v2"
    assert patched["description"] == "更新描述"
    assert patched["status"] == "enabled"
    assert patched["updated_by"] == "local"
    patched = _patch_set(api_client, "regression", {"description": None})
    assert patched["description"] is None
    assert patched["name"] == "回归集合 v2"

    # 互斥 / 校验错误
    error = _assert_error(
        api_client.patch(f"{SETS}/regression", json={"rule": _filter("priority", "in", ["P0"])}),
        422,
        "set_kind_mismatch",
    )
    assert error["details"]["field"] == "rule"
    _assert_error(api_client.patch(f"{SETS}/regression", json={"refs": []}), 422, "validation_error")
    error = _assert_error(
        api_client.patch(f"{SETS}/regression", json={"refs": [{"case_id": "TC-GHOST-01"}]}),
        422,
        "validation_error",
    )
    assert "TC-GHOST-01" in error["message"]
    _assert_error(
        api_client.patch(
            f"{SETS}/regression",
            json={"refs": [{"case_id": "TC-SET-01"}, {"case_id": "TC-SET-01"}]},
        ),
        409,
        "conflict",
    )
    _assert_error(api_client.patch(f"{SETS}/regression", json={"name": None}), 422, "validation_error")
    _assert_error(api_client.patch(f"{SETS}/regression", json={"status": None}), 422, "validation_error")

    # 动态集：rule 替换；显式空 refs 兼容；refs 非空 → set_kind_mismatch；rule null → 422
    _post_set(api_client, _dynamic("high", _filter("priority", "in", ["P0"])))
    error = _assert_error(
        api_client.patch(f"{SETS}/high", json={"refs": [{"case_id": "TC-SET-01"}]}),
        422,
        "set_kind_mismatch",
    )
    assert error["details"]["field"] == "refs"
    _assert_error(api_client.patch(f"{SETS}/high", json={"rule": None}), 422, "validation_error")
    _assert_error(api_client.patch(f"{SETS}/high", json={"rule": {"op": "diff"}}), 422, "rule_invalid")
    patched = _patch_set(api_client, "high", {"rule": _filter("status", "eq", ["active"]), "refs": []})
    assert patched["rule"]["field"] == "status"
    assert patched["rule"]["values"] == ["active"]
    assert _member_ids(api_client, "high") == ["TC-SET-01", "TC-SET-02"]

    # 用例版本仍未变化
    final = _case_detail(api_client, "TC-SET-01")
    assert final["current_version"]["version"] == 1
    assert len(final["versions"]) == 1


# ------------------------------------------------------------------ 引用反查
def test_case_sets_reverse_lookup_static_dynamic_archived_and_unknown(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    _create_case(api_client, fixtures_dir, "TC-SET-01", priority="P0", tags=["settlement"])
    _create_case(
        api_client,
        fixtures_dir,
        "TC-SET-02",
        priority="P1",
        tags=["settlement"],
        final_status="reviewed",
    )
    _create_case(api_client, fixtures_dir, "TC-SET-03", priority="P2", tags=["profile"], final_status="draft")

    _post_set(api_client, _static("smoke", "TC-SET-01"))
    _patch_set(api_client, "smoke", {"status": "archived"})
    _post_set(api_client, _dynamic("by-priority", _filter("priority", "in", ["P0"])))
    _post_set(api_client, _dynamic("nested-union", _union(_ref("smoke"), _ref("by-priority"))))
    _post_set(api_client, _dynamic("settled", _filter("tag", "contains", ["settle"])))
    _post_set(api_client, _dynamic("p1-only", _filter("priority", "in", ["P1"])))

    resp = api_client.get(f"{CASES}/TC-SET-01/sets")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["case_id"] == "TC-SET-01"
    assert body["sets"] == [
        {"id": "by-priority", "name": "集合 by-priority", "kind": "dynamic", "status": "draft"},
        {"id": "nested-union", "name": "集合 nested-union", "kind": "dynamic", "status": "draft"},
        {"id": "settled", "name": "集合 settled", "kind": "dynamic", "status": "draft"},
        {"id": "smoke", "name": "集合 smoke", "kind": "static", "status": "archived"},
    ]

    second = api_client.get(f"{CASES}/TC-SET-02/sets").json()
    assert [item["id"] for item in second["sets"]] == ["p1-only", "settled"]
    assert [item["kind"] for item in second["sets"]] == ["dynamic", "dynamic"]

    none = api_client.get(f"{CASES}/TC-SET-03/sets").json()
    assert none == {"case_id": "TC-SET-03", "sets": []}

    _assert_error(api_client.get(f"{CASES}/TC-NONE-01/sets"), 404, "not_found")


# ------------------------------------------------------------------ 受影响集合 / 存储损坏容错
def test_sets_referencing_set_dependents_and_corrupt_rows_are_skipped(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    _create_case(api_client, fixtures_dir, "TC-SET-01", priority="P0")
    _post_set(api_client, _static("smoke", "TC-SET-01"))
    _post_set(api_client, _dynamic("d1", _ref("smoke")))
    _post_set(api_client, _dynamic("d2", _ref("d1")))
    _post_set(api_client, _dynamic("d3", _union(_ref("d2"), _ref("smoke"))))

    store = api_client.app.state.store
    service = SetsService(store.engine, store=store)
    assert service.sets_referencing_set("smoke") == ("d1", "d2", "d3")
    assert service.sets_referencing_set("d1") == ("d2", "d3")
    assert service.sets_referencing_set("d2") == ("d3",)
    assert service.sets_referencing_set("d3") == ()
    assert service.sets_referencing_set("ghost-set") == ()

    # 归档集合仍被引用：受影响查询照旧
    _patch_set(api_client, "smoke", {"status": "archived"})
    assert service.sets_referencing_set("smoke") == ("d1", "d2", "d3")

    # 存储损坏行（动态缺 rule、静态无 refs）不出现在列表 / 反查，也不让求值崩溃
    now = datetime.now(UTC)
    with Session(store.engine) as session, session.begin():
        session.add_all(
            [
                SetRow(
                    id="broken-dyn",
                    project_id="demo",
                    name="损坏动态",
                    kind="dynamic",
                    status="draft",
                    created_at=now,
                    updated_at=now,
                ),
                SetRow(
                    id="broken-static",
                    project_id="demo",
                    name="损坏静态",
                    kind="static",
                    status="draft",
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )

    listed = api_client.get(SETS).json()
    assert listed["total"] == 4
    assert {item["id"] for item in listed["items"]} == {"smoke", "d1", "d2", "d3"}

    reverse = api_client.get(f"{CASES}/TC-SET-01/sets").json()
    assert [item["id"] for item in reverse["sets"]] == ["d1", "d2", "d3", "smoke"]
    assert service.sets_referencing_set("smoke") == ("d1", "d2", "d3")
    assert _member_ids(api_client, "d3") == ["TC-SET-01"]


# ------------------------------------------------------------------ 最新版本
def test_resolve_reflects_current_case_version_and_status(
    api_client: TestClient, fixtures_dir: Path, demo_project: str
) -> None:
    _create_case(api_client, fixtures_dir, "TC-SET-01", priority="P1")
    _post_set(api_client, _static("regression", "TC-SET-01"))

    before = _resolve(api_client, "regression")["members"][0]
    assert before["current_version"] == 1
    assert before["priority"] == "P1"
    assert before["status"] == "active"
    assert before["executable"] is True

    # 追加用例 v2（改 priority），集合不升级：求值直接反映当前最新版本
    spec = _spec(fixtures_dir, "TC-SET-01", priority="P0", title="结算主路径 v2")
    appended = api_client.post(f"{CASES}/TC-SET-01/versions", json={"spec": spec, "actor": "bob"})
    assert appended.status_code == 201, appended.text

    after = _resolve(api_client, "regression")["members"][0]
    assert after["current_version"] == 2
    assert after["priority"] == "P0"
    assert after["status"] == "draft"
    assert after["executable"] is False
    assert _patch_set(api_client, "regression", {"description": "成员不变"})["refs"] == [
        {"case_id": "TC-SET-01"}
    ]

    # 状态迁移为 deprecated：静态集保留成员但 executable=false
    _transition(api_client, "TC-SET-01", "reviewed")
    _transition(api_client, "TC-SET-01", "deprecated")
    final = _resolve(api_client, "regression")["members"][0]
    assert final["status"] == "deprecated"
    assert final["executable"] is False
    assert final["current_version"] == 2
