"""G0-6 S3 集成测试：单进程同时托管 Vite 构建产物 + 内嵌 worker 推进任务。"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
DIST_INDEX = REPO_ROOT / "web" / "dist" / "index.html"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _request(method: str, url: str, body: object | None = None, timeout: float = 10) -> tuple[int, bytes]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


def test_single_process_hosts_spa_and_embedded_worker(tmp_path: Path) -> None:
    if not DIST_INDEX.is_file():
        pytest.skip("web/dist 未构建：先执行 `pnpm --dir web build`（或 make check）")

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env.update(
        {
            "TRACEPROOF_SPIKE_WORKER": "1",
            "TRACEPROOF_SPIKE_DB": str(tmp_path / "spike.db"),
            "TRACEPROOF_SPIKE_STAGE_DELAY_MS": "30",
        }
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "traceproof", "start", "--port", str(port)],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        deadline = time.time() + 30
        health: dict[str, object] | None = None
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                status, raw = _request("GET", f"{base}/api/health", timeout=1)
            except OSError:
                time.sleep(0.2)
                continue
            if status == 200:
                health = json.loads(raw.decode("utf-8"))
                break
            time.sleep(0.2)
        assert health is not None and health["status"] == "ok", f"控制进程未就绪（poll={proc.poll()}）"

        # 同一进程同一端口：SPA 页面与静态资源
        status, raw = _request("GET", f"{base}/")
        html = raw.decode("utf-8")
        assert status == 200
        assert '<div id="root">' in html
        asset_match = re.search(r'src="(/assets/[^"]+\.js)"', html)
        assert asset_match, "构建产物应引用 /assets/*.js"
        asset_status, asset_raw = _request("GET", base + asset_match.group(1))
        assert asset_status == 200 and len(asset_raw) > 1000

        # 内嵌 worker：创建任务后由同一进程推进到 done
        status, raw = _request("POST", f"{base}/api/spike/tasks", {"stages": ["s1", "s2", "s3"]})
        assert status == 201, raw
        created = json.loads(raw.decode("utf-8"))
        assert created["status"] == "pending" and created["stages"] == ["s1", "s2", "s3"]
        task_id = str(created["task_id"])

        snapshot: dict[str, object] | None = None
        deadline = time.time() + 15
        while time.time() < deadline:
            status, raw = _request("GET", f"{base}/api/spike/tasks/{task_id}")
            assert status == 200
            snapshot = json.loads(raw.decode("utf-8"))
            if snapshot["status"] == "done":
                break
            time.sleep(0.05)
        assert snapshot is not None and snapshot["status"] == "done", snapshot
        committed = snapshot["committed"]
        effects = snapshot["effects"]
        assert [item["stage_key"] for item in committed] == ["s1", "s2", "s3"]
        assert [item["value"] for item in effects] == ["s1:embedded:1", "s2:embedded:1", "s3:embedded:1"]
        assert snapshot["attempts"] == 1 and snapshot["stage_cursor"] == 3
        assert snapshot["lease_owner"] is None

        # 参数校验与 404
        status, _ = _request("POST", f"{base}/api/spike/tasks", {"stages": ["bad stage!"]})
        assert status == 422
        status, _ = _request("POST", f"{base}/api/spike/tasks", {"stages": []})
        assert status == 422
        status, _ = _request("GET", f"{base}/api/spike/tasks/ST-missing")
        assert status == 404
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        assert proc.stdout is not None and proc.stderr is not None
        out = proc.stdout.read()
        err = proc.stderr.read()
        for stream in (proc.stdout, proc.stderr):
            stream.close()
    assert "worker_tick_failed" not in out, out
    assert "Traceback" not in err, err[-2000:]
