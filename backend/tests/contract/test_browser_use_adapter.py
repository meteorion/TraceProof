"""G3-5 browser-use Adapter 契约测试：schema 形状 / 网关边界 / L3 候选不变量。

不联网、不启动真实 Chromium；`browser_use` 由 `BrowserUseDriver` 延迟导入。
"""

from __future__ import annotations

import asyncio
import inspect
import sys
import types

import pytest
from pydantic import ValidationError

from tests.fixtures.fake_gateway import FakeModelGateway
from traceproof.core.contracts.enums import AuthorityLevel, SourceType
from traceproof.core.contracts.ms3 import CandidateOut
from traceproof.gateway.contracts import ModelGateway, ModelOutputError
from traceproof.gateway.explore_candidates import (
    SYSTEM_PROMPT,
    ExploreCandidateDraft,
    ExploreCandidateOutput,
    build_explore_messages,
)
from traceproof.runners.browser_use_adapter import BrowserUseDriver, build_browser_use_driver
from traceproof.runners.explorer import (
    BrowserUseExplorerAdapter,
    DomainGuard,
    DriverOutcome,
    ExplorePlan,
    ExploreResult,
    ExploreStep,
    candidates_from_exploration,
)

PLAN = ExplorePlan(
    target_url="http://app.example.com/login",
    task="确认登录表单可见",
    max_steps=5,
    time_budget_s=5,
    domain_allowlist=("app.example.com",),
)


class _Driver:
    """最小脚本化驱动：只追加一步成功动作。"""

    async def run(self, plan: ExplorePlan, outcome: DriverOutcome, *, guard: DomainGuard) -> None:
        outcome.steps.append(ExploreStep(index=0, action="goto", url=plan.target_url))
        outcome.done = True
        outcome.final_result = "登录表单可见"


# ---------------------------------------------------------------- schema 形状


def test_draft_schema_cannot_carry_expected_or_citation() -> None:
    fields = set(ExploreCandidateDraft.model_fields)
    assert fields == {"title", "preconditions", "steps", "data", "notes"}
    assert "suggested_expected" not in fields
    assert "expected_basis" not in fields
    assert "citation" not in fields
    assert set(ExploreCandidateOutput.model_fields) == {"candidates"}
    assert ExploreCandidateDraft.model_config.get("extra") == "forbid"
    with pytest.raises(ValidationError):
        ExploreCandidateDraft.model_validate(
            {"title": "x", "steps": [{"action": "a"}], "suggested_expected": "boom"}
        )
    with pytest.raises(ValidationError):
        ExploreCandidateOutput.model_validate(
            {"candidates": [{"title": "x", "steps": [{"action": "a", "suggested_expected": "boom"}]}]}
        )
    with pytest.raises(ValidationError):
        ExploreCandidateDraft.model_validate({"title": "x", "steps": []})


def test_explore_plan_contract_shape_and_ranges() -> None:
    assert set(ExplorePlan.model_fields) == {
        "target_url",
        "task",
        "max_steps",
        "time_budget_s",
        "domain_allowlist",
        "headless",
    }
    assert ExplorePlan.model_config.get("extra") == "forbid"
    assert ExplorePlan.model_config.get("frozen") is True
    with pytest.raises(ValidationError):
        ExplorePlan(target_url="http://a.example.com/", task="x", time_budget_s=0)
    with pytest.raises(ValidationError):
        ExplorePlan(target_url="http://a.example.com/", task="x", max_steps=201)


def test_explore_result_has_no_headers_field() -> None:
    assert "headers" not in set(ExploreResult.model_fields)
    assert set(ExploreResult.model_fields) >= {
        "status",
        "reason",
        "steps",
        "screenshots",
        "network",
        "console",
    }


def test_explore_messages_shape_and_prompt_guardrails() -> None:
    messages = build_explore_messages(
        goal=PLAN.task,
        target_url=PLAN.target_url,
        status="ok",
        steps=[{"index": 0, "action": "goto", "url": PLAN.target_url, "status": "ok"}],
        visited_urls=[PLAN.target_url],
        final_result="登录表单可见",
    )
    assert [message.role for message in messages] == ["system", "user"]
    assert messages[0].content == SYSTEM_PROMPT
    assert PLAN.target_url in messages[1].content
    assert "goto" in messages[1].content
    assert "expected" in SYSTEM_PROMPT
    assert "normal" in SYSTEM_PROMPT


# ---------------------------------------------------------------- 网关边界


def test_model_gateway_protocol_is_implemented_by_fake() -> None:
    assert isinstance(FakeModelGateway(), ModelGateway)
    parameters = list(inspect.signature(ModelGateway.complete).parameters)
    assert parameters == ["self", "task_id", "schema", "messages", "budget"]


def test_discover_candidates_without_gateway_flag_never_calls_model_gateway() -> None:
    gateway = FakeModelGateway(by_schema={"ExploreCandidateOutput": [{"candidates": []}]})
    adapter = BrowserUseExplorerAdapter(driver=_Driver(), gateway=gateway)
    candidates = asyncio.run(adapter.discover_candidates(PLAN, project_id="demo"))
    assert len(candidates) == 1
    assert gateway.calls == []
    assert gateway.remaining == 1


def test_gateway_output_error_is_not_swallowed() -> None:
    gateway = FakeModelGateway()
    adapter = BrowserUseExplorerAdapter(driver=_Driver(), gateway=gateway)
    with pytest.raises(ModelOutputError):
        asyncio.run(adapter.discover_candidates(PLAN, project_id="demo", use_gateway=True))
    assert gateway.calls[0].schema_name == "ExploreCandidateOutput"


# ---------------------------------------------------------------- L3 候选不变量


def test_candidate_contract_from_exploration_is_l3_proposal_without_evidence() -> None:
    result = ExploreResult(
        status="ok",
        plan=PLAN,
        steps=(ExploreStep(index=0, action="goto", url=PLAN.target_url),),
        visited_urls=(PLAN.target_url,),
        final_result="登录表单可见",
    )
    candidates = candidates_from_exploration(result, project_id="demo", task_id="TASK-000001-001")
    assert len(candidates) == 1
    candidate = candidates[0]
    assert isinstance(candidate, CandidateOut)
    assert candidate.authority_level is AuthorityLevel.L3
    assert candidate.source_type is SourceType.EXPLORE
    assert candidate.status == "proposed"
    assert candidate.suggested_expected is None
    assert candidate.expected_basis is None
    assert candidate.citation is None
    assert (
        candidate.dedupe_key
        == candidates_from_exploration(result, project_id="demo", task_id="TASK-000001-001")[0].dedupe_key
    )


# ---------------------------------------------------------------- 延迟导入 / 真实驱动


def test_browser_use_driver_requires_llm_without_building_a_browser() -> None:
    def factory() -> object:
        raise AssertionError("未配置 llm 时不应构建真实浏览器")

    driver = build_browser_use_driver(browser_factory=factory)
    assert isinstance(driver, BrowserUseDriver)
    outcome = DriverOutcome()
    asyncio.run(driver.run(PLAN, outcome, guard=DomainGuard(PLAN.domain_allowlist)))
    assert outcome.error is not None
    assert outcome.error.startswith("llm_not_configured")
    assert outcome.steps == []
    assert outcome.screenshots == []
    assert outcome.network == []


def test_browser_use_driver_factory_does_not_import_browser_use() -> None:
    before = "browser_use" in sys.modules
    build_browser_use_driver()
    assert ("browser_use" in sys.modules) == before


# ---------------------------------------------------------------- 注入 fake browser_use


class _FakeHistoryItem:
    def __init__(self, action: str, url: str, result: str = "") -> None:
        self.model_output = {"action": action}
        self.url = url
        self.result = result


class _FakeNetworkItem:
    def __init__(self, method: str, url: str, status: int, resource_type: str) -> None:
        self.method = method
        self.url = url
        self.status = status
        self.resource_type = resource_type


class _FakeConsoleItem:
    def __init__(self, level: str, text: str) -> None:
        self.level = level
        self.text = text


class _FakeHistory:
    def __init__(self, items: list[_FakeHistoryItem], urls: list[str]) -> None:
        self.history = items
        self._urls = urls

    def urls(self) -> list[str]:
        return self._urls

    def final_result(self) -> str:
        return "登录表单可见"

    def screenshots(self) -> list[str]:
        return ["iVBORw0KGgo="]

    def is_done(self) -> bool:
        return True


class _FakeSession:
    """假 BrowserSession：只提供 history / network / console 采集口，不启动浏览器。"""

    created: list[_FakeSession] = []

    def __init__(self, *, browser_profile: object | None = None) -> None:
        entry = PLAN.target_url
        self.browser_profile = browser_profile
        self.history = _FakeHistory(
            [_FakeHistoryItem("goto", entry), _FakeHistoryItem("click", entry)],
            [entry, "http://evil.example.net/steal"],
        )
        self.network_requests = [
            _FakeNetworkItem("GET", entry, 200, "document"),
            _FakeNetworkItem("GET", "http://evil.example.net/steal", 200, "xhr"),
        ]
        self.console_messages = [_FakeConsoleItem("info", "Cookie: session=abc123")]
        self.closed = False
        _FakeSession.created.append(self)

    async def close(self) -> None:
        self.closed = True


class _FakeAgent:
    def __init__(self, *, task: str, llm: object, browser_session: _FakeSession) -> None:
        self.task = task
        self.llm = llm
        self.session = browser_session
        self.max_steps: int | None = None
        self.closed = False

    async def run(self, max_steps: int = 20) -> _FakeHistory:
        self.max_steps = max_steps
        return self.session.history

    async def close(self) -> None:
        self.closed = True


class _FakeBrowserProfile:
    model_fields = {
        "headless": None,
        "enable_default_extensions": None,
        "downloads_path": None,
        "keep_alive": None,
        "user_data_dir": None,
        "allowed_domains": None,
    }

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs


def test_browser_use_driver_harvests_evidence_from_injected_fake_modules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    fake_module = types.ModuleType("browser_use")
    for name, value in (
        ("Agent", _FakeAgent),
        ("BrowserSession", _FakeSession),
        ("BrowserProfile", _FakeBrowserProfile),
    ):
        setattr(fake_module, name, value)
    monkeypatch.setitem(sys.modules, "browser_use", fake_module)
    _FakeSession.created.clear()

    driver = build_browser_use_driver(llm=object(), evidence_dir=tmp_path, headless=True)
    outcome = DriverOutcome()
    asyncio.run(driver.run(PLAN, outcome, guard=DomainGuard(PLAN.domain_allowlist)))

    assert outcome.error is None
    assert [step.action for step in outcome.steps] == ["goto", "click"]
    assert [step.url for step in outcome.steps] == [PLAN.target_url, PLAN.target_url]
    assert outcome.visited_urls == [PLAN.target_url]
    assert outcome.final_result == "登录表单可见"
    assert outcome.done is True
    assert outcome.exhausted_reason is None
    assert len(outcome.network) == 1
    assert outcome.network[0].status_code == 200
    assert outcome.network[0].resource_type == "document"
    assert outcome.console[0].text == "Cookie: ***"
    assert outcome.screenshots[0].data_base64 == "iVBORw0KGgo="

    session = _FakeSession.created[0]
    assert session.closed is True
    profile = session.browser_profile
    assert profile is not None
    kwargs = profile.kwargs
    assert kwargs["enable_default_extensions"] is False
    assert kwargs["headless"] is True
    assert kwargs["keep_alive"] is False
    assert kwargs["allowed_domains"] == ["app.example.com"]
    assert kwargs["downloads_path"] != "/tmp/browser-use-downloads"
    assert str(tmp_path) in str(kwargs["downloads_path"])


def test_browser_use_driver_marks_not_done_agent_as_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_module = types.ModuleType("browser_use")
    for name, value in (
        ("Agent", _FakeAgent),
        ("BrowserSession", _FakeSession),
        ("BrowserProfile", _FakeBrowserProfile),
    ):
        setattr(fake_module, name, value)
    monkeypatch.setitem(sys.modules, "browser_use", fake_module)

    class _UndoneHistory(_FakeHistory):
        def is_done(self) -> bool:
            return False

    original = _FakeSession.__init__

    def patched(self: _FakeSession, *, browser_profile: object | None = None) -> None:
        original(self, browser_profile=browser_profile)
        self.history = _UndoneHistory([], [])

    monkeypatch.setattr(_FakeSession, "__init__", patched)
    driver = build_browser_use_driver(llm=object())
    outcome = DriverOutcome()
    asyncio.run(driver.run(PLAN, outcome, guard=DomainGuard(PLAN.domain_allowlist)))
    assert outcome.done is False
    assert outcome.exhausted_reason == f"agent_not_done:{PLAN.max_steps}"
    assert outcome.steps == []
