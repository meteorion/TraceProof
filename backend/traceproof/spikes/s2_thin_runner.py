"""S2 spike：薄 Runner 的分片、单用例超时、结果 JSON + 证据目录。

验证执行计划 §8.3 S2 成功标准：3 条用例交给 2 个进程执行，结果与证据完整。
只实现 spike 需要的最小闭环（G2-1 会在此基础上长出正式用例模型、编译产物执行与证据契约）：
- `--shard i/n` 轮询分片，`shard_cases()` 纯函数可单测；
- 每个用例独立 BrowserContext，单用例墙钟超时（`asyncio.wait_for`）；
- 输出 `<out>/<run_id>/shard-<i>-of-<n>/raw_result.json`，用例证据在
  `cases/<case_id>/`：`trace.zip`、`final.png`、`dom.html`、`network.json`、`console.json`、`result.json`。

用例步骤是 JSON 迷你 DSL（`goto` / `click` / `fill` / `check` / `wait_selector` /
`wait_text` / `wait_url` / `wait_ms`）与断言（`contains` / `equals` / `url_contains`），
仅用于验证 Runner 机制，不是编译产物格式。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from traceproof.spikes.browser_env import launch_chromium

SCALAR_ACTIONS = ("goto", "click", "check", "wait_selector", "wait_url", "wait_ms")
DICT_ACTIONS: dict[str, tuple[str, ...]] = {
    "fill": ("selector", "value"),
    "wait_text": ("selector", "contains"),
}
RULES = set(SCALAR_ACTIONS) | set(DICT_ACTIONS)
ALLOWED_KEYS = {"key", "timeout_ms"} | RULES


class ManifestError(ValueError):
    """清单 / 分片参数不合法。"""


class StepWaitError(RuntimeError):
    """步骤等待条件未满足（区别于单用例墙钟超时）。"""


class CaseDeadlineExceeded(RuntimeError):
    """单用例墙钟预算用完（区别于步骤自身超时）。"""


def parse_shard(spec: str) -> tuple[int, int]:
    """解析 `i/n`（0 起始），不合法抛 ManifestError。"""
    match = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", spec or "")
    if not match:
        raise ManifestError(f"--shard 需要 i/n 形式（如 0/2），收到：{spec!r}")
    index, total = int(match.group(1)), int(match.group(2))
    if total < 1:
        raise ManifestError(f"分片总数必须 ≥ 1，收到：{spec!r}")
    if not 0 <= index < total:
        raise ManifestError(f"分片序号需满足 0 ≤ i < n，收到：{spec!r}")
    return index, total


def shard_cases(cases: list[Any], index: int, total: int) -> list[Any]:
    """轮询分片：第 i 个分片拿到 cases[i::total]（分片数变化时分布稳定）。"""
    if total < 1:
        raise ManifestError("分片总数必须 ≥ 1")
    if not 0 <= index < total:
        raise ManifestError(f"分片序号需满足 0 ≤ i < n，收到 {index}/{total}")
    return list(cases[index::total])


def _validate_case(raw: Any, position: int) -> dict[str, Any]:
    where = f"cases[{position}]"
    if not isinstance(raw, dict):
        raise ManifestError(f"{where} 必须是对象")
    case_id = raw.get("case_id")
    if not isinstance(case_id, str) or not case_id.strip():
        raise ManifestError(f"{where}.case_id 必须是非空字符串")
    steps = raw.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ManifestError(f"{where}（{case_id}）steps 必须是非空数组")
    for step_pos, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ManifestError(f"{where}.steps[{step_pos}] 必须是对象")
        rules = [name for name in RULES if name in step]
        if len(rules) != 1:
            raise ManifestError(f"{where}.steps[{step_pos}] 需要且只能包含一个动作键：{sorted(RULES)}")
        action = rules[0]
        unknown = sorted(set(step) - ALLOWED_KEYS)
        if unknown:
            raise ManifestError(f"{where}.steps[{step_pos}] 未知字段：{unknown}")
        if action in DICT_ACTIONS:
            payload = step[action]
            if not isinstance(payload, dict):
                raise ManifestError(f"{where}.steps[{step_pos}] 动作 {action} 的值必须是对象")
            missing = [field for field in DICT_ACTIONS[action] if field not in payload]
            if missing:
                raise ManifestError(f"{where}.steps[{step_pos}] 动作 {action} 缺少字段：{missing}")
            extra = sorted(set(payload) - set(DICT_ACTIONS[action]))
            if extra:
                raise ManifestError(f"{where}.steps[{step_pos}] 动作 {action} 含未知字段：{extra}")
        elif action != "wait_ms" and not isinstance(step[action], str):
            raise ManifestError(f"{where}.steps[{step_pos}] 动作 {action} 的值必须是字符串")
        elif action == "wait_ms" and (
            isinstance(step[action], bool) or not isinstance(step[action], (int, float)) or step[action] < 0
        ):
            raise ManifestError(f"{where}.steps[{step_pos}] wait_ms 必须是非负数字")
    asserts = raw.get("asserts", [])
    if not isinstance(asserts, list):
        raise ManifestError(f"{where}.asserts 必须是数组")
    timeout = raw.get("timeout_s", 0)
    if timeout and (not isinstance(timeout, (int, float)) or timeout <= 0):
        raise ManifestError(f"{where}.timeout_s 必须是正数")
    normalized = dict(raw)
    normalized["asserts"] = asserts
    normalized["timeout_s"] = float(timeout) if timeout else 0.0
    return normalized


def load_manifest(path: Path) -> dict[str, Any]:
    """读取并校验 spike 清单。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"无法读取清单 {path}：{exc}") from exc
    if not isinstance(raw, dict):
        raise ManifestError("清单顶层必须是对象")
    run_id = raw.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        raise ManifestError("清单缺少 run_id")
    if "/" in run_id or "\\" in run_id or ".." in run_id:
        raise ManifestError(f"run_id 不能包含路径分隔符：{run_id!r}")
    cases_raw = raw.get("cases")
    if not isinstance(cases_raw, list) or not cases_raw:
        raise ManifestError("清单 cases 必须是非空数组")
    cases = [_validate_case(item, pos) for pos, item in enumerate(cases_raw)]
    seen: set[str] = set()
    for case in cases:
        if case["case_id"] in seen:
            raise ManifestError(f"case_id 重复：{case['case_id']}")
        seen.add(case["case_id"])
    base_url = raw.get("base_url") or ""
    if not isinstance(base_url, str):
        raise ManifestError("base_url 必须是字符串")
    defaults = raw.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise ManifestError("defaults 必须是对象")
    return {
        "run_id": run_id,
        "base_url": base_url.rstrip("/"),
        "defaults": {
            "timeout_s": float(defaults.get("timeout_s", 120)),
            "step_timeout_ms": int(defaults.get("step_timeout_ms", 10_000)),
        },
        "cases": cases,
    }


def _step_timeout_ms(step: dict[str, Any], default_ms: int) -> float:
    return float(step.get("timeout_ms", default_ms))


def _remaining_ms(deadline: float) -> float:
    return (deadline - time.monotonic()) * 1000.0


def _budget_timeout_ms(deadline: float, requested_ms: float) -> float:
    remaining = _remaining_ms(deadline)
    if remaining <= 0:
        raise CaseDeadlineExceeded("单用例墙钟预算已用完")
    return max(1.0, min(float(requested_ms), remaining))


async def _run_step(
    page: Any,
    base_url: str,
    step: dict[str, Any],
    default_ms: int,
    case_deadline: float,
) -> None:
    timeout = _budget_timeout_ms(case_deadline, _step_timeout_ms(step, default_ms))
    if "goto" in step:
        await page.goto(urljoin(base_url + "/", str(step["goto"]).lstrip("/")), wait_until="domcontentloaded")
    elif "click" in step:
        await page.locator(step["click"]).first.click(timeout=timeout)
    elif "fill" in step:
        payload = step["fill"]
        await page.locator(payload["selector"]).first.fill(str(payload["value"]), timeout=timeout)
    elif "check" in step:
        await page.locator(step["check"]).first.check(timeout=timeout)
    elif "wait_selector" in step:
        await page.locator(step["wait_selector"]).first.wait_for(state="visible", timeout=timeout)
    elif "wait_text" in step:
        payload = step["wait_text"]
        locator = page.locator(payload["selector"]).first
        await locator.wait_for(state="visible", timeout=timeout)
        stop_at = time.monotonic() + timeout / 1000
        expected = str(payload["contains"])
        while True:
            text = await locator.inner_text(timeout=max(1.0, _remaining_ms(stop_at)))
            if expected in text:
                return
            if time.monotonic() >= stop_at:
                if time.monotonic() >= case_deadline:
                    raise CaseDeadlineExceeded("单用例墙钟预算已用完")
                raise StepWaitError(
                    f"wait_text 超时：{payload['selector']} 未包含 {expected!r}（当前 {text!r}）"
                )
            await asyncio.sleep(0.05)
    elif "wait_url" in step:
        await page.wait_for_url(str(step["wait_url"]), timeout=timeout)
    elif "wait_ms" in step:
        wait_s = float(step["wait_ms"]) / 1000
        remaining_s = _remaining_ms(case_deadline) / 1000
        if wait_s > remaining_s:
            await asyncio.sleep(max(0.0, remaining_s))
            raise CaseDeadlineExceeded("单用例墙钟预算已用完")
        await asyncio.sleep(wait_s)


async def _evaluate_assertion(
    page: Any,
    assertion: dict[str, Any],
    default_ms: int,
    case_deadline: float,
) -> dict[str, Any]:
    timeout = _budget_timeout_ms(case_deadline, float(assertion.get("timeout_ms", default_ms)))
    key = assertion.get("key")
    try:
        if "contains" in assertion or "equals" in assertion:
            selector = assertion["selector"]
            locator = page.locator(selector).first
            await locator.wait_for(state="visible", timeout=timeout)
            actual = (await locator.inner_text(timeout=timeout)).strip()
            if "contains" in assertion:
                expected = str(assertion["contains"])
                passed = expected in actual
            else:
                expected = str(assertion["equals"])
                passed = actual == expected
            return {
                "key": key,
                "selector": selector,
                "expected": expected,
                "actual": actual,
                "passed": passed,
            }
        if "url_contains" in assertion:
            expected = str(assertion["url_contains"])
            actual_url = page.url
            return {
                "key": key,
                "url_contains": expected,
                "actual": actual_url,
                "passed": expected in actual_url,
            }
        return {"key": key, "passed": False, "error": f"不支持的断言：{sorted(assertion)}"}
    except CaseDeadlineExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 - 断言异常记为该断言失败
        return {"key": key, "passed": False, "error": f"{type(exc).__name__}: {exc}"}


async def _run_case_body(
    page: Any,
    base_url: str,
    case: dict[str, Any],
    default_step_ms: int,
    case_deadline: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    observed: list[dict[str, Any]] = []
    for step in case["steps"]:
        await _run_step(page, base_url, step, default_step_ms, case_deadline)
        if step.get("key"):
            observed.append({"key": step["key"], "done": True})
    if not case["asserts"]:
        return observed, []
    results = [
        await _evaluate_assertion(page, assertion, default_step_ms, case_deadline)
        for assertion in case["asserts"]
    ]
    return observed, results


async def run_case(
    browser: Any,
    base_url: str,
    case: dict[str, Any],
    *,
    default_timeout_s: float,
    default_step_ms: int,
    evidence_dir: Path,
) -> dict[str, Any]:
    """执行单个用例，落盘证据并返回结果字典。异常不向外抛（记 error / timeout）。"""
    case_id = case["case_id"]
    evidence_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    timeout_s = case["timeout_s"] or default_timeout_s
    console_entries: list[dict[str, Any]] = []
    network_entries: list[dict[str, Any]] = []
    assertions: list[dict[str, Any]] = []
    observed: list[dict[str, Any]] = []
    status = "error"
    error_text: str | None = None

    context = await browser.new_context(viewport={"width": 1280, "height": 900})
    page = await context.new_page()
    page.on(
        "console",
        lambda msg: console_entries.append({"type": msg.type, "text": msg.text}),
    )
    page.on("pageerror", lambda err: console_entries.append({"type": "pageerror", "text": str(err)}))
    page.on(
        "response",
        lambda resp: network_entries.append(
            {
                "method": resp.request.method,
                "url": resp.url,
                "status": resp.status,
                "resource_type": resp.request.resource_type,
            }
        ),
    )
    page.on(
        "requestfailed",
        lambda req: network_entries.append(
            {
                "method": req.method,
                "url": req.url,
                "status": None,
                "resource_type": req.resource_type,
                "failure": (req.failure or ""),
            }
        ),
    )
    trace_path = evidence_dir / "trace.zip"
    await context.tracing.start(screenshots=True, snapshots=True, sources=False)
    case_deadline = time.monotonic() + timeout_s
    try:
        observed, assertions = await _run_case_body(page, base_url, case, default_step_ms, case_deadline)
        status = "pass" if all(item.get("passed") for item in assertions) else "fail"
        if status == "fail":
            failed = [item for item in assertions if not item.get("passed")]
            error_text = f"断言未通过：{json.dumps(failed, ensure_ascii=False)[:500]}"
    except CaseDeadlineExceeded:
        status = "timeout"
        error_text = f"单用例超时（{timeout_s:g}s）"
    except Exception as exc:  # noqa: BLE001 - 用例异常转结果
        if time.monotonic() >= case_deadline:
            # 步骤自身的 Playwright 超时被剩余预算截断 → 归为单用例超时
            status = "timeout"
            error_text = f"单用例超时（{timeout_s:g}s）"
        else:
            status = "error"
            error_text = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            await page.screenshot(path=str(evidence_dir / "final.png"), full_page=True, timeout=5000)
        except Exception:  # noqa: BLE001 - 超时 / 崩溃后可能无法截图
            pass
        try:
            (evidence_dir / "dom.html").write_text(await page.content(), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        try:
            await context.tracing.stop(path=str(trace_path))
        except Exception:  # noqa: BLE001
            pass
        (evidence_dir / "network.json").write_text(
            json.dumps(network_entries, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (evidence_dir / "console.json").write_text(
            json.dumps(console_entries, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        await context.close()

    duration_ms = round((time.perf_counter() - started) * 1000, 1)
    evidence = [
        {"kind": kind, "path": str(evidence_dir / name), "bytes": (evidence_dir / name).stat().st_size}
        for kind, name in (
            ("trace", "trace.zip"),
            ("screenshot", "final.png"),
            ("dom", "dom.html"),
            ("network", "network.json"),
            ("console", "console.json"),
        )
        if (evidence_dir / name).is_file()
    ]
    result = {
        "case_id": case_id,
        "title": case.get("title", ""),
        "status": status,
        "duration_ms": duration_ms,
        "timeout_s": timeout_s,
        "assertions": assertions,
        "observed_steps": observed,
        "evidence": evidence,
        "evidence_dir": str(evidence_dir),
        "error": error_text,
    }
    (evidence_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result


async def run_shard(
    manifest: dict[str, Any],
    shard_index: int,
    shard_total: int,
    out_dir: Path,
    *,
    base_url: str | None = None,
    channel: str | None = None,
) -> dict[str, Any]:
    """在独立浏览器内顺序执行一个分片，写出 `raw_result.json` 并返回结果。"""
    selected = shard_cases(manifest["cases"], shard_index, shard_total)
    shard_name = f"shard-{shard_index}-of-{shard_total}"
    shard_dir = out_dir / manifest["run_id"] / shard_name
    shard_dir.mkdir(parents=True, exist_ok=True)
    target_base = (base_url or manifest["base_url"]).rstrip("/")
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    results: list[dict[str, Any]] = []
    launch_error: str | None = None
    if selected:
        try:
            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                browser = await launch_chromium(pw, headless=True, channel=channel)
                try:
                    for case in selected:
                        result = await run_case(
                            browser,
                            target_base,
                            case,
                            default_timeout_s=manifest["defaults"]["timeout_s"],
                            default_step_ms=manifest["defaults"]["step_timeout_ms"],
                            evidence_dir=shard_dir / "cases" / case["case_id"],
                        )
                        results.append(result)
                finally:
                    await browser.close()
        except Exception as exc:  # noqa: BLE001 - Playwright 缺失 / 启动失败统一记为 launch_error
            launch_error = f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}"
    if launch_error is not None:
        for case in selected:
            results.append(
                {
                    "case_id": case["case_id"],
                    "title": case.get("title", ""),
                    "status": "error",
                    "duration_ms": 0.0,
                    "timeout_s": case["timeout_s"] or manifest["defaults"]["timeout_s"],
                    "assertions": [],
                    "observed_steps": [],
                    "evidence": [],
                    "evidence_dir": str(shard_dir / "cases" / case["case_id"]),
                    "error": launch_error,
                }
            )
    counts = {name: 0 for name in ("pass", "fail", "timeout", "error")}
    for item in results:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    payload = {
        "run_id": manifest["run_id"],
        "shard": {"index": shard_index, "total": shard_total, "name": shard_name},
        "base_url": target_base,
        "started_at": started_at,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "counts": counts,
        "cases": results,
    }
    (shard_dir / "raw_result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return payload


def merge_shard_results(out_dir: Path, run_id: str) -> dict[str, Any]:
    """合并一个 run 的全部分片结果，校验分片不重叠、用例不重复。"""
    run_dir = out_dir / run_id
    shard_files = sorted(run_dir.glob("shard-*-of-*/raw_result.json"))
    if not shard_files:
        raise ManifestError(f"未找到任何分片结果：{run_dir}")
    seen_keys: set[tuple[int, int]] = set()
    seen_cases: dict[str, dict[str, Any]] = {}
    shards: list[dict[str, Any]] = []
    totals = {"total": 0, "pass": 0, "fail": 0, "timeout": 0, "error": 0}
    for path in shard_files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("run_id") != run_id:
            raise ManifestError(f"分片 run_id 不一致：{path}")
        shard = payload["shard"]
        key = (int(shard["index"]), int(shard["total"]))
        if key in seen_keys:
            raise ManifestError(f"分片重复：{key}")
        seen_keys.add(key)
        for case in payload["cases"]:
            if case["case_id"] in seen_cases:
                raise ManifestError(f"用例在多个分片重复出现：{case['case_id']}")
            seen_cases[case["case_id"]] = case
            totals["total"] += 1
            totals[case["status"]] = totals.get(case["status"], 0) + 1
        shards.append({"shard": shard, "counts": payload["counts"], "path": str(path)})
    totals_ok = {name: totals[name] for name in ("total", "pass", "fail", "timeout", "error")}
    return {
        "run_id": run_id,
        "shards": shards,
        "cases": list(seen_cases.values()),
        "totals": totals_ok,
    }


def _summarize(payload: dict[str, Any], result_path: Path) -> dict[str, Any]:
    return {
        "run_id": payload["run_id"],
        "shard": f"{payload['shard']['index']}/{payload['shard']['total']}",
        "cases": len(payload["cases"]),
        "counts": payload["counts"],
        "result_path": str(result_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="traceproof-spike-s2", description="S2 薄 Runner 分片执行器")
    parser.add_argument("--manifest", required=True, type=Path, help="用例清单 JSON")
    parser.add_argument("--shard", default="0/1", help="分片 i/n（默认 0/1）")
    parser.add_argument("--out", required=True, type=Path, help="结果与证据输出目录")
    parser.add_argument("--base-url", default=None, help="覆盖清单里的 base_url")
    parser.add_argument("--channel", default=None, help="Playwright 浏览器通道（默认自动兜底）")
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        index, total = parse_shard(args.shard)
    except ManifestError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 2
    payload = asyncio.run(
        run_shard(
            manifest,
            index,
            total,
            args.out,
            base_url=args.base_url,
            channel=args.channel,
        )
    )
    result_path = args.out / manifest["run_id"] / f"shard-{index}-of-{total}" / "raw_result.json"
    summary = _summarize(payload, result_path)
    print(json.dumps(summary, ensure_ascii=False))
    all_passed = all(item["status"] == "pass" for item in payload["cases"])
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
