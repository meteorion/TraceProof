"""基线（I4）与清单差异（G4-4，工作包 T4-7）。

契约（`docs/contracts/ms4-api-contract.md` §3.4）：

- 基线只指向某份已存在的运行清单（`manifest_id`），不复制用例 / 集合内容；
- `manifest_id` 不存在 → `404 not_found`；
- `manifest_diff(baseline_manifest, current_manifest)` 按 `case_id` 升序稳定输出
  `{added, removed, changed, unchanged}`；
- 无基线时 `baseline_id=null` 且 `diff.added` 为全部成员（不报错）；
- 按项目 / 环境取最新基线（`created_at` 倒序、`id` 倒序），环境取自基线所指清单的 `env`。

供 T4-8 / 路由调用的接口：

- `BaselineService.create_baseline(...)` / `get_baseline(...)` / `latest_baseline(...)` /
  `run_baseline_diff(...)` / `manifest_diff(...)`；
- 模块级便捷函数 `create_baseline` / `get_baseline` / `latest_baseline` /
  `run_baseline_diff` / `manifest_diff`（第一个参数是 `OrchestrationStore` 或 `Engine`）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from pydantic import Field
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from traceproof.assets.manifests import ManifestService
from traceproof.core.contracts.base import (
    BaselineId,
    CaseId,
    CaseVersion,
    ContractModel,
    ManifestId,
    ProjectId,
)
from traceproof.core.contracts.manifest import Baseline, RunManifest
from traceproof.db.base import utcnow
from traceproof.db.models import (
    BaselineRow,
    CaseEntityRow,
    ProjectRow,
    RunManifestRow,
    RunRow,
    TaskRow,
)
from traceproof.orchestrator.errors import (
    InvalidInputError,
    InvalidStateError,
    NotFoundError,
    OrchestrationError,
)
from traceproof.orchestrator.ms2_store import _next_id

# ---------------------------------------------------------------------- 请求 / 响应模型


class BaselineCreateRequest(ContractModel):
    """`POST /api/baselines` 请求（契约 §3.4）。"""

    project_id: ProjectId | None = None
    name: str = Field(min_length=1, max_length=120)
    manifest_id: ManifestId
    note: str | None = Field(default=None, max_length=1000)


class DiffEntry(ContractModel):
    case_id: CaseId
    case_version: CaseVersion


class DiffChangedEntry(ContractModel):
    case_id: CaseId
    baseline_version: CaseVersion
    current_version: CaseVersion


class ManifestDiff(ContractModel):
    """两份清单的差异：全部按 `case_id` 升序。"""

    added: tuple[DiffEntry, ...] = ()
    removed: tuple[DiffEntry, ...] = ()
    changed: tuple[DiffChangedEntry, ...] = ()
    unchanged: tuple[DiffEntry, ...] = ()


class BaselineDiff(ContractModel):
    """`GET /api/runs/{run_id}/baseline-diff` 响应（契约 §3.4）。"""

    run_id: str
    manifest_id: str
    baseline_id: BaselineId | None = None
    baseline_manifest_id: ManifestId | None = None
    diff: ManifestDiff


# ---------------------------------------------------------------------- 纯 diff


def manifest_diff(baseline_manifest: RunManifest, current_manifest: RunManifest) -> ManifestDiff:
    """按 `case_id` 稳定计算 added / removed / changed / unchanged。"""
    base = {entry.case_id: entry.case_version for entry in baseline_manifest.entries}
    current = {entry.case_id: entry.case_version for entry in current_manifest.entries}
    added = tuple(
        DiffEntry(case_id=case_id, case_version=current[case_id])
        for case_id in sorted(set(current) - set(base))
    )
    removed = tuple(
        DiffEntry(case_id=case_id, case_version=base[case_id]) for case_id in sorted(set(base) - set(current))
    )
    changed = tuple(
        DiffChangedEntry(
            case_id=case_id,
            baseline_version=base[case_id],
            current_version=current[case_id],
        )
        for case_id in sorted(set(base) & set(current))
        if base[case_id] != current[case_id]
    )
    unchanged = tuple(
        DiffEntry(case_id=case_id, case_version=current[case_id])
        for case_id in sorted(set(base) & set(current))
        if base[case_id] == current[case_id]
    )
    return ManifestDiff(added=added, removed=removed, changed=changed, unchanged=unchanged)


def _diff_without_baseline(current_manifest: RunManifest) -> ManifestDiff:
    added = tuple(
        DiffEntry(case_id=entry.case_id, case_version=entry.case_version)
        for entry in sorted(current_manifest.entries, key=lambda item: item.case_id)
    )
    return ManifestDiff(added=added)


# ---------------------------------------------------------------------- 领域服务


class BaselineService:
    """基线领域服务：标记某份运行清单为基线，并计算运行 vs 最新基线的差异。"""

    def __init__(
        self,
        engine: Engine,
        *,
        store: Any | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._store = store
        self._clock = clock or utcnow
        self._manifests = ManifestService(engine, store=store, clock=self._clock)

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
        after: dict[str, Any] | None = None,
    ) -> None:
        if self._store is None:
            return
        self._store._append_audit(
            session,
            actor=actor,
            action=action,
            resource=resource,
            now=now,
            after=after,
        )

    # ------------------------------------------------------------------ 创建 / 查询
    def create_baseline(
        self,
        manifest_id: str,
        name: str,
        *,
        project_id: str | None = None,
        note: str | None = None,
        created_by: str = "local",
        actor: str | None = None,
    ) -> Baseline:
        """标记已存在的运行清单为基线；只存 `manifest_id`，不复制清单内容。"""
        now = self._now()
        with self._session() as session:
            manifest = self._manifests._load_manifest(session, manifest_id)
            if project_id is None:
                project_id = self._infer_project(session, manifest)
            else:
                if session.get(ProjectRow, project_id) is None:
                    raise NotFoundError("project", project_id)
            try:
                baseline = Baseline(
                    id=_next_id(session, BaselineRow.id, "BASE", now),
                    project_id=project_id,
                    name=name,
                    manifest_id=manifest_id,
                    note=note,
                    created_by=created_by,
                    created_at=now,
                )
            except PydanticValidationError as exc:
                raise InvalidInputError(f"基线不合法：{exc}") from exc
            session.add(
                BaselineRow(
                    id=baseline.id,
                    project_id=baseline.project_id,
                    name=baseline.name,
                    manifest_id=baseline.manifest_id,
                    note=baseline.note,
                    created_by=baseline.created_by,
                    created_at=now,
                )
            )
            session.flush()
            self._audit(
                session,
                actor=actor or created_by,
                action="baseline.created",
                resource=f"baseline:{baseline.id}",
                now=now,
                after={
                    "manifest_id": baseline.manifest_id,
                    "project_id": baseline.project_id,
                    "name": baseline.name,
                    "note": baseline.note,
                },
            )
            return baseline

    def get_baseline(self, baseline_id: str) -> Baseline:
        with self._session() as session:
            row = session.get(BaselineRow, baseline_id)
            if row is None:
                raise NotFoundError("baseline", baseline_id)
            return self._baseline_from_row(session, row)

    def latest_baseline(self, *, project_id: str | None = None, env: str | None = None) -> Baseline | None:
        """按项目 / 环境取最新基线；没有则返回 None（不报错）。"""
        with self._session() as session:
            return self._latest_baseline_in_session(session, project_id=project_id, env=env)

    # ------------------------------------------------------------------ 差异
    def manifest_diff(self, baseline_manifest: RunManifest, current_manifest: RunManifest) -> ManifestDiff:
        return manifest_diff(baseline_manifest, current_manifest)

    def run_baseline_diff(self, run_id: str) -> BaselineDiff:
        """本次运行对应清单 vs 最新基线（按 run 项目 + 清单 env 取最新）。"""
        run_info = self._run_context(run_id)
        manifest_id = str(run_info["manifest_id"])
        current = self._manifests.get_manifest(manifest_id)
        baseline = self.latest_baseline(project_id=run_info["project_id"], env=current.env)
        if baseline is None:
            return BaselineDiff(
                run_id=run_id,
                manifest_id=current.id,
                baseline_id=None,
                baseline_manifest_id=None,
                diff=_diff_without_baseline(current),
            )
        baseline_manifest = self._manifests.get_manifest(baseline.manifest_id)
        return BaselineDiff(
            run_id=run_id,
            manifest_id=current.id,
            baseline_id=baseline.id,
            baseline_manifest_id=baseline.manifest_id,
            diff=manifest_diff(baseline_manifest, current),
        )

    # ------------------------------------------------------------------ 内部
    def _baseline_from_row(self, session: Session, row: BaselineRow) -> Baseline:
        project_id = row.project_id
        if project_id is None:
            # 项目被删除后 FK 置空；尽量从清单重建一个合法 project_id，避免返回非法对象
            manifest = self._manifests._load_manifest(session, row.manifest_id)
            project_id = self._infer_project_optional(session, manifest, require=False) or "unknown"
        try:
            return Baseline(
                id=row.id,
                project_id=project_id,
                name=row.name,
                manifest_id=row.manifest_id,
                note=row.note,
                created_by=row.created_by,
                created_at=row.created_at,
            )
        except PydanticValidationError as exc:
            raise OrchestrationError(
                f"基线内容不合法：{row.id}",
                code="baseline_integrity_error",
                status_code=409,
                details={"baseline_id": row.id},
            ) from exc

    def _latest_baseline_in_session(
        self, session: Session, *, project_id: str | None, env: str | None
    ) -> Baseline | None:
        stmt = select(BaselineRow).order_by(BaselineRow.created_at.desc(), BaselineRow.id.desc())
        if project_id is not None:
            stmt = stmt.where(BaselineRow.project_id == project_id)
        for row in session.scalars(stmt):
            if env is not None:
                manifest_row = session.get(RunManifestRow, row.manifest_id)
                if manifest_row is None:
                    continue
                try:
                    manifest = RunManifest.model_validate_json(manifest_row.content_json)
                except PydanticValidationError:
                    continue
                if manifest.env != env:
                    continue
            return self._baseline_from_row(session, row)
        return None

    def _run_context(self, run_id: str) -> dict[str, Any]:
        with self._session() as session:
            run = session.get(RunRow, run_id)
            if run is None:
                raise NotFoundError("run", run_id)
            if not run.manifest_id:
                raise InvalidStateError(
                    f"运行未关联运行清单：{run_id}",
                    details={"run_id": run_id, "manifest_id": None},
                )
            manifest_row = session.get(RunManifestRow, run.manifest_id)
            if manifest_row is None:
                raise NotFoundError("manifest", str(run.manifest_id))
            project_id: str | None = None
            if run.task_id:
                task = session.get(TaskRow, run.task_id)
                if task is not None:
                    project_id = task.project_id
            if project_id is None:
                try:
                    manifest = RunManifest.model_validate_json(manifest_row.content_json)
                except PydanticValidationError as exc:
                    raise OrchestrationError(
                        f"运行清单内容损坏或被篡改：{manifest_row.id}",
                        code="manifest_integrity_error",
                        status_code=409,
                        details={"manifest_id": manifest_row.id},
                    ) from exc
                project_id = self._project_from_entries_optional(session, manifest)
            return {
                "run_id": run.id,
                "manifest_id": run.manifest_id,
                "project_id": project_id,
            }

    def _infer_project(self, session: Session, manifest: RunManifest) -> str:
        project_id = self._infer_project_optional(session, manifest, require=True)
        assert project_id is not None
        if session.get(ProjectRow, project_id) is None:
            raise NotFoundError("project", project_id)
        return project_id

    def _infer_project_optional(
        self, session: Session, manifest: RunManifest, *, require: bool
    ) -> str | None:
        manifest_row = session.get(RunManifestRow, manifest.id)
        if manifest_row is not None and manifest_row.task_id:
            task = session.get(TaskRow, manifest_row.task_id)
            if task is not None:
                return self._ensure_project(session, task.project_id, require=require)
        candidates = self._project_candidates(session, manifest)
        if len(candidates) == 1:
            return self._ensure_project(session, next(iter(candidates)), require=require)
        if len(candidates) > 1:
            raise InvalidInputError(
                "清单跨多个项目，无法推断 project_id，请显式提供",
                details={"project_ids": sorted(candidates)},
            )
        projects = list(session.scalars(select(ProjectRow.id).limit(2)))
        if len(projects) == 1:
            return projects[0]
        if require:
            raise InvalidInputError(
                "无法从运行清单推断 project_id，请显式提供 project_id",
                details={"manifest_id": manifest.id},
            )
        return None

    @staticmethod
    def _ensure_project(session: Session, project_id: str | None, *, require: bool) -> str | None:
        if not project_id:
            return None
        if session.get(ProjectRow, project_id) is None:
            if require:
                raise NotFoundError("project", project_id)
            return None
        return project_id

    @staticmethod
    def _project_candidates(session: Session, manifest: RunManifest) -> set[str]:
        ids = [entry.case_id for entry in manifest.entries]
        if not ids:
            return set()
        return {
            project_id
            for project_id in session.scalars(
                select(CaseEntityRow.project_id).where(CaseEntityRow.id.in_(ids))
            )
            if project_id
        }

    def _project_from_entries_optional(self, session: Session, manifest: RunManifest) -> str | None:
        candidates = self._project_candidates(session, manifest)
        if len(candidates) == 1:
            return next(iter(candidates))
        return None


# ---------------------------------------------------------------------- 模块级便捷函数


def _service_for(source: Any) -> BaselineService:
    engine = source if isinstance(source, Engine) else getattr(source, "engine", None)
    if engine is None:
        raise InvalidInputError("需要 OrchestrationStore 或 SQLAlchemy Engine")
    store = None if isinstance(source, Engine) else source
    return BaselineService(engine, store=store)


def create_baseline(
    store: Any,
    manifest_id: str,
    name: str,
    *,
    project_id: str | None = None,
    note: str | None = None,
    created_by: str = "local",
    actor: str | None = None,
) -> Baseline:
    """标记已存在的运行清单为基线（`manifest_id` 不存在 → 404 not_found）。"""
    return _service_for(store).create_baseline(
        manifest_id,
        name,
        project_id=project_id,
        note=note,
        created_by=created_by,
        actor=actor,
    )


def get_baseline(store: Any, baseline_id: str) -> Baseline:
    return _service_for(store).get_baseline(baseline_id)


def latest_baseline(store: Any, *, project_id: str | None = None, env: str | None = None) -> Baseline | None:
    return _service_for(store).latest_baseline(project_id=project_id, env=env)


def run_baseline_diff(store: Any, run_id: str) -> BaselineDiff:
    return _service_for(store).run_baseline_diff(run_id)


__all__ = [
    "BaselineCreateRequest",
    "BaselineDiff",
    "BaselineService",
    "DiffChangedEntry",
    "DiffEntry",
    "ManifestDiff",
    "create_baseline",
    "get_baseline",
    "latest_baseline",
    "manifest_diff",
    "run_baseline_diff",
]
