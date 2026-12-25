"""CLI 集成测试（make test-int）：真实子进程 `traceproof start` / `doctor`。"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Sequence
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run_cli(args: Sequence[str], timeout: float = 90) -> subprocess.CompletedProcess[str]:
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


def _json_lines(text: str) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                records.append(parsed)
    return records


def test_cli_start_serves_health() -> None:
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "traceproof", "start", "--port", str(port)],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    body: dict[str, str] | None = None
    try:
        deadline = time.time() + 25
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as resp:
                    if resp.status == 200:
                        body = json.loads(resp.read().decode("utf-8"))
                        break
            except OSError:
                time.sleep(0.25)
        assert body == {"status": "ok", "service": "traceproof", "version": "0.0.1"}, (
            f"server did not become healthy; poll={proc.poll()}"
        )
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


def test_cli_start_reports_port_in_use() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        port = int(blocker.getsockname()[1])
        done = _run_cli(["start", "--port", str(port)], timeout=30)
    assert done.returncode == 1
    assert "已被占用" in (done.stdout + done.stderr)
    records = _json_lines(done.stderr)
    assert any(entry.get("event", "").startswith("server.bind_failed") for entry in records)
    assert all(str(entry.get("trace_id", "")).startswith("tr_") for entry in records)


def test_cli_doctor_json_and_structured_logs() -> None:
    done = _run_cli(["doctor", "--json", "--timeout", "1"])
    assert done.returncode in (0, 1), done.stderr
    data = json.loads(done.stdout)
    names = [c["name"] for c in data["checks"]]
    assert names == ["python", "uv", "sqlite", "build_chain", "playwright", "docker", "model"]
    summary = data["summary"]
    assert summary["pass"] + summary["warn"] + summary["fail"] == len(names)
    assert data["ok"] is (summary["fail"] == 0)

    logs = _json_lines(done.stderr)
    assert logs, f"expected JSON log lines on stderr, got: {done.stderr!r}"
    assert all("trace_id" in entry and "ts" in entry and "level" in entry for entry in logs)
    assert any(str(entry.get("event", "")).startswith("doctor.completed") for entry in logs)


def test_cli_doctor_respects_explicit_trace_id() -> None:
    done = _run_cli(["--trace-id", "tr_integration_001", "doctor", "--json", "--timeout", "1"])
    assert done.returncode in (0, 1)
    logs = _json_lines(done.stderr)
    assert logs and all(entry["trace_id"] == "tr_integration_001" for entry in logs)
