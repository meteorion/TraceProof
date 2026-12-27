"""T6-3 pilot driver for TraceProof MS6 G6-2.

Drives the real control-process HTTP API for the `traceproof` pilot project
(PRD-142 J1 settlement / J2 payment failure) and records reproducible
evidence for the three consecutive regression runs required by G6-2.

Usage:
  uv run --directory backend python ../examples/pilot/pilot_journeys.py decompose
  uv run --directory backend python ../examples/pilot/pilot_journeys.py prepare
  uv run --directory backend python ../examples/pilot/pilot_journeys.py regress
  uv run --directory backend python ../examples/pilot/pilot_journeys.py all
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

API = "http://127.0.0.1:8765"
DEMO_SUT = "http://127.0.0.1:8790"
PROJECT = "traceproof"
SOURCE_ID = "SRC-WE4EXZ9Y"

CASE_J1 = "TC-PILOT-J1-01"
CASE_J2 = "TC-PILOT-J2-01"


def call(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    base: str = API,
    timeout: int = 300,
    allow_error: bool = False,
) -> tuple[int, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        base + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read().decode("utf-8")
        if not allow_error:
            raise RuntimeError(f"{method} {path} -> HTTP {status}: {raw[:1200]}") from None
    payload = json.loads(raw) if raw else None
    if not allow_error and status >= 400:
        raise RuntimeError(f"{method} {path} -> HTTP {status}: {raw[:1200]}")
    return status, payload


def log(message: str) -> None:
    print(message, flush=True)


def reset_demo() -> None:
    call("POST", "/__demo/reset", {"defects": [], "faults": {"pay_fail": False}}, base=DEMO_SUT)


def ensure_tasks() -> dict[str, str]:
    _, listed = call("GET", "/api/tasks?limit=200")
    by_goal = {item.get("goal"): item for item in listed.get("tasks", [])}
    out: dict[str, str] = {}
    for key, journey in (("J1", "J1 结算"), ("J2", "J2 支付失败重试")):
        goal = f"T6-3 试点 {journey}"
        existing = by_goal.get(goal)
        if existing:
            out[key] = existing["id"]
            log(f"task {key} reuse {existing['id']}")
            continue
        _, created = call(
            "POST",
            "/api/tasks",
            {
                "type": "generate",
                "entry": "prd",
                "project_id": PROJECT,
                "env": "demo",
                "journey": journey,
                "goal": goal,
                "auto_start": False,
                "budget_usd": 0.5,
            },
        )
        out[key] = created["task_id"]
        log(f"task {key} create {created['task_id']}")
    return out


def decompose(tasks: dict[str, str]) -> None:
    for key, task_id in tasks.items():
        try:
            status, body = call(
                "POST",
                "/api/generate/decompose",
                {"task_id": task_id, "project_id": PROJECT, "source_id": SOURCE_ID},
                timeout=300,
            )
        except RuntimeError as exc:
            log(f"decompose {key} failed (real model unavailable/invalid): {exc}")
            continue
        candidates = body.get("candidates", [])
        log(f"decompose {key}: HTTP {status}, candidates={len(candidates)}")
        for cand in candidates:
            log(
                f"  {cand['id']} {cand.get('title')} ac_refs={cand.get('ac_refs')} "
                f"quote={str(cand.get('citation', {}).get('quote', ''))[:40]!r}"
            )
        points = body.get("confirmation_points", [])
        for point in points:
            if point.get("status") == "open":
                call(
                    "POST",
                    f"/api/confirmation-points/{point['id']}/resolve",
                    {"action": "adopt", "actor": "pilot", "comment": "T6-3 pilot adopt"},
                )
        log(f"  adopted {len(points)} confirmation points")


def anchor_citation(anchor: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_type": "prd",
        "source_id": SOURCE_ID,
        "section": anchor.get("section"),
        "line_start": anchor["line_start"],
        "line_end": anchor["line_end"],
        "quote": anchor["quote"],
    }


def source_anchors() -> list[dict[str, Any]]:
    _, source = call("GET", f"/api/sources/{SOURCE_ID}")
    return list(source["anchors"])


def build_specs(tasks: dict[str, str]) -> list[dict[str, Any]]:
    anchors = source_anchors()
    ac3 = next(item for item in anchors if item["line_start"] == 41)
    ac4 = next(item for item in anchors if item["line_start"] == 46)
    ac3_cit = anchor_citation(ac3)
    ac4_cit = anchor_citation(ac4)
    return [
        {
            "task_id": tasks["J1"],
            "spec": {
                "case_id": CASE_J1,
                "version": 1,
                "status": "draft",
                "title": "J1 会员使用 CUT30 券并叠加 9 折后实付 ¥169.20 且支付成功",
                "priority": "P1",
                "scenario_type": "normal",
                "authority": "L1",
                "origin": {"source_type": "prd", "source_id": SOURCE_ID, "citation": ac3_cit},
                "tags": ["pilot", "settlement", "j1"],
                "journey": "J1 结算主路径",
                "preconditions": ["买家已登录（会员 buyer 账号，默认购物车 ¥218.00）"],
                "data": {"coupon": "CUT30", "member_discount": True},
                "steps": [
                    {"key": "s0", "action": "goto", "target": "/__demo/reset", "input": {}},
                    {"key": "s1", "action": "goto", "target": "/login", "input": {}},
                    {"key": "s2", "action": "click", "target": "[data-testid='quick-buyer']", "input": {}},
                    {"key": "s3", "action": "wait_selector", "target": "[data-testid='cart-subtotal']", "input": {}},
                    {"key": "s4", "action": "click", "target": "[data-testid='go-checkout']", "input": {}},
                    {"key": "s5", "action": "wait_selector", "target": "[data-testid='payable-amount']", "input": {}},
                    {"key": "s6", "action": "click", "target": "[data-testid='coupon-chip-CUT30']", "input": {}},
                    {"key": "s7", "action": "check", "target": "[data-testid='member-discount']", "input": {}},
                    {"key": "s8", "action": "wait_text", "target": "[data-testid='member-off']", "input": {"contains": "-¥"}},
                    {"key": "s9", "action": "wait_text", "target": "[data-testid='payable-amount']", "input": {"contains": "¥169.20"}},
                    {"key": "s10", "action": "click", "target": "[data-testid='submit-order']", "input": {}},
                    {"key": "s11", "action": "wait_selector", "target": "[data-testid='order-id']", "input": {}},
                    {"key": "s12", "action": "click", "target": "[data-testid='pay-button']", "input": {}},
                    {"key": "s13", "action": "wait_selector", "target": "[data-testid='pay-success']", "input": {}},
                ],
                "assertions": [
                    {
                        "key": "a1",
                        "kind": "ui_text",
                        "target": "[data-testid='payable-amount']",
                        "step_key": "s8",
                        "comparator": "eq",
                        "expected": "¥169.20",
                        "basis": "l1_source",
                        "citation": ac3_cit,
                    },
                    {
                        "key": "a2",
                        "kind": "ui_text",
                        "target": "[data-testid='order-payable']",
                        "step_key": "s11",
                        "comparator": "eq",
                        "expected": "¥169.20",
                        "basis": "l1_source",
                        "citation": ac3_cit,
                    },
                    {
                        "key": "a3",
                        "kind": "ui_text",
                        "target": "[data-testid='order-status']",
                        "step_key": "s13",
                        "comparator": "eq",
                        "expected": "已支付",
                        "basis": "l1_source",
                        "citation": ac4_cit,
                    },
                ],
                "created_at": "2026-12-27T00:00:00Z",
                "created_by": "pilot",
            },
        },
        {
            "task_id": tasks["J2"],
            "spec": {
                "case_id": CASE_J2,
                "version": 1,
                "status": "draft",
                "title": "J2 余额不足支付失败保持待支付并可在原订单重试",
                "priority": "P1",
                "scenario_type": "exception",
                "authority": "L1",
                "origin": {"source_type": "prd", "source_id": SOURCE_ID, "citation": ac4_cit},
                "tags": ["pilot", "settlement", "j2"],
                "journey": "J2 支付失败重试 / 回滚",
                "preconditions": ["买家已登录（会员 empty 账号，余额 ¥1.00，持有有效 CUT30 券）"],
                "data": {"coupon": "CUT30", "member_discount": True, "account": "empty@demo.local"},
                "steps": [
                    {"key": "s0", "action": "goto", "target": "/__demo/reset", "input": {}},
                    {"key": "s1", "action": "goto", "target": "/login", "input": {}},
                    {"key": "s2", "action": "click", "target": "[data-testid='quick-empty']", "input": {}},
                    {"key": "s3", "action": "wait_selector", "target": "[data-testid='cart-subtotal']", "input": {}},
                    {"key": "s4", "action": "click", "target": "[data-testid='go-checkout']", "input": {}},
                    {"key": "s5", "action": "wait_selector", "target": "[data-testid='payable-amount']", "input": {}},
                    {"key": "s6", "action": "click", "target": "[data-testid='coupon-chip-CUT30']", "input": {}},
                    {"key": "s7", "action": "check", "target": "[data-testid='member-discount']", "input": {}},
                    {"key": "s8", "action": "wait_text", "target": "[data-testid='member-off']", "input": {"contains": "-¥"}},
                    {"key": "s9", "action": "click", "target": "[data-testid='submit-order']", "input": {}},
                    {"key": "s10", "action": "wait_selector", "target": "[data-testid='order-id']", "input": {}},
                    {"key": "s11", "action": "click", "target": "[data-testid='pay-button']", "input": {}},
                    {"key": "s12", "action": "wait_text", "target": "[data-testid='pay-error']", "input": {"contains": "支付失败"}},
                    {"key": "s13", "action": "click", "target": "[data-testid='pay-button']", "input": {}},
                    {"key": "s14", "action": "wait_text", "target": "[data-testid='pay-error']", "input": {"contains": "支付失败"}},
                ],
                "assertions": [
                    {
                        "key": "a1",
                        "kind": "ui_text",
                        "target": "[data-testid='pay-error']",
                        "step_key": "s12",
                        "comparator": "contains",
                        "expected": "支付失败",
                        "basis": "l1_source",
                        "citation": ac4_cit,
                    },
                    {
                        "key": "a2",
                        "kind": "ui_text",
                        "target": "[data-testid='order-status']",
                        "step_key": "s14",
                        "comparator": "eq",
                        "expected": "待支付",
                        "basis": "l1_source",
                        "citation": ac4_cit,
                    },
                    {
                        "key": "a3",
                        "kind": "ui_text",
                        "target": "[data-testid='pay-button']",
                        "step_key": "s14",
                        "comparator": "contains",
                        "expected": "余额支付",
                        "basis": "l1_source",
                        "citation": ac4_cit,
                    },
                ],
                "created_at": "2026-12-27T00:00:00Z",
                "created_by": "pilot",
            },
        },
    ]


def prepare_specs(tasks: dict[str, str]) -> None:
    _, listed = call("GET", f"/api/projects/{PROJECT}/specs")
    existing = {item["case_id"]: item for item in listed.get("items", [])}
    for item in build_specs(tasks):
        spec = item["spec"]
        case_id = spec["case_id"]
        reset_demo()
        prior = existing.get(case_id)
        if prior is not None and prior.get("status") == "active":
            log(f"spec {case_id} already active, skip")
            continue
        if prior is None:
            _, created = call(
                "POST",
                f"/api/projects/{PROJECT}/specs",
                {"spec": spec, "actor": "pilot", "task_id": item["task_id"]},
            )
            log(f"spec {case_id} created v{created['version']} status={created['status']}")
        else:
            _, saved = call(
                "PUT",
                f"/api/projects/{PROJECT}/specs/{case_id}/draft",
                {"spec": spec, "actor": "pilot"},
            )
            created = saved["spec_version"]
            log(f"spec {case_id} saved draft v{created['version']} status={created['status']}")
        base = f"/api/projects/{PROJECT}/specs/{case_id}/versions/{created['version']}"
        call("POST", f"{base}/review", {"action": "approve", "actor": "pilot-reviewer"})
        log(f"  reviewed approve")
        _, compiled = call("POST", f"{base}/compile", {})
        log(f"  compile {compiled['status']} path={compiled.get('spec_path')}")
        _, dry = call("POST", f"{base}/dry-run", {})
        log(f"  dry-run {dry['status']} flaky={dry.get('flaky')}")
        for attempt in dry.get("attempts", []):
            log(f"    attempt {attempt.get('attempt')}: {attempt.get('status')} {attempt.get('summary')}")
        _, committed = call("POST", f"{base}/commit", {"actor": "pilot"})
        log(f"  commit {committed['status']} sha={committed.get('commit_sha')}")


def ensure_sets() -> dict[str, str]:
    sets = {"j1": "pilot-j1", "j2": "pilot-j2"}
    _, listed = call("GET", "/api/sets")
    existing = {item["id"] for item in listed.get("items", [])}
    for key, case_id in (("j1", CASE_J1), ("j2", CASE_J2)):
        set_id = sets[key]
        if set_id in existing:
            log(f"set {set_id} reuse")
            continue
        call(
            "POST",
            "/api/sets",
            {
                "id": set_id,
                "name": f"G6-2 试点 {key.upper()} 回归集",
                "project_id": PROJECT,
                "kind": "static",
                "refs": [{"case_id": case_id}],
            },
        )
        log(f"set {set_id} create with {case_id}")
    return sets


def wait_run(run_id: str, timeout_s: int = 420) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        _, body = call("GET", f"/api/runs/{run_id}")
        status = body.get("status")
        if status != last:
            log(f"  run {run_id} status={status}")
            last = status
        if status in {"completed", "failed", "error", "cancelled"}:
            return body
        time.sleep(2)
    raise TimeoutError(f"run {run_id} not terminal after {timeout_s}s")


def regress(sets: dict[str, str], rounds: int) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for round_index in range(1, rounds + 1):
        for key in ("j1", "j2"):
            reset_demo()
            _, queued = call(
                "POST",
                "/api/runs",
                {"set_id": sets[key], "env": "demo"},
            )
            run_id = queued["run_id"]
            log(f"round {round_index} {key}: queued run {run_id} manifest={queued.get('manifest_id')}")
            call("POST", f"/api/tasks/{queued['task_id']}/start", {})
            run = wait_run(run_id)
            summary = run.get("summary") or {}
            verdicts = summary.get("verdicts") or {}
            log(
                f"  done {key} round {round_index}: status={run.get('status')} "
                f"verdict={summary.get('verdict')} verdicts={verdicts} "
                f"pass={summary.get('passed', summary.get('pass'))} fail={summary.get('failed', summary.get('fail'))}"
            )
            results.append(
                {
                    "journey": key,
                    "round": round_index,
                    "run_id": run_id,
                    "manifest_id": queued.get("manifest_id"),
                    "status": run.get("status"),
                    "summary": summary,
                }
            )
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "phase",
        choices=["decompose", "prepare", "regress", "all"],
        nargs="?",
        default="all",
    )
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()

    tasks = ensure_tasks()
    if args.phase in {"decompose", "all"}:
        decompose(tasks)
    if args.phase in {"prepare", "all"}:
        prepare_specs(tasks)
    if args.phase in {"regress", "all"}:
        sets = ensure_sets()
        results = regress(sets, args.rounds)
        log("pilot results:\n" + json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
