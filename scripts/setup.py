#!/usr/bin/env python3
# ruff: noqa: E501
"""TraceProof 一键安装：后端 uv 同步 + 前端依赖/构建 + doctor 体检。

跨平台（Windows PowerShell / Linux / macOS），不依赖 make 或 bash。
用法（仓库根）：
    uv run --directory backend python ../scripts/setup.py
或经由 scripts/install.sh / scripts/install.ps1。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _say(message: str) -> None:
    print(f"[setup] {message}", flush=True)


def _run(cmd: list[str], *, cwd: Path, env: dict[str, str], label: str) -> None:
    started = time.perf_counter()
    _say(f"{label}: {' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(cwd), env=env, check=True)
    _say(f"{label} 完成，用时 {time.perf_counter() - started:.1f}s")


def _pnpm() -> str:
    for name in ("pnpm", "pnpm.cmd"):
        found = shutil.which(name)
        if found:
            return found
    raise SystemExit("[setup] 未找到 pnpm；请先安装 Node 22 与 pnpm 9.14.4（corepack enable 或 npm i -g pnpm@9.14.4）")


def _uv() -> str:
    found = shutil.which("uv")
    if found:
        return found
    raise SystemExit("[setup] 未找到 uv；请先安装 uv（https://docs.astral.sh/uv/）")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TraceProof 一键安装/构建")
    parser.add_argument("--repo", default=str(REPO), help="仓库根目录（默认脚本所在仓库）")
    parser.add_argument("--skip-backend", action="store_true", help="跳过 uv sync")
    parser.add_argument("--skip-web", action="store_true", help="跳过 pnpm install / build")
    parser.add_argument("--skip-browser", action="store_true", help="跳过 Playwright Chromium 安装")
    parser.add_argument("--skip-doctor", action="store_true", help="跳过 traceproof doctor")
    parser.add_argument(
        "--doctor-best-effort",
        action="store_true",
        help="doctor 失败时只警告，脚本仍返回 0（默认返回 doctor 的退出码）",
    )
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    backend = repo / "backend"
    web = repo / "web"
    if not backend.is_dir() or not web.is_dir():
        raise SystemExit(f"[setup] 不像 TraceProof 仓库：{repo}")
    env = os.environ.copy()
    uv = _uv()
    pnpm = _pnpm()
    started = time.perf_counter()

    if not args.skip_backend:
        _run([uv, "sync", "--frozen", "--directory", str(backend)], cwd=repo, env=env, label="后端依赖")
    if not args.skip_web:
        _run([pnpm, "--dir", str(web), "install", "--frozen-lockfile"], cwd=repo, env=env, label="前端依赖")
        _run([pnpm, "--dir", str(web), "build"], cwd=repo, env=env, label="前端构建")
    if not args.skip_browser:
        # 浏览器回归 / 探索需要 Chromium；与 README 的 playwright install chromium 一致。
        # 失败只告警：控制面、eval 基准与 demo SUT 流程不依赖它，doctor 会如实标 FAIL。
        started_browser = time.perf_counter()
        _say("Chromium 浏览器（已缓存时秒过；首次需下载）：playwright install chromium")
        browser = subprocess.run(
            [uv, "run", "--directory", str(backend), "playwright", "install", "chromium"],
            cwd=str(repo),
            env=env,
        )
        if browser.returncode != 0:
            _say(f"警告：Chromium 安装返回 {browser.returncode}；可稍后手动执行 uv run --directory backend playwright install chromium")
        else:
            _say(f"Chromium 安装完成，用时 {time.perf_counter() - started_browser:.1f}s")
    if not args.skip_doctor:
        try:
            _run(
                [uv, "run", "--directory", str(backend), "traceproof", "doctor"],
                cwd=repo,
                env=env,
                label="doctor 体检",
            )
        except subprocess.CalledProcessError as exc:
            _say(f"doctor 返回 {exc.returncode}；按上面的输出补齐环境后重新运行" + ("（best-effort 继续）" if args.doctor_best_effort else ""))
            if not args.doctor_best_effort:
                return exc.returncode
    _say(f"全部完成，总用时 {time.perf_counter() - started:.1f}s")
    _say("下一步：Linux/macOS 运行 scripts/start.sh；Windows 运行 scripts/start.ps1；或 docker compose -f docker/compose.yaml up --build")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
