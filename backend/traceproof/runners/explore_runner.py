"""browser-use 真实探索运行器（本地演示 / generate explore 阶段共用）。

职责：
- 把用户 / 任务输入归一为有界的 `ExplorePlan`（只允许 demo SUT 入口，防 SSRF）；
- 用配置里的 OpenAI 兼容模型构造 browser-use `ChatOpenAI`，驱动 `BrowserUseExplorerAdapter`；
- 把 `ExploreResult` 的截图（base64 / 文件）落盘，并生成适合 UI / 编排阶段消费的摘要。

边界：本模块延迟导入 `browser_use`（仅 runner 依赖组安装），未安装或缺少密钥时抛出
清晰的 `RuntimeError`，由调用方转成失败结果；不下发任意 URL。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from traceproof.config import AppConfig
from traceproof.gateway.secrets import resolve_key_source, resolve_model_api_key
from traceproof.runners.explorer import (
    BrowserUseExplorerAdapter,
    ExplorePlan,
    ExploreResult,
    ExploreScreenshot,
    host_in_allowlist,
    normalize_domain_pattern,
)

DEFAULT_MAX_STEPS = 16
DEFAULT_TIME_BUDGET_S = 300.0
DEFAULT_HEADLESS = True

_DEMO_TASK_TEMPLATE = (
    "Open {target_url}. Click the quick buyer login button (data-testid=quick-buyer). "
    "Then go to the cart page and click go-checkout. On the checkout page, enter coupon "
    "code CUT30 and click apply-coupon. Make sure the member discount checkbox is checked. "
    "Click submit-order to create the order, then on the order page click pay-button to pay. "
    "Finish by reporting the final order status and the payable amount."
)

_SAFE_NAME = re.compile(r"[^\w.\-]+")


class ExploreConfigurationError(RuntimeError):
    """模型 / browser-use 运行时不可用（消息不含密钥）。"""


def default_demo_task(target_url: str) -> str:
    return _DEMO_TASK_TEMPLATE.format(target_url=target_url)


def _normalize_base_url(config: AppConfig) -> str:
    raw = (config.runner.demo_base_url or "").strip().rstrip("/")
    if not raw:
        raise ValueError("runner.demo_base_url 未配置，无法运行真实探索")
    return raw


def explore_allowed_domains(config: AppConfig) -> tuple[str, ...]:
    """读取 `runner.explore_allowed_domains` 并归一化为域名列表（去空、小写、去通配前缀）。"""
    raw = config.runner.explore_allowed_domains or ""
    domains: list[str] = []
    for part in raw.split(","):
        normalized = normalize_domain_pattern(part)
        if not normalized or normalized == "*":
            continue
        if normalized not in domains:
            domains.append(normalized)
    return tuple(domains)


def _is_ip_literal(host: str) -> bool:
    import ipaddress

    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _browser_use_pattern(domain: str) -> str:
    """browser-use 的列表模式对纯域名只精确匹配（+www），子域需 `*.domain` glob。"""
    return domain if _is_ip_literal(domain) else f"*.{domain}"


def validate_demo_target(config: AppConfig, target_url: str | None) -> str:
    """允许 demo SUT 同源目标，或命中 `runner.explore_allowed_domains` 白名单的 http(s) 目标。"""
    base = _normalize_base_url(config)
    base_parts = urlsplit(base)
    target = (target_url or "").strip()
    if not target:
        return f"{base}/login"
    parts = urlsplit(target)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("target_url 必须是 http(s) URL")
    same_demo_origin = (
        parts.scheme.lower() == base_parts.scheme.lower()
        and parts.netloc.lower() == base_parts.netloc.lower()
    )
    allowed = explore_allowed_domains(config)
    if not same_demo_origin and not host_in_allowlist(parts.hostname, allowed):
        allowed_hint = "、".join(allowed) if allowed else "未配置额外白名单"
        raise ValueError(
            f"演示探索仅允许访问 demo SUT（{base_parts.scheme}://{base_parts.netloc}）"
            f"或白名单域名（{allowed_hint}）"
        )
    return target


def domain_allowlist_for(config: AppConfig, target_url: str) -> tuple[str, ...]:
    """本次探索的域名白名单：目标 host + 配置的外部白名单（子域用 `*.domain` 供 browser-use 匹配）。"""
    host = (urlsplit(target_url).hostname or "").lower()
    entries: list[str] = []
    if host:
        entries.append(host)
    for domain in explore_allowed_domains(config):
        pattern = _browser_use_pattern(domain)
        if pattern not in entries:
            entries.append(pattern)
    return tuple(entries)


def is_demo_sut_url(config: AppConfig, target_url: str | None) -> bool:
    """目标是否与 demo SUT 同源（未配置 target 时默认走 demo SUT）。"""
    base = _normalize_base_url(config)
    if not target_url:
        return True
    parts = urlsplit(target_url.strip())
    base_parts = urlsplit(base)
    return (
        parts.scheme.lower() == base_parts.scheme.lower()
        and parts.netloc.lower() == base_parts.netloc.lower()
    )


def default_task_for_target(config: AppConfig, target_url: str | None) -> str:
    """内置 CUT30 任务只适用于 demo SUT；外部白名单目标必须由用户提供任务说明。"""
    valid = validate_demo_target(config, target_url)
    if is_demo_sut_url(config, valid):
        return default_demo_task(valid)
    raise ValueError("外部白名单目标需要填写任务说明；内置 CUT30 任务仅适用于 demo SUT")


def build_explore_plan(
    config: AppConfig,
    *,
    target_url: str | None = None,
    task: str | None = None,
    max_steps: int | None = None,
    time_budget_s: float | None = None,
    headless: bool | None = None,
) -> ExplorePlan:
    url = validate_demo_target(config, target_url)
    task_text = (task or "").strip()
    if not task_text:
        if is_demo_sut_url(config, url):
            task_text = default_demo_task(url)
        else:
            raise ValueError("外部白名单目标需要填写任务说明；内置 CUT30 任务仅适用于 demo SUT")
    if len(task_text) > 2000:
        raise ValueError("task 说明不能超过 2000 字符")
    steps = DEFAULT_MAX_STEPS if max_steps is None else int(max_steps)
    if not 1 <= steps <= 50:
        raise ValueError("max_steps 必须在 1..50 之间")
    budget = DEFAULT_TIME_BUDGET_S if time_budget_s is None else float(time_budget_s)
    if not 30.0 <= budget <= 900.0:
        raise ValueError("time_budget_s 必须在 30..900 秒之间")
    return ExplorePlan(
        target_url=url,
        task=task_text,
        max_steps=steps,
        time_budget_s=budget,
        domain_allowlist=domain_allowlist_for(config, url),
        headless=DEFAULT_HEADLESS if headless is None else bool(headless),
    )


def model_summary(config: AppConfig) -> dict[str, Any]:
    """响应 / 日志可安全展示的模型信息（绝不含密钥）。"""
    return {
        "provider": config.model.provider,
        "model": config.model.model,
        "base_url": config.model.base_url,
        "key_source": resolve_key_source(config),
        "configured": bool(
            (config.model.base_url or "").strip()
            and (config.model.model or "").strip()
            and resolve_model_api_key(config)
        ),
    }


def build_explore_llm(config: AppConfig) -> Any:
    """构造 browser-use 的 OpenAI 兼容 ChatOpenAI；失败抛 ExploreConfigurationError。"""
    model = (config.model.model or "").strip()
    base_url = (config.model.base_url or "").strip()
    api_key = resolve_model_api_key(config)
    if not model or not base_url:
        raise ExploreConfigurationError("模型未配置：请设置 [model].model 与 base_url")
    if not api_key:
        raise ExploreConfigurationError(
            f"模型密钥缺失：请设置环境变量 {config.model.api_key_env} 或写入 keyring"
        )
    try:
        from browser_use.llm import ChatOpenAI
    except ImportError as exc:
        raise ExploreConfigurationError(
            "browser-use 未安装：请使用 `uv run --group runner ...` 或 runner 镜像启动"
        ) from exc
    return ChatOpenAI(
        model=model,
        base_url=base_url,
        api_key=api_key,
        temperature=0.0,
        max_completion_tokens=int(config.model.max_output_tokens),
        timeout=float(config.model.timeout_s),
    )


def _sanitize_shot_name(raw: str, index: int, default_ext: str = ".png") -> str:
    base = Path(raw or f"step-{index}").name
    cleaned = _SAFE_NAME.sub("-", base).strip("-.") or f"step-{index}{default_ext}"
    if not Path(cleaned).suffix:
        cleaned = f"{cleaned}{default_ext}"
    return cleaned[:120]


def _decode_shot_data(shot: ExploreScreenshot) -> tuple[bytes, str] | None:
    raw = (shot.data_base64 or "").strip()
    if raw:
        ext = ".jpg" if "jpeg" in shot.media_type.lower() else ".png"
        if raw.startswith("data:"):
            header, _, payload = raw.partition(",")
            raw = payload
            if "jpeg" in header.lower():
                ext = ".jpg"
        try:
            return base64.b64decode(raw, validate=False), ext
        except (binascii.Error, ValueError):
            return None
    path_raw = (shot.path or "").strip()
    if path_raw:
        path = Path(path_raw).expanduser()
        try:
            if path.is_file() and path.stat().st_size <= 20_000_000:
                return path.read_bytes(), (path.suffix.lower() or ".png")
        except OSError:
            return None
    return None


def save_explore_screenshots(result: ExploreResult, run_dir: Path) -> list[dict[str, Any]]:
    """落盘截图（base64 优先、其次路径复制），返回给 UI 用的相对文件描述。"""
    shots_dir = run_dir / "screenshots"
    saved: list[dict[str, Any]] = []
    for index, shot in enumerate(result.screenshots, start=1):
        decoded = _decode_shot_data(shot)
        if decoded is None:
            continue
        data, ext = decoded
        if not data or len(data) > 20_000_000:
            continue
        shots_dir.mkdir(parents=True, exist_ok=True)
        name = _sanitize_shot_name(shot.name, index, ext)
        if not name.lower().endswith(ext):
            name = f"{Path(name).stem}{ext}"
        target = shots_dir / name
        collision = 1
        while target.exists():
            target = shots_dir / f"{Path(name).stem}-{collision}{Path(name).suffix}"
            collision += 1
        target.write_bytes(data)
        saved.append(
            {
                "name": target.name,
                "file": f"screenshots/{target.name}",
                "step": index,
                "size_bytes": len(data),
                "media_type": shot.media_type,
            }
        )
    return saved


def summarize_explore_result(result: ExploreResult, screenshots: list[dict[str, Any]]) -> dict[str, Any]:
    """给编排阶段 / UI 的安全摘要（不含截图 base64）。"""
    return {
        "status": result.status,
        "reason": result.reason,
        "final_result": result.final_result,
        "driver": result.driver,
        "duration_ms": result.duration_ms,
        "started_at": result.started_at.isoformat() if result.started_at else None,
        "finished_at": result.finished_at.isoformat() if result.finished_at else None,
        "step_count": len(result.steps),
        "steps": [
            {
                "index": step.index,
                "action": step.action,
                "url": step.url,
                "status": step.status,
                "notes": step.notes,
            }
            for step in result.steps
        ],
        "visited_urls": list(result.visited_urls),
        "screenshots": screenshots,
        "network_count": len(result.network),
        "console_count": len(result.console),
        "plan": result.plan.model_dump(mode="json") if result.plan else None,
    }


def persist_explore_result(result: ExploreResult, run_dir: Path) -> tuple[dict[str, Any], str, Path]:
    """保存 result.json（脱敏证据，不含 base64）与截图；返回 (摘要, sha256, 结果文件路径)。"""
    run_dir.mkdir(parents=True, exist_ok=True)
    screenshots = save_explore_screenshots(result, run_dir)
    summary = summarize_explore_result(result, screenshots)
    evidence = {
        **summary,
        "network": [entry.model_dump(mode="json") for entry in result.network],
        "console": [entry.model_dump(mode="json") for entry in result.console],
        "saved_at": datetime.now(UTC).isoformat(),
    }
    raw = json.dumps(evidence, ensure_ascii=False, indent=2).encode("utf-8")
    result_path = run_dir / "result.json"
    result_path.write_bytes(raw)
    return summary, hashlib.sha256(raw).hexdigest(), result_path


async def run_browser_use_explore(
    plan: ExplorePlan,
    *,
    config: AppConfig,
    run_dir: Path,
    llm: Any | None = None,
    driver: Any | None = None,
    adapter: BrowserUseExplorerAdapter | None = None,
) -> ExploreResult:
    """执行一次真实 browser-use 探索；模型 / 依赖不可用时抛 ExploreConfigurationError。"""
    if adapter is not None:
        return await adapter.explore(plan)
    if driver is None:
        if llm is None:
            llm = build_explore_llm(config)
        try:
            from traceproof.runners.browser_use_adapter import build_browser_use_driver
        except ImportError as exc:  # pragma: no cover - runner 组未安装
            raise ExploreConfigurationError(f"browser-use 驱动不可用：{exc}") from exc
        run_dir.mkdir(parents=True, exist_ok=True)
        driver = build_browser_use_driver(
            llm=llm,
            evidence_dir=run_dir,
            headless=bool(plan.headless),
        )
    active = BrowserUseExplorerAdapter(driver=driver)
    return await active.explore(plan)


def remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


__all__ = [
    "DEFAULT_HEADLESS",
    "DEFAULT_MAX_STEPS",
    "DEFAULT_TIME_BUDGET_S",
    "ExploreConfigurationError",
    "build_explore_llm",
    "build_explore_plan",
    "default_demo_task",
    "default_task_for_target",
    "domain_allowlist_for",
    "explore_allowed_domains",
    "model_summary",
    "persist_explore_result",
    "run_browser_use_explore",
    "save_explore_screenshots",
    "summarize_explore_result",
    "validate_demo_target",
]
