"""运行清单生成与查询（G4-4，工作包 T4-7）。

契约（`docs/contracts/ms4-api-contract.md` §0/§1/§2/§3.4）：

- 清单在运行启动时生成，钉住 `case_id + case_version`；
- entries 按 `case_id` 升序且不得重复；
- `hash = manifest_digest(set_id, env, entries)`（复用 `core.contracts.manifest` 的唯一定义）；
- 清单只 INSERT，不提供更新 / 删除接口，查询时复核 hash（I3：清单不可被篡改）；
- 来源三选一：集合求值（mode=set）、显式用例当前版本（mode=cases）、历史清单重放（mode=replay）。
  历史清单重放会新建一份 `run_manifest`，钉住版本 / 优先级不变，不重新求值集合当前视图。

供 T4-8 调用的接口：

- `ManifestService.create_manifest(...)` / `get_manifest(...)` / `list_manifests(...)` /
  `replay_manifest(...)`；
- 模块级便捷函数 `create_manifest_from_set` / `create_manifest_for_cases` /
  `create_manifest_from_manifest` / `get_manifest` / `list_manifests`（第一个参数是
  `OrchestrationStore` 或 `Engine`）。

集合求值（T4-6）通过延迟导入 / 依赖注入对接：默认读取
`traceproof.assets.sets.resolve_set`，并按参数名自动注入 `session` / `engine` / `store` /
`set_id` / `now`；也可通过 `ManifestService(..., resolver=fn)` 注入自定义求值器
（`fn(set_id)` 或参数名匹配的函数）。
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from traceproof.core.contracts.enums import GuardStage, ManifestMode
from traceproof.core.contracts.manifest import ManifestEntry, RunManifest
from traceproof.db.base import utcnow
from traceproof.db.models import (
    CaseEntityRow,
    CaseVersionRow,
    ManifestEntryRow,
    RunManifestRow,
    TaskRow,
)
from traceproof.generation.guards import EmptyAssertionError, ensure_assertions_ready
from traceproof.generation.spec_draft import _load_spec
from traceproof.orchestrator.errors import InvalidInputError, NotFoundError, OrchestrationError
from traceproof.orchestrator.ms2_store import _next_id

SetResolver = Callable[..., Any]


def _to_mapping(obj: Any) -> dict[str, Any]:
    """把契约 / pydantic 对象或普通对象转成 dict，供成员解析使用。"""
    if isinstance(obj, Mapping):
        return dict(obj)
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        return dict(dump(mode="python"))
    return {
        name: getattr(obj, name)
        for name in (
            "set_id",
            "kind",
            "members",
            "warnings",
            "case_id",
            "current_version",
            "case_version",
            "priority",
            "status",
            "executable",
        )
        if hasattr(obj, name)
    }


def _entry_from_member(member: Mapping[str, Any]) -> ManifestEntry:
    """把 `resolve_set` 成员映射成清单条目（只取钉版本所需字段 + 优先级）。"""
    case_id = member.get("case_id")
    version = member.get("current_version", member.get("case_version"))
    priority = member.get("priority") or "P1"
    try:
        return ManifestEntry(case_id=case_id, case_version=version, priority=priority)
    except PydanticValidationError as exc:
        raise InvalidInputError(
            f"集合求值成员无法生成清单条目：{case_id}@{version}",
            details={"case_id": case_id, "case_version": version},
        ) from exc


def _is_executable(member: Mapping[str, Any]) -> bool:
    """契约 §2：deprecated 成员保留在求值结果中但 executable=false，清单生成阶段跳过。"""
    executable = member.get("executable")
    if executable is None:
        return member.get("status") != "deprecated"
    return bool(executable)


def _normalize_entries(raw: Iterable[Any]) -> tuple[ManifestEntry, ...]:
    """条目按 `case_id` 升序排列；同 `case_id` 同版本去重，版本冲突报 422。"""
    by_id: dict[str, ManifestEntry] = {}
    for item in raw:
        if isinstance(item, ManifestEntry):
            entry = item
        elif isinstance(item, Mapping):
            version = item.get("case_version", item.get("version"))
            priority = item.get("priority") or "P1"
            try:
                entry = ManifestEntry(case_id=item.get("case_id"), case_version=version, priority=priority)
            except PydanticValidationError as exc:
                raise InvalidInputError(f"清单条目非法：{item!r}", details={"entry": repr(item)}) from exc
        elif isinstance(item, (tuple, list)) and 2 <= len(item) <= 3:
            case_id, version = item[0], item[1]
            priority = item[2] if len(item) == 3 else "P1"
            try:
                entry = ManifestEntry(case_id=case_id, case_version=version, priority=priority)
            except PydanticValidationError as exc:
                raise InvalidInputError(f"清单条目非法：{item!r}", details={"entry": repr(item)}) from exc
        else:
            raise InvalidInputError(
                "清单条目必须是 ManifestEntry / mapping / (case_id, version)", details={"entry": repr(item)}
            )
        existing = by_id.get(entry.case_id)
        if existing is not None:
            if existing.case_version != entry.case_version:
                raise InvalidInputError(
                    f"清单条目冲突：{entry.case_id} 同时钉住 v{existing.case_version} "
                    f"与 v{entry.case_version}",
                    details={
                        "case_id": entry.case_id,
                        "baseline_version": existing.case_version,
                        "current_version": entry.case_version,
                    },
                )
            continue
        by_id[entry.case_id] = entry
    ordered = tuple(by_id[case_id] for case_id in sorted(by_id))
    if not ordered:
        raise InvalidInputError("运行清单必须至少包含 1 条用例")
    return ordered


class ManifestService:
    """运行清单领域服务：生成 / 查询 / 历史重放（不提供更新与删除）。"""

    def __init__(
        self,
        engine: Engine,
        *,
        store: Any | None = None,
        clock: Callable[[], datetime] | None = None,
        resolver: SetResolver | None = None,
    ) -> None:
        self._engine = engine
        self._store = store
        self._clock = clock or utcnow
        self._resolver = resolver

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

    # ------------------------------------------------------------------ 生成
    def create_manifest(
        self,
        *,
        env: str | None = None,
        set_id: str | None = None,
        case_ids: Iterable[str] | None = None,
        manifest_id: str | None = None,
        entries: Iterable[Any] | None = None,
        resolution: Any | None = None,
        task_id: str | None = None,
        mode: ManifestMode | str | None = None,
        commit: str | None = None,
        created_by: str = "system",
        actor: str | None = None,
    ) -> RunManifest:
        """生成并固化一份运行清单（不可变）。

        来源必须且只能选一种：

        - `set_id`（或直接传 `resolution`）：调用集合求值，生成 `mode=set` 的新清单；
        - `case_ids`：按用例当前版本生成 `mode=cases` 的新清单；
        - `manifest_id`：按历史清单重放，新建 `mode=replay` 清单，钉住版本 / 优先级不变；
        - `entries`：低层直接给条目（`ManifestEntry` / mapping / `(case_id, version)`），
          默认 `mode=cases`（可显式指定 `mode`）。

        `set_id` / `case_ids` 命中的用例当前版本若断言为空，抛
        `OrchestrationError(status_code=409, code="empty_assertion")`（契约 §4 清单 I1 守卫）；
        求值结果中 `executable=false` 的成员会被跳过。`manifest_id` 重放不做当前版本检查。
        """
        now = self._now()
        set_source = set_id is not None or resolution is not None
        cases_source = case_ids is not None
        replay_source = manifest_id is not None
        entries_source = entries is not None
        if sum((set_source, cases_source, replay_source, entries_source)) != 1:
            raise InvalidInputError(
                "必须且只能提供 set_id / case_ids / manifest_id / entries 之一",
                details={
                    "set_id": set_id,
                    "case_ids": case_ids is not None,
                    "manifest_id": manifest_id,
                    "entries": entries_source,
                },
            )
        with self._session() as session:
            if task_id is not None and session.get(TaskRow, task_id) is None:
                raise NotFoundError("task", task_id)
            if replay_source:
                assert manifest_id is not None
                source = self._load_manifest(session, manifest_id)
                manifest_entries = tuple(source.entries)
                manifest_env = env if env is not None else source.env
                manifest_set_id = source.set_id
                manifest_mode = ManifestMode(mode) if mode is not None else ManifestMode.REPLAY
                manifest_commit = commit if commit is not None else source.commit
            elif set_source:
                if resolution is None:
                    if not isinstance(set_id, str) or not set_id:
                        raise InvalidInputError("必须提供 set_id")
                    resolution = self._resolve_set(set_id, session)
                resolution_map = _to_mapping(resolution)
                resolved_set_id = resolution_map.get("set_id") or set_id
                if resolved_set_id is None:
                    raise InvalidInputError("集合求值结果缺少 set_id")
                manifest_set_id = resolved_set_id
                manifest_mode = ManifestMode(mode) if mode is not None else ManifestMode.SET
                manifest_commit = commit
                members = list(resolution_map.get("members") or [])
                execution_entries: list[ManifestEntry] = []
                for member in members:
                    member_map = _to_mapping(member)
                    if not _is_executable(member_map):
                        continue
                    entry = _entry_from_member(member_map)
                    self._guard_empty_assertions(session, entry.case_id, entry.case_version)
                    execution_entries.append(entry)
                manifest_entries = _normalize_entries(execution_entries)
                manifest_env = self._require_env(env)
            elif cases_source:
                if isinstance(case_ids, str):
                    case_ids = [case_ids]
                assert case_ids is not None
                ids = sorted({str(case_id) for case_id in case_ids})
                if not ids:
                    raise InvalidInputError("case_ids 不能为空")
                rows = list(session.scalars(select(CaseEntityRow).where(CaseEntityRow.id.in_(ids))))
                found = {row.id: row for row in rows}
                missing = [case_id for case_id in ids if case_id not in found]
                if missing:
                    raise NotFoundError("case", missing[0])
                built: list[ManifestEntry] = []
                for case_id in ids:
                    entity = found[case_id]
                    version = int(entity.current_version)
                    try:
                        entry = ManifestEntry(case_id=case_id, case_version=version, priority=entity.priority)
                    except PydanticValidationError as exc:
                        raise InvalidInputError(
                            f"用例实体无法生成清单条目：{case_id}",
                            details={"case_id": case_id, "case_version": version},
                        ) from exc
                    self._guard_empty_assertions(session, entry.case_id, entry.case_version)
                    built.append(entry)
                manifest_entries = _normalize_entries(built)
                manifest_mode = ManifestMode(mode) if mode is not None else ManifestMode.CASES
                manifest_set_id = None
                manifest_env = self._require_env(env)
                manifest_commit = commit
            else:
                assert entries is not None
                manifest_entries = _normalize_entries(entries)
                manifest_mode = ManifestMode(mode) if mode is not None else ManifestMode.CASES
                manifest_set_id = set_id
                manifest_env = self._require_env(env)
                manifest_commit = commit
            manifest_id_out = _next_id(session, RunManifestRow.id, "MAN", now)
            try:
                manifest = RunManifest.seal(
                    id=manifest_id_out,
                    env=manifest_env,
                    entries=manifest_entries,
                    created_at=now,
                    mode=manifest_mode,
                    set_id=manifest_set_id,
                    commit=manifest_commit,
                    created_by=created_by,
                )
            except PydanticValidationError as exc:
                raise InvalidInputError(f"运行清单不合法：{exc}") from exc
            session.add(
                RunManifestRow(
                    id=manifest.id,
                    task_id=task_id,
                    mode=manifest.mode.value,
                    content_hash=manifest.hash,
                    content_json=manifest.model_dump_json(),
                    created_at=now,
                )
            )
            session.flush()
            for seq, entry in enumerate(manifest.entries):
                session.add(
                    ManifestEntryRow(
                        manifest_id=manifest.id,
                        seq=seq,
                        case_id=entry.case_id,
                        case_version=entry.case_version,
                    )
                )
            session.flush()
            self._audit(
                session,
                actor=actor or created_by,
                action="manifest.created",
                resource=f"manifest:{manifest.id}",
                now=now,
                after={
                    "hash": manifest.hash,
                    "mode": manifest.mode.value,
                    "env": manifest.env,
                    "set_id": manifest.set_id,
                    "task_id": task_id,
                    "entries": [entry.ref for entry in manifest.entries],
                },
            )
            return manifest

    # ------------------------------------------------------------------ 查询
    def get_manifest(self, manifest_id: str) -> RunManifest:
        with self._session() as session:
            return self._load_manifest(session, manifest_id)

    def replay_manifest(self, manifest_id: str) -> RunManifest:
        """读取已有历史清单（不新建行、不重新求值）；钉住版本保持不变。"""
        return self.get_manifest(manifest_id)

    def list_manifests(
        self,
        *,
        set_id: str | None = None,
        env: str | None = None,
        mode: ManifestMode | str | None = None,
        task_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[RunManifest]:
        """按创建时间倒序列出清单（可按 set_id / env / mode / task_id 过滤）。"""
        if limit < 1 or limit > 500:
            raise InvalidInputError("limit 必须在 1–500 之间", details={"limit": limit})
        if offset < 0:
            raise InvalidInputError("offset 不得为负数", details={"offset": offset})
        mode_filter = ManifestMode(mode) if mode is not None else None
        with self._session() as session:
            stmt = select(RunManifestRow).order_by(RunManifestRow.created_at.desc(), RunManifestRow.id.desc())
            if task_id is not None:
                stmt = stmt.where(RunManifestRow.task_id == task_id)
            if mode_filter is not None:
                stmt = stmt.where(RunManifestRow.mode == mode_filter.value)
            items: list[RunManifest] = []
            matched = 0
            for row in session.scalars(stmt):
                manifest = self._manifest_from_row(row)
                if set_id is not None and manifest.set_id != set_id:
                    continue
                if env is not None and manifest.env != env:
                    continue
                matched += 1
                if matched <= offset:
                    continue
                items.append(manifest)
                if len(items) >= limit:
                    break
            return items

    # ------------------------------------------------------------------ 内部
    @staticmethod
    def _require_env(env: str | None) -> str:
        if env is None or not str(env).strip():
            raise InvalidInputError("env 必填")
        return env

    @staticmethod
    def _manifest_from_row(row: RunManifestRow) -> RunManifest:
        try:
            return RunManifest.model_validate_json(row.content_json)
        except PydanticValidationError as exc:
            raise OrchestrationError(
                f"运行清单内容损坏或被篡改：{row.id}",
                code="manifest_integrity_error",
                status_code=409,
                details={"manifest_id": row.id},
            ) from exc

    def _load_manifest(self, session: Session, manifest_id: str) -> RunManifest:
        row = session.get(RunManifestRow, manifest_id)
        if row is None:
            raise NotFoundError("manifest", manifest_id)
        manifest = self._manifest_from_row(row)
        row_entries = list(
            session.scalars(
                select(ManifestEntryRow)
                .where(ManifestEntryRow.manifest_id == manifest_id)
                .order_by(ManifestEntryRow.seq)
            )
        )
        expected = [(entry.case_id, entry.case_version) for entry in manifest.entries]
        actual = [(entry.case_id, entry.case_version) for entry in row_entries]
        if actual != expected:
            raise OrchestrationError(
                f"运行清单条目与正文不一致：{manifest_id}",
                code="manifest_integrity_error",
                status_code=409,
                details={"manifest_id": manifest_id},
            )
        return manifest

    def _guard_empty_assertions(self, session: Session, case_id: str, version: int) -> None:
        row = session.scalars(
            select(CaseVersionRow)
            .where(CaseVersionRow.case_id == case_id, CaseVersionRow.version == version)
            .limit(1)
        ).first()
        if row is None:
            raise NotFoundError("case_version", f"{case_id}@v{version}")
        spec = _load_spec(row.spec_json)
        try:
            ensure_assertions_ready(spec, GuardStage.COMMIT)
        except EmptyAssertionError as exc:
            details = dict(exc.details or {})
            details["stage"] = "manifest"
            details["case_id"] = case_id
            details["version"] = version
            raise OrchestrationError(
                exc.message,
                code="empty_assertion",
                status_code=409,
                details=details,
            ) from exc

    # ------------------------------------------------------------------ 集合求值对接
    def _resolve_set(self, set_id: str, session: Session) -> Any:
        resolver: SetResolver | None = self._resolver
        if resolver is None:
            try:
                from traceproof.assets import sets as sets_module
            except ImportError as exc:  # pragma: no cover - 并行实现尚未合入时的兜底
                raise OrchestrationError(
                    "集合求值服务不可用（traceproof.assets.sets 未提供）",
                    code="set_resolver_unavailable",
                    status_code=503,
                ) from exc
            resolver = getattr(sets_module, "resolve_set", None)
            if resolver is None:
                # T4-6 目前以 SetsService.resolve_set 提供求值；优先模块级函数，
                # 其次构造同一引擎上的 SetsService（不修改 T4-6 文件）。
                service_cls = getattr(sets_module, "SetsService", None)
                if service_cls is not None:
                    service = service_cls(self._engine, store=self._store, clock=self._clock)
                    resolver = service.resolve_set
            if resolver is None:
                raise OrchestrationError(
                    "集合求值服务不可用（traceproof.assets.sets.resolve_set 未提供）",
                    code="set_resolver_unavailable",
                    status_code=503,
                )
        return self._invoke_resolver(resolver, set_id, session)

    def _invoke_resolver(self, resolver: SetResolver, set_id: str, session: Session) -> Any:
        """按参数名适配 T4-6 `resolve_set`（session / engine / store / set_id / now）。"""
        try:
            signature = inspect.signature(resolver)
        except (TypeError, ValueError):
            return resolver(set_id)
        parameters = list(signature.parameters.values())
        kwargs: dict[str, Any] = {}
        unfilled: list[str] = []
        for parameter in parameters:
            if parameter.kind in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            ):
                continue
            name = parameter.name
            if name == "set_id":
                kwargs[name] = set_id
            elif name in ("session", "db"):
                kwargs[name] = session
            elif name == "engine":
                kwargs[name] = self._engine
            elif name == "store":
                kwargs[name] = self._store
            elif name == "now":
                kwargs[name] = self._now()
            elif parameter.default is inspect.Parameter.empty:
                unfilled.append(name)
        if unfilled:
            # 单参数未知名字的求值器（如 fn(value)）按位置传 set_id
            if len(parameters) == 1 and parameters[0].kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            ):
                return resolver(set_id)
            raise OrchestrationError(
                f"集合求值函数签名无法适配：缺少参数 {', '.join(unfilled)}",
                code="set_resolver_signature",
                status_code=500,
                details={"unfilled": unfilled},
            )
        positional = [
            kwargs.pop(parameter.name)
            for parameter in parameters
            if parameter.kind is inspect.Parameter.POSITIONAL_ONLY and parameter.name in kwargs
        ]
        if positional:
            return resolver(*positional, **kwargs)
        return resolver(**kwargs)

    def latest_manifest_for_project(
        self, *, set_id: str | None = None, env: str | None = None
    ) -> RunManifest | None:
        """便捷查询：按筛选条件取最新清单（没有则 None）。"""
        items = self.list_manifests(set_id=set_id, env=env, limit=1)
        return items[0] if items else None


# ---------------------------------------------------------------------- 模块级便捷函数
def _service_for(
    source: Any,
    *,
    resolver: SetResolver | None = None,
    clock: Callable[[], datetime] | None = None,
) -> ManifestService:
    engine = source if isinstance(source, Engine) else getattr(source, "engine", None)
    if engine is None:
        raise InvalidInputError("需要 OrchestrationStore 或 SQLAlchemy Engine")
    store = None if isinstance(source, Engine) else source
    return ManifestService(engine, store=store, resolver=resolver, clock=clock)


def create_manifest_from_set(
    store: Any,
    set_id: str,
    *,
    env: str,
    task_id: str | None = None,
    commit: str | None = None,
    created_by: str = "system",
    actor: str | None = None,
    resolver: SetResolver | None = None,
) -> RunManifest:
    """集合求值 → 生成 `mode=set` 的新清单（钉当前版本）。"""
    return _service_for(store, resolver=resolver).create_manifest(
        env=env,
        set_id=set_id,
        task_id=task_id,
        commit=commit,
        created_by=created_by,
        actor=actor,
    )


def create_manifest_for_cases(
    store: Any,
    case_ids: Sequence[str],
    *,
    env: str,
    task_id: str | None = None,
    commit: str | None = None,
    created_by: str = "system",
    actor: str | None = None,
) -> RunManifest:
    """按给定用例的当前版本生成 `mode=cases` 的新清单。"""
    return _service_for(store).create_manifest(
        env=env,
        case_ids=list(case_ids),
        task_id=task_id,
        commit=commit,
        created_by=created_by,
        actor=actor,
    )


def create_manifest_from_manifest(
    store: Any,
    manifest_id: str,
    *,
    env: str | None = None,
    task_id: str | None = None,
    created_by: str = "system",
    actor: str | None = None,
) -> RunManifest:
    """按历史清单重放：新建 `mode=replay` 清单，钉住版本 / 优先级不变（I3）。"""
    return _service_for(store).create_manifest(
        env=env,
        manifest_id=manifest_id,
        task_id=task_id,
        created_by=created_by,
        actor=actor,
    )


def get_manifest(store: Any, manifest_id: str) -> RunManifest:
    """读取运行清单；不存在 → `NotFoundError("manifest", manifest_id)`（404）。"""
    return _service_for(store).get_manifest(manifest_id)


def list_manifests(
    store: Any,
    *,
    set_id: str | None = None,
    env: str | None = None,
    mode: ManifestMode | str | None = None,
    task_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[RunManifest]:
    """列出历史清单（按创建时间倒序）。"""
    return _service_for(store).list_manifests(
        set_id=set_id, env=env, mode=mode, task_id=task_id, limit=limit, offset=offset
    )


__all__ = [
    "ManifestService",
    "SetResolver",
    "create_manifest_for_cases",
    "create_manifest_from_manifest",
    "create_manifest_from_set",
    "get_manifest",
    "list_manifests",
]
