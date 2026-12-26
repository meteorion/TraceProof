"""薄 Runner 执行骨架（G2-1 / `traceproof_runner.v0`）。

职责边界：
- 输入 1 个 `CaseDefinition`（一条用例版本）+ 环境 base_url；
- 在真实浏览器执行声明式步骤，采集 **原始观测**：步骤记录、文本检查点、断言 actual、
  截图、DOM 快照、Network（关键字头已过滤、响应体按上限截断）、Console、Playwright trace；
- 输出 `raw_result.json` + 证据文件目录；**不做 pass / fail 判定**（判定在控制面 G2-3）；
- 单用例墙钟超时、`--shard i/n` 分片由本模块与 CLI 提供。

输出目录布局（`out_dir`）：
`raw_result.json`、`screenshot.png`、`dom.html`、`network.json`、`console.json`、`trace.zip`。
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from traceproof_runner.browser import launch_chromium
from traceproof_runner.case import CaptureOptions, CaseAssertion, CaseDefinition, CaseStep
from traceproof_runner.redact import filter_headers, normalize_url, redact_text

RUNNER_CONTRACT = "traceproof_runner.v0"
EVIDENCE_FILES = ("screenshot.png", "dom.html", "network.json", "console.json", "trace.zip")
DEFAULT_BODY_MAX_BYTES = 256 * 1024
DEFAULT_MAX_NETWORK_ENTRIES = 300
DEFAULT_MAX_CONSOLE_ENTRIES = 500
MAX_REQUEST_BODY_BYTES = 16 * 1024
MAX_DOM_BYTES = 4 * 1024 * 1024
_DEFAULT_ASSERTION_TIMEOUT_MS = 3000
_UI_ASSERTION_KINDS = frozenset({"ui_text", "ui_state"})


@dataclass(frozen=True)
class RunnerOptions:
    """Runner 运行选项（test / 演练可覆盖时限、捕获与脱敏上限）。"""

    headless: bool = True
    channel: str | None = None
    default_timeout_s: float = 120.0
    step_timeout_ms: int = 10_000
    body_max_bytes: int = DEFAULT_BODY_MAX_BYTES
    max_network_entries: int = DEFAULT_MAX_NETWORK_ENTRIES
    max_console_entries: int = DEFAULT_MAX_CONSOLE_ENTRIES
    capture_overrides: Mapping[str, bool] = field(default_factory=dict)

    def capture_for(self, case: CaseDefinition) -> CaptureOptions:
        values = case.capture.to_dict()
        for name, override in self.capture_overrides.items():
            if name in values:
                values[name] = bool(override)
        return CaptureOptions(**values)


def resolve_capture(case: CaseDefinition, overrides: Mapping[str, bool] | None = None) -> CaptureOptions:
    return RunnerOptions(capture_overrides=dict(overrides or {})).capture_for(case)


class StepFailure(RuntimeError):
    """步骤执行失败（区别于单用例墙钟超时）。"""

    def __init__(self, step: CaseStep, message: str) -> None:
        super().__init__(message)
        self.step = step


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def _remaining_s(deadline: float) -> float:
    return max(0.001, deadline - time.monotonic())


def _short_error(exc: BaseException) -> str:
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    return f"{type(exc).__name__}: {text}"[:500]


def _step_timeout_ms(step: CaseStep, options: RunnerOptions, deadline: float) -> float:
    requested = float(step.timeout_ms) if step.timeout_ms is not None else float(options.step_timeout_ms)
    return max(1.0, min(requested, _remaining_s(deadline) * 1000.0))


# ---------------------------------------------------------------- 步骤执行


async def _perform_step(
    page: Any,
    base_url: str,
    step: CaseStep,
    options: RunnerOptions,
    deadline: float,
) -> None:
    timeout = _step_timeout_ms(step, options, deadline)
    action = step.action
    if action == "goto":
        assert step.target is not None
        url = urljoin(base_url.rstrip("/") + "/", step.target.lstrip("/"))
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    elif action == "click":
        assert step.target is not None
        await page.locator(step.target).first.click(timeout=timeout)
    elif action == "fill":
        assert step.target is not None and step.value is not None
        await page.locator(step.target).first.fill(step.value, timeout=timeout)
    elif action == "check":
        assert step.target is not None
        await page.locator(step.target).first.check(timeout=timeout)
    elif action == "uncheck":
        assert step.target is not None
        await page.locator(step.target).first.uncheck(timeout=timeout)
    elif action == "wait_selector":
        assert step.target is not None
        await page.locator(step.target).first.wait_for(state="visible", timeout=timeout)
    elif action == "wait_text":
        assert step.target is not None and step.contains is not None
        await _wait_text(page, step.target, step.contains, timeout)
    elif action == "wait_url":
        assert step.pattern is not None
        try:
            regex = re.compile(step.pattern)
        except re.error as exc:
            raise StepFailure(step, f"wait_url 正则不合法：{step.pattern!r}（{exc}）") from exc
        await page.wait_for_url(regex, timeout=timeout)
    elif action == "wait_ms":
        assert step.ms is not None
        await asyncio.sleep(float(step.ms) / 1000.0)


async def _wait_text(page: Any, selector: str, contains: str, timeout_ms: float) -> None:
    local_deadline = time.monotonic() + timeout_ms / 1000.0
    locator = page.locator(selector).first
    visible_ms = max(1.0, min(timeout_ms, 2000.0))
    await locator.wait_for(state="visible", timeout=visible_ms)
    last_text = ""
    while True:
        remaining_ms = max(1.0, (local_deadline - time.monotonic()) * 1000.0)
        last_text = await locator.inner_text(timeout=min(remaining_ms, 1000.0))
        if contains in last_text:
            return
        if time.monotonic() >= local_deadline:
            raise TimeoutError(f"wait_text 超时：{selector} 未包含 {contains!r}（当前 {last_text!r}）")
        await asyncio.sleep(0.05)


async def _capture_checkpoint(
    page: Any,
    step: CaseStep,
    checkpoints_out: list[dict[str, Any]],
) -> None:
    selector = step.selector or "body"
    record: dict[str, Any] = {
        "key": step.key,
        "name": step.name,
        "selector": selector,
        "text": None,
        "url": None,
        "error": None,
    }
    try:
        record["url"] = normalize_url(page.url)
        text = await page.locator(selector).first.inner_text(timeout=3000)
        masked, _ = redact_text(" ".join(text.split()))
        record["text"] = (masked or "")[:2000]
    except Exception as exc:  # noqa: BLE001 - 检查点是观测，不中断用例
        record["error"] = _short_error(exc)
    checkpoints_out.append(record)


async def _run_steps(
    page: Any,
    base_url: str,
    case: CaseDefinition,
    options: RunnerOptions,
    capture: CaptureOptions,
    deadline: float,
    steps_out: list[dict[str, Any]],
    checkpoints_out: list[dict[str, Any]],
    assertions_out: list[dict[str, Any]],
    resolved_keys: set[str],
) -> None:
    bound = {
        step.key: [
            item for item in case.assertions if item.step_key == step.key and item.kind in _UI_ASSERTION_KINDS
        ]
        for step in case.steps
    }
    for step in case.steps:
        step_started = time.perf_counter()
        record: dict[str, Any] = {
            "key": step.key,
            "action": step.action,
            "status": "done",
            "duration_ms": 0.0,
            "error": None,
        }
        try:
            if step.action == "checkpoint":
                await _capture_checkpoint(page, step, checkpoints_out)
                record["duration_ms"] = _elapsed_ms(step_started)
                steps_out.append(record)
                continue
            await _perform_step(page, base_url, step, options, deadline)
            record["duration_ms"] = _elapsed_ms(step_started)
            steps_out.append(record)
            # 绑定到该步骤的 UI 断言立即解析（后续步骤可能跳转到别的页面）
            for assertion in bound.get(step.key, ()):
                if assertion.key in resolved_keys:
                    continue
                assertions_out.append(await _resolve_one_assertion(page, assertion, capture, []))
                resolved_keys.add(assertion.key)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 步骤失败统一转 StepFailure
            record["status"] = "failed"
            record["duration_ms"] = _elapsed_ms(step_started)
            record["error"] = _short_error(exc)
            steps_out.append(record)
            raise StepFailure(step, _short_error(exc)) from exc


# ---------------------------------------------------------------- Network / Console 采集


async def _headers_of(target: Any) -> dict[str, Any]:
    try:
        return dict(await target.all_headers())
    except Exception:  # noqa: BLE001 - 回退到基础 headers
        try:
            return dict(target.headers)
        except Exception:  # noqa: BLE001
            return {}


def _content_length(headers: Mapping[str, Any]) -> int | None:
    for key, value in headers.items():
        if key.lower() == "content-length":
            try:
                return int(str(value))
            except ValueError:
                return None
    return None


async def _prefetch_response(resp: Any, limit: int, seq: int, sink: list[dict[str, Any]]) -> None:
    """在 response 事件当下读取响应体（避免后续页面跳转导致 body 不可用）。"""
    snapshot: dict[str, Any] = {"kind": "response", "seq": seq}
    try:
        request = resp.request
        snapshot["method"] = request.method
        snapshot["url"] = resp.url
        snapshot["resource_type"] = request.resource_type
        snapshot["status"] = resp.status
        snapshot["req_headers"] = await _headers_of(request)
        snapshot["resp_headers"] = await _headers_of(resp)
        try:
            post_data = request.post_data
        except Exception:  # noqa: BLE001
            post_data = None
        snapshot["req_body_raw"] = post_data if isinstance(post_data, str) else None
        content_type = ""
        for key, value in snapshot["resp_headers"].items():
            if key.lower() == "content-type":
                content_type = str(value)
                break
        snapshot["content_type"] = content_type
        snapshot["body_text"] = None
        snapshot["truncated"] = False
        snapshot["body_bytes"] = None
        textish = any(token in content_type.lower() for token in ("json", "text"))
        if request.resource_type in ("xhr", "fetch") and textish:
            declared = _content_length(snapshot["resp_headers"])
            if declared is not None and declared > limit:
                snapshot["truncated"] = True
                snapshot["body_bytes"] = declared
            else:
                try:
                    raw = await resp.body()
                except Exception:  # noqa: BLE001 - 重定向 / 无响应体
                    raw = None
                if raw is not None:
                    snapshot["body_bytes"] = len(raw)
                    if len(raw) > limit:
                        snapshot["truncated"] = True
                        raw = raw[:limit]
                    snapshot["body_text"] = raw.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 - 单条采集失败不拖垮用例
        snapshot["prefetch_error"] = _short_error(exc)
    sink.append(snapshot)


async def _prefetch_failure(request: Any, seq: int, sink: list[dict[str, Any]]) -> None:
    snapshot: dict[str, Any] = {"kind": "failure", "seq": seq}
    try:
        snapshot["method"] = request.method
        snapshot["url"] = request.url
        snapshot["resource_type"] = request.resource_type
        snapshot["req_headers"] = await _headers_of(request)
        try:
            post_data = request.post_data
        except Exception:  # noqa: BLE001
            post_data = None
        snapshot["req_body_raw"] = post_data if isinstance(post_data, str) else None
        try:
            snapshot["failure"] = request.failure or ""
        except Exception:  # noqa: BLE001
            snapshot["failure"] = ""
    except Exception as exc:  # noqa: BLE001
        snapshot["prefetch_error"] = _short_error(exc)
        snapshot.setdefault("method", "?")
        snapshot.setdefault("url", "?")
        snapshot.setdefault("resource_type", "?")
        snapshot.setdefault("failure", "capture_error")
    sink.append(snapshot)


async def _snapshot_via_route(
    request: Any, api_resp: Any, *, seq: int, limit: int, sink: list[dict[str, Any]]
) -> None:
    """route.fetch 拿到完整响应后立即采集（绕过页面跳转导致 response.body 不可用的问题）。"""
    snapshot: dict[str, Any] = {"kind": "response", "seq": seq}
    try:
        snapshot["method"] = request.method
        snapshot["url"] = request.url
        snapshot["resource_type"] = request.resource_type
        snapshot["status"] = api_resp.status
        snapshot["req_headers"] = await _headers_of(request)
        snapshot["resp_headers"] = dict(api_resp.headers)
        try:
            post_data = request.post_data
        except Exception:  # noqa: BLE001
            post_data = None
        snapshot["req_body_raw"] = post_data if isinstance(post_data, str) else None
        content_type = ""
        for key, value in snapshot["resp_headers"].items():
            if key.lower() == "content-type":
                content_type = str(value)
                break
        snapshot["content_type"] = content_type
        snapshot["body_text"] = None
        snapshot["truncated"] = False
        snapshot["body_bytes"] = None
        declared = _content_length(snapshot["resp_headers"])
        if declared is not None and declared > limit:
            snapshot["truncated"] = True
            snapshot["body_bytes"] = declared
        else:
            try:
                raw = await api_resp.body()
            except Exception:  # noqa: BLE001
                raw = None
            if raw is not None:
                snapshot["body_bytes"] = len(raw)
                if len(raw) > limit:
                    snapshot["truncated"] = True
                    raw = raw[:limit]
                snapshot["body_text"] = raw.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        snapshot["prefetch_error"] = _short_error(exc)
    sink.append(snapshot)


def _collect_network(
    prefetched: list[dict[str, Any]], options: RunnerOptions
) -> tuple[list[dict[str, Any]], bool]:
    """把预取快照归一化为可落盘条目（关键字头过滤、脱敏、响应体上限）。"""
    limit = max(1, int(options.body_max_bytes))
    entries: list[dict[str, Any]] = []
    redacted_any = False
    for snapshot in sorted(prefetched, key=lambda item: int(item.get("seq", 0))):
        seq = int(snapshot.get("seq", 0))
        kind = snapshot.get("kind")
        if kind == "failure":
            req_headers, req_changed = filter_headers(snapshot.get("req_headers") or {})
            redacted_any = redacted_any or req_changed
            req_body: str | None = None
            raw_post = snapshot.get("req_body_raw")
            if isinstance(raw_post, str) and raw_post:
                req_body, body_changed = redact_text(raw_post[:MAX_REQUEST_BODY_BYTES])
                redacted_any = redacted_any or bool(body_changed)
            url = normalize_url(str(snapshot.get("url", "?")))
            failure_text, failure_changed = redact_text(str(snapshot.get("failure") or ""))
            redacted_any = redacted_any or bool(failure_changed)
            entries.append(
                {
                    "seq": seq,
                    "method": snapshot.get("method", "?"),
                    "url": url,
                    "path": urlsplit(url).path,
                    "resource_type": snapshot.get("resource_type", "?"),
                    "status": None,
                    "request": {"headers": req_headers, "body": req_body},
                    "response": None,
                    "failure": failure_text,
                }
            )
            continue
        req_headers, req_changed = filter_headers(snapshot.get("req_headers") or {})
        resp_headers, resp_changed = filter_headers(snapshot.get("resp_headers") or {})
        redacted_any = redacted_any or req_changed or resp_changed
        req_body: str | None = None
        raw_post = snapshot.get("req_body_raw")
        if isinstance(raw_post, str) and raw_post:
            req_body, body_changed = redact_text(raw_post[:MAX_REQUEST_BODY_BYTES])
            redacted_any = redacted_any or bool(body_changed)
        body_text: str | None = None
        raw_body = snapshot.get("body_text")
        if isinstance(raw_body, str):
            body_text, body_changed = redact_text(raw_body)
            redacted_any = redacted_any or bool(body_changed)
        url = normalize_url(str(snapshot.get("url", "?")))
        prefetch_error = snapshot.get("prefetch_error")
        entries.append(
            {
                "seq": seq,
                "method": snapshot.get("method", "?"),
                "url": url,
                "path": urlsplit(url).path,
                "resource_type": snapshot.get("resource_type", "?"),
                "status": snapshot.get("status"),
                "request": {"headers": req_headers, "body": req_body},
                "response": {
                    "status": snapshot.get("status"),
                    "headers": resp_headers,
                    "content_type": snapshot.get("content_type", ""),
                    "body": body_text,
                    "body_bytes": snapshot.get("body_bytes"),
                    "truncated": bool(snapshot.get("truncated")),
                    "error": prefetch_error,
                },
                "failure": None,
            }
        )
    _ = limit
    return entries, redacted_any


# ---------------------------------------------------------------- 断言 actual 解析


def _find_network_entry(entries: list[dict[str, Any]], target: str) -> tuple[dict[str, Any] | None, str, str]:
    parts = target.strip().split(None, 1)
    method = parts[0].upper()
    path = parts[1].strip() if len(parts) > 1 else "/"
    matches = [
        entry
        for entry in entries
        if str(entry.get("method", "")).upper() == method and str(entry.get("path", "")) == path
    ]
    if not matches:
        return None, method, path
    return matches[-1], method, path


def _walk_path(value: Any, dotted: str) -> tuple[bool, Any]:
    current = value
    for part in dotted.split("."):
        if part == "":
            continue
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list):
            try:
                index = int(part)
            except ValueError:
                return False, None
            if not 0 <= index < len(current):
                return False, None
            current = current[index]
        else:
            return False, None
    return True, current


def _network_actual(entry: dict[str, Any], extract: str | None) -> tuple[bool, Any]:
    spec = (extract or "status").strip()
    if spec == "status":
        return True, entry.get("status")
    parts = spec.split(".", 1)
    root = parts[0]
    if len(parts) == 1:
        section = entry.get(root)
        if section is None:
            return False, None
        return True, section
    section_name, field_name = root, parts[1]
    section = entry.get(section_name)
    if not isinstance(section, dict):
        return False, None
    if field_name == "body":
        return True, section.get("body")
    headers = section.get("headers") or {}
    for key, value in headers.items():
        if key.lower() == field_name.lower():
            return True, value
    return False, None


def _api_json_actual(entry: dict[str, Any], extract: str | None) -> tuple[bool, Any, str | None]:
    response = entry.get("response") or {}
    body = response.get("body")
    if body is None:
        if response.get("truncated"):
            return False, None, "响应体超过上限已截断，无法解析 JSON"
        return False, None, "未捕获到响应体"
    try:
        parsed = json.loads(body) if isinstance(body, str) else body
    except json.JSONDecodeError as exc:
        return False, None, f"响应体不是合法 JSON：{exc}"
    path = (extract or "body").strip()
    if path.startswith("body."):
        path = path[len("body.") :]
    elif path == "body":
        return True, parsed, None
    found, value = _walk_path(parsed, path)
    if not found:
        return False, None, f"响应 JSON 中不存在字段 {path}"
    return True, value, None


async def _resolve_one_assertion(
    page: Any,
    assertion: CaseAssertion,
    capture: CaptureOptions,
    network_entries: list[dict[str, Any]],
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "key": assertion.key,
        "kind": assertion.kind,
        "target": assertion.target,
        "step_key": assertion.step_key,
        "comparator": assertion.comparator,
        "expected": assertion.expected,
        "extract": assertion.extract,
        "probe": assertion.probe,
        "actual": None,
        "resolution": "resolved",
        "resolution_detail": None,
    }
    timeout = float(assertion.timeout_ms or _DEFAULT_ASSERTION_TIMEOUT_MS)
    if assertion.kind == "ui_text":
        try:
            locator = page.locator(assertion.target).first
            await locator.wait_for(state="visible", timeout=timeout)
            text = await locator.inner_text(timeout=timeout)
            record["actual"] = text.strip()
            record["resolution"] = "resolved"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            record["actual"] = None
            record["resolution"] = "target_not_found"
            record["resolution_detail"] = _short_error(exc)
        return record
    if assertion.kind == "ui_state":
        try:
            locator = page.locator(assertion.target).first
            probe = assertion.probe
            if probe == "visible":
                actual = await locator.is_visible()
            elif probe == "hidden":
                actual = not await locator.is_visible()
            elif probe == "enabled":
                actual = await locator.is_enabled()
            elif probe == "disabled":
                actual = not await locator.is_enabled()
            else:  # checked
                actual = await locator.is_checked()
            record["actual"] = bool(actual)
            record["resolution"] = "resolved"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            record["actual"] = None
            record["resolution"] = "target_not_found"
            record["resolution_detail"] = _short_error(exc)
        return record
    if assertion.kind in ("network", "api_json"):
        if not capture.network:
            record["actual"] = None
            record["resolution"] = "missing_evidence"
            record["resolution_detail"] = "Network 抓包已关闭（无 network 证据）"
            return record
        entry, method, path = _find_network_entry(network_entries, assertion.target)
        if entry is None:
            record["actual"] = None
            record["resolution"] = "entry_not_found"
            record["resolution_detail"] = f"未捕获到匹配请求 {method} {path}"
            return record
        if assertion.kind == "network":
            found, value = _network_actual(entry, assertion.extract or "status")
            if not found:
                record["actual"] = None
                record["resolution"] = "extract_missing"
                record["resolution_detail"] = f"抓包条目缺少字段 {assertion.extract}"
            else:
                record["actual"] = value
                record["resolution"] = "resolved"
            return record
        found, value, detail = _api_json_actual(entry, assertion.extract or "body")
        if not found:
            record["actual"] = None
            record["resolution"] = "extract_missing"
            record["resolution_detail"] = detail
        else:
            record["actual"] = value
            record["resolution"] = "resolved"
        return record
    record["actual"] = None
    record["resolution"] = "unsupported_kind"
    record["resolution_detail"] = f"Runner 不支持断言类型 {assertion.kind}"
    return record


async def _resolve_remaining_assertions(
    page: Any,
    case: CaseDefinition,
    capture: CaptureOptions,
    network_entries: list[dict[str, Any]],
    assertions_out: list[dict[str, Any]],
    resolved_keys: set[str],
) -> None:
    for assertion in case.assertions:
        if assertion.key in resolved_keys:
            continue
        assertions_out.append(await _resolve_one_assertion(page, assertion, capture, network_entries))
        resolved_keys.add(assertion.key)


# ---------------------------------------------------------------- 主入口


def _base_result(case: CaseDefinition, *, env: str, attempt: int, run_id: str | None) -> dict[str, Any]:
    return {
        "runner_contract": RUNNER_CONTRACT,
        "case_id": case.case_id,
        "case_version": case.case_version,
        "title": case.title,
        "env": env,
        "attempt": attempt,
        "run_id": run_id,
        "base_url": "",
        "started_at": _utc_now(),
        "finished_at": None,
        "duration_ms": 0.0,
        "timeout_s": None,
        "status": "error",
        "error": None,
        "capture": {},
        "steps": [],
        "checkpoints": [],
        "assertions": [],
        "network_summary": {"captured": 0, "failed": 0, "redacted": False},
        "console_count": 0,
        "evidence_files": {name: None for name in ("screenshot", "dom", "network", "console", "trace")},
    }


def _classify_error(
    exc: BaseException,
    *,
    snapshots: list[dict[str, Any]],
    elapsed_s: float,
    timeout_s: float,
) -> tuple[str, dict[str, str]]:
    """把执行异常映射为 Runner 状态：blocked（环境 / 登录）或 error（脚本 / 超时）。"""
    if isinstance(exc, StepFailure):
        step = exc.step
        for snap in snapshots:
            with contextlib.suppress(Exception):
                path = urlsplit(str(snap.get("url", ""))).path
                status = snap.get("status")
                if path == "/api/login" and isinstance(status, int) and status >= 400:
                    return "blocked", {
                        "code": "login_failed",
                        "message": f"登录失败（POST /api/login → HTTP {status}）：{exc}",
                        "kind": "blocked",
                    }
        if step.action == "goto" and any(
            token in str(exc) for token in ("ERR_CONNECTION_REFUSED", "ERR_NAME_NOT_RESOLVED", "net::ERR")
        ):
            return "blocked", {
                "code": "env_unreachable",
                "message": f"环境不可达：{exc}",
                "kind": "blocked",
            }
        if elapsed_s >= timeout_s - 0.05:
            return "error", {
                "code": "case_timeout",
                "message": f"单用例超时（{timeout_s:g}s）：{exc}",
                "kind": "timeout",
            }
        return "error", {
            "code": "step_failed",
            "message": f"步骤 {step.key}（{step.action}）失败：{exc}",
            "kind": "error",
        }
    if isinstance(exc, TimeoutError):
        return "error", {
            "code": "case_timeout",
            "message": f"单用例超时（{timeout_s:g}s）",
            "kind": "timeout",
        }
    return "error", {"code": "script_error", "message": _short_error(exc), "kind": "error"}


async def _drain_tasks(tasks: list[asyncio.Task[None]]) -> None:
    if not tasks:
        return
    with contextlib.suppress(Exception):
        async with asyncio.timeout(6):
            await asyncio.gather(*tasks, return_exceptions=True)


async def run_case(
    case: CaseDefinition,
    *,
    base_url: str,
    out_dir: str | Path,
    env: str = "demo",
    options: RunnerOptions | None = None,
    attempt: int = 1,
    run_id: str | None = None,
    browser: Any | None = None,
) -> dict[str, Any]:
    """执行单个用例版本，写出证据文件与 `raw_result.json`，返回结果字典（不抛用例失败）。"""
    options = options or RunnerOptions()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    capture = options.capture_for(case)
    timeout_s = float(case.timeout_s or options.default_timeout_s)
    result = _base_result(case, env=env, attempt=attempt, run_id=run_id)
    result["base_url"] = base_url.rstrip("/")
    result["timeout_s"] = timeout_s
    result["capture"] = capture.to_dict()
    started = time.perf_counter()

    own_stack = contextlib.AsyncExitStack()
    active_browser = browser
    own_browser: Any = None
    try:
        if active_browser is None:
            try:
                from playwright.async_api import async_playwright
            except Exception as exc:  # noqa: BLE001 - 缺 playwright 归为环境 blocked
                result["error"] = {
                    "code": "browser_unavailable",
                    "message": f"Playwright 不可用：{_short_error(exc)}",
                    "kind": "blocked",
                }
                result["status"] = "blocked"
                return _finish(result, out, started)
            pw = await own_stack.enter_async_context(async_playwright())
            try:
                active_browser = await launch_chromium(pw, headless=options.headless, channel=options.channel)
            except Exception as exc:  # noqa: BLE001
                result["error"] = {
                    "code": "browser_unavailable",
                    "message": _short_error(exc),
                    "kind": "blocked",
                }
                result["status"] = "blocked"
                return _finish(result, out, started)
            own_browser = active_browser

        deadline = time.monotonic() + timeout_s
        context = await active_browser.new_context(viewport={"width": 1280, "height": 900})
        page = await context.new_page()
        responses: list[Any] = []
        failed_requests: list[Any] = []
        prefetched: list[dict[str, Any]] = []
        capture_tasks: list[asyncio.Task[None]] = []
        seq_counter = itertools.count(1)
        console_entries: list[dict[str, Any]] = []
        console_limit_hit = False
        trace_started = False

        if capture.console:

            def _on_console(msg: Any) -> None:
                nonlocal console_limit_hit
                if len(console_entries) >= options.max_console_entries:
                    console_limit_hit = True
                    return
                text, _ = redact_text(str(msg.text))
                console_entries.append({"seq": len(console_entries) + 1, "type": msg.type, "text": text})

            def _on_pageerror(err: Any) -> None:
                nonlocal console_limit_hit
                if len(console_entries) >= options.max_console_entries:
                    console_limit_hit = True
                    return
                text, _ = redact_text(str(err))
                console_entries.append({"seq": len(console_entries) + 1, "type": "pageerror", "text": text})

            page.on("console", _on_console)
            page.on("pageerror", _on_pageerror)

        if capture.network:
            body_limit = max(1, int(options.body_max_bytes))

            async def _handle_route(route: Any) -> None:
                request = route.request
                try:
                    resource_type = request.resource_type
                except Exception:  # noqa: BLE001
                    resource_type = ""
                if resource_type not in ("xhr", "fetch"):
                    with contextlib.suppress(Exception):
                        await route.continue_()
                    return
                if len(responses) >= options.max_network_entries:
                    with contextlib.suppress(Exception):
                        await route.continue_()
                    return
                seq = next(seq_counter)
                try:
                    remaining_ms = max(1000.0, (deadline - time.monotonic()) * 1000.0)
                    api_resp = await route.fetch(timeout=min(15000.0, remaining_ms))
                    await _snapshot_via_route(request, api_resp, seq=seq, limit=body_limit, sink=prefetched)
                    await route.fulfill(response=api_resp)
                except Exception as exc:  # noqa: BLE001 - 请求失败 / 取体失败按失败抓包记录
                    prefetched.append(
                        {
                            "kind": "failure",
                            "seq": seq,
                            "method": request.method,
                            "url": request.url,
                            "resource_type": resource_type,
                            "req_headers": {},
                            "req_body_raw": None,
                            "failure": _short_error(exc),
                        }
                    )
                    with contextlib.suppress(Exception):
                        await route.abort()

            def _on_response(resp: Any) -> None:
                try:
                    resource_type = resp.request.resource_type
                except Exception:  # noqa: BLE001
                    resource_type = ""
                if resource_type in ("xhr", "fetch"):
                    return  # 已由 route 拦截采集（含响应体）
                if len(responses) >= options.max_network_entries:
                    return
                responses.append(resp)
                seq = next(seq_counter)
                task = asyncio.create_task(_prefetch_response(resp, body_limit, seq, prefetched))
                capture_tasks.append(task)

            def _on_requestfailed(request: Any) -> None:
                try:
                    resource_type = request.resource_type
                except Exception:  # noqa: BLE001
                    resource_type = ""
                if resource_type in ("xhr", "fetch"):
                    return  # route 处理器已记录
                if len(failed_requests) >= options.max_network_entries:
                    return
                failed_requests.append(request)
                seq = next(seq_counter)
                task = asyncio.create_task(_prefetch_failure(request, seq, prefetched))
                capture_tasks.append(task)

            await context.route("**/*", _handle_route)
            page.on("response", _on_response)
            page.on("requestfailed", _on_requestfailed)

        if capture.trace:
            try:
                await context.tracing.start(screenshots=True, snapshots=True, sources=False)
                trace_started = True
            except Exception:  # noqa: BLE001 - trace 是可选证据
                trace_started = False

        network_entries: list[dict[str, Any]] | None = None
        network_redacted = False
        resolved_keys: set[str] = set()
        try:
            async with asyncio.timeout(timeout_s):
                await _run_steps(
                    page,
                    base_url,
                    case,
                    options,
                    capture,
                    deadline,
                    result["steps"],
                    result["checkpoints"],
                    result["assertions"],
                    resolved_keys,
                )
                if capture.network:
                    await _drain_tasks(capture_tasks)
                    network_entries, network_redacted = _collect_network(prefetched, options)
                await _resolve_remaining_assertions(
                    page,
                    case,
                    capture,
                    network_entries or [],
                    result["assertions"],
                    resolved_keys,
                )
            result["status"] = "completed"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 用例失败转 raw_result
            status, error = _classify_error(
                exc,
                snapshots=prefetched,
                elapsed_s=time.perf_counter() - started,
                timeout_s=timeout_s,
            )
            result["status"] = status
            result["error"] = error
        finally:
            order = {assertion.key: index for index, assertion in enumerate(case.assertions)}
            result["assertions"].sort(key=lambda item: order.get(item.get("key", ""), 999))
            if capture.network and network_entries is None:
                await _drain_tasks(capture_tasks)
                network_entries, network_redacted = _collect_network(prefetched, options)
            await _capture_artifacts(
                page=page,
                context=context,
                out=out,
                capture=capture,
                network_entries=network_entries or [],
                network_redacted=network_redacted,
                console_entries=console_entries,
                console_limit_hit=console_limit_hit,
                trace_started=trace_started,
                result=result,
            )
            with contextlib.suppress(Exception):
                await context.close()
    finally:
        if own_browser is not None:
            await _close_browser(own_browser)
        await own_stack.aclose()
    return _finish(result, out, started)


async def _close_browser(browser: Any) -> None:
    with contextlib.suppress(Exception):
        await browser.close()


async def _capture_artifacts(
    *,
    page: Any,
    context: Any,
    out: Path,
    capture: CaptureOptions,
    network_entries: list[dict[str, Any]],
    network_redacted: bool,
    console_entries: list[dict[str, Any]],
    console_limit_hit: bool,
    trace_started: bool,
    result: dict[str, Any],
) -> None:
    if capture.network:
        _write_json(out / "network.json", network_entries)
        result["evidence_files"]["network"] = "network.json"
        result["network_summary"] = {
            "captured": len(network_entries),
            "failed": sum(1 for item in network_entries if item.get("failure")),
            "redacted": bool(network_redacted),
        }
    if capture.console:
        _write_json(out / "console.json", console_entries)
        result["evidence_files"]["console"] = "console.json"
        result["console_count"] = len(console_entries)
        result["console_truncated"] = bool(console_limit_hit)
    if capture.dom:
        try:
            async with asyncio.timeout(5):
                html = await page.content()
            encoded = html.encode("utf-8")
            if len(encoded) > MAX_DOM_BYTES:
                encoded = encoded[:MAX_DOM_BYTES]
            (out / "dom.html").write_bytes(encoded)
            result["evidence_files"]["dom"] = "dom.html"
        except Exception:  # noqa: BLE001 - 崩溃 / 超时后可能无法取 DOM
            pass
    if capture.screenshot:
        try:
            async with asyncio.timeout(5):
                await page.screenshot(path=str(out / "screenshot.png"), full_page=True, timeout=3000)
            if (out / "screenshot.png").is_file():
                result["evidence_files"]["screenshot"] = "screenshot.png"
        except Exception:  # noqa: BLE001
            pass
    if capture.trace and trace_started:
        try:
            async with asyncio.timeout(10):
                await context.tracing.stop(path=str(out / "trace.zip"))
            if (out / "trace.zip").is_file():
                result["evidence_files"]["trace"] = "trace.zip"
        except Exception:  # noqa: BLE001
            pass


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _finish(result: dict[str, Any], out: Path, started: float) -> dict[str, Any]:
    result["finished_at"] = _utc_now()
    result["duration_ms"] = _elapsed_ms(started)
    _write_json(out / "raw_result.json", result)
    return result


async def run_cases(
    cases: list[CaseDefinition],
    *,
    base_url: str,
    out_dir: str | Path,
    env: str = "demo",
    options: RunnerOptions | None = None,
    attempt: int = 1,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    """在一个浏览器会话内顺序执行多个用例（每个用例独立 BrowserContext）。"""
    options = options or RunnerOptions()
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    if not cases:
        return []
    results: list[dict[str, Any]] = []
    try:
        from playwright.async_api import async_playwright
    except Exception as exc:  # noqa: BLE001
        for case in cases:
            result = _base_result(case, env=env, attempt=attempt, run_id=run_id)
            result["base_url"] = base_url.rstrip("/")
            result["capture"] = options.capture_for(case).to_dict()
            result["status"] = "blocked"
            result["error"] = {
                "code": "browser_unavailable",
                "message": f"Playwright 不可用：{_short_error(exc)}",
                "kind": "blocked",
            }
            results.append(_finish(result, root / case.case_id, time.perf_counter()))
        return results
    async with async_playwright() as pw:
        browser: Any = None
        launch_error: str | None = None
        try:
            browser = await launch_chromium(pw, headless=options.headless, channel=options.channel)
        except Exception as exc:  # noqa: BLE001
            launch_error = _short_error(exc)
        try:
            for case in cases:
                case_out = root / case.case_id
                if browser is None:
                    result = _base_result(case, env=env, attempt=attempt, run_id=run_id)
                    result["base_url"] = base_url.rstrip("/")
                    result["capture"] = options.capture_for(case).to_dict()
                    result["status"] = "blocked"
                    result["error"] = {
                        "code": "browser_unavailable",
                        "message": launch_error or "无法启动 Chromium",
                        "kind": "blocked",
                    }
                    results.append(_finish(result, case_out, time.perf_counter()))
                    continue
                results.append(
                    await run_case(
                        case,
                        base_url=base_url,
                        out_dir=case_out,
                        env=env,
                        options=options,
                        attempt=attempt,
                        run_id=run_id,
                        browser=browser,
                    )
                )
        finally:
            if browser is not None:
                await _close_browser(browser)
    return results


__all__ = [
    "EVIDENCE_FILES",
    "RUNNER_CONTRACT",
    "RunnerOptions",
    "StepFailure",
    "resolve_capture",
    "run_case",
    "run_cases",
]
