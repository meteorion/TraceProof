#!/usr/bin/env python3
# ruff: noqa: E501
"""TraceProof 本地一键启动：可选先拉起 demo SUT，再前台启动控制进程。

默认监听 127.0.0.1:8765（控制面）和 127.0.0.1:8790（demo SUT），数据落在
backend/data/ 下，与 Makefile dev 行为一致。所有参数均可覆盖，便于隔离验证。

用法（仓库根）：
    uv run --directory backend python ../scripts/start_local.py
    uv run --directory backend python ../scripts/start_local.py --no-demo --port 18765
    uv run --directory backend python ../scripts/start_local.py --docker
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _say(message: str) -> None:
    print(f"[start] {message}", flush=True)


def _uv() -> str:
    found = shutil.which("uv")
    if not found:
        raise SystemExit("[start] 未找到 uv；请先运行 scripts/install.sh 或 scripts/install.ps1")
    return found


def _wait_port(host: str, port: int, timeout: float, proc: subprocess.Popen[bytes]) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            if sock.connect_ex((host, port)) == 0:
                return True
        time.sleep(0.25)
    return False


def _wait_health(url: str, timeout: float, proc: subprocess.Popen[bytes]) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=1.5) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.3)
    return False


def _stop(proc: subprocess.Popen[bytes] | None) -> None:
    """终止整棵进程树：uv 会再拉起子 Python，只 terminate uv 会留下孤儿子进程。"""
    if proc is None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
    try:
        proc.wait(timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        pass


def _docker(repo: Path) -> int:
    docker = shutil.which("docker")
    compose = repo / "docker" / "compose.yaml"
    if not docker:
        print("[start] 未找到 docker", file=sys.stderr)
        return 1
    if not compose.is_file():
        print(f"[start] 缺少 {compose}", file=sys.stderr)
        return 1
    return subprocess.call(
        [docker, "compose", "-f", str(compose), "up", "--build"],
        cwd=str(repo),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TraceProof 本地一键启动")
    parser.add_argument("--repo", default=str(REPO), help="仓库根目录")
    parser.add_argument("--config", help="显式配置路径（默认仓库根 config.toml）")
    parser.add_argument("--host", default="127.0.0.1", help="控制面监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765, help="控制面端口（默认 8765）")
    parser.add_argument("--db", help="SQLite 路径（设置 TRACEPROOF_STORAGE__DB_PATH）")
    parser.add_argument("--evidence-root", help="证据目录（设置 TRACEPROOF_EVIDENCE__ROOT）")
    parser.add_argument("--cases-repo", help="cases-repo 目录（设置 TRACEPROOF_CASES_REPO）")
    parser.add_argument("--demo", dest="demo", action="store_true", default=True, help="同时启动 demo SUT（默认）")
    parser.add_argument("--no-demo", dest="demo", action="store_false", help="不启动 demo SUT")
    parser.add_argument("--demo-port", type=int, default=8790, help="demo SUT 端口（默认 8790）")
    parser.add_argument("--demo-base-url", help="覆盖 TRACEPROOF_RUNNER__DEMO_BASE_URL")
    parser.add_argument("--docker", action="store_true", help="改用 docker compose 启动")
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    if args.docker:
        return _docker(repo)
    backend = repo / "backend"
    uv = _uv()
    config = Path(args.config).resolve() if args.config else repo / "config.toml"
    env = os.environ.copy()
    env["TRACEPROOF_CONFIG"] = str(config)
    env["TRACEPROOF_HOST"] = args.host
    env["TRACEPROOF_PORT"] = str(args.port)
    if args.db:
        env["TRACEPROOF_STORAGE__DB_PATH"] = str(Path(args.db).resolve())
    if args.evidence_root:
        env["TRACEPROOF_EVIDENCE__ROOT"] = str(Path(args.evidence_root).resolve())
    if args.cases_repo:
        env["TRACEPROOF_CASES_REPO"] = str(Path(args.cases_repo).resolve())

    demo_base_url = args.demo_base_url
    if demo_base_url:
        env["TRACEPROOF_RUNNER__DEMO_BASE_URL"] = demo_base_url
    elif args.demo and args.demo_port != 8790 and not args.demo_base_url:
        env["TRACEPROOF_RUNNER__DEMO_BASE_URL"] = f"http://127.0.0.1:{args.demo_port}"
    elif args.demo and args.host not in ("127.0.0.1", "localhost", "::1"):
        env["TRACEPROOF_RUNNER__DEMO_BASE_URL"] = f"http://127.0.0.1:{args.demo_port}"

    demo_proc: subprocess.Popen[bytes] | None = None
    control_proc: subprocess.Popen[bytes] | None = None
    # POSIX 下让 uv 自成进程组，_stop 才能 killpg 整棵树；Windows 用 taskkill /T。
    spawn_kwargs: dict[str, object] = {} if os.name == "nt" else {"start_new_session": True}
    try:
        if args.demo:
            demo_script = repo / "examples" / "demo-sut" / "server.py"
            if not demo_script.is_file():
                raise SystemExit(f"[start] 缺少 demo SUT 入口：{demo_script}")
            _say(f"启动 demo SUT：http://127.0.0.1:{args.demo_port}")
            demo_proc = subprocess.Popen(
                [uv, "run", "--directory", str(backend), "python", str(demo_script),
                 "--host", "127.0.0.1", "--port", str(args.demo_port)],
                cwd=str(repo),
                env=env,
                **spawn_kwargs,
            )
            if not _wait_port("127.0.0.1", args.demo_port, 30, demo_proc):
                raise SystemExit(f"[start] demo SUT 未能在 30s 内监听 {args.demo_port}")
        _say(f"启动控制面：http://{args.host}:{args.port}（健康检查 /api/health）")
        control_proc = subprocess.Popen(
            [uv, "run", "--directory", str(backend), "traceproof", "start"],
            cwd=str(repo),
            env=env,
            **spawn_kwargs,
        )
        health = f"http://127.0.0.1:{args.port}/api/health"
        if not _wait_health(health, 45, control_proc):
            if control_proc.poll() is None:
                _say("45s 内未通过 /api/health（继续等待进程输出；按 Ctrl+C 停止）")
        else:
            _say(f"控制面已就绪：{health}；按 Ctrl+C 停止")
        return control_proc.wait()
    except KeyboardInterrupt:
        _say("收到中断，正在停止…")
        return 130
    finally:
        _stop(control_proc)
        _stop(demo_proc)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
