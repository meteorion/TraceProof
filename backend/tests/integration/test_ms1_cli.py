"""MS1 CLI 集成测试（G1-4）：真实子进程 `traceproof db upgrade / task ... / audit verify`。"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from traceproof.db.migrate import head_revision

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]


def _run_cli(args: Sequence[str], timeout: float = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "traceproof", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def test_cli_db_upgrade_and_task_create_start_cancel(tmp_path: Path) -> None:
    db = tmp_path / "cli.db"

    upgraded = _run_cli(["db", "upgrade", "--db", str(db)])
    assert upgraded.returncode == 0, upgraded.stderr
    assert head_revision() in upgraded.stdout
    assert db.is_file()

    created = _run_cli(
        [
            "task",
            "create",
            "--type",
            "generate",
            "--env",
            "demo",
            "--project",
            "demo",
            "--file",
            "examples/prd/settlement.md",
            "--db",
            str(db),
            "--json",
        ]
    )
    assert created.returncode == 0, created.stderr
    payload = json.loads(created.stdout)
    generate_id = payload["task_id"]
    assert payload["status"] == "waiting_human"
    assert payload["created"] is True
    assert payload["entry"] == "prd"
    assert payload["stages"][0]["key"] == "intake"
    assert len(payload["stages"]) == 7

    # waiting_human 任务不能 start
    bad_start = _run_cli(["task", "start", generate_id, "--db", str(db)])
    assert bad_start.returncode == 1
    assert "pending_execution" in bad_start.stderr

    # 幂等键：相同 key 重复创建只生成一个任务
    first = _run_cli(
        [
            "task",
            "create",
            "--type",
            "regression",
            "--env",
            "demo",
            "--project",
            "demo",
            "--idempotency-key",
            "cli-idem-1",
            "--db",
            str(db),
            "--json",
        ]
    )
    assert first.returncode == 0, first.stderr
    first_payload = json.loads(first.stdout)
    reg_id = first_payload["task_id"]
    assert first_payload["status"] == "pending_execution"
    assert first_payload["created"] is True

    replay = _run_cli(
        [
            "task",
            "create",
            "--type",
            "regression",
            "--env",
            "demo",
            "--project",
            "demo",
            "--idempotency-key",
            "cli-idem-1",
            "--db",
            str(db),
            "--json",
        ]
    )
    assert replay.returncode == 0, replay.stderr
    replay_payload = json.loads(replay.stdout)
    assert replay_payload["task_id"] == reg_id
    assert replay_payload["created"] is False
    assert replay_payload["status"] == "pending_execution"

    # 文本模式幂等重放提示
    replay_text = _run_cli(
        [
            "task",
            "create",
            "--type",
            "regression",
            "--env",
            "demo",
            "--project",
            "demo",
            "--idempotency-key",
            "cli-idem-1",
            "--db",
            str(db),
        ]
    )
    assert replay_text.returncode == 0
    assert "幂等重放" in replay_text.stdout

    started = _run_cli(["task", "start", reg_id, "--db", str(db), "--json"])
    assert started.returncode == 0, started.stderr
    assert json.loads(started.stdout) == {"task_id": reg_id, "status": "queued"}

    detail = _run_cli(["task", "get", reg_id, "--db", str(db), "--json"])
    assert detail.returncode == 0, detail.stderr
    detail_payload = json.loads(detail.stdout)
    assert detail_payload["task"]["status"] == "queued"
    assert [s["key"] for s in detail_payload["stages"]] == [
        "intake",
        "queue_run",
        "execute",
        "verify",
        "report",
        "human_confirm",
        "baseline",
    ]

    cancelled = _run_cli(["task", "cancel", reg_id, "--reason", "cli 测试取消", "--db", str(db), "--json"])
    assert cancelled.returncode == 0, cancelled.stderr
    assert json.loads(cancelled.stdout) == {"task_id": reg_id, "status": "cancelled"}

    after_cancel = json.loads(_run_cli(["task", "get", reg_id, "--db", str(db), "--json"]).stdout)
    assert after_cancel["task"]["status"] == "cancelled"
    assert after_cancel["events"][-1]["type"] == "task.cancelled"
    assert after_cancel["events"][-1]["payload"]["reason"] == "cli 测试取消"

    # 文本模式 task get 输出关键区块
    text_get = _run_cli(["task", "get", generate_id, "--db", str(db)])
    assert text_get.returncode == 0
    assert generate_id in text_get.stdout
    assert "waiting_human" in text_get.stdout
    assert "阶段：" in text_get.stdout

    unknown = _run_cli(["task", "get", "TASK-000000-999", "--db", str(db)])
    assert unknown.returncode == 1
    assert "TASK-000000-999" in unknown.stderr


def test_cli_audit_verify_ok_and_detects_tamper(tmp_path: Path) -> None:
    db = tmp_path / "audit.db"
    created = _run_cli(
        [
            "task",
            "create",
            "--type",
            "eval",
            "--env",
            "demo",
            "--project",
            "demo",
            "--db",
            str(db),
            "--json",
        ]
    )
    assert created.returncode == 0, created.stderr

    ok = _run_cli(["audit", "verify", "--db", str(db), "--json"])
    assert ok.returncode == 0, ok.stderr
    report = json.loads(ok.stdout)
    assert report["ok"] is True
    assert report["event"]["ok"] is True
    assert report["event"]["count"] == 2  # task.created + task.confirmed（未 auto_start）
    assert report["audit"]["ok"] is True
    assert report["audit"]["count"] == 2  # task.create + task.confirm

    text_ok = _run_cli(["audit", "verify", "--db", str(db)])
    assert text_ok.returncode == 0
    assert "事件链：" in text_ok.stdout and "OK" in text_ok.stdout
    assert "审计链：" in text_ok.stdout

    # 篡改第一条事件的 payload：链校验失败且退出码 1
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE event SET payload_json = ? WHERE seq = (SELECT MIN(seq) FROM event)",
            (json.dumps({"tampered": True}, ensure_ascii=False),),
        )
        conn.commit()

    tampered = _run_cli(["audit", "verify", "--db", str(db), "--json"])
    assert tampered.returncode == 1
    broken = json.loads(tampered.stdout)
    assert broken["ok"] is False
    assert broken["event"]["ok"] is False
    assert broken["event"]["problems"]
    assert broken["audit"]["ok"] is True

    text_broken = _run_cli(["audit", "verify", "--db", str(db)])
    assert text_broken.returncode == 1
    assert "FAIL" in text_broken.stdout
    assert "[event]" in text_broken.stderr
