#!/usr/bin/env python3
# ruff: noqa: E501
"""TraceProof 端到端冒烟（make e2e）：真实浏览器检查 7+ 页面路由与报告/证据主链。

前置：控制进程已启动（默认 http://127.0.0.1:8765），且已执行过 G6-1/G6-2 试点
（存在至少一个带证据包与 Verdict 的回归任务；例如 `make pilot-setup` + 试点旅程）。
脚本只读：不会提交人工确认或修改业务数据；只打开/取消确认面板。

用法（仓库根）：
    uv run --directory backend --group runner python ../scripts/e2e_smoke.py
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from typing import Any

ROUTES = ("overview", "workbench", "library", "exec", "explore", "report", "sources", "eval")


def _get_json(url: str, timeout: float = 10.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - 本机控制面
        return json.loads(response.read().decode("utf-8"))


def _find_report(base: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    tasks_payload = _get_json(f"{base}/api/tasks?limit=200")
    tasks = tasks_payload.get("tasks", []) if isinstance(tasks_payload, dict) else []
    errors: list[str] = []
    for task in tasks:
        if not isinstance(task, dict) or task.get("type") != "regression":
            continue
        task_id = str(task.get("id") or "")
        if not task_id:
            continue
        try:
            report = _get_json(f"{base}/api/tasks/{task_id}/report")
        except urllib.error.HTTPError as exc:
            errors.append(f"{task_id}: HTTP {exc.code}")
            continue
        runs = report.get("runs", []) if isinstance(report, dict) else []
        for run in runs:
            if not isinstance(run, dict):
                continue
            if run.get("evidence_pack") and run.get("verdict"):
                return task_id, report, run
        errors.append(f"{task_id}: {len(runs)} run(s), 无带证据包+Verdict 的运行")
    hint = "；".join(errors[:5]) if errors else "未找到 regression 任务"
    raise SystemExit(
        f"[e2e] 未找到可验证的报告数据（{hint}）。请先在已启动实例上执行 G6-1/G6-2 试点（make pilot-setup + 试点旅程）。"
    )


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_browser(base: str, task_id: str, run_id: str, timeout_ms: int) -> list[str]:
    from playwright.sync_api import sync_playwright

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []
    headings: list[str] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            def on_console(msg: Any) -> None:
                if msg.type != "error" or "favicon" in msg.text.lower():
                    return
                location = msg.location or {}
                if str(location.get("url", "")).endswith("/api/runs"):
                    return
                console_errors.append(msg.text)

            page.on("console", on_console)
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on(
                "response",
                # `GET /api/runs` 不在 v0.1 契约内，ExecPage 契约未接线时刻意降级 mock（见 api/exec.ts listRuns），
                # 因此只忽略这一个预期的 404；其余 4xx/5xx 仍视为失败。
                lambda response: http_errors.append(f"{response.status} {response.url}")
                if response.status >= 400
                and not (response.status == 404 and response.url.endswith("/api/runs"))
                else None,
            )

            page.goto(f"{base}/#/overview", wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_selector('nav[aria-label="主导航"] a[data-route]', timeout=timeout_ms)
            nav = page.locator('nav[aria-label="主导航"] a[data-route]')
            _assert(nav.count() >= 7, f"侧边导航路由数不足：{nav.count()}")

            for route in ROUTES:
                link = page.locator(f'nav[aria-label="主导航"] a[data-route="{route}"]')
                _assert(link.count() == 1, f"缺少主导航路由 {route}")
                link.click()
                page.wait_for_function(
                    "(r) => window.location.hash.replace(/^#\\/?/, '').split('?')[0] === r",
                    arg=route,
                    timeout=timeout_ms,
                )
                page.wait_for_load_state("networkidle", timeout=timeout_ms)
                heading = page.locator(".page-head h1, main h1").first
                heading.wait_for(state="visible", timeout=timeout_ms)
                title = heading.inner_text().strip()
                _assert(bool(title), f"路由 {route} 没有可见标题")
                headings.append(f"{route}:{title}")

            page.goto(
                f"{base}/#/report?task={task_id}&run={run_id}",
                wait_until="domcontentloaded",
                timeout=timeout_ms,
            )
            page.wait_for_selector(".evid-root", timeout=timeout_ms)
            page.get_by_text("证据包", exact=False).first.wait_for(state="visible", timeout=timeout_ms)
            _assert(page.locator("figure.shot img").count() >= 1, "报告证据包没有截图证据")
            _assert(page.locator("text=人工确认").count() >= 1, "报告页缺少人工确认区域")

            confirm = page.get_by_role("button", name="确认判定")
            confirm.wait_for(state="visible", timeout=timeout_ms)
            confirm.click()
            page.get_by_text("确认当前判定（仅追加审计记录）", exact=False).wait_for(
                state="visible", timeout=timeout_ms
            )
            page.get_by_role("button", name="取消").click()
            page.get_by_text("确认当前判定（仅追加审计记录）", exact=False).wait_for(
                state="hidden", timeout=timeout_ms
            )
            headings.append(f"report:{task_id}/{run_id}:evidence+confirm-panel")
        finally:
            browser.close()

    _assert(not page_errors, f"页面脚本异常：{page_errors[:3]}")
    _assert(not console_errors, f"浏览器 console error：{console_errors[:3]}")
    _assert(not http_errors, f"页面请求失败：{http_errors[:5]}")
    return headings


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TraceProof smoke E2E (Playwright + running control server)")
    parser.add_argument("--base-url", default="http://127.0.0.1:8765", help="运行中的控制面地址")
    parser.add_argument("--timeout-ms", type=int, default=30000, help="单步等待超时（毫秒）")
    args = parser.parse_args(list(argv) if argv is not None else None)
    base = args.base_url.rstrip("/")
    started = time.perf_counter()

    health = _get_json(f"{base}/api/health")
    _assert(health.get("status") == "ok", f"控制面健康检查失败：{health}")
    task_id, report, run = _find_report(base)
    run_id = str(run.get("run_id") or "")
    _assert(bool(run_id), "报告中的运行缺少 run_id")
    headings = _run_browser(base, task_id, run_id, args.timeout_ms)
    print(
        f"[e2e] PASS version={health.get('version')} task={task_id} run={run_id} "
        f"routes={len(headings) - 1} elapsed={time.perf_counter() - started:.2f}s",
        flush=True,
    )
    for item in headings:
        print(f"[e2e]   {item}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print(f"[e2e] FAIL {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1) from exc
