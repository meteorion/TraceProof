"""generate explore 阶段真实执行器：计划归一、证据产物与失败不阻塞。"""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path
from typing import Any

from traceproof.config import AppConfig, EvidenceConfig, RunnerConfig
from traceproof.orchestrator.executor import StageContext
from traceproof.orchestrator.explore_executor import ExploreExecutor
from traceproof.orchestrator.regression import AutoExecutor, build_stage_executor
from traceproof.runners.explorer import ExplorePlan, ExploreResult, ExploreScreenshot, ExploreStep


class FakeStore:
    def __init__(self, detail: dict[str, Any]) -> None:
        self.detail = detail

    def get_task_detail(self, task_id: str) -> dict[str, Any]:
        assert task_id == "TASK-1"
        return self.detail


def _ctx(**overrides: Any) -> StageContext:
    defaults: dict[str, Any] = {
        "task_id": "TASK-1",
        "task_type": "generate",
        "env": "demo",
        "stage_id": "STG-1",
        "stage_key": "explore",
        "stage_kind": "explore",
        "executor": "explore",
        "attempt": 1,
    }
    defaults.update(overrides)
    return StageContext(**defaults)


def _config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        evidence=EvidenceConfig(root=str(tmp_path / "evidence")),
        runner=RunnerConfig(demo_base_url="http://127.0.0.1:8790"),
    )


def test_explore_executor_persists_result_and_screenshots(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}
    png = b"\x89PNG\r\n\x1a\nexplore-image"

    async def fake_runner(plan: ExplorePlan, config: AppConfig, run_dir: Path) -> ExploreResult:
        captured["plan"] = plan
        captured["run_dir"] = run_dir
        return ExploreResult(
            status="ok",
            plan=plan,
            final_result="已支付，应付 ¥190.00",
            steps=(
                ExploreStep(
                    index=1,
                    action="click quick-buyer",
                    url="http://127.0.0.1:8790/login",
                    notes="logged in",
                ),
            ),
            screenshots=(
                ExploreScreenshot(
                    name="step-1.png",
                    data_base64=base64.b64encode(png).decode(),
                    media_type="image/png",
                ),
            ),
        )

    store = FakeStore(
        {
            "task": {
                "goal": "走通 http://127.0.0.1:8790/login 的 CUT30 下单流程",
                "source": "",
            }
        }
    )
    executor = ExploreExecutor(store=store, config=_config(tmp_path), runner=fake_runner)  # type: ignore[arg-type]
    result = asyncio.run(executor.execute(_ctx()))
    assert result.cancelled is False
    assert result.output["status"] == "ok"
    assert result.output["step_count"] == 1
    assert result.output["screenshots"][0]["name"] == "step-1.png"
    plan = captured["plan"]
    assert plan.target_url == "http://127.0.0.1:8790/login"
    assert plan.domain_allowlist == ("127.0.0.1",)
    assert "CUT30" in plan.task
    assert captured["run_dir"] == tmp_path / "evidence" / "explore" / "TASK-1" / "STG-1"
    kinds = [artifact.kind for artifact in result.artifacts]
    assert kinds == ["explore_result", "screenshot"]
    assert result.artifacts[0].sha256 and len(result.artifacts[0].sha256) == 64
    assert result.artifacts[1].sha256 and len(result.artifacts[1].sha256) == 64
    assert (tmp_path / "evidence" / "explore" / "TASK-1" / "STG-1" / "result.json").is_file()
    assert (captured["run_dir"] / "screenshots" / "step-1.png").read_bytes() == png


def test_explore_executor_falls_back_to_demo_url_for_external_task_url(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    async def fake_runner(plan: ExplorePlan, config: AppConfig, run_dir: Path) -> ExploreResult:
        captured["plan"] = plan
        return ExploreResult(status="failed", reason="model timeout", plan=plan)

    store = FakeStore({"task": {"goal": "打开 https://evil.example/phish 并登录", "source": "jira"}})
    executor = ExploreExecutor(store=store, config=_config(tmp_path), runner=fake_runner)  # type: ignore[arg-type]
    result = asyncio.run(executor.execute(_ctx()))
    assert captured["plan"].target_url == "http://127.0.0.1:8790/login"
    assert captured["plan"].domain_allowlist == ("127.0.0.1",)
    assert result.output["status"] == "failed"
    assert result.output["reason"] == "model timeout"
    assert [artifact.kind for artifact in result.artifacts] == ["explore_result"]


def test_explore_executor_missing_model_key_does_not_block_chain(tmp_path: Path) -> None:
    async def fake_runner(plan: ExplorePlan, config: AppConfig, run_dir: Path) -> ExploreResult:
        raise RuntimeError("模型密钥缺失")

    store = FakeStore({"task": {"goal": "demo", "source": ""}})
    executor = ExploreExecutor(store=store, config=_config(tmp_path), runner=fake_runner)  # type: ignore[arg-type]
    result = asyncio.run(executor.execute(_ctx()))
    assert result.error is None
    assert result.output["status"] == "failed"
    assert "模型密钥缺失" in result.output["reason"]
    assert "sk-" not in result.output["reason"]
    assert result.artifacts == ()


def test_explore_executor_respects_cancellation(tmp_path: Path) -> None:
    async def fake_runner(plan: ExplorePlan, config: AppConfig, run_dir: Path) -> ExploreResult:
        return ExploreResult(status="ok", plan=plan)

    store = FakeStore({"task": {"goal": "demo", "source": ""}})
    executor = ExploreExecutor(store=store, config=_config(tmp_path), runner=fake_runner)  # type: ignore[arg-type]
    result = asyncio.run(executor.execute(_ctx(cancelled=lambda: True)))
    assert result.cancelled is True
    assert result.artifacts == ()


def test_auto_executor_routes_explore_stage_to_explore_executor() -> None:
    class Named:
        def __init__(self, name: str) -> None:
            self.name = name

        async def execute(self, ctx: StageContext):  # type: ignore[no-untyped-def]
            from traceproof.orchestrator.executor import StageResult

            return StageResult(output={"target": self.name})

    router = AutoExecutor(fake=Named("fake"), regression=Named("regression"), explore=Named("explore"))
    explore_ctx = _ctx(executor="explore", stage_key="explore", stage_kind="explore")
    assert asyncio.run(router.execute(explore_ctx)).output["target"] == "explore"
    fake_ctx = _ctx(executor="prompt", stage_key="intake", stage_kind="intake")
    assert asyncio.run(router.execute(fake_ctx)).output["target"] == "fake"
    regression_ctx = _ctx(task_type="regression", executor="explore", stage_key="run")
    assert asyncio.run(router.execute(regression_ctx)).output["target"] == "regression"


def test_build_stage_executor_wires_explore_executor(tmp_path: Path) -> None:
    store = FakeStore({"task": {"goal": "demo", "source": ""}})
    executor = build_stage_executor(_config(tmp_path), store)  # type: ignore[arg-type]
    assert isinstance(executor, AutoExecutor)
    assert isinstance(executor.explore, ExploreExecutor)
