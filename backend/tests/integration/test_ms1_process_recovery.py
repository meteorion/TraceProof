"""MS1 真进程恢复测试（G1-5）。

杀进程重启后过期 running 阶段以新 attempt 恢复；waiting_human 不丢；已完成阶段不重复提交。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http(method: str, url: str, payload: dict | None = None, timeout: float = 5.0) -> tuple[int, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return exc.code, json.loads(raw) if raw else {}


class ServerProcess:
    def __init__(self, db: Path, name: str, *, stage_delay_ms: int, lease_ttl_s: float) -> None:
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.log_path = db.parent / f"{name}.log"
        env = dict(os.environ)
        env["TRACEPROOF_STORAGE__DB_PATH"] = str(db)
        env["TRACEPROOF_FAKE_STAGE_DELAY_MS"] = str(stage_delay_ms)
        env["TRACEPROOF_WORKER_LEASE_TTL_S"] = str(lease_ttl_s)
        env["TRACEPROOF_EXECUTOR"] = "fake"
        self._log = self.log_path.open("w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "traceproof", "start", "--port", str(self.port)],
            cwd=REPO_ROOT,
            env=env,
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )

    def log_tail(self) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
        except OSError:
            return ""

    def wait_health(self, timeout: float = 30.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                pytest.fail(f"服务提前退出 code={self.proc.returncode}\n{self.log_tail()}")
            try:
                status, body = _http("GET", f"{self.base}/api/health", timeout=1.0)
                if status == 200 and body.get("status") == "ok":
                    return
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(0.15)
        pytest.fail(f"服务未在 {timeout}s 内就绪\n{self.log_tail()}")

    def kill(self) -> None:
        """模拟进程被强杀（不做优雅退出）。"""
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)
        self._log.close()

    def terminate(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        if not self._log.closed:
            self._log.close()


def _wait_detail(
    server: ServerProcess,
    task_id: str,
    predicate,
    *,
    description: str,
    timeout: float = 30.0,
) -> dict:
    deadline = time.monotonic() + timeout
    detail: dict = {}
    while time.monotonic() < deadline:
        status, body = _http("GET", f"{server.base}/api/tasks/{task_id}", timeout=2.0)
        if status == 200:
            detail = body
            if predicate(detail):
                return detail
        time.sleep(0.05)
    task = detail.get("task", {})
    pytest.fail(
        f"等待超时（{description}）：status={task.get('status')} current_stage={task.get('current_stage')}\n"
        f"{server.log_tail()}"
    )


def test_kill_and_restart_recovers_running_stage_and_keeps_waiting_human(tmp_path: Path) -> None:
    db = tmp_path / "recovery.db"
    # 每阶段 600ms，租约 0.8s（心跳间隔 ~0.27s）：杀进程后租约很快过期，恢复无需等 30s
    servers: list[ServerProcess] = []
    try:
        # ---------- 第一次启动：跑到 execute 阶段中途
        s1 = ServerProcess(db, "server1", stage_delay_ms=600, lease_ttl_s=0.8)
        servers.append(s1)
        s1.wait_health()

        status, created = _http(
            "POST",
            f"{s1.base}/api/tasks",
            {
                "type": "regression",
                "project_id": "demo",
                "env": "demo",
                "auto_start": True,
            },
        )
        assert status == 201, created
        task_id = created["task_id"]

        before_kill = _wait_detail(
            s1,
            task_id,
            lambda d: d["task"]["status"] == "running" and d["task"]["current_stage"] == "execute",
            description="进入 execute 阶段",
        )
        assert before_kill["stages"][0]["status"] == "done"
        assert before_kill["stages"][1]["status"] == "done"
        assert before_kill["stages"][2]["status"] == "running"
        assert before_kill["stages"][2]["attempt"] == 1

        # 强杀（阶段执行中，结果未提交）
        s1.kill()

        # ---------- 第二次启动：过期 running 阶段以新 attempt 恢复，推进到 waiting_human
        s2 = ServerProcess(db, "server2", stage_delay_ms=600, lease_ttl_s=0.8)
        servers.append(s2)
        s2.wait_health()

        waiting = _wait_detail(
            s2,
            task_id,
            lambda d: d["task"]["status"] == "waiting_human",
            description="恢复后推进到 waiting_human",
            timeout=30.0,
        )
        stages = {stage["key"]: stage for stage in waiting["stages"]}
        assert stages["intake"]["status"] == "done"
        assert stages["intake"]["attempt"] == 1
        assert stages["queue_run"]["status"] == "done"
        assert stages["queue_run"]["attempt"] == 1
        # 被强杀的 execute 阶段：新 attempt 重放成功
        assert stages["execute"]["status"] == "done"
        assert stages["execute"]["attempt"] == 2
        assert stages["verify"]["status"] == "done"
        assert stages["report"]["status"] == "done"
        assert stages["human_confirm"]["status"] == "waiting_human"
        assert stages["baseline"]["status"] == "pending"

        # 被杀 attempt 的 stage_run 标记 abandoned，新 attempt committed
        runs_by_key: dict[str, list[dict]] = {}
        for item in waiting["stage_runs"]:
            runs_by_key.setdefault(item["stage_key"], []).append(item)
        assert [r["outcome"] for r in runs_by_key["execute"]] == ["abandoned", "committed"]
        assert [r["attempt"] for r in runs_by_key["execute"]] == [1, 2]
        # 已完成阶段不重复提交
        for key in ("intake", "queue_run", "verify", "report"):
            assert [r["outcome"] for r in runs_by_key[key]] == ["committed"], key
            assert [r["attempt"] for r in runs_by_key[key]] == [1], key

        event_types = [event["type"] for event in waiting["events"]]
        completed_keys = [
            event["payload"]["stage_key"] for event in waiting["events"] if event["type"] == "stage.completed"
        ]
        assert Counter(completed_keys) == Counter(
            {"intake": 1, "queue_run": 1, "execute": 1, "verify": 1, "report": 1}
        )
        assert event_types.count("human.requested") == 1
        started_events = [
            event
            for event in waiting["events"]
            if event["type"] == "stage.started" and event["payload"].get("stage_key") == "execute"
        ]
        assert len(started_events) == 2
        assert started_events[-1]["payload"].get("recovered") is True
        assert started_events[-1]["payload"].get("attempt") == 2
        # 被杀 attempt 未提交的 Run 不重复累积
        assert waiting["run_summary"]["total_runs"] == 2
        assert waiting["run_summary"]["cost_usd"] == 0.03

        assert len(waiting["human_tasks"]) == 1
        human = waiting["human_tasks"][0]
        assert human["status"] == "pending"
        assert human["kind"] == "confirm_verdict"
        human_id = human["id"]
        events_before = len(waiting["events"])

        # ---------- 第三次启动：waiting_human 不丢、人工待办仍在、不产生重复事件
        s2.kill()
        s3 = ServerProcess(db, "server3", stage_delay_ms=300, lease_ttl_s=0.8)
        servers.append(s3)
        s3.wait_health()
        time.sleep(1.0)  # 给 worker 若干轮询周期，确认不会认领 waiting_human 任务

        status, persisted = _http("GET", f"{s3.base}/api/tasks/{task_id}")
        assert status == 200
        assert persisted["task"]["status"] == "waiting_human"
        assert persisted["task"]["current_stage"] == "human_confirm"
        assert len(persisted["human_tasks"]) == 1
        assert persisted["human_tasks"][0]["id"] == human_id
        assert persisted["human_tasks"][0]["status"] == "pending"
        assert len(persisted["events"]) == events_before
        assert all(stage["status"] != "running" for stage in persisted["stages"])

        # 重启后人工 resolve → 继续 baseline → succeeded
        status, resolved = _http(
            "POST",
            f"{s3.base}/api/human-tasks/{human_id}/resolve",
            {"decision": "confirm", "comment": "重启后人工确认"},
        )
        assert status == 200, resolved
        assert resolved["task_status"] == "queued"

        final = _wait_detail(
            s3,
            task_id,
            lambda d: d["task"]["status"] == "succeeded",
            description="resolve 后完成 baseline",
            timeout=20.0,
        )
        assert all(stage["status"] == "done" for stage in final["stages"])
        assert final["stages"][6]["attempt"] == 1
        assert final["events"][-1]["type"] == "task.succeeded"
        assert final["run_summary"]["total_runs"] == 2

        s3.terminate()

        # ---------- 哈希链在多次杀进程重启后依然完整
        chained = subprocess.run(
            [sys.executable, "-m", "traceproof", "audit", "verify", "--db", str(db), "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        assert chained.returncode == 0, chained.stdout + chained.stderr
        report = json.loads(chained.stdout)
        assert report["ok"] is True
        assert report["event"]["count"] == len(final["events"])
        assert report["audit"]["count"] == 4  # create / confirm / start(auto) / human.resolve
    finally:
        for server in servers:
            server.terminate()
