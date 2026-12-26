"""G0-6 S4 集成测试：杀掉 worker 进程后重启，任务恢复且已完成阶段不重复提交。"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from traceproof.spikes.s4_lease import LeaseStore

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
MODULE = "traceproof.spikes.s4_lease"
TASK_ID = "ST-CRASH-1"


def _pump(stream: Any, target: queue.Queue[str]) -> None:
    for line in stream:
        target.put(line)


def _read_until(proc: subprocess.Popen[str], predicate: Any, timeout: float = 25.0) -> list[dict[str, Any]]:
    """读取 worker 的 JSON 事件行，直到 predicate(event) 为真或进程退出 / 超时。"""
    assert proc.stdout is not None
    lines: queue.Queue[str] = queue.Queue()
    reader = threading.Thread(target=_pump, args=(proc.stdout, lines), daemon=True)
    reader.start()
    events: list[dict[str, Any]] = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            line = lines.get(timeout=0.2)
        except queue.Empty:
            if proc.poll() is not None and not reader.is_alive():
                break
            continue
        text = line.strip()
        if not text.startswith("{"):
            continue
        event = json.loads(text)
        events.append(event)
        if predicate(event):
            return events
    return events


def test_kill_worker_then_recover_without_duplicate_stage_commit(tmp_path: Path) -> None:
    db = tmp_path / "spike.db"
    w1 = subprocess.Popen(
        [
            sys.executable,
            "-m",
            MODULE,
            "--db",
            str(db),
            "--owner",
            "w1",
            "--lease-ttl",
            "1.5",
            "--stage-delay",
            "0.35",
            "--once",
            "--enqueue",
            "s1",
            "s2",
            "s3",
            "--task-id",
            TASK_ID,
        ],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        events_w1 = _read_until(
            w1,
            lambda event: event.get("event") == "stage_started" and event.get("stage_key") == "s2",
        )
        reached_s2 = any(
            event.get("event") == "stage_started" and event.get("stage_key") == "s2" for event in events_w1
        )
        if not reached_s2:
            w1.kill()
            _, err = w1.communicate(timeout=10)
            pytest.fail(f"w1 未到达 s2：events={events_w1} stderr={err[-1500:]}")
        # 此时 s1 已提交、s2 正在执行 → 硬杀 w1（模拟控制进程崩溃）
        w1.kill()
        w1.wait(timeout=10)
    finally:
        if w1.poll() is None:
            w1.kill()
            w1.wait(timeout=5)
        for stream in (w1.stdout, w1.stderr):
            if stream is not None:
                stream.close()

    store = LeaseStore(db)
    try:
        crashed = store.get_task(TASK_ID)
        assert crashed is not None
        assert crashed["status"] == "running"
        assert crashed["attempts"] == 1
        assert [(c["stage_key"], c["committed_by"]) for c in crashed["committed"]] == [("s1", "w1")]
        assert [(r["stage_key"], r["outcome"]) for r in crashed["stage_runs"]] == [
            ("s1", "committed"),
            ("s2", "started"),
        ]
    finally:
        store.close()

    # 重启 worker（不同 owner，等待旧租约过期后接管）
    restarted_at = time.time()
    w2 = subprocess.run(
        [
            sys.executable,
            "-m",
            MODULE,
            "--db",
            str(db),
            "--owner",
            "w2",
            "--lease-ttl",
            "1.5",
            "--stage-delay",
            "0.05",
            "--poll-interval",
            "0.05",
            "--once",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=40,
        check=False,
    )
    elapsed = time.time() - restarted_at
    assert w2.returncode == 0, w2.stderr
    assert "Traceback" not in w2.stderr
    events_w2 = [json.loads(line) for line in w2.stdout.splitlines() if line.strip().startswith("{")]
    claimed = next(event for event in events_w2 if event.get("event") == "task_claimed")
    assert claimed["attempt"] == 2 and claimed["owner"] == "w2"
    skipped = [event for event in events_w2 if event.get("event") == "stage_skipped"]
    assert [(event["stage_key"], event["reason"]) for event in skipped] == [("s1", "already_committed")]
    assert elapsed >= 0.3, "w2 应等待旧租约过期后再接管"

    store = LeaseStore(db)
    try:
        final = store.get_task(TASK_ID)
        assert final is not None
        assert final["status"] == "done"
        assert final["attempts"] == 2
        assert final["stage_cursor"] == 3
        assert [(c["stage_key"], c["committed_by"], c["attempt"]) for c in final["committed"]] == [
            ("s1", "w1", 1),
            ("s2", "w2", 2),
            ("s3", "w2", 2),
        ]
        # 已完成阶段 s1 只执行过 1 次，副作用保持 w1 首次写入的值（不重复生效）
        assert [e["value"] for e in final["effects"]] == ["s1:w1:1", "s2:w2:2", "s3:w2:2"]
        s1_runs = [run for run in final["stage_runs"] if run["stage_key"] == "s1"]
        assert len(s1_runs) == 1 and s1_runs[0]["outcome"] == "committed"
        s2_runs = [(run["owner"], run["outcome"]) for run in final["stage_runs"] if run["stage_key"] == "s2"]
        assert s2_runs == [("w1", "abandoned"), ("w2", "committed")]
        assert store.journal_mode() == "wal"
    finally:
        store.close()
