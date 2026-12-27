"""真实探索运行器（browser-use 支撑层）纯单测：计划边界、截图落盘、模型构造。"""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from traceproof.config import AppConfig, EvidenceConfig, ModelConfig, RunnerConfig
from traceproof.runners import explore_runner
from traceproof.runners.explorer import (
    ExplorePlan,
    ExploreResult,
    ExploreScreenshot,
    ExploreStep,
)


def _config(tmp_path: Path, **model_kwargs: Any) -> AppConfig:
    model = ModelConfig(
        base_url=model_kwargs.pop("base_url", "https://tokens.store/v1"),
        model=model_kwargs.pop("model", "deepseek-v4.1-flash-1214"),
        api_key_env=model_kwargs.pop("api_key_env", "TRACEPROOF_TEST_MODEL_KEY"),
        **model_kwargs,
    )
    return AppConfig(
        model=model,
        evidence=EvidenceConfig(root=str(tmp_path / "evidence")),
        runner=RunnerConfig(demo_base_url="http://127.0.0.1:8790"),
    )


def test_build_explore_plan_defaults_and_validation(tmp_path: Path) -> None:
    cfg = _config(tmp_path)
    plan = explore_runner.build_explore_plan(cfg)
    assert plan.target_url == "http://127.0.0.1:8790/login"
    assert plan.domain_allowlist == ("127.0.0.1",)
    assert plan.max_steps == explore_runner.DEFAULT_MAX_STEPS
    assert plan.headless is True
    assert "CUT30" in plan.task and "data-testid=quick-buyer" in plan.task
    assert "http://127.0.0.1:8790/login" in plan.task

    custom = explore_runner.build_explore_plan(
        cfg, target_url="http://127.0.0.1:8790/cart", task="去结算", max_steps=4, headless=False
    )
    assert custom.target_url == "http://127.0.0.1:8790/cart"
    assert custom.task == "去结算"
    assert custom.max_steps == 4
    assert custom.headless is False


def test_explore_extra_allowed_domains_accept_target_and_expand_allowlist(tmp_path: Path) -> None:
    cfg = AppConfig(
        evidence=EvidenceConfig(root=str(tmp_path / "evidence")),
        runner=RunnerConfig(
            demo_base_url="http://127.0.0.1:8790",
            explore_allowed_domains="https://Baidu.com/, *.example.org ,, 127.0.0.1",
        ),
    )
    assert explore_runner.explore_allowed_domains(cfg) == ("baidu.com", "example.org", "127.0.0.1")

    plan = explore_runner.build_explore_plan(
        cfg,
        target_url="https://www.baidu.com/s?wd=traceproof",
        task="搜索 traceproof",
    )
    assert plan.target_url == "https://www.baidu.com/s?wd=traceproof"
    assert plan.domain_allowlist == ("www.baidu.com", "*.baidu.com", "*.example.org", "127.0.0.1")

    with pytest.raises(ValueError, match="需要填写任务说明"):
        explore_runner.build_explore_plan(cfg, target_url="https://www.baidu.com/s?wd=traceproof")

    still_demo = explore_runner.build_explore_plan(cfg, target_url="http://127.0.0.1:8790/cart")
    assert still_demo.domain_allowlist == ("127.0.0.1", "*.baidu.com", "*.example.org")

    with pytest.raises(ValueError, match="仅允许访问"):
        explore_runner.build_explore_plan(cfg, target_url="https://evil.example/login")


@pytest.mark.parametrize(
    "target_url",
    [
        "http://evil.example/login",
        "http://127.0.0.1:8791/login",
        "https://127.0.0.1:8790/login",
        "file:///etc/passwd",
        "http://127.0.0.1:8790@evil.example/login",
        "ftp://127.0.0.1:8790/login",
    ],
)
def test_explore_target_rejects_non_demo_origin(tmp_path: Path, target_url: str) -> None:
    with pytest.raises(ValueError):
        explore_runner.validate_demo_target(_config(tmp_path), target_url)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"max_steps": 0}, "max_steps"),
        ({"max_steps": 51}, "max_steps"),
        ({"time_budget_s": 29}, "time_budget_s"),
        ({"task": "x" * 2001}, "2000"),
    ],
)
def test_build_explore_plan_bounds(tmp_path: Path, kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        explore_runner.build_explore_plan(_config(tmp_path), **kwargs)


def test_model_summary_never_contains_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-super-secret-value-123456"
    monkeypatch.setenv("TRACEPROOF_TEST_MODEL_KEY", secret)
    summary = explore_runner.model_summary(_config(tmp_path))
    assert summary["configured"] is True
    assert summary["key_source"] == "env"
    assert secret not in json.dumps(summary, ensure_ascii=False)


def test_build_explore_llm_requires_model_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(explore_runner, "resolve_model_api_key", lambda _config: None)
    with pytest.raises(explore_runner.ExploreConfigurationError, match="密钥缺失"):
        explore_runner.build_explore_llm(_config(tmp_path))


def test_build_explore_llm_requires_base_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(explore_runner, "resolve_model_api_key", lambda _config: "sk-test")
    with pytest.raises(explore_runner.ExploreConfigurationError, match="未配置"):
        explore_runner.build_explore_llm(_config(tmp_path, base_url=""))


def test_build_explore_llm_constructs_browser_use_chat_openai(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, Any] = {}

    class FakeChatOpenAI:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    fake_pkg = types.ModuleType("browser_use")
    fake_llm = types.ModuleType("browser_use.llm")
    fake_llm.ChatOpenAI = FakeChatOpenAI  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "browser_use", fake_pkg)
    monkeypatch.setitem(sys.modules, "browser_use.llm", fake_llm)
    monkeypatch.setattr(explore_runner, "resolve_model_api_key", lambda _config: "sk-test-123")

    llm = explore_runner.build_explore_llm(_config(tmp_path, timeout_s=42.0, max_output_tokens=512))
    assert isinstance(llm, FakeChatOpenAI)
    assert captured == {
        "model": "deepseek-v4.1-flash-1214",
        "base_url": "https://tokens.store/v1",
        "api_key": "sk-test-123",
        "temperature": 0.0,
        "max_completion_tokens": 512,
        "timeout": 42.0,
    }


def test_persist_explore_result_writes_screenshots_without_base64(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    png = b"\x89PNG\r\n\x1a\nfake-image"
    external = tmp_path / "external.jpg"
    external.write_bytes(b"jpeg-bytes")
    result = ExploreResult(
        status="ok",
        final_result="订单已支付，应付 ¥...",
        driver="browser_use",
        duration_ms=1234,
        plan=ExplorePlan(
            target_url="http://127.0.0.1:8790/login",
            task="demo",
            domain_allowlist=("127.0.0.1",),
        ),
        steps=(ExploreStep(index=1, action="click", url="http://127.0.0.1:8790/login", notes="ok"),),
        screenshots=(
            ExploreScreenshot(
                name="同一张.png", data_base64=base64.b64encode(png).decode(), media_type="image/png"
            ),
            ExploreScreenshot(name="同一张.png", data_base64=base64.b64encode(png).decode()),
            ExploreScreenshot(name="../../escape.jpg", path=str(external), media_type="image/jpeg"),
            ExploreScreenshot(name="empty.png", data_base64="not-base64!!"),
        ),
    )
    summary, digest, result_path = explore_runner.persist_explore_result(result, run_dir)
    assert len(digest) == 64
    assert summary["screenshots"] == [
        {
            "name": "同一张.png",
            "file": "screenshots/同一张.png",
            "step": 1,
            "size_bytes": len(png),
            "media_type": "image/png",
        },
        {
            "name": "同一张-1.png",
            "file": "screenshots/同一张-1.png",
            "step": 2,
            "size_bytes": len(png),
            "media_type": "image/png",
        },
        {
            "name": "escape.jpg",
            "file": "screenshots/escape.jpg",
            "step": 3,
            "size_bytes": len(b"jpeg-bytes"),
            "media_type": "image/jpeg",
        },
    ]
    assert (run_dir / "screenshots" / "同一张.png").read_bytes() == png
    assert (run_dir / "screenshots" / "同一张-1.png").read_bytes() == png
    assert (run_dir / "screenshots" / "escape.jpg").read_bytes() == b"jpeg-bytes"
    raw = result_path.read_text(encoding="utf-8")
    assert "data:image" not in raw
    assert base64.b64encode(png).decode() not in raw
    evidence = json.loads(raw)
    assert evidence["step_count"] == 1
    assert evidence["screenshots"][0]["file"] == "screenshots/同一张.png"


def test_sanitize_shot_name_strips_control_and_traversal() -> None:
    assert explore_runner._sanitize_shot_name("../../evil name", 1) == "evil-name.png"
    assert explore_runner._sanitize_shot_name("", 2, ".jpg") == "step-2.jpg"


def test_run_browser_use_explore_uses_injected_adapter(tmp_path: Path) -> None:
    class FakeAdapter:
        async def explore(self, plan: ExplorePlan) -> ExploreResult:
            return ExploreResult(status="ok", plan=plan, final_result="done")

    async def scenario() -> ExploreResult:
        plan = ExplorePlan(target_url="http://127.0.0.1:8790/login", task="demo")
        return await explore_runner.run_browser_use_explore(
            plan,
            config=_config(tmp_path),
            run_dir=tmp_path / "run",
            adapter=FakeAdapter(),  # type: ignore[arg-type]
        )

    result = asyncio.run(scenario())
    assert result.status == "ok"
    assert result.final_result == "done"
