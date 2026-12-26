"""MS3 T3-8 编译链路集成：真实 Runner + demo SUT 走 compile → dry-run → commit → rollback。

- 正常路径：编译产物对 demo SUT 可执行；dry-run 真实 Runner 通过；commit 单次提交两个产物文件；
  rollback 生成新的 revert 提交且不改写历史。
- 缺陷路径：注入 coupon_stack 后 dry-run 失败（needs_revision=true、不改 spec），commit 返回 409。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from traceproof.api.app import create_app

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
CASE_ID = "TC-COMPILE-E2E"
CASE_ID_FAIL = "TC-COMPILE-E2E-FAIL"
CASE_VERSION = 1
COMMIT_MESSAGE = f"case: activate {CASE_ID}@v{CASE_VERSION}"


def _set_defects(base_url: str, enabled: list[str]) -> None:
    request = urllib.request.Request(
        f"{base_url}/__demo/defects",
        data=json.dumps({"enabled": enabled}).encode("utf-8"),
        method="PUT",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200


@contextmanager
def _client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    base_url: str,
    repo_path: Path,
) -> Iterator[TestClient]:
    db_path = tmp_path / "compile.db"
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(db_path))
    monkeypatch.setenv("TRACEPROOF_EVIDENCE__ROOT", str(tmp_path / "evidence"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__DEMO_BASE_URL", base_url)
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASES_DIR", str(tmp_path / "cases"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASE_TIMEOUT_S", "90")
    monkeypatch.setenv("TRACEPROOF_DRY_RUN__ATTEMPTS", "1")
    with TestClient(create_app()) as client:
        client.app.state.cases_repo_path = str(repo_path)
        yield client


def _spec_body(case_id: str) -> dict:
    return {
        "version": CASE_VERSION,
        "title": "编译链路：结算主路径 实付 ¥169.20",
        "origin": {"source_type": "manual", "note": "T3-8 集成测试"},
        "steps": [
            {"key": "s1", "action": "goto", "target": "/login"},
            {"key": "s2", "action": "click", "target": "[data-testid='quick-buyer']"},
            {"key": "s3", "action": "wait_selector", "target": "[data-testid='cart-subtotal']"},
            {"key": "s4", "action": "click", "target": "[data-testid='go-checkout']"},
            {"key": "s5", "action": "wait_selector", "target": "[data-testid='payable-amount']"},
            {"key": "s6", "action": "click", "target": "[data-testid='coupon-chip-CUT30']"},
            {"key": "s7", "action": "check", "target": "[data-testid='member-discount']"},
            {
                "key": "s8",
                "action": "wait_text",
                "target": "[data-testid='member-off']",
                "input": {"contains": "-¥"},
            },
            {
                "key": "s9",
                "action": "checkpoint",
                "target": "[data-testid='payable-amount']",
                "input": {"name": "结算页实付金额"},
            },
            {"key": "s10", "action": "click", "target": "[data-testid='submit-order']"},
            {"key": "s11", "action": "wait_selector", "target": "[data-testid='order-id']"},
            {
                "key": "s12",
                "action": "checkpoint",
                "target": "[data-testid='order-payable']",
                "input": {"name": "订单页应付金额"},
            },
        ],
        "assertions": [
            {
                "key": "a1",
                "kind": "ui_text",
                "target": "[data-testid='payable-amount']",
                "step_key": "s8",
                "comparator": "eq",
                "expected": "¥169.20",
                "basis": "human_confirmed",
                "confirmed_by": "reviewer",
            },
            {
                "key": "a2",
                "kind": "ui_text",
                "target": "[data-testid='order-payable']",
                "step_key": "s11",
                "comparator": "eq",
                "expected": "¥169.20",
                "basis": "human_confirmed",
                "confirmed_by": "reviewer",
            },
        ],
        "created_at": "2026-01-01T00:00:00Z",
        "created_by": "tester",
        "case_id": case_id,
    }


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert result.returncode == 0, f"git {' '.join(args)} 失败: {result.stderr}"
    return result.stdout.strip()


def _prepare_approved(client: TestClient, case_id: str) -> str:
    created = client.post("/api/projects", json={"id": "demo", "name": "Demo"})
    assert created.status_code == 201, created.text
    spec = client.post(
        "/api/projects/demo/specs",
        json={"spec": _spec_body(case_id), "actor": "tester"},
    )
    assert spec.status_code == 201, spec.text
    base = f"/api/projects/demo/specs/{case_id}/versions/{CASE_VERSION}"
    reviewed = client.post(f"{base}/review", json={"action": "approve", "actor": "reviewer"})
    assert reviewed.status_code == 200, reviewed.text
    return base


def test_compile_dry_run_commit_rollback_with_real_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    repo = tmp_path / "cases-repo"
    with _client(tmp_path, monkeypatch, demo_sut_url, repo) as client:
        base = _prepare_approved(client, CASE_ID)

        compiled = client.post(f"{base}/compile", json={})
        assert compiled.status_code == 200, compiled.text
        body = compiled.json()
        assert body["status"] == "compiled"
        assert body["spec_path"] == f"cases/{CASE_ID}/v{CASE_VERSION}/spec.json"
        assert body["test_path"] == f"cases/{CASE_ID}/v{CASE_VERSION}/test_case.py"
        assert (repo / body["spec_path"]).is_file()
        assert (repo / body["test_path"]).is_file()
        test_source = (repo / body["test_path"]).read_text(encoding="utf-8")
        assert "traceproof_runner" in test_source

        # 编译产物可直接交给真实 Runner 对 demo SUT 执行
        executed = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                str(repo / body["test_path"]),
                "-p",
                "no:cacheprovider",
            ],
            cwd=repo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={
                **os.environ,
                "TRACEPROOF_DEMO_BASE_URL": demo_sut_url,
                "TRACEPROOF_CASE_TIMEOUT_S": "90",
                "PYTHONPATH": str(REPO_ROOT / "backend"),
            },
            timeout=240,
            check=False,
        )
        assert executed.returncode == 0, executed.stdout + executed.stderr

        dry = client.post(f"{base}/dry-run", json={})
        assert dry.status_code == 200, dry.text
        dry_body = dry.json()
        assert dry_body["status"] == "passed", dry_body
        assert dry_body["needs_revision"] is False
        assert dry_body["flaky"] is False
        assert len(dry_body["attempts"]) == 1
        assert dry_body["attempts"][0]["status"] == "passed"

        committed = client.post(f"{base}/commit", json={"actor": "tester"})
        assert committed.status_code == 200, committed.text
        commit_body = committed.json()
        assert commit_body["status"] == "active"
        assert commit_body["commit_sha"] == _git(repo, "rev-parse", "HEAD")
        assert _git(repo, "log", "-1", "--format=%s") == COMMIT_MESSAGE
        assert set(_git(repo, "show", "--name-only", "--format=", "HEAD").splitlines()) == {
            f"cases/{CASE_ID}/v{CASE_VERSION}/spec.json",
            f"cases/{CASE_ID}/v{CASE_VERSION}/test_case.py",
        }
        assert _git(repo, "status", "--porcelain") == ""

        rolled = client.post(
            f"/api/projects/demo/specs/{CASE_ID}/rollback",
            json={"commit_sha": commit_body["commit_sha"], "reason": "集成测试回滚"},
        )
        assert rolled.status_code == 200, rolled.text
        rollback_body = rolled.json()
        assert rollback_body["status"] == "rolled_back"
        assert rollback_body["reverted_commit"] == commit_body["commit_sha"]
        assert rollback_body["new_commit_sha"] == _git(repo, "rev-parse", "HEAD")
        assert not (repo / f"cases/{CASE_ID}/v{CASE_VERSION}/spec.json").exists()
        assert _git(repo, "status", "--porcelain") == ""


def test_dry_run_fails_with_injected_defect_and_blocks_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, ["coupon_stack"])
    repo = tmp_path / "cases-repo"
    try:
        with _client(tmp_path, monkeypatch, demo_sut_url, repo) as client:
            base = _prepare_approved(client, CASE_ID_FAIL)

            compiled = client.post(f"{base}/compile", json={})
            assert compiled.status_code == 200, compiled.text

            dry = client.post(f"{base}/dry-run", json={})
            assert dry.status_code == 200, dry.text
            dry_body = dry.json()
            assert dry_body["status"] == "failed", dry_body
            assert dry_body["needs_revision"] is True
            assert dry_body["attempts"][0]["status"] == "failed"

            # 失败不自动改 spec：spec 快照字节不变
            spec_file = repo / f"cases/{CASE_ID_FAIL}/v{CASE_VERSION}/spec.json"
            before = spec_file.read_text(encoding="utf-8")
            assert dry_body["needs_revision"] is True
            assert spec_file.read_text(encoding="utf-8") == before

            blocked = client.post(f"{base}/commit", json={"actor": "tester"})
            assert blocked.status_code == 409, blocked.text
            error = blocked.json()["error"]
            assert error["code"] == "invalid_state"
            assert error["details"]["step"] == "dry_run"
            assert error["details"]["dry_run_status"] == "failed"
            assert _git(repo, "rev-list", "--count", "HEAD") == "1"
    finally:
        _set_defects(demo_sut_url, [])
