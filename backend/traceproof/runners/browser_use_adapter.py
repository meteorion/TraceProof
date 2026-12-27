"""browser-use 0.11.1 真实驱动（G3-5 T3-3）：`browser_use` 只在函数 / 方法体内延迟导入。

`explorer.BrowserUseExplorerAdapter` 负责预算 / 白名单 / 证据契约；本模块只把一次
browser-use `Agent.run()` 转成 `DriverOutcome`。测试不实例化真实浏览器（注入脚本化驱动）。

真实入口（冒烟留待模型 key 配置后由 Integrator 补录）::

    from browser_use.llm.openai import ChatOpenAI  # 或任意 browser-use BaseChatModel
    from traceproof.runners.browser_use_adapter import build_browser_use_driver
    from traceproof.runners.explorer import BrowserUseExplorerAdapter, ExplorePlan

    driver = build_browser_use_driver(llm=ChatOpenAI(model="gpt-4.1-mini"),
                                      evidence_dir=Path("data/raw/explore"))
    adapter = BrowserUseExplorerAdapter(driver=driver)
    result = await adapter.explore(ExplorePlan(target_url="http://127.0.0.1:8790/login",
                                               task="确认登录表单可见", max_steps=8,
                                               time_budget_s=60, domain_allowlist=("127.0.0.1",)))

来自 `docs/reports/spike-g0-6-report.md` 的硬约束（已在本实现落实）：

- `BrowserProfile(enable_default_extensions=False)`：默认扩展下载在受限网络下会阻塞启动；
- 必须显式 `downloads_path`：0.11.1 默认硬编码 `/tmp/browser-use-downloads-*`（Windows 上是盘根）；
- 步数用 `agent.run(max_steps=…)`，外层再叠 `asyncio.wait_for(time_budget_s)` 双预算；
- 动态 `ActionModel` 形态见 `traceproof/spikes/s1_env.py`（真实冒烟时按实际 history 字段微调）。

已知限制：Network / Console 汇总依赖 browser-use 会话内部字段，0.11.1 上字段名未经真实冒烟
验证，这里做 best-effort 采集；薄版以步骤 / 截图证据为主。
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from traceproof.runners.explorer import (
    DomainGuard,
    DriverOutcome,
    ExploreConsoleEntry,
    ExploreNetworkEntry,
    ExplorePlan,
    ExploreScreenshot,
    ExploreStep,
    redact_sensitive_text,
)

_ACTION_MAX = 500
_NOTES_MAX = 2000
_FINAL_MAX = 4000
_SCREENSHOT_MAX_CHARS = 20_000_000


def _clip(value: str, limit: int) -> str:
    text = value or ""
    return text if len(text) <= limit else text[:limit]


def _stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump(exclude_none=True)
        except Exception:  # noqa: BLE001 - 动态 ActionModel 形态差异，采集失败不影响主流程
            return {}
        if isinstance(dumped, Mapping):
            return dumped
    return {}


def _action_name(item: Any) -> str:
    """从 browser-use history item / 动态 ActionModel 里取动作名（形态差异时降级为 unknown）。"""
    output = _as_mapping(getattr(item, "model_output", None))
    action = output.get("action")
    if action is None:
        action = getattr(item, "action", None)
    if isinstance(action, (list, tuple)):
        for entry in action:
            dumped = _as_mapping(entry)
            if dumped:
                return next(iter(dumped))
        if action:
            return _stringify(action[0])
    dumped = _as_mapping(action)
    if dumped:
        return next(iter(dumped))
    return _stringify(action) or "unknown"


def _iter_items(value: Any) -> Iterable[Any]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple, set)):
        return value
    return (value,) if isinstance(value, Mapping) else ()


def _item_get(item: Any, *names: str) -> Any:
    if isinstance(item, Mapping):
        for name in names:
            if name in item:
                return item[name]
        return None
    for name in names:
        if hasattr(item, name):
            return getattr(item, name)
    return None


class BrowserUseDriver:
    """把一次 browser-use `Agent.run(max_steps)` 转成 `DriverOutcome`。

    - `llm`：browser-use `BaseChatModel`（必须注入；缺失时直接置 `llm_not_configured`，不导入 browser_use）；
    - `browser_factory`：可选，注入已构建的 `BrowserSession`（测试 / 复用会话）；
    - `evidence_dir`：截图落盘与 `downloads_path` 的目录；不传时用系统临时目录（绝不落盘根 `/tmp`）。
    """

    def __init__(
        self,
        *,
        llm: Any | None = None,
        browser_factory: Callable[[], Any] | None = None,
        evidence_dir: Any | None = None,
        headless: bool = True,
        downloads_path: str | None = None,
        close_timeout_s: float = 10.0,
    ) -> None:
        self._llm = llm
        self._browser_factory = browser_factory
        self._session: Any | None = None
        self._evidence_dir = Path(evidence_dir) if evidence_dir is not None else None
        self._headless = headless
        self._downloads_path = downloads_path
        self._close_timeout_s = close_timeout_s

    # ------------------------------------------------ 环境准备

    def _downloads_dir(self) -> Path:
        if self._downloads_path:
            return Path(self._downloads_path)
        if self._evidence_dir is not None:
            return self._evidence_dir / "downloads"
        return Path(tempfile.gettempdir()) / "traceproof-browser-use-downloads"

    def _build_profile(self, plan: ExplorePlan) -> Any:
        from browser_use import BrowserProfile

        downloads = self._downloads_dir()
        downloads.mkdir(parents=True, exist_ok=True)
        kwargs: dict[str, Any] = {
            "headless": plan.headless if plan.headless is not None else self._headless,
            # spike 结论：默认扩展下载会在受限网络下拖慢 / 阻塞启动
            "enable_default_extensions": False,
            # spike 结论：默认 downloads_path 硬编码 /tmp，必须显式收进可写目录
            "downloads_path": str(downloads),
            "keep_alive": False,
        }
        if self._evidence_dir is not None:
            self._evidence_dir.mkdir(parents=True, exist_ok=True)
            kwargs["user_data_dir"] = str(self._evidence_dir / "browser-profile")
        if plan.domain_allowlist:
            kwargs["allowed_domains"] = list(plan.domain_allowlist)
        fields = getattr(BrowserProfile, "model_fields", {}) or {}
        return BrowserProfile(**{key: value for key, value in kwargs.items() if key in fields})

    # ------------------------------------------------ 主循环

    async def run(self, plan: ExplorePlan, outcome: DriverOutcome, *, guard: DomainGuard) -> None:
        if self._llm is None:
            outcome.error = (
                "llm_not_configured: 需要注入 browser-use BaseChatModel（build_browser_use_driver(llm=…)）"
            )
            return
        try:
            from browser_use import Agent, BrowserSession
        except ImportError as exc:  # runner 依赖组未安装
            outcome.error = f"browser_use_unavailable: {exc}"
            return

        agent: Any | None = None
        session: Any | None = None
        try:
            if self._browser_factory is not None:
                session = self._browser_factory()
            else:
                session = BrowserSession(browser_profile=self._build_profile(plan))
            self._session = session
            agent = Agent(task=plan.task, llm=self._llm, browser_session=session)
            history = await agent.run(max_steps=plan.max_steps)
            self._harvest(plan, outcome, history, guard=guard)
        except Exception as exc:  # noqa: BLE001 - 驱动失败由 Adapter 转为 failed 结果
            outcome.error = f"{type(exc).__name__}: {exc}"
        finally:
            await self._close(agent, session)

    async def _close(self, agent: Any | None, session: Any | None) -> None:
        for target in (agent, session):
            close = getattr(target, "close", None)
            if close is None:
                continue
            try:
                result = close()
                if hasattr(result, "__await__"):
                    await result
            except Exception:  # noqa: BLE001 - 关闭失败不覆盖主结果
                pass

    # ------------------------------------------------ 证据采集

    def _harvest(
        self, plan: ExplorePlan, outcome: DriverOutcome, history: Any, *, guard: DomainGuard
    ) -> None:
        raw_steps = getattr(history, "history", None) or ()
        for index, item in enumerate(_iter_items(raw_steps), start=1):
            url = _stringify(_item_get(item, "url", "current_url")) or None
            notes = _stringify(_item_get(item, "result", "llm_response", "error"))
            outcome.steps.append(
                ExploreStep(
                    index=index,
                    action=_clip(_action_name(item), _ACTION_MAX) or "unknown",
                    url=_clip(url, 2000) if url else None,
                    status="ok",
                    notes=_clip(redact_sensitive_text(notes), _NOTES_MAX),
                )
            )

        for url in _iter_items(self._safe_call(history, "urls")):
            text = _stringify(url)
            if text and guard.check(text).allowed:
                outcome.visited_urls.append(text)

        final = self._safe_call(history, "final_result")
        if final:
            outcome.final_result = _clip(redact_sensitive_text(_stringify(final)), _FINAL_MAX)

        for shot_index, data in enumerate(_iter_items(self._safe_call(history, "screenshots")), start=1):
            if isinstance(data, str) and data and len(data) <= _SCREENSHOT_MAX_CHARS:
                outcome.screenshots.append(ExploreScreenshot(name=f"step-{shot_index}.png", data_base64=data))
        if not outcome.screenshots:
            # 某些 browser-use 版本只落盘截图路径；保留路径交给运行器读取。
            for shot_index, raw_path in enumerate(
                _iter_items(self._safe_call(history, "screenshot_paths")), start=1
            ):
                text = (
                    raw_path
                    if isinstance(raw_path, str)
                    else _stringify(_item_get(raw_path, "path", "file_path"))
                )
                if text and len(text) <= 1000:
                    outcome.screenshots.append(ExploreScreenshot(name=f"step-{shot_index}.png", path=text))

        done = self._safe_call(history, "is_done")
        outcome.done = bool(done) if isinstance(done, bool) else False
        if not outcome.done:
            outcome.exhausted_reason = f"agent_not_done:{plan.max_steps}"

        self._harvest_console_network(outcome, guard=guard)

    def _harvest_console_network(self, outcome: DriverOutcome, *, guard: DomainGuard) -> None:
        """best-effort：从会话内部字段采 Network / Console（字段名随 0.11.x 可能变化）。"""
        for raw in _iter_items(
            self._session_field("network_requests", "_network_requests", "network_log", "network")
        ):
            url = _stringify(_item_get(raw, "url", "request_url"))
            if not url or not guard.check(url).allowed:
                continue
            method = _stringify(_item_get(raw, "method", "request_method")) or "GET"
            status_code = _item_get(raw, "status", "status_code", "response_status")
            resource_type = _item_get(raw, "resource_type", "resourceType")
            outcome.network.append(
                ExploreNetworkEntry(
                    method=_clip(method.upper(), 20),
                    url=_clip(url, 2000),
                    status_code=status_code if isinstance(status_code, int) else None,
                    resource_type=_clip(_stringify(resource_type), 60) or None,
                )
            )
        for raw in _iter_items(
            self._session_field("console_messages", "_console_messages", "console_log", "console")
        ):
            text = _stringify(_item_get(raw, "text", "message", "content"))
            if not text:
                continue
            url = _stringify(_item_get(raw, "url", "source_url")) or None
            level = _stringify(_item_get(raw, "level", "type")) or "log"
            outcome.console.append(
                ExploreConsoleEntry(
                    level=_clip(level, 20),
                    text=_clip(redact_sensitive_text(text), _FINAL_MAX),
                    url=_clip(url, 2000) if url else None,
                )
            )

    def _session_field(self, *names: str) -> Any:
        if self._session is None:
            return None
        for name in names:
            if hasattr(self._session, name):
                return getattr(self._session, name)
        return None

    @staticmethod
    def _safe_call(target: Any, name: str) -> Any:
        method = getattr(target, name, None)
        if not callable(method):
            return None
        try:
            return method()
        except Exception:  # noqa: BLE001 - history 接口形态差异，单点失败不影响主结果
            return None


def build_browser_use_driver(
    *,
    llm: Any | None = None,
    browser_factory: Callable[[], Any] | None = None,
    evidence_dir: Any | None = None,
    headless: bool = True,
    downloads_path: str | None = None,
) -> BrowserUseDriver:
    """构造真实驱动（不 import browser_use）；`llm` 未注入时 `run()` 直接返回失败原因。"""
    return BrowserUseDriver(
        llm=llm,
        browser_factory=browser_factory,
        evidence_dir=evidence_dir,
        headless=headless,
        downloads_path=downloads_path,
    )


__all__ = ["BrowserUseDriver", "build_browser_use_driver"]
