"""G0-6 S1 集成测试：Runner 依赖精确版本 + Playwright 用例（trace / network）+ browser-use 有界探索。

需要 runner 依赖组（`make test-int` 已带 `--group runner`）与本机 Chromium；缺少时按原因跳过。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from traceproof.spikes.browser_env import probe_browser_launch
from traceproof.spikes.s1_env import (
    PINNED_BROWSER_USE,
    PINNED_PLAYWRIGHT,
    run_browser_use_probe,
    run_playwright_probe,
    version_pins_ok,
)

pytestmark = pytest.mark.integration


def test_s1_runner_versions_are_pinned() -> None:
    ok, versions = version_pins_ok()
    assert versions["playwright"] == PINNED_PLAYWRIGHT, f"playwright 版本不符：{versions}"
    assert versions["browser-use"] == PINNED_BROWSER_USE, (
        f"browser-use 版本不符（runner 组是否已安装？make test-int 应带 --group runner）：{versions}"
    )
    assert ok is True


def _require_browser() -> None:
    available, error = probe_browser_launch()
    if available is None:
        pytest.skip(
            f"Chromium 不可用（先执行 `uv run --directory backend playwright install chromium`）：{error}"
        )


def test_s1_playwright_probe_with_trace_and_network(demo_sut_url: str, tmp_path: Path) -> None:
    _require_browser()
    result = asyncio.run(run_playwright_probe(demo_sut_url, tmp_path))
    assert result["status"] == "pass", result
    assert result["trace_bytes"] > 1000
    assert result["network_requests"] >= 5
    assert result["assertions"] and all(item["passed"] for item in result["assertions"])
    assert Path(result["result_path"]).is_file()


def test_s1_browser_use_bounded_exploration(demo_sut_url: str, tmp_path: Path) -> None:
    _require_browser()
    pytest.importorskip("browser_use")
    result = asyncio.run(run_browser_use_probe(demo_sut_url, tmp_path / "browser-use", max_steps=3))
    assert result["done"] is True, result
    assert result["max_steps"] == 3
    assert 1 <= result["llm_calls"] <= 3
    assert result["final_result"] and "/login" in result["final_result"]
    assert any(str(url).endswith("/login") for url in result["visited_urls"])
    assert (tmp_path / "browser-use" / "result.json").is_file()
    assert (tmp_path / "browser-use" / "history.txt").is_file()
