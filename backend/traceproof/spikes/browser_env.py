"""Chromium 启动兜底（Playwright 驱动）。

Runner 镜像内 `playwright install chromium` 会装好默认 headless shell，直接 `launch()` 即可。
开发机上如果只装了完整 Chromium（或想复用系统 Edge），按顺序兜底：

1. `TRACEPROOF_SPIKE_BROWSER_CHANNEL` 指定的通道（显式优先）；
2. 默认 launch（bundled headless shell）；
3. `channel="chromium"`（bundled 完整 Chromium，新 headless 模式）；
4. `channel="msedge"`（系统 Edge）。

这一步只影响本地 spike / 开发验证；镜像内仍以锁定版本的 bundled Chromium 为准。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any


def browser_search_dirs() -> list[Path]:
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured and configured != "0":
        return [Path(configured)]
    home = Path.home()
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        return [local / "ms-playwright"]
    if sys.platform == "darwin":
        return [home / "Library" / "Caches" / "ms-playwright"]
    return [home / ".cache" / "ms-playwright"]


def candidate_launch_options(headless: bool = True, channel: str | None = None) -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    explicit = channel or os.environ.get("TRACEPROOF_SPIKE_BROWSER_CHANNEL") or None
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


def resolve_chromium_executable() -> Path | None:
    """找到本机可用的 Chromium 可执行文件（供 browser-use 这类自己 launch 的组件使用）。"""
    rel_candidates = [
        ("chrome-win", "chrome.exe"),
        ("chrome-linux", "chrome"),
        ("chrome-mac", "Chromium.app", "Contents", "MacOS", "Chromium"),
    ]
    for base in browser_search_dirs():
        if not base.is_dir():
            continue
        for entry in sorted(base.iterdir()):
            if not entry.is_dir() or not entry.name.lower().startswith("chromium"):
                continue
            for rel in rel_candidates:
                exe = entry.joinpath(*rel)
                if exe.is_file():
                    return exe
    return None


async def launch_chromium(playwright: Any, headless: bool = True, channel: str | None = None) -> Any:
    """按兜底顺序启动 Chromium，全部失败时抛出聚合错误。"""
    errors: list[str] = []
    for options in candidate_launch_options(headless=headless, channel=channel):
        try:
            return await playwright.chromium.launch(**options)
        except Exception as exc:  # noqa: BLE001 - 逐个候选尝试，保留首个错误行
            first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            errors.append(f"{options}: {first_line}")
    raise RuntimeError("无法启动 Chromium：" + " | ".join(errors))


def probe_browser_launch() -> tuple[dict[str, Any] | None, str | None]:
    """同步探测一次浏览器能否启动（测试跳过判定用）。返回 (可用参数, 错误信息)。"""
    from playwright.sync_api import sync_playwright

    errors: list[str] = []
    try:
        with sync_playwright() as pw:
            for options in candidate_launch_options(headless=True):
                try:
                    browser = pw.chromium.launch(**options)
                    version = browser.version
                    browser.close()
                    return {"options": options, "version": version}, None
                except Exception as exc:  # noqa: BLE001
                    first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
                    errors.append(f"{options}: {first_line}")
    except Exception as exc:  # noqa: BLE001 - playwright 包缺失等
        return None, f"{type(exc).__name__}: {exc}"
    return None, " | ".join(errors)
