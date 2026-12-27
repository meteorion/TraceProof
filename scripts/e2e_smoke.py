#!/usr/bin/env python3
# ruff: noqa: E501
"""TraceProof 端到端冒烟（make e2e）：真实浏览器检查 7+ 页面路由、报告/证据主链与深链。

前置：控制进程已启动（默认 http://127.0.0.1:8765），且已执行过 G6-1/G6-2 试点
（存在至少一个带证据包与 Verdict 的回归任务；例如 `make pilot-setup` + 试点旅程）。
脚本只读：不会提交人工确认或修改业务数据；只打开/取消确认面板。
同时验证项目上下文过滤（tasks/runs 按项目查询）、Exec 页真实运行列表加载与
报告页 `runId` 入口别名、报告 `case` 定位深链、用例库 `journey` 筛选深链与
顶栏不显示原始 hash 路由。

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
from urllib.parse import quote

ROUTES = ("overview", "workbench", "library", "exec", "explore", "report", "sources", "eval")


def _get_json(url: str, timeout: float = 10.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - 本机控制面
        return json.loads(response.read().decode("utf-8"))


def _find_report(base: str) -> tuple[str, str, dict[str, Any], dict[str, Any]]:
    tasks_payload = _get_json(f"{base}/api/tasks?limit=200")
    tasks = tasks_payload.get("tasks", []) if isinstance(tasks_payload, dict) else []
    errors: list[str] = []
    for task in tasks:
        if not isinstance(task, dict) or task.get("type") != "regression":
            continue
        task_id = str(task.get("id") or "")
        if not task_id:
            continue
        project_id = str(task.get("project_id") or "")
        if not project_id:
            errors.append(f"{task_id}: 缺少 project_id")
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
                return task_id, project_id, report, run
        errors.append(f"{task_id}: {len(runs)} run(s), 无带证据包+Verdict 的运行")
    hint = "；".join(errors[:5]) if errors else "未找到 regression 任务"
    raise SystemExit(
        f"[e2e] 未找到可验证的报告数据（{hint}）。请先在已启动实例上执行 G6-1/G6-2 试点（make pilot-setup + 试点旅程）。"
    )


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _verify_active_project(base: str, project_id: str, task_id: str, run_id: str) -> None:
    """通过真实 API 验证项目过滤契约，供浏览器阶段断言真实数据已接线。"""
    pid = quote(project_id, safe="")
    tasks_payload = _get_json(f"{base}/api/tasks?project_id={pid}&limit=200")
    tasks = tasks_payload.get("tasks", []) if isinstance(tasks_payload, dict) else []
    _assert(
        all(isinstance(task, dict) and task.get("project_id") == project_id for task in tasks),
        f"GET /api/tasks?project_id={project_id} 返回了其他项目任务",
    )
    _assert(
        any(isinstance(task, dict) and task.get("id") == task_id for task in tasks),
        f"GET /api/tasks?project_id={project_id} 未包含目标任务 {task_id}",
    )

    runs_payload = _get_json(f"{base}/api/runs?project_id={pid}&limit=200")
    _assert(isinstance(runs_payload, dict), "GET /api/runs 未返回对象")
    runs = runs_payload.get("items", [])
    total = runs_payload.get("total")
    _assert(isinstance(runs, list), "GET /api/runs 缺少 items 数组")
    _assert(isinstance(total, int) and total >= len(runs), "GET /api/runs total 非法")
    _assert(
        any(isinstance(run, dict) and run.get("run_id") == run_id for run in runs),
        f"GET /api/runs?project_id={project_id} 未包含目标运行 {run_id}",
    )


def _run_browser(
    base: str, project_id: str, task_id: str, run_id: str, case_id: str, timeout_ms: int
) -> list[str]:
    from playwright.sync_api import sync_playwright

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []
    headings: list[str] = []
    run_list_loaded: list[str] = []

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

            def on_response(response: Any) -> None:
                if response.status >= 400:
                    http_errors.append(f"{response.status} {response.url}")
                if (
                    response.status == 200
                    and "/api/runs?" in response.url
                    and response.request.method == "GET"
                ):
                    run_list_loaded.append(response.url)

            page.on("response", on_response)

            page.goto(f"{base}/#/overview", wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_selector('nav[aria-label="主导航"] a[data-route]', timeout=timeout_ms)
            nav = page.locator('nav[aria-label="主导航"] a[data-route]')
            _assert(nav.count() >= 7, f"侧边导航路由数不足：{nav.count()}")

            # 通过项目切换器切到拥有报告数据的项目，验证项目上下文切换真实生效。
            trigger = page.locator(".tp-proj-trigger")
            trigger.wait_for(state="visible", timeout=timeout_ms)
            page.wait_for_function(
                """() => {
                    const el = document.querySelector('.tp-proj-sub-text');
                    if (!el) return false;
                    const text = el.textContent?.trim() ?? '';
                    return text.length > 0 && !text.includes('加载') && !text.includes('点击新建');
                }""",
                timeout=timeout_ms,
            )
            current = page.locator(".tp-proj-sub-text").inner_text().strip()
            if current != project_id:
                trigger.click()
                option = page.locator(f'.tp-proj-menu [data-project-id="{project_id}"]')
                option.wait_for(state="visible", timeout=timeout_ms)
                option.click()
                page.wait_for_function(
                    "(pid) => document.querySelector('.tp-proj-sub-text')?.textContent?.trim() === pid",
                    arg=project_id,
                    timeout=timeout_ms,
                )
                page.wait_for_load_state("networkidle", timeout=timeout_ms)
            _assert(
                page.locator(".tp-proj-sub-text").inner_text().strip() == project_id,
                f"项目上下文未切到目标项目 {project_id}",
            )
            headings.append(f"project:{project_id}")
            topbar_text = page.locator("header.topbar").inner_text()
            _assert("#/" not in topbar_text, f"顶栏不应显示原始 hash 路由：{topbar_text!r}")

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

            _assert(
                any(f"project_id={quote(project_id, safe='')}" in url for url in run_list_loaded),
                "Exec 页未按当前项目成功加载 GET /api/runs 真实运行列表（不允许静默降级 mock）",
            )

            page.goto(
                f"{base}/#/report?task={task_id}&runId={run_id}",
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

            # 报告 case 定位深链：只读校验高亮行与 URL 保留 case 参数。
            if case_id:
                page.goto(
                    f"{base}/#/report?task={task_id}&run={run_id}&case={quote(case_id, safe='')}",
                    wait_until="domcontentloaded",
                    timeout=timeout_ms,
                )
                page.wait_for_selector(".case-row-target", timeout=timeout_ms)
                _assert(
                    f"case={quote(case_id, safe='')}" in page.url,
                    "报告 case 深链未在 URL 保留 case 参数",
                )
                headings.append(f"report:case={case_id}")

            # 用例库 journey 筛选深链：不存在的旅程必须展示诚实空态并保留筛选标签。
            synthetic_journey = "__e2e_no_such_journey__"
            page.goto(
                f"{base}/#/library?journey={quote(synthetic_journey, safe='')}",
                wait_until="domcontentloaded",
                timeout=timeout_ms,
            )
            page.wait_for_selector(".lib-journey-filter", timeout=timeout_ms)
            _assert(
                page.locator(".lib-journey-filter b").inner_text().strip() == synthetic_journey,
                "用例库未应用 journey 深链筛选",
            )
            page.get_by_text(f"当前旅程「{synthetic_journey}」下没有对应用例", exact=False).first.wait_for(
                state="visible", timeout=timeout_ms
            )
            headings.append(f"library:journey={synthetic_journey}")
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
    task_id, project_id, report, run = _find_report(base)
    run_id = str(run.get("run_id") or "")
    _assert(bool(run_id), "报告中的运行缺少 run_id")
    case_id = next(
        (
            str(case.get("case_id"))
            for case in run.get("case_results", [])
            if isinstance(case, dict) and case.get("case_id")
        ),
        "",
    )
    _verify_active_project(base, project_id, task_id, run_id)
    headings = _run_browser(base, project_id, task_id, run_id, case_id, args.timeout_ms)
    print(
        f"[e2e] PASS version={health.get('version')} project={project_id} task={task_id} run={run_id} "
        f"routes={len(ROUTES)} checks={len(headings)} elapsed={time.perf_counter() - started:.2f}s",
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
