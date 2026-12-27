"""编译 / dry-run / 入库 / 回滚路由（T3-8 实现，G3-6）。

端点与语义见 ``docs/contracts/ms3-api-contract.md`` §5：

- ``POST /api/projects/{project_id}/specs/{case_id}/versions/{version}/compile``
  只接受 ``review_status=approved`` 且非 stale 的版本；先跑空断言守卫（stage=compile）；
  CaseSpec → 可执行 pytest 测试（调用 ``traceproof_runner``）写入 cases-repo 工作区（不提交）；
  重复编译同 ``spec_hash`` 返回 ``status="already_compiled"``。
- ``POST .../dry-run`` 需已有编译产物；守卫 stage=dry_run；复用 MS2 Runner 执行编译产物，
  每次 attempt 记录 attempt / status / duration_ms / summary；两次结果不一致标 ``flaky=true``；
  失败 ``needs_revision=true`` 且不自动改 spec。
- ``POST .../commit`` 需评审通过 + 编译完成 + dry-run 通过 + 工作区仅有本用例改动；
  守卫 stage=commit；编译服务是唯一 Git 写者，单次提交 ``spec.json`` + 生成测试，
  提交信息 ``case: activate <case_id>@v<version>``；失败回滚工作区；成功后用例与版本 ``active``。
- ``POST .../rollback`` ``commit_sha`` 必须属于该用例的入库提交；生成新的 revert 提交（不改写历史），
  版本标 ``deprecated``。

依赖注入风格同 ``spec_routes.py``：DB 引擎与编排存储来自 ``app.state.store``；
cases-repo 路径可经 ``app.state.cases_repo_path``（测试注入）或环境变量 ``TRACEPROOF_CASES_REPO`` 覆盖；
错误统一抛 ``OrchestrationError`` 子类，由 ``api/errors.py`` 输出错误信封。
"""

from __future__ import annotations

import contextlib
import copy
import json
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from traceproof.config import AppConfig, load_config
from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.enums import ArtifactStatus, CaseStatus, GuardStage
from traceproof.core.contracts.ms3 import (
    CommitRequest,
    CommitResponse,
    CompileRequest,
    CompileResponse,
    DryRunAttempt,
    DryRunRequest,
    DryRunResponse,
    RollbackRequest,
    RollbackResponse,
)
from traceproof.db.base import utcnow
from traceproof.db.models import (
    ArtifactRow,
    CaseEntityRow,
    CaseVersionRow,
    ProjectRow,
    StageRow,
)
from traceproof.generation.cases_repo import (
    COMMIT_MESSAGE_TEMPLATE,
    CasesRepo,
    case_lock,
    new_state,
    resolve_cases_repo_path,
)
from traceproof.generation.compiler import (
    DEFAULT_BASE_URL,
    DEFAULT_ENV,
    DEFAULT_TIMEOUT_S,
    CompileError,
    compile_case_spec,
    spec_path_for,
    test_path_for,
)
from traceproof.generation.dry_run import DryRunOutcome, execute_dry_run, runner_case_from_artifact
from traceproof.generation.guards import ensure_assertions_ready
from traceproof.orchestrator.errors import (
    InvalidInputError,
    InvalidStateError,
    NotFoundError,
    OrchestrationError,
)
from traceproof.orchestrator.store import OrchestrationStore

if TYPE_CHECKING:
    from traceproof.evidence.store import EvidenceStore

__all__ = ["CompileService", "router"]

router = APIRouter(prefix="/api", tags=["compile"])

_PROJECT = "项目"
_CASE = "用例"
_CASE_VERSION = "用例版本"
_COMMIT = "提交"
_DRY_RUN_ACTOR = "local"


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _artifact_id(now: datetime) -> str:
    """产物 ID（``ART-YYMMDD-<hex>``，长度 < 24，满足 ArtifactRow.id String(24)）。"""
    return f"ART-{now:%y%m%d}-{secrets.token_hex(4)}"


class CompileService:
    """编译 / dry-run / 入库 / 回滚领域服务（cases-repo + DB 状态 + 审计）。"""

    def __init__(
        self,
        engine: Engine,
        *,
        store: OrchestrationStore | None = None,
        repo: CasesRepo,
        evidence: EvidenceStore | None = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        attempts: int = 1,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._store = store
        self._repo = repo
        self._evidence = evidence
        self._base_url = base_url
        self._timeout_s = timeout_s
        self._attempts = attempts
        self._clock = clock or utcnow

    # ------------------------------------------------------------------ 基础设施
    @contextmanager
    def _session(self) -> Iterator[Session]:
        session = Session(self._engine, expire_on_commit=False)
        try:
            with session.begin():
                yield session
        finally:
            session.close()

    def _now(self) -> datetime:
        current = self._clock()
        if current.tzinfo is None:
            raise ValueError("clock 必须返回带时区的 datetime")
        return current.astimezone(UTC)

    def _audit(
        self,
        session: Session,
        *,
        actor: str,
        action: str,
        resource: str,
        now: datetime,
        before: Any = None,
        after: Any = None,
        evidence_hash: str | None = None,
    ) -> None:
        if self._store is None:
            return
        self._store._append_audit(
            session,
            actor=actor,
            action=action,
            resource=resource,
            now=now,
            before=before,
            after=after,
            evidence_hash=evidence_hash,
        )

    def _record_audit(
        self,
        *,
        actor: str,
        action: str,
        resource: str,
        now: datetime,
        before: Any = None,
        after: Any = None,
        evidence_hash: str | None = None,
        artifact: ArtifactRow | None = None,
    ) -> None:
        if self._store is None and artifact is None:
            return
        with self._session() as session:
            if artifact is not None:
                session.add(artifact)
                session.flush()
            if self._store is not None:
                self._audit(
                    session,
                    actor=actor,
                    action=action,
                    resource=resource,
                    now=now,
                    before=before,
                    after=after,
                    evidence_hash=evidence_hash,
                )

    @staticmethod
    def _require_project(session: Session, project_id: str) -> ProjectRow:
        project = session.get(ProjectRow, project_id)
        if project is None:
            raise NotFoundError(_PROJECT, project_id)
        return project

    @staticmethod
    def _require_entity(session: Session, project_id: str, case_id: str) -> CaseEntityRow:
        entity = session.get(CaseEntityRow, case_id)
        if entity is None or entity.project_id != project_id:
            raise NotFoundError(_CASE, case_id)
        return entity

    @staticmethod
    def _require_version(session: Session, case_id: str, version: int) -> CaseVersionRow:
        row = session.scalar(
            select(CaseVersionRow).where(CaseVersionRow.case_id == case_id, CaseVersionRow.version == version)
        )
        if row is None:
            raise NotFoundError(_CASE_VERSION, f"{case_id}@v{version}")
        return row

    @staticmethod
    def _check_request_version(version: int, requested: int | None) -> None:
        if requested is not None and requested != version:
            raise InvalidInputError(
                "请求体 version 与路径不一致",
                details={"path_version": version, "body_version": requested},
            )

    @staticmethod
    def _load_spec(row: CaseVersionRow, case_id: str, version: int) -> CaseSpec:
        try:
            return CaseSpec.model_validate_json(row.spec_json)
        except ValueError as exc:
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 的 spec 内容损坏，无法解析",
                details={"case_id": case_id, "version": version},
            ) from exc

    @staticmethod
    def _require_approved(row: CaseVersionRow, case_id: str, version: int) -> None:
        if row.stale:
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 已过期（stale），需重新评审后再编译",
                details={
                    "case_id": case_id,
                    "version": version,
                    "stale": True,
                    "stale_reason": row.stale_reason,
                },
            )
        if row.review_status != "approved" or row.status not in (
            CaseStatus.REVIEWED.value,
            CaseStatus.ACTIVE.value,
        ):
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 未通过评审（status={row.status}, "
                f"review_status={row.review_status}）",
                details={
                    "case_id": case_id,
                    "version": version,
                    "status": row.status,
                    "review_status": row.review_status,
                },
            )

    @staticmethod
    def _spec_digest(row: CaseVersionRow, spec: CaseSpec, case_id: str, version: int) -> str:
        digest = content_hash(spec)
        if row.spec_hash and row.spec_hash != digest:
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 的 spec_hash 与 spec 内容不一致",
                details={
                    "case_id": case_id,
                    "version": version,
                    "row_spec_hash": row.spec_hash,
                    "computed_spec_hash": digest,
                },
            )
        return digest

    @staticmethod
    def _linked_stage_id(session: Session, task_id: str | None, key: str) -> tuple[str | None, str | None]:
        """返回 (source_task_id, 对应阶段 id)；无来源任务或阶段不存在时为 None。"""
        if task_id is None:
            return None, None
        stage = session.scalar(select(StageRow).where(StageRow.task_id == task_id, StageRow.key == key))
        return task_id, stage.id if stage is not None else None

    @staticmethod
    def _compile_artifact(
        *,
        case_id: str,
        version: int,
        task_id: str | None,
        stage_id: str | None,
        compiled: Any,
        now: datetime,
    ) -> ArtifactRow | None:
        if task_id is None:
            return None
        meta = {
            "case_id": case_id,
            "version": version,
            "spec_hash": compiled.spec_hash,
            "spec_path": compiled.spec_path,
            "test_path": compiled.test_path,
            "spec_sha256": compiled.spec_sha256,
            "test_sha256": compiled.test_sha256,
        }
        return ArtifactRow(
            id=_artifact_id(now),
            task_id=task_id,
            stage_id=stage_id,
            kind="compile",
            name=f"{case_id}@v{version} compile artifact",
            sha256=compiled.spec_sha256,
            status=ArtifactStatus.GENERATED.value,
            meta_json=json.dumps(meta, ensure_ascii=False, sort_keys=True),
            created_at=now,
        )

    def _dry_run_artifact(
        self,
        *,
        case_id: str,
        version: int,
        task_id: str | None,
        stage_id: str | None,
        outcome: DryRunOutcome,
        spec_hash: str,
        test_sha256: Any,
        now: datetime,
    ) -> ArtifactRow | None:
        if task_id is None:
            return None
        meta = {
            "case_id": case_id,
            "version": version,
            "spec_hash": spec_hash,
            "test_sha256": test_sha256,
            "dry_run_status": outcome.status,
            "passed": outcome.status == "passed",
            "flaky": outcome.flaky,
            "needs_revision": outcome.needs_revision,
            "attempts": len(outcome.attempts),
        }
        return ArtifactRow(
            id=_artifact_id(now),
            task_id=task_id,
            stage_id=stage_id,
            kind="dry_run",
            name=f"{case_id}@v{version} dry_run artifact",
            sha256=self._evidence_hash(outcome),
            status=ArtifactStatus.GENERATED.value,
            meta_json=json.dumps(meta, ensure_ascii=False, sort_keys=True),
            created_at=now,
        )

    def _restore_compile_snapshot(
        self, case_id: str, version: int, old_state: Any, old_artifact: Any
    ) -> None:
        """compile 文件/DB 写入中途失败时，把工作区与状态文件恢复为写入前快照。"""
        if old_state is not None:
            with contextlib.suppress(OSError, OrchestrationError):
                self._repo.write_state(old_state)
        else:
            with contextlib.suppress(OSError, OrchestrationError):
                self._repo.delete_state(case_id, version)
        if old_artifact is not None:
            with contextlib.suppress(OSError, OrchestrationError):
                self._repo.restore_artifact(old_artifact)
        else:
            with contextlib.suppress(OSError, OrchestrationError):
                self._repo.delete_artifact(case_id, version)

    # ------------------------------------------------------------------ 编译
    def compile(
        self,
        project_id: str,
        case_id: str,
        version: int,
        payload: CompileRequest | None = None,
    ) -> CompileResponse:
        with case_lock(case_id):
            return self._compile_locked(project_id, case_id, version, payload)

    def _compile_locked(
        self,
        project_id: str,
        case_id: str,
        version: int,
        payload: CompileRequest | None = None,
    ) -> CompileResponse:
        request = payload or CompileRequest()
        self._check_request_version(version, request.version)
        now = self._now()
        with self._session() as session:
            self._require_project(session, project_id)
            entity = self._require_entity(session, project_id, case_id)
            row = self._require_version(session, case_id, version)
            self._require_approved(row, case_id, version)
            spec = self._load_spec(row, case_id, version)
            ensure_assertions_ready(spec, GuardStage.COMPILE)
            spec_hash = self._spec_digest(row, spec, case_id, version)
            before_status = row.status
            task_id, stage_id = self._linked_stage_id(session, entity.source_task_id, "compile")

        self._repo.ensure_repo()
        state = self._repo.read_state(case_id, version)
        if state is not None:
            state_status = str(state.get("status") or "")
            state_hash = str(state.get("spec_hash") or "")
            if state_status == "deprecated":
                raise InvalidStateError(
                    f"版本 {case_id}@v{version} 已回滚（deprecated），不可重新编译",
                    details={"case_id": case_id, "version": version, "status": state_status},
                )
            if (
                state_status in ("compiled", "committed")
                and state_hash == spec_hash
                and self._repo.artifact_matches_state(state)
            ):
                spec_path = str(state.get("spec_path") or spec_path_for(case_id, version))
                test_path = str(state.get("test_path") or test_path_for(case_id, version))
                commit_sha = state.get("commit_sha") if state_status == "committed" else None
                self._record_audit(
                    actor=request.actor,
                    action="case.compile",
                    resource=f"case:{case_id}@v{version}",
                    now=now,
                    before={"status": state_status, "spec_hash": state_hash},
                    after={
                        "status": "already_compiled",
                        "spec_path": spec_path,
                        "test_path": test_path,
                    },
                )
                return CompileResponse(
                    case_id=case_id,
                    version=version,
                    status="already_compiled",
                    commit_sha=commit_sha,
                    spec_path=spec_path,
                    test_path=test_path,
                )
            if state_status == "committed":
                raise InvalidStateError(
                    f"版本 {case_id}@v{version} 已入库，且工作区产物与当前 spec 不一致，不可重编译",
                    details={
                        "case_id": case_id,
                        "version": version,
                        "status": state_status,
                        "commit_sha": state.get("commit_sha"),
                        "state_spec_hash": state_hash,
                        "spec_hash": spec_hash,
                    },
                )

        try:
            compiled = compile_case_spec(spec, spec_hash=spec_hash)
        except CompileError as exc:
            raise InvalidInputError(exc.message, details=exc.details) from exc
        old_state = state
        old_artifact = self._repo.read_artifact(case_id, version)
        artifact = self._compile_artifact(
            case_id=case_id,
            version=version,
            task_id=task_id,
            stage_id=stage_id,
            compiled=compiled,
            now=now,
        )
        try:
            self._repo.write_artifact(compiled)
            self._repo.write_state(new_state(compiled=compiled, compiled_at=now, compiled_by=request.actor))
            self._record_audit(
                actor=request.actor,
                action="case.compile",
                resource=f"case:{case_id}@v{version}",
                now=now,
                before={"status": before_status, "spec_hash": spec_hash},
                after={
                    "status": "compiled",
                    "spec_path": compiled.spec_path,
                    "test_path": compiled.test_path,
                    "spec_sha256": compiled.spec_sha256,
                    "test_sha256": compiled.test_sha256,
                },
                artifact=artifact,
            )
        except Exception:
            self._restore_compile_snapshot(case_id, version, old_state, old_artifact)
            raise
        return CompileResponse(
            case_id=case_id,
            version=version,
            status="compiled",
            commit_sha=None,
            spec_path=compiled.spec_path,
            test_path=compiled.test_path,
        )

    # ------------------------------------------------------------------ dry-run
    async def dry_run(
        self,
        project_id: str,
        case_id: str,
        version: int,
        payload: DryRunRequest | None = None,
    ) -> DryRunResponse:
        with case_lock(case_id):
            return await self._dry_run_locked(project_id, case_id, version, payload)

    async def _dry_run_locked(
        self,
        project_id: str,
        case_id: str,
        version: int,
        payload: DryRunRequest | None = None,
    ) -> DryRunResponse:
        request = payload or DryRunRequest()
        self._check_request_version(version, request.version)
        now = self._now()
        with self._session() as session:
            self._require_project(session, project_id)
            entity = self._require_entity(session, project_id, case_id)
            row = self._require_version(session, case_id, version)
            self._require_approved(row, case_id, version)
            spec = self._load_spec(row, case_id, version)
            ensure_assertions_ready(spec, GuardStage.DRY_RUN)
            spec_hash = self._spec_digest(row, spec, case_id, version)
            task_id, stage_id = self._linked_stage_id(session, entity.source_task_id, "dry_run")

        state = self._repo.read_state(case_id, version)
        if state is None:
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 尚未编译，不可 dry-run",
                details={"case_id": case_id, "version": version, "step": "compile"},
            )
        state_status = str(state.get("status") or "")
        if state_status == "deprecated":
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 已回滚（deprecated），不可 dry-run",
                details={"case_id": case_id, "version": version, "status": state_status},
            )
        if str(state.get("spec_hash") or "") != spec_hash:
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 的编译产物已过期（spec_hash 不一致），请重新编译",
                details={
                    "case_id": case_id,
                    "version": version,
                    "state_spec_hash": state.get("spec_hash"),
                    "spec_hash": spec_hash,
                },
            )
        artifact = self._repo.read_artifact(case_id, version)
        if artifact is None or not self._repo.artifact_matches_state(state):
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 的编译产物缺失或与编译记录不一致，请重新编译",
                details={"case_id": case_id, "version": version, "step": "compile"},
            )
        try:
            runner_case = runner_case_from_artifact(artifact)
        except CompileError as exc:
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 的编译产物损坏：{exc.message}",
                details={"case_id": case_id, "version": version, **exc.details},
            ) from exc

        previous_dry_run = state.get("dry_run") if isinstance(state.get("dry_run"), dict) else None
        outcome = await execute_dry_run(
            runner_case=runner_case,
            case_id=case_id,
            case_version=version,
            base_url=self._base_url,
            attempts=request.attempts,
            configured_attempts=self._attempts,
            evidence=self._evidence,
            env=DEFAULT_ENV,
            timeout_s=self._timeout_s,
        )
        state_before = copy.deepcopy(state)
        state["status"] = "compiled"
        state["dry_run"] = self._dry_run_record(
            outcome, spec_hash=spec_hash, test_sha256=state.get("test_sha256"), now=now
        )
        artifact = self._dry_run_artifact(
            case_id=case_id,
            version=version,
            task_id=task_id,
            stage_id=stage_id,
            outcome=outcome,
            spec_hash=spec_hash,
            test_sha256=state.get("test_sha256"),
            now=now,
        )
        try:
            self._repo.write_state(state)
            self._record_audit(
                actor=_DRY_RUN_ACTOR,
                action="case.dry_run",
                resource=f"case:{case_id}@v{version}",
                now=now,
                before={
                    "status": state_status,
                    "dry_run": (previous_dry_run or {}).get("status"),
                },
                after={
                    "status": outcome.status,
                    "flaky": outcome.flaky,
                    "needs_revision": outcome.needs_revision,
                    "attempts": [
                        {
                            "attempt": item.attempt,
                            "status": item.status,
                            "duration_ms": item.duration_ms,
                        }
                        for item in outcome.attempts
                    ],
                    "base_url": self._base_url,
                },
                evidence_hash=self._evidence_hash(outcome),
                artifact=artifact,
            )
        except Exception:
            with contextlib.suppress(OSError, OrchestrationError):
                self._repo.write_state(state_before)
            raise
        return DryRunResponse(
            case_id=case_id,
            version=version,
            status=outcome.status,
            attempts=tuple(
                DryRunAttempt(
                    attempt=item.attempt,
                    status=item.status,
                    duration_ms=item.duration_ms,
                    summary=dict(item.summary),
                )
                for item in outcome.attempts
            ),
            flaky=outcome.flaky,
            needs_revision=outcome.needs_revision,
        )

    def _dry_run_record(
        self,
        outcome: DryRunOutcome,
        *,
        spec_hash: str,
        test_sha256: Any,
        now: datetime,
    ) -> dict[str, Any]:
        record = outcome.to_dict(base_url=self._base_url)
        record.update(
            {
                "spec_hash": spec_hash,
                "test_sha256": test_sha256,
                "passed": outcome.status == "passed",
                "ran_at": _iso(now),
            }
        )
        return record

    @staticmethod
    def _evidence_hash(outcome: DryRunOutcome) -> str | None:
        for item in outcome.attempts:
            value = item.summary.get("evidence_hash")
            if isinstance(value, str) and value:
                return value
        return None

    # ------------------------------------------------------------------ 入库
    def commit(
        self,
        project_id: str,
        case_id: str,
        version: int,
        payload: CommitRequest | None = None,
    ) -> CommitResponse:
        with case_lock(case_id):
            return self._commit_locked(project_id, case_id, version, payload)

    def _commit_locked(
        self,
        project_id: str,
        case_id: str,
        version: int,
        payload: CommitRequest | None = None,
    ) -> CommitResponse:
        request = payload or CommitRequest()
        self._check_request_version(version, request.version)
        now = self._now()
        with self._session() as session:
            self._require_project(session, project_id)
            self._require_entity(session, project_id, case_id)
            row = self._require_version(session, case_id, version)
            self._require_approved(row, case_id, version)
            spec = self._load_spec(row, case_id, version)
            ensure_assertions_ready(spec, GuardStage.COMMIT)
            spec_hash = self._spec_digest(row, spec, case_id, version)
            before_status = row.status
            before_review_status = row.review_status

        state = self._repo.read_state(case_id, version)
        if state is None:
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 尚未编译，不可入库",
                details={"case_id": case_id, "version": version, "step": "compile"},
            )
        state_status = str(state.get("status") or "")
        if state_status == "committed":
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 已入库，不可重复提交",
                details={
                    "case_id": case_id,
                    "version": version,
                    "status": state_status,
                    "commit_sha": state.get("commit_sha"),
                },
            )
        if state_status != "compiled":
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 当前状态 {state_status} 不可入库",
                details={"case_id": case_id, "version": version, "status": state_status},
            )
        if str(state.get("spec_hash") or "") != spec_hash:
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 的编译产物与当前 spec 不一致，请重新编译",
                details={"case_id": case_id, "version": version, "step": "compile"},
            )
        if not self._repo.artifact_matches_state(state):
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 的编译产物缺失或与编译记录不一致，请重新编译",
                details={"case_id": case_id, "version": version, "step": "compile"},
            )
        dry_run = state.get("dry_run") if isinstance(state.get("dry_run"), dict) else None
        if not dry_run or dry_run.get("status") != "passed" or dry_run.get("passed") is not True:
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 尚无 dry-run 通过记录，不可入库",
                details={
                    "case_id": case_id,
                    "version": version,
                    "step": "dry_run",
                    "dry_run_status": (dry_run or {}).get("status"),
                },
            )
        if dry_run.get("test_sha256") != state.get("test_sha256") or dry_run.get("spec_hash") != spec_hash:
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 的 dry-run 记录与当前产物不一致，请重新 dry-run",
                details={"case_id": case_id, "version": version, "step": "dry_run"},
            )

        spec_path = str(state.get("spec_path") or spec_path_for(case_id, version))
        test_path = str(state.get("test_path") or test_path_for(case_id, version))
        expected_paths = {spec_path, test_path}
        changed_paths = set(self._repo.changed_paths())
        if changed_paths != expected_paths:
            raise InvalidStateError(
                "工作区存在本用例之外的改动（或缺少编译产物改动），不可入库",
                details={
                    "case_id": case_id,
                    "version": version,
                    "expected_paths": sorted(expected_paths),
                    "changed_paths": sorted(changed_paths),
                },
            )

        # 编译服务是唯一 Git 写者：单次提交 spec.json + 生成测试；失败由 CasesRepo 回滚工作区。
        commit_sha = self._repo.commit_artifact(case_id, version)
        commit_message = COMMIT_MESSAGE_TEMPLATE.format(case_id=case_id, version=version)
        state_before_commit = copy.deepcopy(state)
        try:
            state["status"] = "committed"
            state["commit_sha"] = commit_sha
            state["committed_at"] = _iso(now)
            state["commit_message"] = commit_message
            self._repo.write_state(state)
            with self._session() as session:
                entity = self._require_entity(session, project_id, case_id)
                row = self._require_version(session, case_id, version)
                row.status = CaseStatus.ACTIVE.value
                row.updated_at = now
                entity.status = CaseStatus.ACTIVE.value
                entity.current_version = max(entity.current_version, version)
                entity.updated_at = now
                self._audit(
                    session,
                    actor=request.actor,
                    action="case.commit",
                    resource=f"case:{case_id}@v{version}",
                    now=now,
                    before={
                        "status": before_status,
                        "review_status": before_review_status,
                    },
                    after={
                        "status": CaseStatus.ACTIVE.value,
                        "commit_sha": commit_sha,
                        "commit_message": commit_message,
                        "spec_path": spec_path,
                        "test_path": test_path,
                        "spec_hash": spec_hash,
                        "test_sha256": state.get("test_sha256"),
                        "dry_run_status": dry_run.get("status"),
                        "flaky": dry_run.get("flaky", False),
                    },
                    evidence_hash=self._dry_run_evidence_hash(dry_run),
                )
        except Exception:
            # DB 更新失败时补偿：撤回本次 git 提交并恢复状态文件，保持「工作区 = 未入库」。
            with contextlib.suppress(OrchestrationError):
                self._repo.revert_commit(
                    commit_sha,
                    case_id=case_id,
                    version=version,
                    reason="compensate: database update failed",
                )
            with contextlib.suppress(OSError):
                self._repo.write_state(state_before_commit)
            raise

        return CommitResponse(
            case_id=case_id,
            version=version,
            status="active",
            commit_sha=commit_sha,
            spec_path=spec_path,
            test_path=test_path,
            commit_message=commit_message,
        )

    @staticmethod
    def _dry_run_evidence_hash(dry_run: dict[str, Any]) -> str | None:
        attempts = dry_run.get("attempts")
        if not isinstance(attempts, list):
            return None
        for item in attempts:
            summary = item.get("summary") if isinstance(item, dict) else None
            if isinstance(summary, dict):
                value = summary.get("evidence_hash")
                if isinstance(value, str) and value:
                    return value
        return None

    # ------------------------------------------------------------------ 回滚
    def rollback(
        self,
        project_id: str,
        case_id: str,
        payload: RollbackRequest,
    ) -> RollbackResponse:
        with case_lock(case_id):
            return self._rollback_locked(project_id, case_id, payload)

    def _rollback_locked(
        self,
        project_id: str,
        case_id: str,
        payload: RollbackRequest,
    ) -> RollbackResponse:
        now = self._now()
        with self._session() as session:
            self._require_project(session, project_id)
            self._require_entity(session, project_id, case_id)

        resolved = self._repo.resolve_commit(payload.commit_sha) if self._repo.has_repo() else None
        if resolved is None:
            raise NotFoundError(_COMMIT, payload.commit_sha)

        matched: tuple[int, dict[str, Any]] | None = None
        for item in self._repo.list_states(case_id):
            if str(item.get("commit_sha") or "") == resolved:
                matched = (int(item.get("version", 0)), item)
                break
        if matched is None:
            raise InvalidStateError(
                f"提交 {payload.commit_sha} 不属于用例 {case_id} 的入库提交",
                details={"case_id": case_id, "commit_sha": resolved},
            )
        version, state = matched
        state_status = str(state.get("status") or "")
        if state_status != "committed":
            raise InvalidStateError(
                f"版本 {case_id}@v{version} 当前状态 {state_status} 不可回滚（可能已回滚）",
                details={
                    "case_id": case_id,
                    "version": version,
                    "status": state_status,
                    "commit_sha": resolved,
                },
            )
        with self._session() as session:
            self._require_version(session, case_id, version)
        if not self._repo.is_ancestor(resolved):
            raise InvalidStateError(
                f"提交 {resolved} 不在当前分支历史中，无法生成 revert 提交",
                details={"case_id": case_id, "version": version, "commit_sha": resolved},
            )

        head_before = self._repo.head_sha()
        state_before = copy.deepcopy(state)
        new_commit_sha = self._repo.revert_commit(
            resolved, case_id=case_id, version=version, reason=payload.reason
        )
        try:
            rollbacks = state.get("rollbacks") if isinstance(state.get("rollbacks"), list) else []
            state["rollbacks"] = [
                *rollbacks,
                {
                    "reverted_commit": resolved,
                    "new_commit_sha": new_commit_sha,
                    "actor": payload.actor,
                    "reason": payload.reason,
                    "at": _iso(now),
                },
            ]
            state["status"] = "deprecated"
            self._repo.write_state(state)
            with self._session() as session:
                entity = self._require_entity(session, project_id, case_id)
                row = self._require_version(session, case_id, version)
                before_status = row.status
                row.status = CaseStatus.DEPRECATED.value
                row.updated_at = now
                if entity.current_version == version:
                    entity.status = CaseStatus.DEPRECATED.value
                    entity.updated_at = now
                self._audit(
                    session,
                    actor=payload.actor,
                    action="case.rollback",
                    resource=f"case:{case_id}@v{version}",
                    now=now,
                    before={"status": before_status, "commit_sha": resolved},
                    after={
                        "status": CaseStatus.DEPRECATED.value,
                        "reverted_commit": resolved,
                        "new_commit_sha": new_commit_sha,
                        "reason": payload.reason,
                    },
                )
        except Exception:
            # 状态文件写入 / DB 更新失败补偿：撤销 revert 提交并恢复状态文件旧值。
            with contextlib.suppress(OSError, OrchestrationError):
                self._repo.reset_hard(head_before)
            with contextlib.suppress(OSError):
                self._repo.write_state(state_before)
            raise
        return RollbackResponse(
            case_id=case_id,
            reverted_commit=resolved,
            new_commit_sha=new_commit_sha,
            status="rolled_back",
        )


# ---------------------------------------------------------------------- 依赖装配
def _state_override(request: Request, name: str, default: Any) -> Any:
    value = getattr(request.app.state, name, None)
    return default if value is None else value


def _service(request: Request) -> CompileService:
    store: OrchestrationStore | None = getattr(request.app.state, "store", None)
    if store is None:
        raise InvalidStateError("编排存储未初始化", code="store_unavailable", status_code=503)
    config: AppConfig = _state_override(request, "config", None) or load_config()
    repo_path = _state_override(request, "cases_repo_path", None)
    repo = CasesRepo(repo_path if repo_path is not None else resolve_cases_repo_path())
    return CompileService(
        store.engine,
        store=store,
        repo=repo,
        evidence=getattr(request.app.state, "evidence_store", None),
        base_url=str(_state_override(request, "compile_base_url", config.runner.demo_base_url)),
        timeout_s=float(_state_override(request, "compile_timeout_s", config.runner.case_timeout_s)),
        attempts=int(_state_override(request, "compile_attempts", config.dry_run.attempts)),
    )


# ---------------------------------------------------------------------- 端点
@router.post(
    "/projects/{project_id}/specs/{case_id}/versions/{version}/compile",
    response_model=CompileResponse,
)
def compile_case_spec_version(
    project_id: str,
    case_id: str,
    version: int,
    request: Request,
    payload: CompileRequest | None = None,
) -> CompileResponse:
    return _service(request).compile(project_id, case_id, version, payload)


@router.post(
    "/projects/{project_id}/specs/{case_id}/versions/{version}/dry-run",
    response_model=DryRunResponse,
)
async def dry_run_case_version(
    project_id: str,
    case_id: str,
    version: int,
    request: Request,
    payload: DryRunRequest | None = None,
) -> DryRunResponse:
    return await _service(request).dry_run(project_id, case_id, version, payload)


@router.post(
    "/projects/{project_id}/specs/{case_id}/versions/{version}/commit",
    response_model=CommitResponse,
)
def commit_case_version(
    project_id: str,
    case_id: str,
    version: int,
    request: Request,
    payload: CommitRequest | None = None,
) -> CommitResponse:
    return _service(request).commit(project_id, case_id, version, payload)


@router.post(
    "/projects/{project_id}/specs/{case_id}/rollback",
    response_model=RollbackResponse,
)
def rollback_case_version(
    project_id: str,
    case_id: str,
    payload: RollbackRequest,
    request: Request,
) -> RollbackResponse:
    return _service(request).rollback(project_id, case_id, payload)
