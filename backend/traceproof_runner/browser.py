"""Chromium 启动兜底（traceproof_runner 独立实现，不依赖控制面）。

Runner 镜像内 `playwright install chromium` 会装好默认 headless shell；开发机按
显式通道 → 默认 launch → `channel="chromium"` → `channel="msedge"` 顺序兜底。
"""

from __future__ import annotations

import os
from typing import Any


def candidate_launch_options(headless: bool = True, channel: str | None = None) -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    explicit = channel or os.environ.get("TRACEPROOF_RUNNER_BROWSER_CHANNEL") or None
    if explicit:
        options.append({"headless": headless, "channel": explicit})
    options.append({"headless": headless})
    options.append({"headless": headless, "channel": "chromium"})
    options.append({"headless": headless, "channel": "msedge"})
    deduped: list[dict[str, Any]] = []
    for item in options:
        if item not in deduped:
            deduped.append(item)
    return deduped


async def launch_chromium(playwright: Any, headless: bool = True, channel: str | None = None) -> Any:
    """按兜底顺序启动 Chromium；全部失败时抛出聚合错误。"""
    errors: list[str] = []
    for options in candidate_launch_options(headless=headless, channel=channel):
        try:
            return await playwright.chromium.launch(**options)
        except Exception as exc:  # noqa: BLE001 - 逐个候选尝试，保留首个错误行
            first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            errors.append(f"{options}: {first_line}")
    raise RuntimeError("无法启动 Chromium：" + " | ".join(errors))


__all__ = ["candidate_launch_options", "launch_chromium"]
