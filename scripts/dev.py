"""本地开发启动器：同时拉起控制进程与 Web dev server，Ctrl+C 一起退出。

由 `make dev` 调用：`uv run --directory backend python ../scripts/dev.py`。
仅用标准库，不依赖第三方包。

端口策略：默认 127.0.0.1:8765（执行计划 §3.5）；若被占用则顺延到下一个空闲端口，
并把实际端口通过 TRACEPROOF_PORT 同时传给控制进程与 Vite（代理目标同步）。
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFERRED_API_PORT = int(os.environ.get("TRACEPROOF_PORT", "8765"))
WEB_PORT = 5173


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _pick_api_port(preferred: int) -> tuple[int, bool]:
    for port in range(preferred, preferred + 20):
        if _port_free(port):
            return port, port != preferred
    print(f"[dev] {preferred}–{preferred + 19} 端口均被占用，无法启动", flush=True)
    raise SystemExit(1)


def _prefix_pipe(prefix: str, proc: subprocess.Popen[bytes]) -> threading.Thread:
    def run() -> None:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            sys.stdout.write(f"[{prefix}] {line}\n")
            sys.stdout.flush()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def _spawn(cmd: list[str], env: dict[str, str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        **(
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            if os.name == "nt"
            else {"start_new_session": True}
        ),
    )


def _kill_tree(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def main() -> int:
    if os.name == "nt" and shutil.which("pnpm") is None:
        print("[dev] 找不到 pnpm，请先安装 pnpm 9 并确保在 PATH 中", flush=True)
        return 1

    api_port, shifted = _pick_api_port(PREFERRED_API_PORT)
    if shifted:
        print(f"[dev] 端口 {PREFERRED_API_PORT} 被占用，改用 {api_port}", flush=True)
    env = os.environ.copy()
    env["TRACEPROOF_PORT"] = str(api_port)

    api_cmd = ["uv", "run", "--directory", str(ROOT / "backend"), "python", "-m", "traceproof", "start"]
    web_cmd = ["pnpm", "--dir", str(ROOT / "web"), "dev"]
    if os.name == "nt":
        web_cmd = ["cmd", "/c", *web_cmd]

    print(f"[dev] api  http://127.0.0.1:{api_port}", flush=True)
    print(f"[dev] web  http://127.0.0.1:{WEB_PORT}  (代理 /api -> 127.0.0.1:{api_port})", flush=True)

    api = _spawn(api_cmd, env)
    web: subprocess.Popen[bytes] | None = None
    _prefix_pipe("api", api)

    def start_web() -> None:
        nonlocal web
        web = _spawn(web_cmd, env)
        _prefix_pipe("web", web)

    # Web 与 API 并行启动；一方异常退出则整体退出，避免假活着
    threading.Thread(target=start_web, daemon=True).start()

    try:
        while True:
            if api.poll() is not None:
                print(f"[dev] api 已退出（code={api.returncode}）", flush=True)
                break
            if web is not None and web.poll() is not None:
                print(f"[dev] web 已退出（code={web.returncode}）", flush=True)
                break
            threading.Event().wait(0.3)
    except KeyboardInterrupt:
        print("\n[dev] 收到中断，正在停止…", flush=True)
    finally:
        _kill_tree(web)
        _kill_tree(api)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
