"""UI 自动化演示 API 端到端（假 runner，不启动真实浏览器/模型）。"""

from __future__ import annotations

import asyncio
import base64
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from traceproof.api.app import create_app
from traceproof.runners.explorer import ExplorePlan, ExploreResult, ExploreScreenshot, ExploreStep

PNG = b"\x89PNG\r\n\x1a\nfake-browser-shot"


@pytest.fixture
def demo_client(temp_storage: Any, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    async def fake_runner(plan: ExplorePlan, *, config: Any, run_dir: Path) -> ExploreResult:
        await asyncio.sleep(0.25)
        return ExploreResult(
            status="ok",
            plan=plan,
            final_result="下单成功：应付 ¥190.00",
            steps=(
                ExploreStep(
                    index=1,
                    action="click submit-order",
                    url=f"{plan.target_url.rstrip('/')}",
                    notes="order created",
                ),
            ),
            screenshots=(
                ExploreScreenshot(
                    name="step-1.png",
                    data_base64=base64.b64encode(PNG).decode(),
                    media_type="image/png",
                ),
            ),
        )

    monkeypatch.setattr("traceproof.api.explore_demo_routes.run_browser_use_explore", fake_runner)
    # 与仓库 config.toml 解耦：默认夹具不放开外部域名白名单。
    monkeypatch.setenv("TRACEPROOF_RUNNER__EXPLORE_ALLOWED_DOMAINS", "")
    with TestClient(create_app()) as client:
        yield client


def _wait_done(client: TestClient, run_id: str, timeout_s: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        response = client.get(f"/api/explore-demo/runs/{run_id}")
        assert response.status_code == 200
        body = response.json()
        if body["status"] != "running":
            return body
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish in {timeout_s}s")


def test_explore_demo_run_lifecycle_and_screenshot(demo_client: TestClient) -> None:
    model = demo_client.get("/api/explore-demo/model")
    assert model.status_code == 200
    assert set(model.json()["model"]) == {
        "provider",
        "model",
        "base_url",
        "key_source",
        "configured",
    }
    assert "default_task" in model.json()

    created = demo_client.post(
        "/api/explore-demo/runs",
        json={"task": "走 CUT30 流程", "max_steps": 8, "time_budget_s": 60, "headless": False},
    )
    assert created.status_code == 202, created.text
    run = created.json()
    run_id = run["run_id"]
    assert run_id.startswith("EXP-")
    assert run["status"] == "running"
    assert run["plan"]["target_url"] == "http://127.0.0.1:8790/login"
    assert run["plan"]["headless"] is False
    assert run["plan"]["domain_allowlist"] == ["127.0.0.1"]

    conflict = demo_client.post("/api/explore-demo/runs", json={})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "invalid_state"

    done = _wait_done(demo_client, run_id)
    assert done["status"] == "succeeded"
    assert done["error"] is None
    result = done["result"]
    assert result["status"] == "ok"
    assert result["final_result"] == "下单成功：应付 ¥190.00"
    assert result["step_count"] == 1
    assert result["screenshots"][0]["name"] == "step-1.png"
    shot_url = result["screenshots"][0]["url"]
    assert shot_url == f"/api/explore-demo/runs/{run_id}/screenshots/step-1.png"
    assert base64.b64encode(PNG).decode() not in done["result"].__str__()

    shot = demo_client.get(shot_url)
    assert shot.status_code == 200
    assert shot.headers["content-type"].startswith("image/png")
    assert shot.content == PNG

    listed = demo_client.get("/api/explore-demo/runs", params={"limit": 5})
    assert listed.status_code == 200
    assert listed.json()["total"] >= 1
    assert any(item["run_id"] == run_id for item in listed.json()["runs"])

    missing = demo_client.get("/api/explore-demo/runs/EXP-NOT-THERE")
    assert missing.status_code == 404
    bad_shot = demo_client.get(f"/api/explore-demo/runs/{run_id}/screenshots/..%2Fresult.json")
    assert bad_shot.status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"target_url": "http://evil.example/login"},
        {"target_url": "http://127.0.0.1:8790@evil.example/login"},
        {"time_budget_s": 5},
        {"max_steps": 0},
        {"task": "x" * 2001},
    ],
)
def test_explore_demo_rejects_invalid_input(demo_client: TestClient, payload: dict[str, Any]) -> None:
    response = demo_client.post("/api/explore-demo/runs", json=payload)
    assert response.status_code in (400, 422), response.text


def test_explore_demo_allowlisted_external_target_requires_task(
    temp_storage: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_runner(plan: ExplorePlan, *, config: Any, run_dir: Path) -> ExploreResult:
        return ExploreResult(status="ok", plan=plan, final_result="百度搜索成功")

    monkeypatch.setenv("TRACEPROOF_RUNNER__EXPLORE_ALLOWED_DOMAINS", "baidu.com")
    monkeypatch.setattr("traceproof.api.explore_demo_routes.run_browser_use_explore", fake_runner)
    with TestClient(create_app()) as client:
        model = client.get("/api/explore-demo/model")
        assert model.status_code == 200
        assert model.json()["allowed_domains"] == ["baidu.com"]

        missing_task = client.post(
            "/api/explore-demo/runs",
            json={"target_url": "https://www.baidu.com/s?wd=traceproof", "headless": True},
        )
        assert missing_task.status_code == 422, missing_task.text
        assert "需要填写任务说明" in missing_task.json()["error"]["message"]

        created = client.post(
            "/api/explore-demo/runs",
            json={
                "target_url": "https://www.baidu.com/s?wd=traceproof",
                "task": "搜索 traceproof",
                "headless": True,
            },
        )
        assert created.status_code == 202, created.text
        plan = created.json()["plan"]
        assert plan["target_url"] == "https://www.baidu.com/s?wd=traceproof"
        assert plan["task"] == "搜索 traceproof"
        assert plan["domain_allowlist"] == ["www.baidu.com", "*.baidu.com"]

        blocked = client.post(
            "/api/explore-demo/runs",
            json={"target_url": "https://evil.example/login", "task": "x"},
        )
        assert blocked.status_code in (400, 422), blocked.text
