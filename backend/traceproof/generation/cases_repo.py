"""cases-repo：编译产物工作区 + Git 单写者（T3-8 / G3-6 / I7）。

目录布局（根目录 `repo_path`）::

    .git/
    .gitignore                                    # 忽略 `.traceproof/` 等（见 GITIGNORE_TEXT）
    .traceproof/state/<case_id>@v<version>.json   # 编译 / dry-run / 入库状态（被 .gitignore 忽略）
    cases/<case_id>/v<version>/spec.json          # 编译产物（提交内容之一）
    cases/<case_id>/v<version>/test_case.py       # 编译产物（提交内容之二）

Git 规则：

- 编译服务是 cases-repo 的**唯一写者**：入库时只做一个 commit，恰好包含该用例该版本的
  `spec.json` + `test_case.py`，提交信息 ``case: activate <case_id>@v<version>``；
- 所有 git 调用都带 ``-c user.name=... -c user.email=... -c commit.gpgsign=false -c core.autocrlf=false``，
  不依赖也不改动全局 git 配置；
- 提交失败回滚工作区（该路径恢复到 HEAD 状态 / 删除新文件）；
- 回滚 = 新的 revert 提交（``git revert --no-commit`` + 自定义提交信息），不改写历史。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import subprocess
import tempfile
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from traceproof.generation.compiler import CompiledCase, spec_path_for, test_path_for
from traceproof.orchestrator.errors import OrchestrationError

DEFAULT_BRANCH = "main"
AUTHOR_NAME = "TraceProof Compiler"
AUTHOR_EMAIL = "compiler@traceproof.local"
GITIGNORE_TEXT = ".traceproof/\n__pycache__/\n*.pyc\n"
STATE_DIRNAME = ".traceproof/state"
COMMIT_MESSAGE_TEMPLATE = "case: activate {case_id}@v{version}"
ROLLBACK_MESSAGE_TEMPLATE = "case: rollback {case_id}@v{version}"
CASES_REPO_ENV = "TRACEPROOF_CASES_REPO"
_GIT_TIMEOUT_S = 60.0

_CASE_LOCKS_GUARD = threading.Lock()
_CASE_LOCKS: dict[str, threading.RLock] = {}


@contextmanager
def case_lock(case_id: str) -> Iterator[None]:
    """同一 case 的编译 / dry-run / 入库 / 回滚 / 草稿保存-重置串行化（进程内，per-case）。"""
    with _CASE_LOCKS_GUARD:
        lock = _CASE_LOCKS.setdefault(case_id, threading.RLock())
    with lock:
        yield


class CasesRepoError(OrchestrationError):
    """cases-repo Git / 工作区操作失败（服务端 500；不伪造业务错误码）。"""

    code = "internal_error"
    status_code = 500


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _write_text(path: Path, text: str) -> None:
    """以 UTF-8 + LF 精确写入（不随平台转换换行，保证 sha256 与文本一致）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _read_text(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ArtifactFiles:
    """cases-repo 工作区里现存的编译产物（读回内容，供 dry-run 执行 / 幂等比较）。"""

    case_id: str
    version: int
    spec_path: str
    test_path: str
    spec_text: str
    test_source: str

    @property
    def spec_sha256(self) -> str:
        return _sha256_text(self.spec_text)

    @property
    def test_sha256(self) -> str:
        return _sha256_text(self.test_source)


def new_state(
    *,
    compiled: CompiledCase,
    compiled_at: datetime,
    compiled_by: str,
) -> dict[str, Any]:
    """新建一份编译状态（status=compiled；尚未 dry-run / 入库）。"""
    return {
        "case_id": compiled.case_id,
        "version": compiled.version,
        "spec_hash": compiled.spec_hash,
        "status": "compiled",
        "spec_path": compiled.spec_path,
        "test_path": compiled.test_path,
        "spec_sha256": compiled.spec_sha256,
        "test_sha256": compiled.test_sha256,
        "compiled_at": _iso(compiled_at),
        "compiled_by": compiled_by,
        "commit_sha": None,
        "committed_at": None,
        "commit_message": None,
        "dry_run": None,
        "rollbacks": [],
    }


class CasesRepo:
    """cases-repo 工作区 + Git 单写者的可注入封装（路由测试用临时目录 / 临时 git repo）。"""

    def __init__(
        self,
        repo_path: str | Path,
        *,
        author_name: str = AUTHOR_NAME,
        author_email: str = AUTHOR_EMAIL,
        git_bin: str = "git",
    ) -> None:
        self.repo_path = Path(repo_path).expanduser().resolve()
        self.author_name = author_name
        self.author_email = author_email
        self._git_bin = git_bin

    # ------------------------------------------------------------------ git 基础
    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        command = [
            self._git_bin,
            "-c",
            f"user.name={self.author_name}",
            "-c",
            f"user.email={self.author_email}",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            "-c",
            "core.quotePath=false",
            *args,
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=str(self.repo_path),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_GIT_TIMEOUT_S,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CasesRepoError(f"git 执行失败：{exc}", details={"args": list(args)}) from exc
        if check and completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise CasesRepoError(
                f"git {' '.join(args)} 失败（exit {completed.returncode}）：{detail}",
                details={"args": list(args), "returncode": completed.returncode},
            )
        return completed

    def has_repo(self) -> bool:
        return (self.repo_path / ".git").exists()

    def ensure_repo(self) -> None:
        """确保 `repo_path` 是 git 仓库且 `.gitignore` 已提交（首次调用做初始化提交）。"""
        self.repo_path.mkdir(parents=True, exist_ok=True)
        if not self.has_repo():
            completed = self._git("init", "-b", DEFAULT_BRANCH, check=False)
            if completed.returncode != 0:
                self._git("init")
                self._git("symbolic-ref", "HEAD", f"refs/heads/{DEFAULT_BRANCH}")
        gitignore = self.repo_path / ".gitignore"
        if not gitignore.exists():
            _write_text(gitignore, GITIGNORE_TEXT)
        if self._git("status", "--porcelain", "--", ".gitignore").stdout.strip():
            self._git("add", "--", ".gitignore")
            self._git("commit", "-m", "chore: init cases-repo", "--", ".gitignore")

    def head_sha(self) -> str | None:
        if not self.has_repo():
            return None
        completed = self._git("rev-parse", "--verify", "HEAD", check=False)
        return completed.stdout.strip() or None

    def resolve_commit(self, ref: str) -> str | None:
        """把完整 / 短 sha 解析为仓库内的完整 commit sha；不存在返回 None。"""
        if not self.has_repo() or not ref.strip():
            return None
        completed = self._git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
        if completed.returncode != 0:
            return None
        return completed.stdout.strip() or None

    def is_ancestor(self, commit_sha: str, ref: str = "HEAD") -> bool:
        return self._git("merge-base", "--is-ancestor", commit_sha, ref, check=False).returncode == 0

    def commit_subject(self, commit_sha: str) -> str:
        return self._git("log", "-1", "--format=%s", commit_sha, check=False).stdout.strip()

    def commit_message(self, commit_sha: str) -> str:
        return self._git("log", "-1", "--format=%B", commit_sha, check=False).stdout.strip()

    def commit_files(self, commit_sha: str) -> list[str]:
        """列出某个提交涉及的文件路径。"""
        completed = self._git(
            "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", commit_sha, check=False
        )
        return [line.strip() for line in completed.stdout.splitlines() if line.strip()]

    def porcelain(self) -> list[tuple[str, str]]:
        """工作区状态 `(XY code, 相对路径)`；未跟踪文件展开到文件级（`--untracked-files=all`）。"""
        if not self.has_repo():
            return []
        completed = self._git("status", "--porcelain", "--untracked-files=all")
        entries: list[tuple[str, str]] = []
        for line in completed.stdout.splitlines():
            if len(line) < 4:
                continue
            code = line[:2]
            raw_path = line[3:]
            if " -> " in raw_path:
                raw_path = raw_path.split(" -> ", 1)[1]
            entries.append((code, raw_path.strip().strip('"')))
        return entries

    def changed_paths(self) -> list[str]:
        return [path for _code, path in self.porcelain()]

    # ------------------------------------------------------------------ 产物文件
    def spec_file(self, case_id: str, version: int) -> Path:
        return self.repo_path / spec_path_for(case_id, version)

    def test_file(self, case_id: str, version: int) -> Path:
        return self.repo_path / test_path_for(case_id, version)

    def write_artifact(self, compiled: CompiledCase) -> None:
        """把编译产物写入工作区（不提交、不 stage）。"""
        self.ensure_repo()
        _write_text(self.repo_path / compiled.spec_path, compiled.spec_text)
        _write_text(self.repo_path / compiled.test_path, compiled.test_source)

    def restore_artifact(self, artifact: ArtifactFiles) -> None:
        """把工作区产物恢复为已读回的旧内容（失败补偿用）。"""
        self.ensure_repo()
        _write_text(self.repo_path / artifact.spec_path, artifact.spec_text)
        _write_text(self.repo_path / artifact.test_path, artifact.test_source)

    def delete_artifact(self, case_id: str, version: int) -> None:
        """删除某用例某版本的编译产物文件（新写入产物回滚用）。"""
        for target in (self.spec_file(case_id, version), self.test_file(case_id, version)):
            with contextlib.suppress(OSError):
                target.unlink()
            _prune_empty_parents(target.parent, self.repo_path)

    def read_artifact(self, case_id: str, version: int) -> ArtifactFiles | None:
        """读回工作区的编译产物；文件缺失返回 None。"""
        spec_file = self.spec_file(case_id, version)
        test_file = self.test_file(case_id, version)
        if not (spec_file.is_file() and test_file.is_file()):
            return None
        return ArtifactFiles(
            case_id=case_id,
            version=version,
            spec_path=spec_path_for(case_id, version),
            test_path=test_path_for(case_id, version),
            spec_text=_read_text(spec_file),
            test_source=_read_text(test_file),
        )

    def artifact_matches_state(self, state: Mapping[str, Any]) -> bool:
        """工作区产物与状态记录是否一致（sha256 比较）。"""
        artifact = self.read_artifact(str(state.get("case_id")), int(state.get("version", 0)))
        if artifact is None:
            return False
        return artifact.spec_sha256 == state.get("spec_sha256") and artifact.test_sha256 == state.get(
            "test_sha256"
        )

    # ------------------------------------------------------------------ 状态文件
    def state_dir(self) -> Path:
        return self.repo_path / STATE_DIRNAME

    def state_path(self, case_id: str, version: int) -> Path:
        return self.state_dir() / f"{case_id}@v{version}.json"

    def read_state(self, case_id: str, version: int) -> dict[str, Any] | None:
        path = self.state_path(case_id, version)
        if not path.is_file():
            return None
        try:
            data = json.loads(_read_text(path))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CasesRepoError(
                f"cases-repo 状态文件损坏：{path.name}", details={"path": str(path)}
            ) from exc
        if not isinstance(data, dict):
            raise CasesRepoError(f"cases-repo 状态文件格式错误：{path.name}", details={"path": str(path)})
        return data

    def write_state(self, state: Mapping[str, Any]) -> Path:
        """原子写入状态文件（临时文件 + os.replace，LF 换行）。"""
        case_id = str(state.get("case_id"))
        version = int(state.get("version", 0))
        path = self.state_path(case_id, version)
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(dict(state), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".state-", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            os.replace(tmp_name, path)
        finally:
            if os.path.exists(tmp_name):
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
        return path

    def delete_state(self, case_id: str, version: int) -> None:
        """删除某用例某版本的状态文件（新写入状态回滚用）。"""
        path = self.state_path(case_id, version)
        with contextlib.suppress(OSError):
            path.unlink()

    def list_states(self, case_id: str) -> list[dict[str, Any]]:
        """列出某用例所有版本的状态（按 version 升序）。"""
        directory = self.state_dir()
        if not directory.is_dir():
            return []
        states: list[dict[str, Any]] = []
        for path in sorted(directory.glob(f"{case_id}@v*.json")):
            try:
                data = json.loads(_read_text(path))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and data.get("case_id") == case_id:
                states.append(data)
        states.sort(key=lambda item: int(item.get("version", 0)))
        return states

    # ------------------------------------------------------------------ 提交 / 回滚
    def commit_artifact(self, case_id: str, version: int) -> str:
        """单次提交该用例该版本的 `spec.json` + `test_case.py`；失败回滚工作区。"""
        message = COMMIT_MESSAGE_TEMPLATE.format(case_id=case_id, version=version)
        paths = (spec_path_for(case_id, version), test_path_for(case_id, version))
        return self.commit_paths(paths, message)

    def commit_paths(self, paths: Sequence[str], message: str) -> str:
        """`git add -- <paths>` + `git commit -m <message> -- <paths>`；失败回滚这些路径。"""
        self.ensure_repo()
        head_before = self.head_sha()
        try:
            self._git("add", "--", *paths)
            self._git("commit", "-m", message, "--", *paths)
            sha = self.head_sha()
            if not sha or sha == head_before:
                raise CasesRepoError(
                    "git commit 未产生新提交（没有可提交的改动）",
                    details={"paths": list(paths)},
                )
            return sha
        except OrchestrationError:
            self._restore_paths(paths, head_before)
            raise

    def revert_commit(self, commit_sha: str, *, case_id: str, version: int, reason: str | None = None) -> str:
        """生成新的 revert 提交（不改写历史）；失败恢复到 revert 前的工作区状态。"""
        self.ensure_repo()
        head_before = self.head_sha()
        completed = self._git("revert", "--no-commit", commit_sha, check=False)
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            self._git("revert", "--abort", check=False)
            if head_before:
                self._git("reset", "--hard", head_before, check=False)
            raise CasesRepoError(f"git revert 失败：{detail}", details={"commit_sha": commit_sha})
        message = ROLLBACK_MESSAGE_TEMPLATE.format(case_id=case_id, version=version)
        if reason:
            message = f"{message}\n\n{reason}"
        try:
            self._git("commit", "-m", message)
            sha = self.head_sha()
            if not sha or sha == head_before:
                raise CasesRepoError("git revert 未产生新提交", details={"commit_sha": commit_sha})
            return sha
        except OrchestrationError:
            self._git("revert", "--abort", check=False)
            if head_before:
                self._git("reset", "--hard", head_before, check=False)
            raise

    def reset_hard(self, commit_sha: str) -> None:
        """把仓库硬重置到指定提交（回滚后 DB 失败时撤回新产生的 revert 提交）。"""
        self._git("reset", "--hard", commit_sha)

    def _restore_paths(self, paths: Sequence[str], head: str | None) -> None:
        """把给定路径恢复到 `head` 版本（不存在于 head 的文件直接删除，并清掉空目录）。"""
        with contextlib.suppress(OrchestrationError):
            self._git("reset", "-q", head or "HEAD", "--", *paths, check=False)
        for path in paths:
            in_head = (
                head is not None
                and self._git("cat-file", "-e", f"{head}:{path}", check=False).returncode == 0
            )
            if in_head:
                with contextlib.suppress(OrchestrationError):
                    self._git("checkout", head or "HEAD", "--", path, check=False)
                continue
            target = self.repo_path / path
            with contextlib.suppress(OSError):
                if target.exists():
                    target.unlink()
            _prune_empty_parents(target.parent, self.repo_path)


def _prune_empty_parents(directory: Path, stop: Path) -> None:
    current = directory
    while current != stop and stop in current.parents:
        try:
            if any(current.iterdir()):
                return
            current.rmdir()
        except OSError:
            return
        current = current.parent


def resolve_cases_repo_path(*, env: Mapping[str, str] | None = None) -> Path:
    """cases-repo 根目录：`TRACEPROOF_CASES_REPO` 优先，否则 `<仓库根>/examples/cases-repo`。

    注意：`config.runner.cases_dir` 是 MS2 只读用例目录（`examples/cases`），不是 cases-repo。
    """
    env_map = os.environ if env is None else env
    raw = env_map.get(CASES_REPO_ENV)
    if raw:
        return Path(raw).expanduser().resolve()
    repo_root = Path(__file__).resolve().parents[3]
    return repo_root / "examples" / "cases-repo"


__all__ = [
    "AUTHOR_EMAIL",
    "AUTHOR_NAME",
    "CASES_REPO_ENV",
    "COMMIT_MESSAGE_TEMPLATE",
    "DEFAULT_BRANCH",
    "GITIGNORE_TEXT",
    "ROLLBACK_MESSAGE_TEMPLATE",
    "STATE_DIRNAME",
    "ArtifactFiles",
    "CasesRepo",
    "CasesRepoError",
    "case_lock",
    "new_state",
    "resolve_cases_repo_path",
]
