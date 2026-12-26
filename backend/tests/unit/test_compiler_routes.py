"""编译 / dry-run / commit / rollback 路由测试（T3-8，G3-6）。

通过 ``api_client`` 走真实 HTTP 路由 + 临时 SQLite + 临时 cases-repo（临时目录内 git init），
Runner 用 monkeypatch 替换 ``traceproof.generation.dry_run.run_cases``，不依赖真实浏览器 / 共享 data/。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from traceproof.api.compile_routes import CompileService
from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.db.base import utcnow
from traceproof.db.models import ArtifactRow, AuditRow, CaseEntityRow, CaseVersionRow
from traceproof.evidence.store import EvidenceStore
from traceproof.generation import dry_run
from traceproof.generation.cases_repo import CasesRepo

PROJECT_ID = "demo"
CASE_ID = "TC-ROUTE-01"
OTHER_CASE_ID = "TC-ROUTE-02"
BASE_URL = "http://demo.invalid:8790"
EXPECTED_TEXT = "¥169.20"
MANIFEST_HASH = "a" * 64


def _spec_dict(case_id: str = CASE_ID, *, version: int = 1) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "version": version,
        "status": "draft",
        "title": "路由测试：结算页实付金额",
        "origin": {"source_type": "manual"},
        "created_at": "2026-12-26T00:00:00Z",
        "created_by": "alice",
        "steps": [
            {"key": "s1", "action": "goto", "target": "/checkout", "input": {}},
            {"key": "s2", "action": "click", "target": "#pay-button", "input": {}},
        ],
        "assertions": [
            {
                "key": "a1",
                "kind": "ui_text",
                "target": "#payable-amount",
                "step_key": "s2",
                "comparator": "eq",
                "expected": EXPECTED_TEXT,
                "basis": "human_confirmed",
                "confirmed_by": "alice",
            }
        ],
    }


def _raw_result(
    case_id: str,
    case_version: int,
    *,
    attempt: int = 1,
    actual: str = EXPECTED_TEXT,
) -> dict[str, Any]:
    return {
        "runner_contract": "traceproof_runner.v0",
        "case_id": case_id,
        "case_version": case_version,
        "title": "路由测试",
        "env": "demo",
        "attempt": attempt,
        "run_id": f"RUN-TEST-{attempt:04d}",
        "base_url": BASE_URL,
        "started_at": "2026-12-26T00:00:00Z",
        "finished_at": "2026-12-26T00:00:01Z",
        "duration_ms": 12,
        "timeout_s": 120.0,
        "status": "completed",
        "error": None,
        "capture": {"screenshot": True, "dom": True, "network": True, "console": True, "trace": False},
        "steps": [],
        "checkpoints": [],
        "assertions": [
            {
                "key": "a1",
                "kind": "ui_text",
                "target": "#payable-amount",
                "step_key": "s2",
                "comparator": "eq",
                "expected": EXPECTED_TEXT,
                "actual": actual,
                "resolution": "resolved",
            }
        ],
        "network_summary": {},
        "console_count": 0,
        "evidence_files": {},
    }


class _FakeRunner:
    """按顺序返回预设 actual（超过长度后重复最后一项）的假 Runner。"""

    def __init__(self, actuals: list[str]) -> None:
        self._actuals = list(actuals)
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, cases: Any, **kwargs: Any) -> list[dict[str, Any]]:
        index = len(self.calls)
        self.calls.append({**kwargs, "case_ids": [item.case_id for item in cases]})
        actual = self._actuals[index] if index < len(self._actuals) else self._actuals[-1]
        case = cases[0]
        return [_raw_result(case.case_id, case.case_version, attempt=kwargs.get("attempt", 1), actual=actual)]


def _fake_build_pack(self: Any, raw_result: dict[str, Any], raw_dir: Path, **kwargs: Any) -> Any:
    return SimpleNamespace(
        pack=SimpleNamespace(id=kwargs["pack_id"]),
        manifest_hash=MANIFEST_HASH,
        raw_result_hash="raw-result-hash",
    )


def _fake_evaluate_and_judge(raw_result: dict[str, Any], pack: Any, **kwargs: Any) -> Any:
    records = list(raw_result.get("assertions") or [])
    judged = [
        {
            "key": item.get("key"),
            "target": item.get("target"),
            "status": "matched" if item.get("actual") == item.get("expected") else "mismatched",
            "reason_code": None,
        }
        for item in records
    ]
    matched = bool(judged) and all(item["status"] == "matched" for item in judged)
    verdict = SimpleNamespace(
        id=kwargs.get("verdict_id", "VRD-TEST"),
        outcome=SimpleNamespace(value="pass" if matched else "fail"),
        reason_codes=[] if matched else ["assertion_mismatch"],
        summary="全部断言匹配" if matched else "断言不匹配",
    )
    return verdict, judged


@pytest.fixture
def fake_dry_run(monkeypatch: pytest.MonkeyPatch) -> Any:
    def _install(actuals: list[str] | None = None) -> _FakeRunner:
        runner = _FakeRunner(actuals or [EXPECTED_TEXT])
        monkeypatch.setattr(dry_run, "run_cases", runner)
        monkeypatch.setattr(EvidenceStore, "build_pack", _fake_build_pack)
        monkeypatch.setattr(dry_run, "evaluate_and_judge", _fake_evaluate_and_judge)
        return runner

    return _install


@pytest.fixture
def repo(api_client: TestClient, tmp_path: Path) -> Path:
    """把 cases-repo 指到临时目录（不写仓库内 examples/cases-repo），并固定 dry-run 参数。"""
    repo_path = tmp_path / "cases-repo"
    api_client.app.state.cases_repo_path = str(repo_path)
    api_client.app.state.compile_base_url = BASE_URL
    api_client.app.state.compile_timeout_s = 5.0
    api_client.app.state.compile_attempts = 1
    return repo_path


def _git(repo_path: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return completed.stdout.strip()


def _ensure_project(api_client: TestClient) -> None:
    if api_client.get(f"/api/projects/{PROJECT_ID}").status_code == 200:
        return
    response = api_client.post("/api/projects", json={"id": PROJECT_ID, "name": "Demo"})
    assert response.status_code == 201, response.text


def _create_approved_spec(
    api_client: TestClient, case_id: str = CASE_ID, *, task_id: str | None = None
) -> None:
    _ensure_project(api_client)
    payload: dict[str, Any] = {"spec": _spec_dict(case_id), "actor": "alice"}
    if task_id is not None:
        payload["task_id"] = task_id
    response = api_client.post(f"/api/projects/{PROJECT_ID}/specs", json=payload)
    assert response.status_code == 201, response.text
    response = api_client.post(
        f"/api/projects/{PROJECT_ID}/specs/{case_id}/versions/1/review",
        json={"action": "approve", "actor": "reviewer"},
    )
    assert response.status_code == 200, response.text


def _insert_approved_row(
    api_client: TestClient,
    case_id: str,
    spec: dict[str, Any],
    *,
    stale: bool = False,
) -> None:
    """直接写 DB 构造「已通过评审但内容异常」的版本（绕过评审校验以测试路由守卫）。"""
    store = api_client.app.state.store
    now = utcnow()
    spec_model = CaseSpec.model_validate(spec)
    with Session(store.engine) as session, session.begin():
        entity = session.get(CaseEntityRow, case_id)
        if entity is None:
            session.add(
                CaseEntityRow(
                    id=case_id,
                    project_id=PROJECT_ID,
                    title=spec_model.title,
                    priority=spec_model.priority,
                    scenario_type=spec_model.scenario_type.value,
                    status="reviewed",
                    current_version=spec_model.version,
                    created_at=now,
                    updated_at=now,
                )
            )
        session.add(
            CaseVersionRow(
                id=f"CV-{case_id}-{spec_model.version}",
                case_id=case_id,
                version=spec_model.version,
                status="reviewed",
                review_status="approved",
                spec_json=spec_model.model_dump_json(),
                spec_hash=content_hash(spec_model),
                stale=stale,
                stale_reason="test stale" if stale else None,
                created_by="alice",
                created_at=now,
                updated_at=now,
            )
        )


def _compile(api_client: TestClient, case_id: str = CASE_ID, *, body: dict[str, Any] | None = None) -> Any:
    url = f"/api/projects/{PROJECT_ID}/specs/{case_id}/versions/1/compile"
    if body is None:
        return api_client.post(url)
    return api_client.post(url, json=body)


def _dry_run(api_client: TestClient, case_id: str = CASE_ID, *, body: dict[str, Any] | None = None) -> Any:
    url = f"/api/projects/{PROJECT_ID}/specs/{case_id}/versions/1/dry-run"
    if body is None:
        return api_client.post(url)
    return api_client.post(url, json=body)


def _commit(api_client: TestClient, case_id: str = CASE_ID, *, body: dict[str, Any] | None = None) -> Any:
    url = f"/api/projects/{PROJECT_ID}/specs/{case_id}/versions/1/commit"
    if body is None:
        return api_client.post(url)
    return api_client.post(url, json=body)


def _rollback(api_client: TestClient, payload: dict[str, Any], case_id: str = CASE_ID) -> Any:
    return api_client.post(f"/api/projects/{PROJECT_ID}/specs/{case_id}/rollback", json=payload)


def _compiled_and_passed(api_client: TestClient, case_id: str = CASE_ID) -> None:
    response = _compile(api_client, case_id)
    assert response.status_code == 200, response.text
    response = _dry_run(api_client, case_id, body={"attempts": 1})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "passed", response.text


def _state_file(repo_path: Path, case_id: str = CASE_ID) -> dict[str, Any]:
    return json.loads((repo_path / ".traceproof" / "state" / f"{case_id}@v1.json").read_text("utf-8"))


def _db_snapshot(api_client: TestClient, case_id: str = CASE_ID) -> dict[str, Any]:
    store = api_client.app.state.store
    with Session(store.engine) as session:
        entity = session.get(CaseEntityRow, case_id)
        row = session.scalar(
            select(CaseVersionRow).where(CaseVersionRow.case_id == case_id, CaseVersionRow.version == 1)
        )
        assert entity is not None and row is not None
        return {
            "entity_status": entity.status,
            "current_version": entity.current_version,
            "version_status": row.status,
            "review_status": row.review_status,
            "stale": row.stale,
            "spec_hash": row.spec_hash,
        }


def _audit_actions(api_client: TestClient) -> list[str]:
    store = api_client.app.state.store
    with Session(store.engine) as session:
        return list(session.scalars(select(AuditRow.action).order_by(AuditRow.seq)))


def _audit_rows(api_client: TestClient, action: str) -> list[AuditRow]:
    store = api_client.app.state.store
    with Session(store.engine) as session:
        return list(session.scalars(select(AuditRow).where(AuditRow.action == action).order_by(AuditRow.seq)))


# ---------------------------------------------------------------------- compile


def test_compile_writes_artifacts_without_committing(api_client: TestClient, repo: Path) -> None:
    _create_approved_spec(api_client)

    response = _compile(api_client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {
        "case_id": CASE_ID,
        "version": 1,
        "status": "compiled",
        "commit_sha": None,
        "spec_path": f"cases/{CASE_ID}/v1/spec.json",
        "test_path": f"cases/{CASE_ID}/v1/test_case.py",
    }

    spec_file = repo / "cases" / CASE_ID / "v1" / "spec.json"
    test_file = repo / "cases" / CASE_ID / "v1" / "test_case.py"
    assert spec_file.is_file() and test_file.is_file()
    spec_payload = json.loads(spec_file.read_text("utf-8"))
    assert spec_payload["case_id"] == CASE_ID
    assert spec_payload["assertions"][0]["expected"] == EXPECTED_TEXT
    test_source = test_file.read_text("utf-8")
    assert "_RUNNER_CASE_JSON" in test_source
    assert "traceproof_runner" in test_source

    state = _state_file(repo)
    assert state["status"] == "compiled"
    assert state["commit_sha"] is None
    assert state["dry_run"] is None

    # 编译不提交：cases-repo 里只有初始化提交（.gitignore），产物是未跟踪文件。
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"
    assert _git(repo, "ls-files").splitlines() == [".gitignore"]
    assert set(_git(repo, "status", "--porcelain", "--untracked-files=all").splitlines()) >= {
        f"?? cases/{CASE_ID}/v1/spec.json",
        f"?? cases/{CASE_ID}/v1/test_case.py",
    }
    assert "case.compile" in _audit_actions(api_client)


def test_compile_is_idempotent_for_same_spec_hash(api_client: TestClient, repo: Path) -> None:
    _create_approved_spec(api_client)
    first = _compile(api_client, body={})
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "compiled"

    second = _compile(api_client, body={"actor": "bob"})
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "already_compiled"
    assert second.json()["commit_sha"] is None
    assert second.json()["spec_path"] == f"cases/{CASE_ID}/v1/spec.json"

    # 产物与状态未被改写，git 也没有新提交。
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"
    assert _state_file(repo)["status"] == "compiled"
    compile_audits = _audit_rows(api_client, "case.compile")
    assert len(compile_audits) == 2
    assert compile_audits[-1].after_json is not None
    assert json.loads(compile_audits[-1].after_json)["status"] == "already_compiled"
    assert compile_audits[-1].actor == "bob"


def test_compile_rewrites_when_workspace_artifact_was_tampered(api_client: TestClient, repo: Path) -> None:
    _create_approved_spec(api_client)
    assert _compile(api_client).status_code == 200
    test_file = repo / "cases" / CASE_ID / "v1" / "test_case.py"
    test_file.unlink()

    response = _compile(api_client)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "compiled"
    assert test_file.is_file()


def test_compile_rejects_request_version_mismatch(api_client: TestClient, repo: Path) -> None:
    _create_approved_spec(api_client)
    response = _compile(api_client, body={"version": 2})
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_input"
    assert not (repo / "cases").exists()


def test_compile_rejects_pending_version(api_client: TestClient, repo: Path) -> None:
    _ensure_project(api_client)
    response = api_client.post(
        f"/api/projects/{PROJECT_ID}/specs", json={"spec": _spec_dict(), "actor": "alice"}
    )
    assert response.status_code == 201, response.text

    response = _compile(api_client)
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "invalid_state"
    assert error["details"]["review_status"] == "pending"
    assert not (repo / "cases").exists()


def test_compile_rejects_stale_version(api_client: TestClient, repo: Path) -> None:
    _create_approved_spec(api_client)
    store = api_client.app.state.store
    with Session(store.engine) as session, session.begin():
        row = session.scalar(
            select(CaseVersionRow).where(CaseVersionRow.case_id == CASE_ID, CaseVersionRow.version == 1)
        )
        assert row is not None
        row.stale = True
        row.stale_reason = "spec_updated_to_v2"

    response = _compile(api_client)
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "invalid_state"
    assert error["details"]["stale"] is True
    assert error["details"]["stale_reason"] == "spec_updated_to_v2"
    assert not (repo / "cases").exists()


def test_empty_assertion_guard_blocks_compile_dry_run_and_commit(
    api_client: TestClient, repo: Path, fake_dry_run: Any
) -> None:
    _ensure_project(api_client)
    empty_spec = _spec_dict()
    empty_spec["assertions"][0]["expected"] = None
    empty_spec["assertions"][0].pop("basis")
    empty_spec["assertions"][0].pop("confirmed_by")
    _insert_approved_row(api_client, CASE_ID, empty_spec)
    fake_dry_run()

    expectations = [
        (_compile(api_client), "compile"),
        (_dry_run(api_client), "dry_run"),
        (_commit(api_client), "commit"),
    ]
    for response, stage in expectations:
        assert response.status_code == 422, response.text
        error = response.json()["error"]
        assert error["code"] == "empty_assertion"
        assert error["details"]["stage"] == stage
        assert error["details"]["case_id"] == CASE_ID
        assert error["details"]["version"] == 1
        assert error["details"]["missing_assertions"] == ["a1"]
        assert error["details"]["has_assertions"] is True

    assert not (repo / "cases").exists()
    assert _audit_actions(api_client).count("case.commit") == 0


# ---------------------------------------------------------------------- dry-run


def test_dry_run_requires_compile(api_client: TestClient, repo: Path, fake_dry_run: Any) -> None:
    _create_approved_spec(api_client)
    fake_dry_run()
    response = _dry_run(api_client)
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "invalid_state"
    assert error["details"]["step"] == "compile"


def test_dry_run_passes_and_records_attempts(api_client: TestClient, repo: Path, fake_dry_run: Any) -> None:
    _create_approved_spec(api_client)
    runner = fake_dry_run([EXPECTED_TEXT, EXPECTED_TEXT])
    assert _compile(api_client).status_code == 200
    spec_before = (repo / "cases" / CASE_ID / "v1" / "spec.json").read_bytes()
    db_before = _db_snapshot(api_client)

    response = _dry_run(api_client, body={"attempts": 2})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["case_id"] == CASE_ID
    assert body["version"] == 1
    assert body["status"] == "passed"
    assert body["flaky"] is False
    assert body["needs_revision"] is False
    attempts = body["attempts"]
    assert [item["attempt"] for item in attempts] == [1, 2]
    assert [item["status"] for item in attempts] == ["passed", "passed"]
    for item in attempts:
        assert isinstance(item["duration_ms"], int) and item["duration_ms"] >= 0
        assert item["summary"]["verdict_outcome"] == "pass"
        assert item["summary"]["evidence_hash"] == MANIFEST_HASH
        assert item["summary"]["reason_codes"] == []

    assert len(runner.calls) == 2
    assert [call["attempt"] for call in runner.calls] == [1, 2]
    for call in runner.calls:
        assert call["base_url"] == BASE_URL
        assert call["env"] == "demo"
        assert call["case_ids"] == [CASE_ID]
        assert call["options"].default_timeout_s == 5.0

    state = _state_file(repo)
    assert state["status"] == "compiled"
    assert state["dry_run"]["status"] == "passed"
    assert state["dry_run"]["passed"] is True
    assert state["dry_run"]["flaky"] is False
    assert len(state["dry_run"]["attempts"]) == 2

    # dry-run 不修改 spec / 评审状态。
    assert (repo / "cases" / CASE_ID / "v1" / "spec.json").read_bytes() == spec_before
    assert _db_snapshot(api_client) == db_before
    assert "case.dry_run" in _audit_actions(api_client)


def test_dry_run_uses_configured_attempts_when_request_omits_it(
    api_client: TestClient, repo: Path, fake_dry_run: Any
) -> None:
    api_client.app.state.compile_attempts = 2
    _create_approved_spec(api_client)
    runner = fake_dry_run([EXPECTED_TEXT, EXPECTED_TEXT])
    assert _compile(api_client).status_code == 200

    response = _dry_run(api_client)
    assert response.status_code == 200, response.text
    assert len(response.json()["attempts"]) == 2
    assert len(runner.calls) == 2


def test_dry_run_failure_needs_revision_without_touching_spec(
    api_client: TestClient, repo: Path, fake_dry_run: Any
) -> None:
    _create_approved_spec(api_client)
    fake_dry_run(["¥199.00"])
    assert _compile(api_client).status_code == 200
    spec_before = (repo / "cases" / CASE_ID / "v1" / "spec.json").read_bytes()
    db_before = _db_snapshot(api_client)
    audits_before = _audit_actions(api_client).count("case.dry_run")

    failed = _dry_run(api_client, body={"attempts": 1})
    assert failed.status_code == 200, failed.text
    body = failed.json()
    assert body["status"] == "failed"
    assert body["needs_revision"] is True
    assert body["flaky"] is False
    assert body["attempts"][0]["status"] == "failed"
    assert body["attempts"][0]["summary"]["verdict_outcome"] == "fail"
    assert body["attempts"][0]["summary"]["reason_codes"] == ["assertion_mismatch"]

    state = _state_file(repo)
    assert state["dry_run"]["status"] == "failed"
    assert state["dry_run"]["passed"] is False
    # 失败不自动改 spec / 不自动退回评审状态。
    assert (repo / "cases" / CASE_ID / "v1" / "spec.json").read_bytes() == spec_before
    assert _db_snapshot(api_client) == db_before
    assert _audit_actions(api_client).count("case.dry_run") == audits_before + 1

    blocked = _commit(api_client)
    assert blocked.status_code == 409, blocked.text
    error = blocked.json()["error"]
    assert error["code"] == "invalid_state"
    assert error["details"]["step"] == "dry_run"
    assert error["details"]["dry_run_status"] == "failed"
    # 未产生入库提交。
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"


def test_dry_run_inconsistent_attempts_are_labelled_flaky(
    api_client: TestClient, repo: Path, fake_dry_run: Any
) -> None:
    _create_approved_spec(api_client)
    fake_dry_run([EXPECTED_TEXT, "¥199.00"])
    assert _compile(api_client).status_code == 200

    response = _dry_run(api_client, body={"attempts": 2})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["flaky"] is True
    assert body["needs_revision"] is True
    assert body["status"] == "failed"
    assert [item["status"] for item in body["attempts"]] == ["passed", "failed"]
    assert _state_file(repo)["dry_run"]["flaky"] is True


def test_dry_run_guard_failure_does_not_need_compile_state(api_client: TestClient, repo: Path) -> None:
    # 空断言版本即使没编译产物，也先被 stage=dry_run 守卫拦住（422 而非 409）。
    _ensure_project(api_client)
    empty_spec = _spec_dict()
    empty_spec["assertions"][0]["expected"] = None
    empty_spec["assertions"][0].pop("basis")
    empty_spec["assertions"][0].pop("confirmed_by")
    _insert_approved_row(api_client, CASE_ID, empty_spec)

    response = _dry_run(api_client)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["stage"] == "dry_run"


# ---------------------------------------------------------------------- commit


def test_commit_creates_single_activate_commit(api_client: TestClient, repo: Path, fake_dry_run: Any) -> None:
    _create_approved_spec(api_client)
    fake_dry_run([EXPECTED_TEXT])
    _compiled_and_passed(api_client)

    response = _commit(api_client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["case_id"] == CASE_ID
    assert body["version"] == 1
    assert body["status"] == "active"
    assert body["commit_message"] == f"case: activate {CASE_ID}@v1"
    assert body["spec_path"] == f"cases/{CASE_ID}/v1/spec.json"
    assert body["test_path"] == f"cases/{CASE_ID}/v1/test_case.py"
    sha = body["commit_sha"]
    assert len(sha) == 40

    # Git：单次提交只含 spec.json + test_case.py，提交信息、作者来自服务配置。
    assert _git(repo, "rev-parse", "HEAD") == sha
    assert _git(repo, "rev-list", "--count", "HEAD") == "2"
    assert _git(repo, "log", "-1", "--format=%s") == f"case: activate {CASE_ID}@v1"
    assert sorted(_git(repo, "show", "--name-only", "--format=", sha).splitlines()) == sorted(
        [f"cases/{CASE_ID}/v1/spec.json", f"cases/{CASE_ID}/v1/test_case.py"]
    )
    assert _git(repo, "log", "-1", "--format=%an") == "TraceProof Compiler"
    assert _git(repo, "log", "-1", "--format=%ae") == "compiler@traceproof.local"
    assert _git(repo, "status", "--porcelain", "--untracked-files=all") == ""

    state = _state_file(repo)
    assert state["status"] == "committed"
    assert state["commit_sha"] == sha
    assert state["commit_message"] == f"case: activate {CASE_ID}@v1"

    snapshot = _db_snapshot(api_client)
    assert snapshot["entity_status"] == "active"
    assert snapshot["current_version"] == 1
    assert snapshot["version_status"] == "active"
    assert snapshot["review_status"] == "approved"

    audits = _audit_rows(api_client, "case.commit")
    assert len(audits) == 1
    after = json.loads(audits[0].after_json or "{}")
    assert after["commit_sha"] == sha
    assert after["status"] == "active"
    assert after["dry_run_status"] == "passed"
    assert after["spec_path"] == f"cases/{CASE_ID}/v1/spec.json"
    assert audits[0].evidence_hash == MANIFEST_HASH


def test_compile_after_commit_returns_already_compiled_with_sha(
    api_client: TestClient, repo: Path, fake_dry_run: Any
) -> None:
    _create_approved_spec(api_client)
    fake_dry_run()
    _compiled_and_passed(api_client)
    committed = _commit(api_client)
    assert committed.status_code == 200, committed.text
    sha = committed.json()["commit_sha"]

    again = _compile(api_client)
    assert again.status_code == 200, again.text
    assert again.json()["status"] == "already_compiled"
    assert again.json()["commit_sha"] == sha


def test_commit_requires_compile_and_dry_run(api_client: TestClient, repo: Path, fake_dry_run: Any) -> None:
    _create_approved_spec(api_client)
    fake_dry_run()
    assert _commit(api_client).status_code == 409
    assert _commit(api_client).json()["error"]["details"]["step"] == "compile"

    assert _compile(api_client).status_code == 200
    response = _commit(api_client)
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "invalid_state"
    assert error["details"]["step"] == "dry_run"
    assert error["details"]["dry_run_status"] is None
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"


def test_commit_rejects_unrelated_workspace_changes(
    api_client: TestClient, repo: Path, fake_dry_run: Any
) -> None:
    _create_approved_spec(api_client)
    fake_dry_run()
    _compiled_and_passed(api_client)
    (repo / "notes.txt").write_text("unrelated change\n", encoding="utf-8")

    response = _commit(api_client)
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "invalid_state"
    assert error["details"]["expected_paths"] == sorted(
        [f"cases/{CASE_ID}/v1/spec.json", f"cases/{CASE_ID}/v1/test_case.py"]
    )
    assert "notes.txt" in error["details"]["changed_paths"]
    assert _git(repo, "rev-list", "--count", "HEAD") == "1"

    (repo / "notes.txt").unlink()
    response = _commit(api_client)
    assert response.status_code == 200, response.text
    assert _git(repo, "rev-list", "--count", "HEAD") == "2"


def test_commit_twice_is_rejected(api_client: TestClient, repo: Path, fake_dry_run: Any) -> None:
    _create_approved_spec(api_client)
    fake_dry_run()
    _compiled_and_passed(api_client)
    first = _commit(api_client)
    assert first.status_code == 200, first.text
    head = first.json()["commit_sha"]

    second = _commit(api_client)
    assert second.status_code == 409, second.text
    error = second.json()["error"]
    assert error["code"] == "invalid_state"
    assert error["details"]["status"] == "committed"
    assert error["details"]["commit_sha"] == head
    assert _git(repo, "rev-parse", "HEAD") == head


# ---------------------------------------------------------------------- rollback


def test_rollback_creates_revert_commit_and_deprecates(
    api_client: TestClient, repo: Path, fake_dry_run: Any
) -> None:
    _create_approved_spec(api_client)
    fake_dry_run()
    _compiled_and_passed(api_client)
    committed = _commit(api_client)
    assert committed.status_code == 200, committed.text
    sha = committed.json()["commit_sha"]

    response = _rollback(api_client, {"commit_sha": sha, "reason": "线上验证失败", "actor": "alice"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["case_id"] == CASE_ID
    assert body["reverted_commit"] == sha
    assert body["status"] == "rolled_back"
    new_sha = body["new_commit_sha"]
    assert len(new_sha) == 40 and new_sha != sha

    # 新 revert 提交保留历史：HEAD 前进、旧提交仍在历史中、用例文件被移除。
    assert _git(repo, "rev-parse", "HEAD") == new_sha
    assert _git(repo, "rev-list", "--count", "HEAD") == "3"
    assert sha in _git(repo, "rev-list", "HEAD").splitlines()
    assert _git(repo, "log", "-1", "--format=%s") == f"case: rollback {CASE_ID}@v1"
    assert "线上验证失败" in _git(repo, "log", "-1", "--format=%B")
    assert not (repo / "cases" / CASE_ID / "v1" / "spec.json").exists()
    assert not (repo / "cases" / CASE_ID / "v1" / "test_case.py").exists()
    assert CASE_ID not in _git(repo, "ls-files")
    assert _git(repo, "status", "--porcelain", "--untracked-files=all") == ""

    state = _state_file(repo)
    assert state["status"] == "deprecated"
    assert len(state["rollbacks"]) == 1
    assert state["rollbacks"][0]["reverted_commit"] == sha
    assert state["rollbacks"][0]["new_commit_sha"] == new_sha

    snapshot = _db_snapshot(api_client)
    assert snapshot["entity_status"] == "deprecated"
    assert snapshot["version_status"] == "deprecated"
    audits = _audit_rows(api_client, "case.rollback")
    assert len(audits) == 1
    after = json.loads(audits[0].after_json or "{}")
    assert after["new_commit_sha"] == new_sha
    assert after["reverted_commit"] == sha

    # 回滚后：不可重复回滚 / 重新编译 / dry-run。
    again = _rollback(api_client, {"commit_sha": sha})
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == "invalid_state"
    recompile = _compile(api_client)
    assert recompile.status_code == 409, recompile.text
    assert recompile.json()["error"]["code"] == "invalid_state"
    rerun = _dry_run(api_client)
    assert rerun.status_code == 409, rerun.text


def test_rollback_unknown_commit_returns_404(api_client: TestClient, repo: Path) -> None:
    _create_approved_spec(api_client)
    response = _rollback(api_client, {"commit_sha": "0" * 40})
    assert response.status_code == 404, response.text
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["details"]["key"] == "0" * 40


def test_rollback_commit_of_other_case_returns_409(
    api_client: TestClient, repo: Path, fake_dry_run: Any
) -> None:
    fake_dry_run()
    _create_approved_spec(api_client, CASE_ID)
    _compiled_and_passed(api_client, CASE_ID)
    first = _commit(api_client, CASE_ID)
    assert first.status_code == 200, first.text
    other_sha = first.json()["commit_sha"]

    _create_approved_spec(api_client, OTHER_CASE_ID)
    _compiled_and_passed(api_client, OTHER_CASE_ID)
    second = _commit(api_client, OTHER_CASE_ID)
    assert second.status_code == 200, second.text

    response = _rollback(api_client, {"commit_sha": other_sha}, case_id=OTHER_CASE_ID)
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "invalid_state"
    assert error["details"]["case_id"] == OTHER_CASE_ID
    assert error["details"]["commit_sha"] == other_sha


def test_rollback_requires_case_and_project(api_client: TestClient, repo: Path) -> None:
    _ensure_project(api_client)
    response = _rollback(api_client, {"commit_sha": "a" * 40})
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------- 缺失资源


def test_compile_unknown_case_or_version_returns_404(api_client: TestClient, repo: Path) -> None:
    _create_approved_spec(api_client)
    unknown = _compile(api_client, "TC-MISSING-01")
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["error"]["code"] == "not_found"

    url = f"/api/projects/{PROJECT_ID}/specs/{CASE_ID}/versions/9/compile"
    missing_version = api_client.post(url)
    assert missing_version.status_code == 404, missing_version.text
    assert missing_version.json()["error"]["code"] == "not_found"


# ---------------------------------------------------------------------- 产物记录 / 失败补偿


def _create_generate_task(api_client: TestClient) -> str:
    _ensure_project(api_client)
    store = api_client.app.state.store
    result = store.create_task(
        task_type="generate",
        entry="prd",
        env="demo",
        project_id=PROJECT_ID,
        goal="通用生成任务（goal 不含用例号）",
        actor="tester",
    )
    return result.task.id


def test_compile_and_dry_run_record_case_artifacts(
    api_client: TestClient, repo: Path, fake_dry_run: Any
) -> None:
    fake_dry_run([EXPECTED_TEXT])
    task_id = _create_generate_task(api_client)
    _create_approved_spec(api_client, task_id=task_id)

    assert _compile(api_client).status_code == 200
    store = api_client.app.state.store
    with Session(store.engine) as session:
        rows = list(session.scalars(select(ArtifactRow).where(ArtifactRow.task_id == task_id)))
        assert len(rows) == 1
        compile_row = rows[0]
        assert compile_row.kind == "compile"
        assert compile_row.status == "generated"
        assert compile_row.stage_id is not None
        assert CASE_ID in compile_row.name
        compile_meta = json.loads(compile_row.meta_json or "{}")
        assert compile_meta["case_id"] == CASE_ID
        assert compile_meta["version"] == 1

    response = _dry_run(api_client, body={"attempts": 1})
    assert response.status_code == 200, response.text
    with Session(store.engine) as session:
        rows = list(
            session.scalars(
                select(ArtifactRow).where(ArtifactRow.task_id == task_id).order_by(ArtifactRow.kind)
            )
        )
        assert [row.kind for row in rows] == ["compile", "dry_run"]
        dry_row = rows[1]
        assert dry_row.status == "generated"
        assert dry_row.stage_id is not None
        assert CASE_ID in dry_row.name
        dry_meta = json.loads(dry_row.meta_json or "{}")
        assert dry_meta["case_id"] == CASE_ID
        assert dry_meta["version"] == 1
        assert dry_meta["dry_run_status"] == "passed"
        assert dry_meta["passed"] is True


def test_compile_write_state_failure_leaves_no_db_artifact_or_audit(
    api_client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = _create_generate_task(api_client)
    _create_approved_spec(api_client, task_id=task_id)

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(CasesRepo, "write_state", _boom)
    with pytest.raises(OSError):
        _compile(api_client)

    assert not (repo / ".traceproof" / "state" / f"{CASE_ID}@v1.json").exists()
    store = api_client.app.state.store
    with Session(store.engine) as session:
        rows = list(session.scalars(select(ArtifactRow).where(ArtifactRow.task_id == task_id)))
        assert rows == []
    assert _audit_rows(api_client, "case.compile") == []


def test_compile_db_failure_restores_state_file_and_no_artifact(
    api_client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = _create_generate_task(api_client)
    _create_approved_spec(api_client, task_id=task_id)

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(CompileService, "_record_audit", _boom)
    with pytest.raises(RuntimeError):
        _compile(api_client)

    assert not (repo / ".traceproof" / "state" / f"{CASE_ID}@v1.json").exists()
    store = api_client.app.state.store
    with Session(store.engine) as session:
        rows = list(session.scalars(select(ArtifactRow).where(ArtifactRow.task_id == task_id)))
        assert rows == []
    assert _audit_rows(api_client, "case.compile") == []


def test_dry_run_write_state_failure_keeps_old_state_and_no_artifact(
    api_client: TestClient, repo: Path, fake_dry_run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_dry_run([EXPECTED_TEXT])
    task_id = _create_generate_task(api_client)
    _create_approved_spec(api_client, task_id=task_id)
    assert _compile(api_client).status_code == 200
    state_before = _state_file(repo)

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(CasesRepo, "write_state", _boom)
    with pytest.raises(OSError):
        _dry_run(api_client, body={"attempts": 1})

    assert _state_file(repo) == state_before
    store = api_client.app.state.store
    with Session(store.engine) as session:
        rows = list(session.scalars(select(ArtifactRow).where(ArtifactRow.task_id == task_id)))
        assert [row.kind for row in rows] == ["compile"]
    assert _audit_rows(api_client, "case.dry_run") == []


def test_rollback_write_state_failure_restores_head_and_keeps_old_state(
    api_client: TestClient, repo: Path, fake_dry_run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_dry_run([EXPECTED_TEXT])
    _create_approved_spec(api_client)
    _compiled_and_passed(api_client)
    committed = _commit(api_client)
    assert committed.status_code == 200, committed.text
    sha = committed.json()["commit_sha"]
    state_before = _state_file(repo)

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(CasesRepo, "write_state", _boom)
    with pytest.raises(OSError):
        _rollback(api_client, {"commit_sha": sha, "reason": "写入失败"})

    assert _git(repo, "rev-parse", "HEAD") == sha
    assert _state_file(repo) == state_before
    snapshot = _db_snapshot(api_client)
    assert snapshot["entity_status"] == "active"
    assert snapshot["version_status"] == "active"
    assert _audit_rows(api_client, "case.rollback") == []
