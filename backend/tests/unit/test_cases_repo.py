"""cases-repo 单测（T3-8 / G3-6）：编译产物写入、状态文件、Git 单写者提交 / revert。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.generation.cases_repo import (
    AUTHOR_EMAIL,
    AUTHOR_NAME,
    CASES_REPO_ENV,
    COMMIT_MESSAGE_TEMPLATE,
    ROLLBACK_MESSAGE_TEMPLATE,
    STATE_DIRNAME,
    ArtifactFiles,
    CasesRepo,
    CasesRepoError,
    new_state,
    resolve_cases_repo_path,
)
from traceproof.generation.compiler import CompiledCase, compile_case_spec

CASE_ID = "TC-REPO-01"
_NOW = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)


def _spec(case_id: str = CASE_ID) -> CaseSpec:
    return CaseSpec.model_validate(
        {
            "case_id": case_id,
            "version": 1,
            "status": "reviewed",
            "title": "仓库测试用例",
            "priority": "P1",
            "scenario_type": "normal",
            "authority": "L1",
            "origin": {
                "source_type": "prd",
                "source_id": "SRC-1",
                "citation": {
                    "source_type": "prd",
                    "source_id": "SRC-1",
                    "section": "R1",
                    "line_start": 1,
                    "line_end": 1,
                    "quote": "下单成功",
                },
            },
            "steps": [
                {"key": "s1", "action": "goto", "target": "/checkout"},
                {"key": "s2", "action": "click", "target": "[data-testid='pay-button']"},
            ],
            "assertions": [
                {
                    "key": "a1",
                    "kind": "ui_text",
                    "target": "[data-testid='order-payable']",
                    "step_key": "s2",
                    "comparator": "eq",
                    "expected": "¥169.20",
                    "basis": "human_confirmed",
                    "confirmed_by": "reviewer",
                }
            ],
            "created_at": "2026-12-26T00:00:00Z",
            "created_by": "fixture",
        }
    )


def _compiled(case_id: str = CASE_ID, version: int = 1) -> CompiledCase:
    spec = _spec(case_id).model_copy(update={"version": version})
    return compile_case_spec(spec, spec_hash=content_hash(spec))


def _state(compiled: CompiledCase, *, compiled_by: str = "alice") -> dict[str, Any]:
    return new_state(compiled=compiled, compiled_at=_NOW, compiled_by=compiled_by)


def _repo(tmp_path: Path) -> CasesRepo:
    return CasesRepo(tmp_path / "cases-repo", author_name="Test Author", author_email="t@example.com")


# ------------------------------------------------------------------ 工作区 / 状态文件


def test_write_artifact_and_state_layout(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    compiled = _compiled()
    repo.ensure_repo()
    repo.write_artifact(compiled)
    state_path = repo.write_state(_state(compiled))

    spec_file = repo.repo_path / "cases" / CASE_ID / "v1" / "spec.json"
    test_file = repo.repo_path / "cases" / CASE_ID / "v1" / "test_case.py"
    assert spec_file.is_file() and test_file.is_file()
    assert spec_file.read_text(encoding="utf-8") == compiled.spec_text
    assert test_file.read_text(encoding="utf-8") == compiled.test_source
    assert repo.spec_file(CASE_ID, 1) == spec_file
    assert repo.test_file(CASE_ID, 1) == test_file

    # 状态文件在 .traceproof/state/ 下，被 .gitignore 忽略，不出现在工作区改动里
    assert state_path == repo.repo_path / STATE_DIRNAME / f"{CASE_ID}@v1.json"
    assert state_path.is_file()
    changed = repo.changed_paths()
    assert changed == sorted([compiled.spec_path, compiled.test_path])
    assert repo.porcelain() == sorted([("??", compiled.spec_path), ("??", compiled.test_path)])

    # .gitignore 已提交（ensure_repo 首次提交）
    assert repo.changed_paths().count(".gitignore") == 0
    loaded = repo.read_state(CASE_ID, 1)
    assert loaded == _state(compiled)
    assert loaded["case_id"] == CASE_ID and loaded["status"] == "compiled"
    assert loaded["spec_hash"] == compiled.spec_hash
    assert loaded["spec_sha256"] == compiled.spec_sha256
    assert loaded["test_sha256"] == compiled.test_sha256
    assert loaded["commit_sha"] is None and loaded["dry_run"] is None


def test_read_artifact_and_matches_state(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    compiled = _compiled()
    assert repo.read_artifact(CASE_ID, 1) is None
    repo.write_artifact(compiled)

    files = repo.read_artifact(CASE_ID, 1)
    assert isinstance(files, ArtifactFiles)
    assert files.case_id == CASE_ID and files.version == 1
    assert files.spec_path == compiled.spec_path
    assert files.test_path == compiled.test_path
    assert files.spec_text == compiled.spec_text
    assert files.test_source == compiled.test_source
    assert files.spec_sha256 == compiled.spec_sha256
    assert files.test_sha256 == compiled.test_sha256

    state = _state(compiled)
    assert repo.artifact_matches_state(state) is True
    for key, bad in (
        ("spec_sha256", "0" * 64),
        ("test_sha256", "0" * 64),
        ("case_id", "TC-OTHER"),
        ("version", 9),
    ):
        tampered = dict(state)
        tampered[key] = bad
        assert repo.artifact_matches_state(tampered) is False, key

    # 手工改坏产物内容 → 不再匹配
    repo.test_file(CASE_ID, 1).write_text("# tampered\n", encoding="utf-8", newline="\n")
    assert repo.artifact_matches_state(state) is False


def test_list_states_and_missing_state(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    compiled = _compiled()
    repo.write_artifact(compiled)
    repo.write_state(_state(compiled))
    assert repo.list_states(CASE_ID) == [_state(compiled)]
    assert repo.list_states("TC-NOPE") == []
    assert repo.read_state(CASE_ID, 9) is None


def test_resolve_cases_repo_path(tmp_path: Path) -> None:
    target = tmp_path / "custom-cases-repo"
    assert resolve_cases_repo_path(env={CASES_REPO_ENV: str(target)}) == target.resolve()
    default = resolve_cases_repo_path(env={})
    assert default.parts[-2:] == ("examples", "cases-repo")
    assert default.is_absolute()


# ------------------------------------------------------------------ Git 提交 / revert


def test_commit_artifact_single_commit_and_message(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    compiled = _compiled()
    repo.ensure_repo()
    repo.write_artifact(compiled)
    before = repo.head_sha()
    assert before is not None

    sha = repo.commit_artifact(CASE_ID, 1)
    assert sha == repo.head_sha()
    assert sha != before
    assert repo.commit_subject(sha) == COMMIT_MESSAGE_TEMPLATE.format(case_id=CASE_ID, version=1)
    assert repo.commit_message(sha) == f"case: activate {CASE_ID}@v1"
    assert repo.commit_files(sha) == sorted([compiled.spec_path, compiled.test_path])
    assert repo.changed_paths() == []

    # 只产生了一个新提交，且没有本地 user.* 配置（-c 传参，不改全局 / 本地 git 配置）
    count = repo._git("rev-list", "--count", f"{before}..{sha}").stdout.strip()
    assert count == "1"
    config_text = (repo.repo_path / ".git" / "config").read_text(encoding="utf-8")
    assert "user.name" not in config_text and "user.email" not in config_text

    # 状态文件不进提交
    tracked = repo._git("ls-files").stdout.splitlines()
    assert sorted(tracked) == sorted([".gitignore", compiled.spec_path, compiled.test_path])


def test_commit_artifact_commits_only_its_paths(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    compiled = _compiled()
    repo.ensure_repo()
    repo.write_artifact(compiled)
    other = repo.repo_path / "notes.txt"
    other.write_text("untracked\n", encoding="utf-8", newline="\n")
    sha = repo.commit_artifact(CASE_ID, 1)
    assert repo.commit_files(sha) == sorted([compiled.spec_path, compiled.test_path])
    assert repo.changed_paths() == ["notes.txt"]


def test_commit_artifact_twice_fails_and_restores_workspace(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    compiled = _compiled()
    repo.ensure_repo()
    repo.write_artifact(compiled)
    first = repo.commit_artifact(CASE_ID, 1)

    with pytest.raises(CasesRepoError):
        repo.commit_artifact(CASE_ID, 1)
    assert repo.head_sha() == first
    assert repo.changed_paths() == []
    assert (repo.repo_path / compiled.spec_path).is_file()


def test_revert_commit_creates_new_commit_and_keeps_history(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    compiled = _compiled()
    repo.ensure_repo()
    repo.write_artifact(compiled)
    sha = repo.commit_artifact(CASE_ID, 1)

    new_sha = repo.revert_commit(sha, case_id=CASE_ID, version=1, reason="broken in prod")
    assert new_sha != sha
    assert repo.head_sha() == new_sha
    assert repo.is_ancestor(sha) is True
    assert repo.commit_subject(new_sha) == ROLLBACK_MESSAGE_TEMPLATE.format(case_id=CASE_ID, version=1)
    body = repo.commit_message(new_sha)
    assert body.startswith(f"case: rollback {CASE_ID}@v1")
    assert "broken in prod" in body
    assert repo.commit_files(new_sha) == sorted([compiled.spec_path, compiled.test_path])
    assert not (repo.repo_path / compiled.spec_path).exists()
    assert not (repo.repo_path / compiled.test_path).exists()
    assert repo.changed_paths() == []

    # 历史保留：原提交仍在
    count = repo._git("rev-list", "--count", f"{sha}..{new_sha}").stdout.strip()
    assert count == "1"


def test_revert_unknown_commit_raises_and_restores(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    compiled = _compiled()
    repo.ensure_repo()
    repo.write_artifact(compiled)
    sha = repo.commit_artifact(CASE_ID, 1)
    with pytest.raises(CasesRepoError):
        repo.revert_commit("0" * 40, case_id=CASE_ID, version=1)
    assert repo.head_sha() == sha
    assert repo.changed_paths() == []


def test_resolve_commit_and_ancestor(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    compiled = _compiled()
    repo.ensure_repo()
    repo.write_artifact(compiled)
    sha = repo.commit_artifact(CASE_ID, 1)
    assert repo.resolve_commit(sha[:8]) == sha
    assert repo.resolve_commit("nope-nope") is None
    assert repo.is_ancestor(sha) is True
    assert repo.is_ancestor("0" * 40) is False


def test_author_defaults_are_used_for_commits(tmp_path: Path) -> None:
    repo = CasesRepo(tmp_path / "cases-repo")
    assert repo.author_name == AUTHOR_NAME and repo.author_email == AUTHOR_EMAIL
    compiled = _compiled()
    repo.ensure_repo()
    repo.write_artifact(compiled)
    sha = repo.commit_artifact(CASE_ID, 1)
    author = repo._git("log", "-1", "--format=%an <%ae>", sha).stdout.strip()
    assert author == f"{AUTHOR_NAME} <{AUTHOR_EMAIL}>"
