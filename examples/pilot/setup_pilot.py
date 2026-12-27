"""Provision the TraceProof G6-1 pilot project against a running control process.

The pilot project uses TraceProof's own development goal as the project objective and
the bundled demo SUT (settlement web app) as the pilot application under test:

- J1 settlement happy path with stacked coupon + member discount
- J2 payment failure retry / rollback

The script is idempotent: existing project/application/environment/health check are
reused; credential and PRD source are only created when missing. Secrets are never
printed; the demo SUT account is passwordless, so ``buyer@demo.local`` is stored as an
account reference only (override with TRACEPROOF_PILOT_ACCOUNT_SECRET if a real pilot
account secret is available).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PRD = REPO_ROOT / "examples" / "prd" / "settlement.md"

PROJECT_ID = "traceproof"
PROJECT_NAME = "TraceProof"
PROJECT_DESCRIPTION = (
    "当前开发项目目标：自用、本地优先的 UI 测试用例生成与管控工具"
    "（PRD → AI 拆解 → 人工确认 → 草稿/评审 → 编译 → dry-run → 入库 → "
    "集合回归 → 证据/判定 → 人工确认 → 报告/基线）。"
    "试点被测应用为本仓库自带 demo SUT（结算与支付），覆盖 J1 结算主路径"
    "（优惠券 + 会员折扣叠加）与 J2 支付失败重试/回滚。"
)
APPLICATION_ID = "demo-sut"
APPLICATION_NAME = "Demo 结算应用（TraceProof 试点被测应用）"
APPLICATION_DESCRIPTION = "examples/demo-sut：结算页/购物车/优惠券/会员折扣/余额支付；J1 结算主路径、J2 支付失败重试与回滚。"
ENVIRONMENT_ID = "demo"
ENVIRONMENT_NAME = "本地 demo SUT"
DEFAULT_BASE_URL = "http://127.0.0.1:8790"
CREDENTIAL_NAME = "demo-buyer-account"
SOURCE_TITLE = "PRD-142 结算与支付（J1/J2 试点需求）"


def _request(
    api_base: str,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 15.0,
) -> tuple[int, Any]:
    url = f"{api_base.rstrip('/')}{path}"
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            body = json.loads(raw) if raw else None
            return response.status, body
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw.decode("utf-8", errors="replace")
        return exc.code, body


def _ensure(
    api_base: str,
    list_path: str,
    existing_ids: set[str],
    ident: str,
    create_path: str,
    payload: dict[str, Any],
    label: str,
) -> tuple[dict[str, Any] | None, bool]:
    if ident in existing_ids:
        return None, False
    status, body = _request(api_base, "POST", create_path, payload)
    if status not in (200, 201, 409):
        raise RuntimeError(f"{label} creation failed: HTTP {status}: {body}")
    if status == 409:
        return body, False
    return body, True


def _items(body: Any) -> list[dict[str, Any]]:
    if isinstance(body, dict):
        items = body.get("items")
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base", default=os.environ.get("TRACEPROOF_API_BASE", "http://127.0.0.1:8765/api"))
    parser.add_argument("--base-url", default=os.environ.get("TRACEPROOF_PILOT_BASE_URL", DEFAULT_BASE_URL))
    parser.add_argument("--prd", type=Path, default=DEFAULT_PRD)
    parser.add_argument("--environment-id", default=ENVIRONMENT_ID)
    args = parser.parse_args()

    api_base = args.api_base
    summary: dict[str, Any] = {"api_base": api_base, "created": [], "reused": [], "journeys": ["J1", "J2"]}

    # 1) project
    status, projects = _request(api_base, "GET", "/projects")
    if status != 200:
        raise RuntimeError(f"GET /projects failed: HTTP {status}: {projects}")
    project_ids = {str(item.get("id")) for item in _items(projects)}
    if PROJECT_ID not in project_ids:
        body, created = _ensure(
            api_base,
            "/projects",
            project_ids,
            PROJECT_ID,
            "/projects",
            {"id": PROJECT_ID, "name": PROJECT_NAME, "description": PROJECT_DESCRIPTION},
            "project",
        )
    else:
        body, created = None, False
    summary["project"] = {"id": PROJECT_ID, "name": PROJECT_NAME, "created": created}
    summary["created" if created else "reused"].append("project:traceproof")

    # 2) application
    status, apps = _request(api_base, "GET", f"/projects/{PROJECT_ID}/applications")
    if status != 200:
        raise RuntimeError(f"GET applications failed: HTTP {status}: {apps}")
    app_ids = {str(item.get("id")) for item in _items(apps)}
    if APPLICATION_ID not in app_ids:
        body, created = _ensure(
            api_base,
            f"/projects/{PROJECT_ID}/applications",
            app_ids,
            APPLICATION_ID,
            f"/projects/{PROJECT_ID}/applications",
            {"id": APPLICATION_ID, "name": APPLICATION_NAME, "description": APPLICATION_DESCRIPTION},
            "application",
        )
    else:
        body, created = None, False
    summary["application"] = {"id": APPLICATION_ID, "created": created}
    summary["created" if created else "reused"].append("application:demo-sut")

    # 3) environment
    status, envs = _request(api_base, "GET", f"/applications/{APPLICATION_ID}/environments")
    if status != 200:
        raise RuntimeError(f"GET environments failed: HTTP {status}: {envs}")
    env_ids = {str(item.get("id")) for item in _items(envs)}
    if args.environment_id not in env_ids:
        body, created = _ensure(
            api_base,
            f"/applications/{APPLICATION_ID}/environments",
            env_ids,
            args.environment_id,
            f"/applications/{APPLICATION_ID}/environments",
            {"id": args.environment_id, "name": ENVIRONMENT_NAME, "base_url": args.base_url, "kind": "demo"},
            "environment",
        )
    else:
        body, created = None, False
    summary["environment"] = {"id": args.environment_id, "base_url": args.base_url, "created": created}
    summary["created" if created else "reused"].append(f"environment:{args.environment_id}")

    # 4) health check (always refresh)
    status, health = _request(api_base, "POST", f"/environments/{args.environment_id}/health-check", {})
    if status not in (200, 201):
        raise RuntimeError(f"health check failed: HTTP {status}: {health}")
    summary["health"] = health
    if isinstance(health, dict) and health.get("status") != "ok":
        raise RuntimeError(f"environment health is not ok: {health}")

    # 5) credential reference (never print secret)
    status, creds = _request(api_base, "GET", f"/projects/{PROJECT_ID}/credentials")
    if status != 200:
        raise RuntimeError(f"GET credentials failed: HTTP {status}: {creds}")
    cred_names = {str(item.get("name")) for item in _items(creds)}
    if CREDENTIAL_NAME not in cred_names:
        secret = os.environ.get("TRACEPROOF_PILOT_ACCOUNT_SECRET", "buyer@demo.local")
        body, created = _ensure(
            api_base,
            f"/projects/{PROJECT_ID}/credentials",
            cred_names,
            CREDENTIAL_NAME,
            f"/projects/{PROJECT_ID}/credentials",
            {"name": CREDENTIAL_NAME, "kind": "account", "secret": secret},
            "credential",
        )
        summary["credential"] = {
            "id": (body or {}).get("id") if isinstance(body, dict) else None,
            "name": CREDENTIAL_NAME,
            "created": created,
            "secret_echoed": False,
        }
        summary["created" if created else "reused"].append(f"credential:{CREDENTIAL_NAME}")
    else:
        summary["credential"] = {"name": CREDENTIAL_NAME, "created": False, "secret_echoed": False}
        summary["reused"].append(f"credential:{CREDENTIAL_NAME}")

    # 6) PRD source (settlement PRD covers J1 + J2)
    status, sources = _request(api_base, "GET", f"/projects/{PROJECT_ID}/sources")
    if status != 200:
        raise RuntimeError(f"GET sources failed: HTTP {status}: {sources}")
    titles = {str(item.get("title")) for item in _items(sources)}
    if SOURCE_TITLE not in titles:
        content = args.prd.read_text(encoding="utf-8")
        status, source = _request(
            api_base,
            "POST",
            f"/projects/{PROJECT_ID}/sources",
            {
                "kind": "prd",
                "title": SOURCE_TITLE,
                "content": content,
                "meta": {
                    "file": str(args.prd.relative_to(REPO_ROOT)).replace("\\", "/") if args.prd.is_relative_to(REPO_ROOT) else str(args.prd),
                    "journeys": ["J1", "J2"],
                },
            },
        )
        if status not in (200, 201):
            raise RuntimeError(f"source creation failed: HTTP {status}: {source}")
        summary["source"] = {
            "id": source.get("id") if isinstance(source, dict) else None,
            "title": SOURCE_TITLE,
            "anchors": len(source.get("anchors", [])) if isinstance(source, dict) else 0,
            "created": True,
        }
        summary["created"].append("source:prd-142")
    else:
        summary["source"] = {"title": SOURCE_TITLE, "created": False}
        summary["reused"].append("source:prd-142")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # pragma: no cover - CLI error path
        print(f"pilot setup failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
