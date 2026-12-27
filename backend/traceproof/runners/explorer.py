"""G3-5 browser-use Adapter（探索取证薄版，T3-3）。

职责边界（与 `docs/contracts/ms3-api-contract.md` §1.3 / §6.1 对齐）：

- **有界执行**：步数（`ExplorePlan.max_steps`）与时间（`ExplorePlan.time_budget_s`）双预算；
  超限即停并返回已收集证据，`status` 取 `budget_exhausted`（或 `failed` / `skipped`）且带
  `reason`，**不抛未捕获异常阻断主链**。
- **域名白名单**：`DomainGuard` 双层拦截 —— 驱动可在导航前调 `guard.check(url)`，
  Adapter 还会在收尾时对每个步骤 / 已访问 URL / Network 条目复检；越界导航记为
  `status="skipped"` + `notes="domain_not_allowed"`，入口 URL 越界直接整轮 `skipped`。
- **证据输出**：`ExploreResult` 携带步骤 / 截图 / Network / Console，`model_dump_json`
  可序列化；模型里**没有 headers 字段**，并额外对 notes / console / 最终结果做敏感串
  脱敏（Cookie / Authorization / Bearer / token= 等），不落敏感头。
- **发现回流候选池**：`candidates_from_exploration()` 纯函数把证据映射为 `CandidateOut`，
  固定 `authority_level="L3"`、`source_type="explore"`、`status="proposed"`、
  `suggested_expected=None` / `expected_basis=None` / `citation=None`（探索无原文依据，
  绝不编造 expected）。只返回候选，**不写 DB、不改任务状态、不绕过 ModelGateway**。
- **模型调用**：需要模型辅助时走注入的 `ModelGateway` 协议
  （`traceproof/gateway/explore_candidates.py` 提供 schema / prompt 构建），
  预算触顶的 `BudgetExceeded` **不吞**，按 §6.2 交由编排层置 blocked。
- **延迟导入**：本模块不导入 `browser_use`；真实驱动在
  `traceproof/runners/browser_use_adapter.py` 内按需导入，测试不启动真实 Chromium。

真实入口用法（冒烟留待模型 key 配置后由 Integrator 补录）::

    from traceproof.runners.browser_use_adapter import build_browser_use_driver
    from traceproof.runners.explorer import BrowserUseExplorerAdapter, ExplorePlan

    driver = build_browser_use_driver(llm=<browser-use BaseChatModel>, evidence_dir=Path("data/raw/explore"))
    adapter = BrowserUseExplorerAdapter(driver=driver, gateway=<ModelGateway>)
    result = await adapter.explore(ExplorePlan(target_url="http://127.0.0.1:8790/login",
                                               task="确认登录表单可见", max_steps=8,
                                               time_budget_s=60, domain_allowlist=("127.0.0.1",)))
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, runtime_checkable
from urllib.parse import urlsplit

from pydantic import Field, ValidationError

from traceproof.config import BudgetConfig
from traceproof.core.contracts.base import (
    ContractModel,
    UtcDatetime,
    canonical_json,
    sha256_hex,
    validation_error_lines,
)
from traceproof.core.contracts.enums import AuthorityLevel, ScenarioType, SourceType
from traceproof.core.contracts.ms3 import CandidateOut, CandidateStep, ModelMessage
from traceproof.gateway.contracts import GatewayNotConfiguredError, ModelGateway

# ---------------------------------------------------------------- 常量 / 脱敏

ExploreOutcome = Literal["ok", "skipped", "failed", "budget_exhausted"]
StepStatus = Literal["ok", "failed", "skipped"]

SENSITIVE_HEADER_NAMES = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "proxy-authorization",
        "x-api-key",
        "api-key",
        "x-auth-token",
        "x-csrf-token",
    }
)

_TITLE_MAX = 200
_NOTES_MAX = 2000
_ACTION_MAX = 500
_FINAL_MAX = 4000

_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?i)\b(cookie|set-cookie|authorization|proxy-authorization|x-api-key|api-key)\s*:\s*[^\r\n;]*"
        ),
        lambda match: f"{match.group(1)}: ***",
    ),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+"), lambda _match: "Bearer ***"),
    (re.compile(r"(?i)\bsk-[A-Za-z0-9]{6,}"), lambda _match: "sk-***"),
    (
        re.compile(r"(?i)\b(token|access_token|api_key|apikey|password|secret)=([^&\s;]+)"),
        lambda match: f"{match.group(1)}=***",
    ),
)


def redact_sensitive_text(value: str) -> str:
    """把控制台 / 备注 / URL 里的 Cookie / Authorization / token 之类敏感串替换为 `***`。"""
    text = value or ""
    for pattern, replacement in _TEXT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def scrub_headers(headers: Mapping[str, Any] | None) -> dict[str, str]:
    """按白名单剔除敏感请求 / 响应头；Adapter 证据模型本就不带 headers，此函数供驱动侧兜底。"""
    if not headers:
        return {}
    out: dict[str, str] = {}
    for name, raw in headers.items():
        key = str(name).strip().lower()
        if key in SENSITIVE_HEADER_NAMES or "cookie" in key or "auth" in key:
            continue
        out[str(name)] = redact_sensitive_text(str(raw))
    return out


def _clip(value: str, limit: int) -> str:
    text = value or ""
    return text if len(text) <= limit else text[:limit]


# ---------------------------------------------------------------- 计划 / 证据模型


class ExplorePlan(ContractModel):
    """一次有界探索计划：入口、任务说明、步数 / 时间预算、域名白名单。"""

    target_url: str = Field(min_length=1, max_length=2000, description="探索入口 URL")
    task: str = Field(min_length=1, max_length=2000, description="自然语言任务说明（交给浏览器 Agent）")
    max_steps: int = Field(default=20, ge=1, le=200, description="步数硬上限，超限即停")
    time_budget_s: float = Field(default=120.0, gt=0, le=3600, description="墙钟时间硬上限（秒）")
    domain_allowlist: tuple[str, ...] = Field(
        default=(),
        description="域名白名单；空 / `*` 为不限制（支持 example.com、子域、URL）",
    )
    headless: bool = True


class ExploreStep(ContractModel):
    """一步动作：动作名 / 目标 URL / 结果状态 / 备注（备注已脱敏）。"""

    index: int = Field(ge=0)
    action: str = Field(min_length=1, max_length=_ACTION_MAX)
    url: str | None = Field(default=None, max_length=2000)
    status: StepStatus = "ok"
    notes: str = Field(default="", max_length=_NOTES_MAX)


class ExploreScreenshot(ContractModel):
    """截图证据：base64 或落盘路径，二者皆可空；不携带任何头 / Cookie。"""

    name: str = Field(min_length=1, max_length=200)
    path: str | None = Field(default=None, max_length=1000)
    data_base64: str | None = Field(default=None, max_length=20_000_000)
    media_type: str = Field(default="image/png", max_length=60)
    size_bytes: int | None = Field(default=None, ge=0)


class ExploreNetworkEntry(ContractModel):
    """Network 条目：只保留方法 / URL / 状态 / 类型 / 耗时，不含请求响应头。"""

    method: str = Field(min_length=1, max_length=20)
    url: str = Field(min_length=1, max_length=2000)
    status_code: int | None = Field(default=None, ge=0, le=999)
    resource_type: str | None = Field(default=None, max_length=60)
    duration_ms: int | None = Field(default=None, ge=0)


class ExploreConsoleEntry(ContractModel):
    """Console 条目：级别 / 文本 / 来源 URL；文本已脱敏。"""

    level: str = Field(default="log", max_length=20)
    text: str = Field(default="", max_length=_FINAL_MAX)
    url: str | None = Field(default=None, max_length=2000)


class ExploreResult(ContractModel):
    """一次有界探索的完整结果；`model_dump_json` 可直接落盘 / 入库为证据。"""

    status: ExploreOutcome = "ok"
    reason: str | None = Field(default=None, max_length=_NOTES_MAX)
    plan: ExplorePlan | None = None
    steps: tuple[ExploreStep, ...] = ()
    screenshots: tuple[ExploreScreenshot, ...] = ()
    network: tuple[ExploreNetworkEntry, ...] = ()
    console: tuple[ExploreConsoleEntry, ...] = ()
    visited_urls: tuple[str, ...] = ()
    final_result: str | None = Field(default=None, max_length=_FINAL_MAX)
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None
    duration_ms: int = Field(default=0, ge=0)
    driver: str = "none"

    @property
    def failed(self) -> bool:
        return self.status in ("failed", "budget_exhausted")

    def ok_steps(self) -> tuple[ExploreStep, ...]:
        return tuple(step for step in self.steps if step.status == "ok")


@dataclass
class DriverOutcome:
    """驱动与 Adapter 共享的可变累加器：驱动边跑边追加，超时 / 异常后仍保留已收集证据。"""

    steps: list[ExploreStep] = field(default_factory=list)
    screenshots: list[ExploreScreenshot] = field(default_factory=list)
    network: list[ExploreNetworkEntry] = field(default_factory=list)
    console: list[ExploreConsoleEntry] = field(default_factory=list)
    visited_urls: list[str] = field(default_factory=list)
    final_result: str | None = None
    error: str | None = None
    exhausted_reason: str | None = None
    done: bool = False


@runtime_checkable
class ExploreDriver(Protocol):
    """探索驱动协议：真实实现见 `browser_use_adapter.BrowserUseDriver`，测试注入脚本化替身。

    驱动必须在导航前调 `guard.check(url)`，并把每步结果追加进 `outcome`（不要在结束后一次性返回）。
    """

    async def run(self, plan: ExplorePlan, outcome: DriverOutcome, *, guard: DomainGuard) -> None: ...


# ---------------------------------------------------------------- 域名白名单


def url_host(url: str | None) -> str | None:
    """取 http(s) URL 的 host（小写、去端口 / 方括号）；非 http(s) 或缺少 host 返回 None。"""
    if not url:
        return None
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    return parts.hostname


def normalize_domain_pattern(pattern: str) -> str:
    """把 `*.example.com` / `.example.com` / `https://example.com:8443/x` 归一为 `example.com`。"""
    raw = (pattern or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        raw = raw.split("://", 1)[1]
    raw = raw.split("/", 1)[0].split("?", 1)[0]
    if "@" in raw:
        raw = raw.rsplit("@", 1)[-1]
    if raw.startswith("[") and "]" in raw:  # IPv6 字面量
        return raw[1 : raw.index("]")]
    raw = raw.split(":", 1)[0]
    return raw.lstrip("*").lstrip(".")


def host_in_allowlist(host: str, allowlist: Sequence[str]) -> bool:
    """host 是否命中白名单：精确匹配或子域匹配（`example.com` 命中 `a.example.com`）。"""
    target = (host or "").strip().lower()
    if not target:
        return False
    for pattern in allowlist:
        normalized = normalize_domain_pattern(pattern)
        if not normalized:
            continue
        if target == normalized or target.endswith("." + normalized):
            return True
    return False


def is_url_allowed(url: str | None, allowlist: Sequence[str]) -> bool:
    """URL 是否在白名单内；白名单为空 / 含 `*` 视为不限制。"""
    if not allowlist or any((p or "").strip() == "*" for p in allowlist):
        return True
    host = url_host(url)
    if host is None:
        return False
    return host_in_allowlist(host, allowlist)


@dataclass(frozen=True)
class DomainCheck:
    allowed: bool
    reason: str | None = None
    host: str | None = None


class DomainGuard:
    """白名单守卫：入口 / 每步 URL / 已访问 URL / Network 条目统一走这里判定。"""

    def __init__(self, allowlist: Sequence[str] = ()) -> None:
        self.allowlist: tuple[str, ...] = tuple(allowlist)

    @property
    def unrestricted(self) -> bool:
        return is_url_allowed("https://placeholder.invalid/", self.allowlist)

    def check(self, url: str | None) -> DomainCheck:
        if self.unrestricted:
            return DomainCheck(allowed=True, host=url_host(url))
        host = url_host(url)
        if host is None:
            return DomainCheck(allowed=False, reason="invalid_url", host=None)
        if host_in_allowlist(host, self.allowlist):
            return DomainCheck(allowed=True, host=host)
        return DomainCheck(allowed=False, reason="domain_not_allowed", host=host)


# ---------------------------------------------------------------- 候选回流（纯函数）


def dedupe_key_for(title: str, steps: Sequence[CandidateStep]) -> str:
    """确定性去重键：规范化标题 + 步骤序列的 sha256（对齐 §1.3 的 dedupe_key 定义）。"""
    payload = {
        "title": " ".join((title or "").split()).casefold(),
        "steps": [
            {"action": step.action, "target": step.target, "input": dict(step.input)} for step in steps
        ],
    }
    return sha256_hex(canonical_json(payload))


def _default_candidate_id(key: str) -> str:
    return f"CND-XPL-{key[:12]}"


def _step_from_explore(step: ExploreStep) -> CandidateStep:
    payload: dict[str, Any] = {}
    if step.url:
        payload["url"] = step.url
    return CandidateStep(
        action=_clip(step.action, _ACTION_MAX),
        target=_clip(step.url, 500) if step.url else None,
        input=payload,
    )


def _build_candidate(
    *,
    project_id: str,
    task_id: str | None,
    source_id: str | None,
    title: str,
    steps: Sequence[CandidateStep],
    preconditions: tuple[str, ...],
    data: dict[str, Any],
    meta: dict[str, Any],
    id_factory: Callable[[str], str],
    utcnow: Callable[[], datetime],
) -> CandidateOut:
    key = dedupe_key_for(title, steps)
    stamp = utcnow()
    return CandidateOut(
        id=id_factory(key),
        project_id=project_id,
        task_id=task_id,
        source_id=source_id,
        title=_clip(title, _TITLE_MAX),
        scenario_type=ScenarioType.NORMAL,
        authority_level=AuthorityLevel.L3,
        preconditions=preconditions,
        steps=tuple(steps),
        data=data,
        # 探索没有原文依据：expected 一律为空，绝不编造（§1.3 / I1）
        suggested_expected=None,
        expected_basis=None,
        citation=None,
        source_type=SourceType.EXPLORE,
        status="proposed",
        dedupe_key=key,
        merged_into_id=None,
        meta=meta,
        created_at=stamp,
        updated_at=stamp,
    )


def candidates_from_exploration(
    result: ExploreResult,
    *,
    project_id: str,
    task_id: str | None = None,
    source_id: str | None = None,
    include_partial: bool = True,
    split_steps: bool = False,
    id_factory: Callable[[str], str] | None = None,
    utcnow: Callable[[], datetime] | None = None,
) -> tuple[CandidateOut, ...]:
    """把探索证据映射为 L3 候选（纯函数，不写库、不改任务状态）。

    - `status in ("failed", "skipped")` → 空：失败 / 跳过没有可信证据，不编造候选；
    - 成功步骤为空 → 空；`include_partial=False` 时 `budget_exhausted` 也返回空；
    - `split_steps=True` 时每个成功步骤产出一张候选（标题带步骤名），否则整轮产出 1 张；
    - expected / citation 恒为 None（探索无原文依据）。
    """
    if result.plan is None or result.status in ("failed", "skipped"):
        return ()
    if result.status != "ok" and not include_partial:
        return ()
    ok_steps = result.ok_steps()
    if not ok_steps:
        return ()

    plan = result.plan
    make_id = id_factory or _default_candidate_id
    now = utcnow or (lambda: datetime.now(UTC))
    base_data: dict[str, Any] = {
        "explore_status": result.status,
        "target_url": plan.target_url,
        "visited_urls": list(result.visited_urls),
        "final_result": result.final_result,
        "evidence_counts": {
            "steps": len(ok_steps),
            "screenshots": len(result.screenshots),
            "network": len(result.network),
            "console": len(result.console),
        },
    }
    base_meta: dict[str, Any] = {
        "source": "browser-use-explorer",
        "authority_note": "L3 推断，仅候选；采用需人工确认",
        "explore_status": result.status,
        "explore_reason": result.reason,
    }

    if split_steps:
        out: list[CandidateOut] = []
        for step in ok_steps:
            title = _clip(f"{plan.task} · {step.action}", _TITLE_MAX)
            steps = [_step_from_explore(step)]
            out.append(
                _build_candidate(
                    project_id=project_id,
                    task_id=task_id,
                    source_id=source_id,
                    title=title,
                    steps=steps,
                    preconditions=(f"入口可访问：{plan.target_url}",),
                    data={**base_data, "step_index": step.index},
                    meta=base_meta,
                    id_factory=make_id,
                    utcnow=now,
                )
            )
        return tuple(out)

    steps = [_step_from_explore(step) for step in ok_steps]
    return (
        _build_candidate(
            project_id=project_id,
            task_id=task_id,
            source_id=source_id,
            title=plan.task,
            steps=steps,
            preconditions=(f"入口可访问：{plan.target_url}",),
            data=base_data,
            meta=base_meta,
            id_factory=make_id,
            utcnow=now,
        ),
    )


# ---------------------------------------------------------------- Adapter


def _default_driver_factory() -> ExploreDriver:
    """默认驱动：延迟导入真实 browser-use 驱动（本模块不 import browser_use）。"""
    from traceproof.runners.browser_use_adapter import build_browser_use_driver

    return build_browser_use_driver()


class BrowserUseExplorerAdapter:
    """browser-use 探索 Adapter（可注入驱动 / 网关 / 时钟）。

    与 `docs/plan/multi-agent-execution-plan.md` T3-3 对齐：`explore()` 永不抛异常（返回
    `status=failed/skipped/budget_exhausted` + `reason`）；`discover_candidates()` 需要网关时
    只走 `ModelGateway.complete`，预算触顶的 `BudgetExceeded` 不吞、冒泡给编排层。
    """

    def __init__(
        self,
        *,
        driver: ExploreDriver | None = None,
        driver_factory: Callable[[], ExploreDriver] | None = None,
        gateway: ModelGateway | None = None,
        browser_factory: Callable[[], Any] | None = None,
        llm: Any | None = None,
        evidence_dir: Any | None = None,
        candidate_id_factory: Callable[[str], str] | None = None,
        clock: Callable[[], float] | None = None,
        utcnow: Callable[[], datetime] | None = None,
    ) -> None:
        self._driver = driver
        self._driver_factory = driver_factory
        self._gateway = gateway
        self._browser_factory = browser_factory
        self._llm = llm
        self._evidence_dir = evidence_dir
        self._candidate_id_factory = candidate_id_factory
        self._clock = clock or time.monotonic
        self._utcnow = utcnow or (lambda: datetime.now(UTC))

    # ------------------------------------------------ 计划 / 驱动解析

    @staticmethod
    def _coerce_plan(plan: ExplorePlan | Mapping[str, Any]) -> tuple[ExplorePlan | None, str | None]:
        if isinstance(plan, ExplorePlan):
            return plan, None
        try:
            return ExplorePlan.model_validate(dict(plan)), None
        except (ValidationError, TypeError, ValueError) as exc:
            if isinstance(exc, ValidationError):
                detail = "; ".join(validation_error_lines(exc))
            else:
                detail = f"{type(exc).__name__}: {exc}"
            return None, _clip(f"invalid_plan: {detail}", _NOTES_MAX)

    def _resolve_driver(self) -> tuple[ExploreDriver | None, str | None]:
        if self._driver is not None:
            return self._driver, None
        factory = self._driver_factory
        try:
            if factory is not None:
                return factory(), None
            from traceproof.runners.browser_use_adapter import build_browser_use_driver

            return (
                build_browser_use_driver(
                    browser_factory=self._browser_factory,
                    llm=self._llm,
                    evidence_dir=self._evidence_dir,
                ),
                None,
            )
        except Exception as exc:  # noqa: BLE001 - 驱动不可用时降级为 failed 结果，不阻断主链
            return None, _clip(f"driver_unavailable: {type(exc).__name__}: {exc}", _NOTES_MAX)

    # ------------------------------------------------ 有界执行

    async def explore(self, plan: ExplorePlan | Mapping[str, Any]) -> ExploreResult:
        """执行一次有界探索；任何失败都转为结果对象（含已收集证据），不抛未捕获异常。"""
        plan_model, plan_error = self._coerce_plan(plan)
        if plan_model is None:
            return ExploreResult(status="failed", reason=plan_error, driver="none")

        guard = DomainGuard(plan_model.domain_allowlist)
        entry = guard.check(plan_model.target_url)
        if not entry.allowed:
            return ExploreResult(
                status="skipped",
                reason=f"{entry.reason}:{entry.host or 'unknown'}",
                plan=plan_model,
                started_at=self._utcnow(),
                finished_at=self._utcnow(),
                driver="none",
            )

        driver, driver_error = self._resolve_driver()
        if driver is None:
            return ExploreResult(
                status="failed",
                reason=driver_error,
                plan=plan_model,
                started_at=self._utcnow(),
                finished_at=self._utcnow(),
                driver="none",
            )

        outcome = DriverOutcome()
        started_monotonic = self._clock()
        started_at = self._utcnow()
        timed_out = False
        try:
            await asyncio.wait_for(
                driver.run(plan_model, outcome, guard=guard),
                timeout=plan_model.time_budget_s,
            )
        except TimeoutError:
            timed_out = True
        except Exception as exc:  # noqa: BLE001 - 探索失败可跳过，收集到的证据仍然返回
            outcome.error = f"{type(exc).__name__}: {exc}"

        finished_at = self._utcnow()
        duration_ms = max(0, int((self._clock() - started_monotonic) * 1000))
        return self._finalize(
            plan_model,
            outcome,
            guard=guard,
            timed_out=timed_out,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            driver_name=type(driver).__name__,
        )

    def _finalize(
        self,
        plan: ExplorePlan,
        outcome: DriverOutcome,
        *,
        guard: DomainGuard,
        timed_out: bool,
        started_at: datetime,
        finished_at: datetime,
        duration_ms: int,
        driver_name: str,
    ) -> ExploreResult:
        steps = [self._sanitize_step(step, guard, index) for index, step in enumerate(outcome.steps)]
        over_budget = len(steps) > plan.max_steps
        steps = steps[: plan.max_steps]
        visited = [redact_sensitive_text(url) for url in outcome.visited_urls if guard.check(url).allowed]
        network = [entry for entry in outcome.network if guard.check(entry.url).allowed]
        console = [
            entry.model_copy(update={"text": redact_sensitive_text(entry.text)}) for entry in outcome.console
        ]

        error = redact_sensitive_text(outcome.error) if outcome.error else None
        if error:
            status: ExploreOutcome = "failed"
            reason = _clip(error, _NOTES_MAX)
        elif timed_out:
            status = "budget_exhausted"
            reason = f"time_budget_exceeded:{plan.time_budget_s}"
        elif over_budget:
            status = "budget_exhausted"
            reason = f"max_steps_exceeded:{plan.max_steps}"
        elif outcome.exhausted_reason:
            status = "budget_exhausted"
            reason = _clip(redact_sensitive_text(outcome.exhausted_reason), _NOTES_MAX)
        else:
            status = "ok"
            reason = None

        final = redact_sensitive_text(outcome.final_result) if outcome.final_result else None
        return ExploreResult(
            status=status,
            reason=reason,
            plan=plan,
            steps=tuple(steps),
            screenshots=tuple(outcome.screenshots),
            network=tuple(network),
            console=tuple(console),
            visited_urls=tuple(visited),
            final_result=_clip(final, _FINAL_MAX) if final else None,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            driver=driver_name,
        )

    @staticmethod
    def _sanitize_step(step: ExploreStep, guard: DomainGuard, index: int) -> ExploreStep:
        url = redact_sensitive_text(step.url) if step.url else None
        notes = redact_sensitive_text(step.notes)
        status: StepStatus = step.status
        if url and not guard.check(url).allowed:
            status = "skipped"
            marker = "domain_not_allowed"
            notes = f"{notes} | {marker}".strip(" |") if marker not in notes else notes
        return step.model_copy(
            update={"index": index, "url": url, "notes": _clip(notes, _NOTES_MAX), "status": status}
        )

    # ------------------------------------------------ 发现回流候选池

    async def discover_candidates(
        self,
        plan: ExplorePlan | Mapping[str, Any],
        *,
        project_id: str,
        task_id: str | None = None,
        source_id: str | None = None,
        include_partial: bool = True,
        use_gateway: bool = False,
        budget: BudgetConfig | None = None,
    ) -> tuple[CandidateOut, ...]:
        """探索 + 映射为 L3 候选（只返回候选，不写库、不改任务状态）。

        `use_gateway=True` 时额外调用注入的 `ModelGateway` 产出模型辅助草稿；
        网关缺失抛 `GatewayNotConfiguredError`，预算触顶的 `BudgetExceeded` 直接冒泡（§6.2）。
        """
        result = await self.explore(plan)
        candidates = list(
            candidates_from_exploration(
                result,
                project_id=project_id,
                task_id=task_id,
                source_id=source_id,
                include_partial=include_partial,
                id_factory=self._candidate_id_factory,
                utcnow=self._utcnow,
            )
        )
        if not use_gateway or result.plan is None:
            return tuple(candidates)
        if self._gateway is None:
            raise GatewayNotConfiguredError("discover_candidates 需要模型辅助，但未注入 ModelGateway")

        from traceproof.gateway.explore_candidates import build_explore_messages, generate_drafts

        messages: tuple[ModelMessage, ...] = build_explore_messages(
            goal=result.plan.task,
            target_url=result.plan.target_url,
            status=result.status,
            reason=result.reason,
            steps=[
                {"index": step.index, "action": step.action, "url": step.url, "status": step.status}
                for step in result.steps
            ],
            visited_urls=list(result.visited_urls),
            final_result=result.final_result,
        )
        drafts = await generate_drafts(
            self._gateway,
            task_id=task_id or f"explore-{project_id}",
            messages=messages,
            budget=budget,
        )
        seen = {candidate.dedupe_key for candidate in candidates}
        for draft in drafts:
            candidate = candidate_from_draft(
                draft,
                project_id=project_id,
                task_id=task_id,
                source_id=source_id,
                target_url=result.plan.target_url,
                explore_status=result.status,
                id_factory=self._candidate_id_factory,
                utcnow=self._utcnow,
            )
            if candidate is None or candidate.dedupe_key in seen:
                continue
            seen.add(candidate.dedupe_key)
            candidates.append(candidate)
        return tuple(candidates)


def candidate_from_draft(
    draft: Any,
    *,
    project_id: str,
    task_id: str | None = None,
    source_id: str | None = None,
    target_url: str = "",
    explore_status: str = "ok",
    id_factory: Callable[[str], str] | None = None,
    utcnow: Callable[[], datetime] | None = None,
) -> CandidateOut | None:
    """把网关返回的 `ExploreCandidateDraft` 映射为 `CandidateOut`（无 expected / 无 citation）。"""
    raw_steps = getattr(draft, "steps", ()) or ()
    steps = tuple(
        CandidateStep(
            action=_clip(getattr(step, "action", "探索步骤"), _ACTION_MAX),
            target=_clip(getattr(step, "target", "") or "", 500) or None,
            input=dict(getattr(step, "input", {}) or {}),
        )
        for step in raw_steps
    )
    if not steps:
        return None
    title = _clip(getattr(draft, "title", "") or "探索发现", _TITLE_MAX)
    preconditions = tuple(str(item) for item in (getattr(draft, "preconditions", ()) or ()))
    data: dict[str, Any] = {"explore_status": explore_status, "target_url": target_url}
    provided = getattr(draft, "data", None)
    if isinstance(provided, Mapping):
        data.update(dict(provided))
    meta: dict[str, Any] = {
        "source": "browser-use-explorer",
        "model_assisted": True,
        "authority_note": "L3 推断，仅候选；采用需人工确认",
        "notes": _clip(str(getattr(draft, "notes", "") or ""), 500),
    }
    if not preconditions and target_url:
        preconditions = (f"入口可访问：{target_url}",)
    return _build_candidate(
        project_id=project_id,
        task_id=task_id,
        source_id=source_id,
        title=title,
        steps=steps,
        preconditions=preconditions,
        data=data,
        meta=meta,
        id_factory=id_factory or _default_candidate_id,
        utcnow=utcnow or (lambda: datetime.now(UTC)),
    )


__all__ = [
    "BrowserUseExplorerAdapter",
    "DomainCheck",
    "DomainGuard",
    "DriverOutcome",
    "ExploreConsoleEntry",
    "ExploreDriver",
    "ExploreNetworkEntry",
    "ExplorePlan",
    "ExploreResult",
    "ExploreScreenshot",
    "ExploreStep",
    "SENSITIVE_HEADER_NAMES",
    "candidate_from_draft",
    "candidates_from_exploration",
    "dedupe_key_for",
    "host_in_allowlist",
    "is_url_allowed",
    "normalize_domain_pattern",
    "redact_sensitive_text",
    "scrub_headers",
    "url_host",
]
