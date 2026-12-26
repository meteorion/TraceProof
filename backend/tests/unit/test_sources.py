"""来源接入与锚点解析测试（T3-2）：HTTP 契约 + 纯函数规则 + 哈希/级联语义。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from traceproof.core.contracts.base import sha256_hex
from traceproof.db.models import CandidateRow, SourceAnchorRow, SourceRow
from traceproof.generation.sources import ParsedAnchor, parse_anchors
from traceproof.logging import set_trace_id

PROJECT_ID = "sources-demo"
ANCHORED_CONTENT = """# 结算需求

- 登录后进入工作台。

## R1 登录

- 使用体验账号登录。

## R2 会员折扣结算

- 会员自动享受 9 折。
- 使用 CUT30 券后实付 ¥169.20。

正文段落，用于验证段落锚点。
"""

# 契约模型 `str_strip_whitespace=True`：正文首尾空白在入库前被剥离。
STORED_CONTENT = ANCHORED_CONTENT.strip()
# sha256(UTF-8(STORED_CONTENT))，独立于服务端实现验证哈希算法。
ANCHORED_CONTENT_HASH = hashlib.sha256(STORED_CONTENT.encode("utf-8")).hexdigest()


@pytest.fixture
def project(api_client) -> dict[str, object]:
    response = api_client.post(
        "/api/projects",
        json={"id": PROJECT_ID, "name": "来源项目", "description": "T3-2 sources"},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture(autouse=True)
def isolated_trace_id() -> None:
    """隔离其他测试泄漏的 trace_id（`ErrorEnvelope.trace_id` 只接受 `^tr_[0-9a-f]{6,32}$`）。"""
    set_trace_id("-")


def _anchor_tuples(anchors: list[dict[str, object]]) -> list[tuple]:
    return [(a["anchor_key"], a["section"], a["line_start"], a["line_end"], a["quote"]) for a in anchors]


def test_create_source_hash_anchors_and_list_summary(api_client, project) -> None:
    created = api_client.post(
        f"/api/projects/{PROJECT_ID}/sources",
        json={"title": "结算需求", "content": ANCHORED_CONTENT},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["project_id"] == PROJECT_ID
    assert body["kind"] == "prd"
    assert body["title"] == "结算需求"
    assert body["content"] == STORED_CONTENT
    assert body["content_hash"] == ANCHORED_CONTENT_HASH
    assert body["content_hash"] == sha256_hex(STORED_CONTENT)
    assert body["meta"] == {}
    assert body["anchors"] and all("quote" in anchor for anchor in body["anchors"])

    detail = api_client.get(f"/api/sources/{body['id']}")
    assert detail.status_code == 200
    assert detail.json()["content"] == STORED_CONTENT
    assert detail.json()["anchors"] == body["anchors"]

    listed = api_client.get(f"/api/projects/{PROJECT_ID}/sources")
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert len(items) == 1
    summary = items[0]
    assert set(summary) == {
        "id",
        "project_id",
        "kind",
        "title",
        "content_hash",
        "anchor_count",
        "created_at",
        "updated_at",
    }
    assert summary["anchor_count"] == len(body["anchors"])
    assert "content" not in summary
    assert "meta" not in summary
    assert "CUT30" not in listed.text


def test_sample_prd_anchors_align_to_expected_lines(api_client, project) -> None:
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "sample_prd.md"
    content = fixture.read_text(encoding="utf-8")
    created = api_client.post(
        f"/api/projects/{PROJECT_ID}/sources",
        json={"title": "sample_prd", "content": content},
    )
    assert created.status_code == 201, created.text
    anchors = created.json()["anchors"]
    assert len(anchors) == 8
    assert _anchor_tuples(anchors) == [
        (
            "示例需求：会员结算",
            "示例需求：会员结算",
            1,
            1,
            "# 示例需求：会员结算",
        ),
        ("R1", "R1", 3, 3, "## R1 登录"),
        (
            "R1-1",
            "R1 登录",
            4,
            4,
            "买家使用体验账号登录后进入工作台。",
        ),
        ("R2", "R2", 6, 6, "## R2 会员折扣结算"),
        (
            "R2-1",
            "R2 会员折扣结算",
            7,
            7,
            "购物车中结算商品时，会员自动享受 9 折。",
        ),
        (
            "R2-2",
            "R2 会员折扣结算",
            8,
            8,
            "使用 CUT30 券后，实付金额为 ¥169.20。",
        ),
        ("R3", "R3", 10, 10, "## R3 订单确认"),
        (
            "R3-1",
            "R3 订单确认",
            11,
            11,
            "提交订单后展示订单号，订单页应付金额与结算页一致。",
        ),
    ]
    assert len({anchor["anchor_key"] for anchor in anchors}) == len(anchors)


def test_source_duplicate_title_allowed_and_validation(api_client, project) -> None:
    first = api_client.post(
        f"/api/projects/{PROJECT_ID}/sources",
        json={"title": "重复标题", "content": "## R1 A\n\n- 内容一\n"},
    )
    assert first.status_code == 201, first.text
    # 契约 §0：`conflict` 仅覆盖同项目同名的应用 / 环境 / 密钥引用；source 无唯一标题约束。
    second = api_client.post(
        f"/api/projects/{PROJECT_ID}/sources",
        json={"title": "重复标题", "content": "## R2 B\n\n- 内容二\n"},
    )
    assert second.status_code == 201, second.text
    assert second.json()["id"] != first.json()["id"]
    listed_ids = {
        item["id"] for item in api_client.get(f"/api/projects/{PROJECT_ID}/sources").json()["items"]
    }
    assert listed_ids == {first.json()["id"], second.json()["id"]}

    for payload in (
        {"title": "空正文", "content": ""},
        {"title": "纯空白", "content": "   \n\n\t"},
    ):
        response = api_client.post(f"/api/projects/{PROJECT_ID}/sources", json=payload)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_error"

    assert api_client.get("/api/sources/SRC-not-there").status_code == 404
    assert api_client.delete("/api/sources/SRC-not-there").status_code == 404
    rejected = api_client.post("/api/projects/not-there/sources", json={"title": "x", "content": "y"})
    assert rejected.status_code == 404


def test_sources_list_is_ascending_by_created_at(api_client, project, monkeypatch) -> None:
    from datetime import UTC, datetime, timedelta

    import traceproof.core.projects as projects_module

    ticks = {"value": datetime(2026, 1, 1, tzinfo=UTC)}

    def fake_clock() -> datetime:
        ticks["value"] = ticks["value"] + timedelta(seconds=1)
        return ticks["value"]

    monkeypatch.setattr(projects_module, "utcnow", fake_clock)
    ids = []
    for index in range(3):
        response = api_client.post(
            f"/api/projects/{PROJECT_ID}/sources",
            json={"title": f"来源 {index}", "content": f"## H{index}\n\n- 条目 {index}\n"},
        )
        assert response.status_code == 201, response.text
        ids.append(response.json()["id"])

    listed = api_client.get(f"/api/projects/{PROJECT_ID}/sources").json()["items"]
    assert [item["id"] for item in listed] == ids


def test_delete_source_sets_candidate_source_id_null(api_client, project) -> None:
    created = api_client.post(
        f"/api/projects/{PROJECT_ID}/sources",
        json={"title": "带候选的来源", "content": "## R1 标题\n\n- 列表项\n"},
    )
    assert created.status_code == 201, created.text
    source = created.json()
    anchor_id = source["anchors"][0]["id"]
    store = api_client.app.state.store

    from traceproof.db.base import utcnow

    now = utcnow()
    with store._session() as session:
        session.add(
            CandidateRow(
                id="CAND-000001",
                project_id=PROJECT_ID,
                title="候选：列表项核对",
                source_id=source["id"],
                origin_anchor_id=anchor_id,
                scenario_type="normal",
                authority_level="L3",
                dedupe_key="candidate-0001",
                created_at=now,
                updated_at=now,
            )
        )

    anchor_rows = api_client.get(f"/api/sources/{source['id']}").json()["anchors"]
    assert anchor_rows
    assert api_client.delete(f"/api/sources/{source['id']}").status_code == 204, "delete must succeed"

    with store._session() as session:
        candidate = session.get(CandidateRow, "CAND-000001")
        assert candidate is not None
        assert candidate.source_id is None
        assert candidate.origin_anchor_id is None
        assert candidate.title == "候选：列表项核对"
        assert session.get(SourceRow, source["id"]) is None
        assert session.scalars(select(SourceAnchorRow)).all() == []

    assert api_client.get(f"/api/sources/{source['id']}").status_code == 404
    assert api_client.get(f"/api/projects/{PROJECT_ID}/sources").json()["items"] == []


# --------------------------------------------------------- 纯函数：解析规则
def test_parse_anchors_returns_empty_for_blank_content() -> None:
    assert parse_anchors("") == ()
    assert parse_anchors("  \n\n\t \n") == ()


def test_parse_anchors_paragraphs_and_list_continuation() -> None:
    content = (
        "普通段落第一行\n"
        "普通段落第二行\n"
        "\n"
        "> 引用行不算段落\n"
        "\n"
        "## S1 章节\n"
        "\n"
        "- 列表项主行\n"
        "  缩进续行\n"
        "\n"
        "第二个段落\n"
    )
    anchors = parse_anchors(content)
    by_key = {anchor.anchor_key: anchor for anchor in anchors}
    assert by_key["S1"].line_start == by_key["S1"].line_end == 6
    assert by_key["S1-1"].section == "S1 章节"
    assert by_key["S1-1"].line_start == 8 and by_key["S1-1"].line_end == 9
    assert by_key["S1-1"].quote == "列表项主行\n缩进续行"
    assert [a.anchor_key for a in anchors if a.anchor_key.startswith("P-")] == [
        "P-1",
        "P-2",
        "P-3",
    ]
    assert by_key["P-1"].quote == "普通段落第一行\n普通段落第二行"
    assert by_key["P-2"].line_start == by_key["P-2"].line_end == 4
    assert by_key["P-2"].quote == "> 引用行不算段落"
    assert by_key["P-3"].section == "S1 章节"
    assert by_key["P-3"].line_start == by_key["P-3"].line_end == 11
    assert all(anchor.quote.strip() == anchor.quote for anchor in anchors)


def test_parse_anchors_makes_keys_unique_and_clips_long_headings() -> None:
    content = "## 重复标题\n\n## 重复标题\n\n### 重复标题\n"
    anchors = parse_anchors(content)
    keys = [anchor.anchor_key for anchor in anchors]
    assert len(set(keys)) == len(keys) == 3
    assert keys == ["重复标题", "重复标题-2", "重复标题-3"]

    long_heading = "# " + "很长的标题" * 20
    clipped = parse_anchors(f"{long_heading}\n")
    assert len(clipped) == 1
    assert len(clipped[0].anchor_key) == 80
    assert clipped[0].quote == long_heading


def test_parsed_anchor_shape_is_out_compatible() -> None:
    anchors = parse_anchors("## R2 会员折扣结算\n\n- 使用 CUT30 券后，实付金额为 ¥169.20。\n")
    assert isinstance(anchors[0], ParsedAnchor)
    dumped = json.dumps(
        [
            {
                "anchor_key": anchor.anchor_key,
                "section": anchor.section,
                "line_start": anchor.line_start,
                "line_end": anchor.line_end,
                "quote": anchor.quote,
            }
            for anchor in anchors
        ],
        ensure_ascii=False,
    )
    assert "CUT30" in dumped
