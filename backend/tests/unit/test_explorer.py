"""G3-5 探索 Adapter 单元测试：预算截断 / 白名单 / 失败降级 / 证据与候选契约。

全部使用脚本化驱动 + `asyncio.run`，不联网、不启动真实 Chromium、不在收集阶段 import
`browser_use`（base 环境即可运行）。
"""

from __future__ import annotations

import asyncio
import inspect
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from tests.fixtures.fake_gateway import FakeModelGateway
from traceproof.core.contracts.enums import AuthorityLevel, ScenarioType, SourceType
from traceproof.gateway.contracts import BudgetExceeded, GatewayNotConfiguredError
from traceproof.runners import browser_use_adapter as adapter_module
from traceproof.runners import explorer as explorer_module
from traceproof.runners.explorer import (
    BrowserUseExplorerAdapter,
    DomainGuard,
    DriverOutcome,
    ExploreConsoleEntry,
    ExploreDriver,
    ExploreNetworkEntry,
    ExplorePlan,
    ExploreResult,
    ExploreScreenshot,
    ExploreStep,
    candidates_from_exploration,
    dedupe_key_for,
    host_in_allowlist,
    is_url_allowed,
    normalize_domain_pattern,
    redact_sensitive_text,
    scrub_headers,
    url_host,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
RUNNER_FILES = (Path(explorer_module.__file__), Path(adapter_module.__file__))
FORBIDDEN_SOURCE_TOKENS = ("sqlalchemy", "traceproof.storage", "session.add", ".commit()", "INSERT INTO")
FIXED_TS = datetime(2026, 1, 1, tzinfo=UTC)
ENTRY_URL = "http://app.example.com/login"
FOREIGN_URL = "http://evil.example.net/steal"


class ScriptedDriver:
    """脚本化探索驱动替身：可同步 / 异步，可注入异常；不启动真实浏览器。"""

    def __init__(self, script: Any | None = None, *, error: Exception | None = None) -> None:
        self._script = script
        self._error = error
        self.calls: list[ExplorePlan] = []

    async def run(self, plan: ExplorePlan, outcome: DriverOutcome, *, guard: DomainGuard) -> None:
        self.calls.append(plan)
        if self._error is not None:
            raise self._error
        if self._script is None:
            outcome.done = True
            return
        result = self._script(plan, outcome, guard)
        if inspect.isawaitable(result):
            await result


def _add_step(
    outcome: DriverOutcome,
    url: str | None,
    *,
    action: str = "click",
    status: str = "ok",
    notes: str = "",
) -> None:
    outcome.steps.append(
        ExploreStep(index=len(outcome.steps), action=action, url=url, status=status, notes=notes)
    )


def _demo_plan(**overrides: Any) -> ExplorePlan:
    payload: dict[str, Any] = {
        "target_url": ENTRY_URL,
        "task": "确认登录表单可见",
        "max_steps": 5,
        "time_budget_s": 5,
        "domain_allowlist": ("app.example.com",),
    }
    payload.update(overrides)
    return ExplorePlan(**payload)


def _ok_driver() -> ScriptedDriver:
    def script(plan: ExplorePlan, outcome: DriverOutcome, guard: DomainGuard) -> None:
        _add_step(outcome, plan.target_url, action="goto")
        outcome.visited_urls.append(plan.target_url)
        outcome.done = True
        outcome.final_result = "登录表单可见"

    return ScriptedDriver(script)


def _successful_result() -> ExploreResult:
    plan = _demo_plan()
    return ExploreResult(
        status="ok",
        plan=plan,
        started_at=FIXED_TS,
        finished_at=FIXED_TS,
        steps=(
            ExploreStep(index=0, action="goto", url=plan.target_url, notes="ok"),
            ExploreStep(index=1, action="click", url=plan.target_url, notes="ok"),
        ),
        screenshots=(ExploreScreenshot(name="step-1.png", data_base64="iVBORw0KGgo="),),
        network=(ExploreNetworkEntry(method="GET", url=plan.target_url, status_code=200),),
        console=(ExploreConsoleEntry(level="info", text="ready"),),
        visited_urls=(plan.target_url,),
        final_result="登录表单可见",
    )


# ---------------------------------------------------------------- 计划 / 证据模型


def test_explore_plan_defaults_and_rejects_out_of_range_budgets() -> None:
    plan = ExplorePlan(target_url=ENTRY_URL, task="看看首页")
    assert plan.max_steps == 20
    assert plan.time_budget_s == 120.0
    assert plan.domain_allowlist == ()
    assert plan.headless is True
    with pytest.raises(ValidationError):
        ExplorePlan(target_url=ENTRY_URL, task="看看首页", max_steps=0)
    with pytest.raises(ValidationError):
        ExplorePlan(target_url=ENTRY_URL, task="看看首页", time_budget_s=0)
    with pytest.raises(ValidationError):
        ExplorePlan(target_url="", task="看看首页")


def test_explore_result_serializes_without_sensitive_headers() -> None:
    def script(plan: ExplorePlan, outcome: DriverOutcome, guard: DomainGuard) -> None:
        _add_step(outcome, plan.target_url, action="goto", notes="Authorization: Bearer abcdef123")
        outcome.console.append(ExploreConsoleEntry(level="info", text="Cookie: session=secret123; Path=/"))
        outcome.network.append(
            ExploreNetworkEntry(method="GET", url=plan.target_url, status_code=200, resource_type="document")
        )
        outcome.screenshots.append(ExploreScreenshot(name="step-1.png", data_base64="iVBORw0KGgo="))
        outcome.visited_urls.append(plan.target_url)
        outcome.done = True
        outcome.final_result = "已确认登录表单可见"

    result = asyncio.run(BrowserUseExplorerAdapter(driver=ScriptedDriver(script)).explore(_demo_plan()))
    dumped = result.model_dump_json()
    assert "Bearer abcdef123" not in dumped
    assert "secret123" not in dumped
    assert '"headers"' not in dumped
    assert result.steps[0].notes == "Authorization: ***"
    assert result.console[0].text.startswith("Cookie: ***")
    assert result.screenshots[0].data_base64 == "iVBORw0KGgo="
    assert result.network[0].status_code == 200
    assert ExploreResult.model_validate_json(dumped) == result


def test_redact_sensitive_text_and_scrub_headers() -> None:
    masked = redact_sensitive_text("https://app.example.com/?token=abc123&x=1 password=hunter2")
    assert "abc123" not in masked
    assert "hunter2" not in masked
    assert "token=***" in masked
    assert "password=***" in masked
    scrubbed = scrub_headers(
        {
            "Cookie": "session=abc",
            "Authorization": "Bearer zzz",
            "X-Api-Key": "sk-1234567890",
            "Accept": "application/json",
        }
    )
    assert set(scrubbed) == {"Accept"}
    assert scrubbed["Accept"] == "application/json"


# ---------------------------------------------------------------- 域名白名单


def test_domain_guard_allows_subdomains_and_rejects_foreign_hosts() -> None:
    guard = DomainGuard(("app.example.com",))
    assert guard.check(ENTRY_URL).allowed is True
    assert guard.check("https://auth.app.example.com/login").allowed is True
    foreign = guard.check(FOREIGN_URL)
    assert foreign.allowed is False
    assert foreign.reason == "domain_not_allowed"
    assert foreign.host == "evil.example.net"
    assert guard.check("ftp://app.example.com/x").reason == "invalid_url"
    assert guard.unrestricted is False
    assert DomainGuard(()).unrestricted is True
    assert DomainGuard(("*",)).unrestricted is True


def test_allowlist_normalization_and_host_parsing() -> None:
    assert url_host("https://App.Example.com:8443/x") == "app.example.com"
    assert url_host("not-a-url") is None
    assert normalize_domain_pattern("*.Example.com") == "example.com"
    assert normalize_domain_pattern("https://example.com:8443/x?y=1") == "example.com"
    assert host_in_allowlist("a.example.com", ("example.com",)) is True
    assert host_in_allowlist("badexample.com", ("example.com",)) is False
    assert is_url_allowed(FOREIGN_URL, ()) is True
    assert is_url_allowed(FOREIGN_URL, ("app.example.com",)) is False


# ---------------------------------------------------------------- 有界执行


def test_entry_outside_allowlist_skips_without_calling_driver() -> None:
    driver = ScriptedDriver()
    result = asyncio.run(BrowserUseExplorerAdapter(driver=driver).explore(_demo_plan(target_url=FOREIGN_URL)))
    assert result.status == "skipped"
    assert result.reason == "domain_not_allowed:evil.example.net"
    assert driver.calls == []
    assert result.steps == ()
    assert result.driver == "none"


def test_max_steps_budget_truncates_and_reports_budget_exhausted() -> None:
    def script(plan: ExplorePlan, outcome: DriverOutcome, guard: DomainGuard) -> None:
        for index in range(plan.max_steps + 3):
            _add_step(outcome, plan.target_url, action=f"step-{index}")
        outcome.done = True

    result = asyncio.run(
        BrowserUseExplorerAdapter(driver=ScriptedDriver(script)).explore(_demo_plan(max_steps=3))
    )
    assert result.status == "budget_exhausted"
    assert result.reason == "max_steps_exceeded:3"
    assert len(result.steps) == 3
    assert [step.index for step in result.steps] == [0, 1, 2]
    assert [step.action for step in result.steps] == ["step-0", "step-1", "step-2"]


def test_time_budget_timeout_keeps_collected_evidence() -> None:
    async def script(plan: ExplorePlan, outcome: DriverOutcome, guard: DomainGuard) -> None:
        _add_step(outcome, plan.target_url, action="goto")
        await asyncio.sleep(30)

    result = asyncio.run(
        BrowserUseExplorerAdapter(driver=ScriptedDriver(script)).explore(_demo_plan(time_budget_s=0.05))
    )
    assert result.status == "budget_exhausted"
    assert result.reason == "time_budget_exceeded:0.05"
    assert len(result.steps) == 1
    assert result.steps[0].action == "goto"
    assert result.duration_ms >= 0
    assert result.driver == "ScriptedDriver"


def test_out_of_allowlist_step_is_skipped_and_filtered_from_evidence() -> None:
    plan = _demo_plan()

    def script(plan: ExplorePlan, outcome: DriverOutcome, guard: DomainGuard) -> None:
        _add_step(outcome, plan.target_url, action="goto")
        _add_step(outcome, FOREIGN_URL, action="click")
        outcome.visited_urls.extend([plan.target_url, FOREIGN_URL])
        outcome.network.append(ExploreNetworkEntry(method="GET", url=FOREIGN_URL, status_code=200))
        outcome.done = True

    result = asyncio.run(BrowserUseExplorerAdapter(driver=ScriptedDriver(script)).explore(plan))
    assert result.status == "ok"
    assert [step.status for step in result.steps] == ["ok", "skipped"]
    assert "domain_not_allowed" in result.steps[1].notes
    assert result.visited_urls == (ENTRY_URL,)
    assert result.network == ()
    candidates = candidates_from_exploration(result, project_id="demo")
    assert len(candidates) == 1
    assert [step.action for step in candidates[0].steps] == ["goto"]


def test_step_without_url_keeps_its_status() -> None:
    plan = _demo_plan()

    def script(plan: ExplorePlan, outcome: DriverOutcome, guard: DomainGuard) -> None:
        outcome.steps.append(ExploreStep(index=0, action="extract", url=None, status="ok"))
        outcome.done = True

    result = asyncio.run(BrowserUseExplorerAdapter(driver=ScriptedDriver(script)).explore(plan))
    assert result.status == "ok"
    assert [step.status for step in result.steps] == ["ok"]


def test_driver_exception_becomes_failed_result_with_partial_evidence() -> None:
    def script(plan: ExplorePlan, outcome: DriverOutcome, guard: DomainGuard) -> None:
        _add_step(outcome, plan.target_url, action="goto")
        raise RuntimeError("cdp disconnected")

    result = asyncio.run(BrowserUseExplorerAdapter(driver=ScriptedDriver(script)).explore(_demo_plan()))
    assert result.status == "failed"
    assert result.reason == "RuntimeError: cdp disconnected"
    assert len(result.steps) == 1
    assert result.failed is True
    assert candidates_from_exploration(result, project_id="demo") == ()


def test_driver_factory_failure_is_reported_as_failed() -> None:
    def factory() -> ScriptedDriver:
        raise ImportError("browser_use 未安装")

    result = asyncio.run(BrowserUseExplorerAdapter(driver_factory=factory).explore(_demo_plan()))
    assert result.status == "failed"
    assert result.reason is not None
    assert result.reason.startswith("driver_unavailable:")
    assert "ImportError" in result.reason


def test_default_driver_without_llm_fails_without_launching_browser() -> None:
    result = asyncio.run(BrowserUseExplorerAdapter().explore(_demo_plan()))
    assert result.status == "failed"
    assert result.reason is not None
    assert "llm_not_configured" in result.reason
    assert result.driver == "BrowserUseDriver"
    assert result.steps == ()


def test_invalid_plan_returns_failed_without_raising() -> None:
    adapter = BrowserUseExplorerAdapter(driver=ScriptedDriver())
    result = asyncio.run(adapter.explore({"target_url": ENTRY_URL, "task": "x", "max_steps": 0}))
    assert result.status == "failed"
    assert result.reason is not None
    assert result.reason.startswith("invalid_plan:")
    assert result.plan is None
    assert asyncio.run(adapter.explore("not-a-plan")).status == "failed"


def test_explore_driver_protocol_and_outcome_shape() -> None:
    assert isinstance(ScriptedDriver(), ExploreDriver)
    outcome = DriverOutcome()
    for name in (
        "steps",
        "screenshots",
        "network",
        "console",
        "visited_urls",
        "final_result",
        "error",
        "exhausted_reason",
        "done",
    ):
        assert hasattr(outcome, name)
    assert outcome.steps == [] and outcome.error is None and outcome.done is False


# ---------------------------------------------------------------- 候选回流（纯函数）


def test_candidates_from_exploration_are_l3_proposals_without_expected() -> None:
    candidates = candidates_from_exploration(
        _successful_result(), project_id="demo", task_id="TASK-000001-001", source_id="SRC-EXPLORE-1"
    )
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.authority_level is AuthorityLevel.L3
    assert candidate.scenario_type is ScenarioType.NORMAL
    assert candidate.source_type is SourceType.EXPLORE
    assert candidate.status == "proposed"
    assert candidate.suggested_expected is None
    assert candidate.expected_basis is None
    assert candidate.citation is None
    assert candidate.merged_into_id is None
    assert candidate.project_id == "demo"
    assert candidate.task_id == "TASK-000001-001"
    assert candidate.source_id == "SRC-EXPLORE-1"
    assert candidate.dedupe_key
    assert candidate.id.startswith("CND-XPL-")
    assert [step.action for step in candidate.steps] == ["goto", "click"]
    assert candidate.preconditions == (f"入口可访问：{ENTRY_URL}",)
    assert candidate.data["explore_status"] == "ok"
    assert candidate.meta["source"] == "browser-use-explorer"


def test_dedupe_key_is_deterministic_across_calls() -> None:
    first = candidates_from_exploration(_successful_result(), project_id="demo")
    second = candidates_from_exploration(_successful_result(), project_id="demo")
    assert first[0].dedupe_key == second[0].dedupe_key
    assert first[0].id == second[0].id
    assert dedupe_key_for("A  B", list(first[0].steps)) == dedupe_key_for("a b", list(first[0].steps))


def test_split_steps_emits_one_candidate_per_ok_step() -> None:
    candidates = candidates_from_exploration(_successful_result(), project_id="demo", split_steps=True)
    assert len(candidates) == 2
    assert len({candidate.dedupe_key for candidate in candidates}) == 2
    assert all(candidate.suggested_expected is None for candidate in candidates)
    assert all(candidate.authority_level is AuthorityLevel.L3 for candidate in candidates)


def test_failed_or_skipped_exploration_yields_no_candidates() -> None:
    for status in ("failed", "skipped"):
        result = _successful_result().model_copy(update={"status": status})
        assert candidates_from_exploration(result, project_id="demo") == ()
    assert candidates_from_exploration(ExploreResult(status="ok"), project_id="demo") == ()
    no_ok_steps = _successful_result().model_copy(
        update={"steps": (ExploreStep(index=0, action="goto", url=ENTRY_URL, status="skipped"),)}
    )
    assert candidates_from_exploration(no_ok_steps, project_id="demo") == ()


def test_include_partial_false_drops_budget_exhausted_candidates() -> None:
    result = _successful_result().model_copy(
        update={"status": "budget_exhausted", "reason": "time_budget_exceeded:5"}
    )
    assert candidates_from_exploration(result, project_id="demo", include_partial=True) != ()
    assert candidates_from_exploration(result, project_id="demo", include_partial=False) == ()


# ---------------------------------------------------------------- 网关边界


def test_use_gateway_without_gateway_raises_not_configured() -> None:
    adapter = BrowserUseExplorerAdapter(driver=_ok_driver())
    with pytest.raises(GatewayNotConfiguredError):
        asyncio.run(adapter.discover_candidates(_demo_plan(), project_id="demo", use_gateway=True))


def test_budget_exceeded_from_gateway_propagates() -> None:
    gateway = FakeModelGateway(
        error=BudgetExceeded(task_id="explore-demo", limit_type="task", spent_usd=1.0, limit_usd=1.0)
    )
    adapter = BrowserUseExplorerAdapter(driver=_ok_driver(), gateway=gateway)
    with pytest.raises(BudgetExceeded):
        asyncio.run(adapter.discover_candidates(_demo_plan(), project_id="demo", use_gateway=True))


def test_gateway_drafts_become_l3_candidates_and_call_is_recorded() -> None:
    gateway = FakeModelGateway(
        by_schema={
            "ExploreCandidateOutput": [
                {
                    "candidates": [
                        {
                            "title": "登录后校验欢迎语",
                            "preconditions": ["已注册账号"],
                            "steps": [
                                {"action": "fill", "target": "用户名"},
                                {"action": "click", "target": "登录"},
                            ],
                        }
                    ]
                }
            ]
        }
    )
    adapter = BrowserUseExplorerAdapter(driver=_ok_driver(), gateway=gateway)
    candidates = asyncio.run(adapter.discover_candidates(_demo_plan(), project_id="demo", use_gateway=True))
    assert len(candidates) == 2
    assert gateway.calls[0].schema_name == "ExploreCandidateOutput"
    assert gateway.calls[0].task_id == "explore-demo"
    assert [message.role for message in gateway.calls[0].messages] == ["system", "user"]
    assert ENTRY_URL in gateway.calls[0].messages[1].content
    draft_candidate = candidates[1]
    assert draft_candidate.title == "登录后校验欢迎语"
    assert draft_candidate.authority_level is AuthorityLevel.L3
    assert draft_candidate.source_type is SourceType.EXPLORE
    assert draft_candidate.status == "proposed"
    assert draft_candidate.suggested_expected is None
    assert draft_candidate.expected_basis is None
    assert draft_candidate.citation is None
    assert draft_candidate.meta["model_assisted"] is True
    assert draft_candidate.preconditions == ("已注册账号",)
    assert draft_candidate.dedupe_key != candidates[0].dedupe_key
    assert all(candidate.authority_level is AuthorityLevel.L3 for candidate in candidates)


# ---------------------------------------------------------------- 无真实浏览器 / 无 DB


def test_runner_modules_do_not_eagerly_import_browser_use_or_storage() -> None:
    for path in RUNNER_FILES:
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            assert not line.startswith("import browser_use"), f"{path.name}: {line}"
            assert not line.startswith("from browser_use"), f"{path.name}: {line}"
        for token in FORBIDDEN_SOURCE_TOKENS:
            assert token not in text, f"{path.name} 不应出现 {token}"


def test_fresh_interpreter_imports_runner_modules_without_browser_use() -> None:
    script = (
        "import sys;"
        "import traceproof.runners.explorer;"
        "import traceproof.runners.browser_use_adapter;"
        "assert 'browser_use' not in sys.modules, 'browser_use imported eagerly';"
        "print('runner imports clean')"
    )
    env = {**os.environ, "PYTHONPATH": f"{BACKEND_DIR}{os.sep}{os.environ.get('PYTHONPATH', '')}"}
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "runner imports clean" in proc.stdout
