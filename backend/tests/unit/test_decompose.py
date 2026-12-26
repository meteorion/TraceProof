"""AI 拆解（T3-6 / G3-3）单测：纯函数规则 + fake gateway 全链路。

覆盖：候选生成 / 引用可回点 / 无依据留空 / 确定性 dedupe / 多匹配标记 /
确认点生成 / 预算触顶不重试 / 无模型配置 503 / 空正文 422 / 来源不存在 404 /
错误信封。
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.fixtures.fake_gateway import FakeModelGateway
from traceproof.config import BudgetConfig, load_config
from traceproof.core.contracts.base import Citation, canonical_json, sha256_hex
from traceproof.core.contracts.enums import AuthorityLevel, ExpectedBasis, ScenarioType, SourceType
from traceproof.core.contracts.ms3 import CandidateStep, ModelMessage
from traceproof.db.models import CandidateRow, ConfirmationPointRow, SourceRow
from traceproof.gateway.contracts import BudgetExceeded, GatewayNotConfiguredError
from traceproof.gateway.usage import UsageRecord, UsageStore
from traceproof.generation.candidates import (
    SourceAnchorView,
    SourceContext,
    compute_dedupe_key,
    normalize_text,
)
from traceproof.generation.decompose import (
    DecomposedCandidate,
    DecomposeOutput,
    DecomposeService,
    build_decompose_messages,
    draft_from_item,
    normalize_decompose_output,
)
from traceproof.logging import set_trace_id

PROJECT_ID = "decompose-demo"
PRD_CONTENT = """# 示例需求：会员结算

## R2 会员折扣结算
- 使用 CUT30 券后，实付金额为 ¥169.20。
- 会员自动享受 9 折。
"""

ANCHORS = (
    SourceAnchorView(
        anchor_id="ANC-000001",
        anchor_key="R2",
        section="R2",
        line_start=3,
        line_end=3,
        quote="## R2 会员折扣结算",
    ),
    SourceAnchorView(
        anchor_id="ANC-000002",
        anchor_key="R2-1",
        section="R2 会员折扣结算",
        line_start=4,
        line_end=4,
        quote="- 使用 CUT30 券后，实付金额为 ¥169.20。",
    ),
    SourceAnchorView(
        anchor_id="ANC-000003",
        anchor_key="R2-2",
        section="R2 会员折扣结算",
        line_start=5,
        line_end=5,
        quote="- 会员自动享受 9 折。",
    ),
)


def _context() -> SourceContext:
    return SourceContext(
        project_id=PROJECT_ID,
        source_id="SRC-000001",
        source_kind="prd",
        source_title="示例需求",
        content=PRD_CONTENT,
        source_type=SourceType.PRD,
        task_id=None,
        anchors=ANCHORS,
    )


def _candidate_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": "会员使用 CUT30 券后按 9 折结算",
        "preconditions": ["买家已登录"],
        "steps": [
            {"action": "打开结算页", "target": "/checkout", "input": {}},
            {"action": "使用 CUT30 券", "target": "CUT30", "input": {}},
        ],
        "data": {"coupon": "CUT30"},
        "suggested_expected": "¥169.20",
        "expected_basis": "l1_source",
        "anchor_key": "R2-1",
        "quote": "使用 CUT30 券后，实付金额为 ¥169.20。",
        "ac_refs": ["R2-1"],
    }
    payload.update(overrides)
    return payload


def _decompose_body(source_id: str, task_id: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"project_id": PROJECT_ID, "source_id": source_id}
    if task_id is not None:
        body["task_id"] = task_id
    return body


@pytest.fixture(autouse=True)
def isolated_trace_id() -> None:
    set_trace_id("-")


@pytest.fixture
def project(api_client) -> dict[str, Any]:
    response = api_client.post(
        "/api/projects",
        json={"id": PROJECT_ID, "name": "拆解项目", "description": "T3-6 decompose"},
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


def _use_gateway(api_client, gateway: FakeModelGateway) -> FakeModelGateway:
    api_client.app.state.model_gateway = gateway
    return gateway


# ---------------------------------------------------------------- 纯函数：dedupe / 引用 / 归一
def test_dedupe_key_is_deterministic_and_normalized() -> None:
    steps = [CandidateStep(action="打开  结算页"), CandidateStep(action="提交订单", target="OK")]
    first = compute_dedupe_key("会员 使用 CUT30 券", steps)
    second = compute_dedupe_key(
        " 会员 使用 cut30 券 ",
        [
            CandidateStep(action="打开 结算页"),
            CandidateStep(action="提交订单", target="ok"),
        ],
    )
    assert first == second
    assert first == sha256_hex(
        canonical_json(
            {
                "title": "会员 使用 cut30 券",
                "steps": [
                    {"action": "打开 结算页", "target": None, "input": {}},
                    {"action": "提交订单", "target": "ok", "input": {}},
                ],
            }
        )
    )
    reordered = compute_dedupe_key(
        "会员 使用 CUT30 券",
        [CandidateStep(action="提交订单", target="OK"), CandidateStep(action="打开  结算页")],
    )
    assert reordered != first
    assert normalize_text(" A  B ") == "a b"


def test_draft_with_anchor_keeps_source_citation_not_model_quote() -> None:
    item = DecomposedCandidate(
        title="会员使用 CUT30 券后按 9 折结算",
        steps=(CandidateStep(action="使用 CUT30 券"),),
        suggested_expected="¥169.20",
        anchor_key="R2-1",
        quote="模型编造的引文",
        ac_refs=("R2-1",),
        scenario_type=ScenarioType.VALIDATION,
        meta={"origin": "test", "multi_match": True},
    )
    draft = draft_from_item(item, _context())
    assert draft is not None
    assert draft.scenario_type is ScenarioType.NORMAL
    assert draft.authority_level is AuthorityLevel.L1
    assert draft.source_type is SourceType.PRD
    assert draft.origin_anchor_id == "ANC-000002"
    assert draft.suggested_expected == "¥169.20"
    assert draft.expected_basis is ExpectedBasis.L1_SOURCE
    assert draft.citation is not None
    assert draft.citation.source_id == "SRC-000001"
    assert draft.citation.quote == ANCHORS[1].quote
    assert draft.citation.line_start == 4
    assert draft.citation.line_end == 4
    # 服务端掌控的 meta 键不允许模型自设
    assert "multi_match" not in draft.meta
    assert draft.meta["origin"] == "test"
    assert draft.meta["ac_refs"] == ["R2-1"]


def test_draft_without_anchor_never_fabricates_expected() -> None:
    item = DecomposedCandidate(
        title="无依据的推断场景",
        steps=(CandidateStep(action="做点什么"),),
        suggested_expected="应该成功",
        expected_basis=ExpectedBasis.L1_SOURCE,
        anchor_key="NOT-EXIST",
        quote="不存在的引文",
    )
    draft = draft_from_item(item, _context())
    assert draft is not None
    assert draft.citation is None
    assert draft.suggested_expected is None
    assert draft.expected_basis is None
    assert draft.authority_level is AuthorityLevel.L3
    assert draft.origin_anchor_id is None


def test_draft_with_anchor_but_blank_expected_has_no_basis() -> None:
    item = DecomposedCandidate(
        title="仅描述流程",
        steps=(CandidateStep(action="登录"),),
        suggested_expected="   ",
        anchor_key="R2-2",
        quote=ANCHORS[2].quote,
    )
    draft = draft_from_item(item, _context())
    assert draft is not None
    assert draft.citation is not None
    assert draft.suggested_expected is None
    assert draft.expected_basis is None
    assert draft.authority_level is AuthorityLevel.L1


def test_draft_empty_title_is_dropped() -> None:
    item = DecomposedCandidate.model_construct(
        title="   ", scenario_type=ScenarioType.NORMAL, preconditions=(), steps=(), data={}
    )
    assert draft_from_item(item, _context()) is None


def test_normalize_folds_exact_duplicates_and_marks_multi_match() -> None:
    context = _context()
    duplicate = _candidate_payload(ac_refs=["R2-1"])
    other_ac = _candidate_payload(anchor_key="R2-2", ac_refs=["R2-2"])
    output = DecomposeOutput(
        candidates=(
            DecomposedCandidate.model_validate(duplicate),
            DecomposedCandidate.model_validate(duplicate),
            DecomposedCandidate.model_validate(other_ac),
        )
    )
    drafts = normalize_decompose_output(output, context)
    assert len(drafts) == 2
    assert all(draft.dedupe_key == drafts[0].dedupe_key for draft in drafts)
    assert all(draft.meta["multi_match"] is True for draft in drafts)
    anchor_ids = {draft.origin_anchor_id for draft in drafts}
    assert anchor_ids == {"ANC-000002", "ANC-000003"}
    assert drafts[0].meta["ac_refs"] == ["R2-1", "R2-2"]


def test_normalize_single_anchor_same_ac_key_stays_single() -> None:
    context = _context()
    payload = _candidate_payload()
    output = DecomposeOutput(
        candidates=(
            DecomposedCandidate.model_validate(payload),
            DecomposedCandidate.model_validate(payload),
        )
    )
    drafts = normalize_decompose_output(output, context)
    assert len(drafts) == 1
    assert "multi_match" not in drafts[0].meta


def test_prompt_lists_anchors_and_never_contains_secrets() -> None:
    messages = build_decompose_messages(_context())
    assert [message.role for message in messages] == ["system", "user"]
    user = messages[1].content
    for anchor in ANCHORS:
        assert anchor.anchor_key in user
        assert anchor.quote in user
    assert "¥169.20" in user
    assert "api_key" not in user.lower()
    assert "sk-" not in user


# ---------------------------------------------------------------- API 全链路
def test_decompose_creates_candidates_and_open_confirmation_points(api_client, source) -> None:
    gateway = _use_gateway(
        api_client,
        FakeModelGateway(
            [
                {
                    "candidates": [
                        _candidate_payload(),
                        _candidate_payload(
                            title="无依据推断",
                            anchor_key=None,
                            quote=None,
                            suggested_expected="编造的预期",
                            expected_basis="l1_source",
                        ),
                    ]
                }
            ]
        ),
    )
    response = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"]))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project_id"] == PROJECT_ID
    assert body["source_id"] == source["id"]
    assert body["task_id"] is None
    assert len(body["candidates"]) == 2
    assert len(body["confirmation_points"]) == 2

    first, second = body["candidates"]
    assert first["id"].startswith("CND-")
    assert first["status"] == "proposed"
    assert first["scenario_type"] == "normal"
    assert first["source_type"] == "prd"
    assert first["authority_level"] == "L1"
    assert first["suggested_expected"] == "¥169.20"
    assert first["expected_basis"] == "l1_source"
    assert first["citation"]["source_id"] == source["id"]
    # 解析后的正文锚点 quote 剥掉了列表符号 "- "
    assert first["citation"]["quote"] == "使用 CUT30 券后，实付金额为 ¥169.20。"
    assert first["citation"]["line_start"] == 4
    assert first["dedupe_key"] == compute_dedupe_key(first["title"], first["steps"])

    assert second["citation"] is None
    assert second["suggested_expected"] is None
    assert second["expected_basis"] is None
    assert second["authority_level"] == "L3"

    for candidate, point in zip(body["candidates"], body["confirmation_points"], strict=True):
        assert point["id"].startswith("CPT-")
        assert point["candidate_id"] == candidate["id"]
        assert point["project_id"] == PROJECT_ID
        assert point["status"] == "open"
        assert point["options"] == ["adopt", "merge", "ignore", "edit"]
        assert candidate["title"] in point["prompt"]

    assert len(gateway.calls) == 1
    call = gateway.calls[0]
    # FakeModelGateway 记录的是 schema 类名（真实 gateway 亦同）；白名单注册名为 "decompose"。
    assert call.schema_name == "DecomposeOutput"
    assert call.task_id == f"decompose:{source['id']}"
    assert "CUT30" in call.messages[1].content
    assert len(call.task_id) <= 24

    listed = api_client.get(f"/api/projects/{PROJECT_ID}/candidates")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [
        candidate["id"] for candidate in body["candidates"]
    ]

    points = api_client.get(f"/api/projects/{PROJECT_ID}/confirmation-points?status=open")
    assert points.status_code == 200
    assert len(points.json()["items"]) == 2

    with Session(api_client.app.state.store.engine) as session:
        rows = session.scalars(select(CandidateRow)).all()
        assert len(rows) == 2
        assert {row.status for row in rows} == {"proposed"}
        assert len(session.scalars(select(ConfirmationPointRow)).all()) == 2


def test_decompose_attaches_optional_task_and_uses_task_budget_scope(api_client, source) -> None:
    task = api_client.post(
        "/api/tasks",
        json={
            "type": "generate",
            "entry": "prd",
            "project_id": PROJECT_ID,
            "env": "test",
            "goal": "拆解 PRD",
        },
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["task_id"]

    _use_gateway(api_client, FakeModelGateway([{"candidates": [_candidate_payload()]}]))
    response = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"], task_id=task_id))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["task_id"] == task_id
    assert body["candidates"][0]["task_id"] == task_id
    assert body["confirmation_points"][0]["task_id"] == task_id

    filtered = api_client.get(f"/api/projects/{PROJECT_ID}/candidates", params={"task_id": task_id})
    assert [item["id"] for item in filtered.json()["items"]] == [body["candidates"][0]["id"]]
    assert api_client.get(f"/api/candidates/{body['candidates'][0]['id']}").status_code == 200

    gateway = api_client.app.state.model_gateway
    assert gateway.calls[-1].task_id == task_id
    budget = gateway.calls[-1].budget
    config = load_config()
    assert budget is not None
    assert budget.task_usd == pytest.approx(config.budget.task_usd)
    assert budget.day_usd == pytest.approx(config.budget.day_usd)


def test_decompose_uses_task_budget_and_keeps_global_day_limit(api_client, source) -> None:
    task = api_client.post(
        "/api/tasks",
        json={
            "type": "generate",
            "entry": "prd",
            "project_id": PROJECT_ID,
            "env": "test",
            "goal": "拆解 PRD",
            "budget_usd": 2.5,
        },
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["task_id"]
    gateway = _use_gateway(api_client, FakeModelGateway([{"candidates": [_candidate_payload()]}]))
    response = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"], task_id=task_id))
    assert response.status_code == 200, response.text
    budget = gateway.calls[-1].budget
    config = load_config()
    assert budget is not None
    assert budget.task_usd == pytest.approx(2.5)
    assert budget.day_usd == pytest.approx(config.budget.day_usd)


def test_decompose_seeded_usage_over_task_budget_returns_409_without_gateway_call(api_client, source) -> None:
    task = api_client.post(
        "/api/tasks",
        json={
            "type": "generate",
            "entry": "prd",
            "project_id": PROJECT_ID,
            "env": "test",
            "goal": "拆解 PRD",
            "budget_usd": 2.5,
        },
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["task_id"]
    usage_store = UsageStore(engine=api_client.app.state.store.engine)
    usage_store.record(UsageRecord(task_id=task_id, provider="fake", model="fake", cost_usd=3.0, status="ok"))
    gateway = _use_gateway(api_client, FakeModelGateway([{"candidates": []}]))
    response = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"], task_id=task_id))
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "budget_exceeded"
    assert error["details"]["limit_type"] == "task"
    assert error["details"]["limit_usd"] == pytest.approx(2.5)
    assert error["details"]["spent_usd"] == pytest.approx(3.0)
    assert gateway.calls == []


def test_decompose_empty_candidates_is_allowed(api_client, source) -> None:
    _use_gateway(api_client, FakeModelGateway([{"candidates": []}]))
    response = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"]))
    assert response.status_code == 200, response.text
    assert response.json() == {
        "task_id": None,
        "project_id": PROJECT_ID,
        "source_id": source["id"],
        "candidates": [],
        "confirmation_points": [],
    }


def test_decompose_marks_already_covered_scenario_without_auto_adopting(api_client, source) -> None:
    payload = {"candidates": [_candidate_payload()]}
    _use_gateway(api_client, FakeModelGateway([payload, payload]))
    first = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"]))
    assert first.status_code == 200, first.text
    candidate_id = first.json()["candidates"][0]["id"]
    point_id = first.json()["confirmation_points"][0]["id"]
    adopted = api_client.post(f"/api/confirmation-points/{point_id}/resolve", json={"action": "adopt"})
    assert adopted.status_code == 200, adopted.text

    second = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"]))
    assert second.status_code == 200, second.text
    second_candidate = second.json()["candidates"][0]
    assert second_candidate["status"] == "proposed"
    assert second_candidate["meta"]["covered_scenario"] is True
    assert second_candidate["meta"]["covered_by"] == [candidate_id]
    assert second_candidate["meta"]["suggestion"] == "add_assertion"

    batch = api_client.post(
        f"/api/projects/{PROJECT_ID}/candidate-pool/batch-adopt",
        json={"candidate_ids": [second_candidate["id"]]},
    )
    assert batch.status_code == 200, batch.text
    assert batch.json() == {
        "adopted": [],
        "skipped": [{"candidate_id": second_candidate["id"], "reason": "conflict"}],
    }
    pool = api_client.get(f"/api/projects/{PROJECT_ID}/candidate-pool")
    assert [item["id"] for item in pool.json()["items"]] == [candidate_id]


# ---------------------------------------------------------------- 错误语义
def test_decompose_budget_exceeded_returns_409_without_retry(api_client, source) -> None:
    gateway = _use_gateway(
        api_client,
        FakeModelGateway(error=BudgetExceeded(task_id="t1", limit_type="task", spent_usd=1.5, limit_usd=1.0)),
    )
    response = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"]))
    assert response.status_code == 409
    envelope = response.json()["error"]
    assert envelope["code"] == "budget_exceeded"
    assert envelope["details"]["limit_type"] == "task"
    assert len(gateway.calls) == 1
    assert api_client.get(f"/api/projects/{PROJECT_ID}/candidates").json()["items"] == []
    assert api_client.get(f"/api/projects/{PROJECT_ID}/confirmation-points").json()["items"] == []


def test_decompose_model_not_configured_returns_503(api_client, source) -> None:
    gateway = _use_gateway(
        api_client,
        FakeModelGateway(error=GatewayNotConfiguredError("未配置模型 base_url / model")),
    )
    response = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"]))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_not_configured"
    assert "details" not in response.json()["error"]
    assert len(gateway.calls) == 1
    assert "api_key" not in response.text.lower()


def test_decompose_missing_source_returns_404_not_found(api_client, project) -> None:
    _use_gateway(api_client, FakeModelGateway([{"candidates": []}]))
    response = api_client.post(
        "/api/generate/decompose",
        json={"project_id": PROJECT_ID, "source_id": "SRC-404404"},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert api_client.app.state.model_gateway.calls == []


def test_decompose_empty_content_returns_422_invalid_input(api_client, source) -> None:
    with Session(api_client.app.state.store.engine) as session:
        row = session.get(SourceRow, source["id"])
        assert row is not None
        row.content = "   "
        session.commit()
    _use_gateway(api_client, FakeModelGateway([{"candidates": []}]))
    response = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"]))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"
    assert api_client.app.state.model_gateway.calls == []


def test_decompose_invalid_model_output_returns_502_envelope(api_client, source) -> None:
    _use_gateway(api_client, FakeModelGateway([{"candidates": [{"preconditions": ["x"]}]}]))
    response = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"]))
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "model_output_invalid"
    assert api_client.get(f"/api/projects/{PROJECT_ID}/candidates").json()["items"] == []


def test_decompose_request_validation_uses_standard_envelope(api_client, project) -> None:
    response = api_client.post("/api/generate/decompose", json={"project_id": PROJECT_ID})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"


def test_gateway_receives_no_secret_or_authority_from_caller(api_client, source) -> None:
    gateway = _use_gateway(api_client, FakeModelGateway([{"candidates": [_candidate_payload()]}]))
    response = api_client.post("/api/generate/decompose", json=_decompose_body(source["id"]))
    assert response.status_code == 200, response.text
    sent = "\n".join(message.content for message in gateway.calls[0].messages)
    assert "TRACEPROOF" not in sent
    assert "OpenAI" not in sent
    assert "Authorization" not in sent


# ---------------------------------------------------------------- 服务层（不经 HTTP）
def test_service_passes_budget_none_and_task_scope(api_client, source) -> None:
    import asyncio

    from traceproof.core.contracts.ms3 import DecomposeRequest
    from traceproof.generation.candidates import CandidateService

    service = CandidateService(api_client.app.state.store.engine)
    gateway = FakeModelGateway([{"candidates": [_candidate_payload()]}])
    result = asyncio.run(
        DecomposeService(service, gateway).decompose(
            DecomposeRequest(project_id=PROJECT_ID, source_id=source["id"], task_id=None)
        )
    )
    assert len(result.candidates) == 1
    assert gateway.calls[0].budget is None
    assert gateway.calls[0].task_id == f"decompose:{source['id']}"


def test_citation_contract_model_serializes_source_quote() -> None:
    citation = Citation(
        source_type=SourceType.PRD,
        source_id="SRC-000001",
        section="R2",
        line_start=4,
        line_end=4,
        quote=ANCHORS[1].quote,
    )
    dumped = citation.model_dump(mode="json")
    assert dumped["source_id"] == "SRC-000001"
    assert dumped["quote"] == ANCHORS[1].quote


def test_budget_config_import_is_available() -> None:
    assert BudgetConfig().task_usd > 0


def test_model_messages_are_contract_models() -> None:
    messages = build_decompose_messages(_context())
    assert all(isinstance(message, ModelMessage) for message in messages)
