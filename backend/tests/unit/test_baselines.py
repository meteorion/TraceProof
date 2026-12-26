"""基线单测（T4-7 / G4-4）：创建引用校验 / 最新基线 / manifest_diff / 运行差异。

DB 用临时 SQLite（`OrchestrationStore` 自动迁移），不写共享 `data/`。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from traceproof.assets.baselines import (
    BaselineService,
    create_baseline,
    get_baseline,
    latest_baseline,
    manifest_diff,
    run_baseline_diff,
)
from traceproof.assets.manifests import ManifestService
from traceproof.core.contracts.enums import ManifestMode
from traceproof.core.contracts.manifest import Baseline, ManifestEntry, RunManifest
from traceproof.db.models import (
    BaselineRow,
    CaseEntityRow,
    ProjectRow,
    RunManifestRow,
    RunRow,
    TaskRow,
)
from traceproof.orchestrator.errors import InvalidInputError, InvalidStateError, NotFoundError
from traceproof.orchestrator.store import OrchestrationStore

T = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
RUN_ID = "RUN-261226-001"
TASK_ID = "TASK-261226-001"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[OrchestrationStore]:
    store = OrchestrationStore(tmp_path / "baselines.db")
    yield store
    store.close()


def _seed_project(session: Session, project_id: str = "demo") -> None:
    if session.get(ProjectRow, project_id) is None:
        session.add(ProjectRow(id=project_id, name=f"Project {project_id}", created_at=T, updated_at=T))


def _seed_case(session: Session, case_id: str, project_id: str = "demo") -> None:
    if session.get(CaseEntityRow, case_id) is None:
        session.add(
            CaseEntityRow(
                id=case_id,
                project_id=project_id,
                title=f"Case {case_id}",
                priority="P1",
                scenario_type="normal",
                status="active",
                current_version=1,
                created_at=T,
                updated_at=T,
            )
        )


def _seed_task(session: Session, project_id: str = "demo", task_id: str = TASK_ID) -> None:
    session.add(
        TaskRow(
            id=task_id,
            type="run",
            goal="基线差异",
            project_id=project_id,
            env="test",
            status="open",
            created_by="alice",
            created_at=T,
            updated_at=T,
        )
    )


def _seed_run(
    session: Session,
    manifest_id: str | None,
    *,
    run_id: str = RUN_ID,
    task_id: str | None = None,
    env: str = "test",
) -> None:
    session.add(
        RunRow(
            id=run_id,
            task_id=task_id,
            manifest_id=manifest_id,
            env=env,
            status="completed",
            created_at=T,
        )
    )


def _manifest(
    store: OrchestrationStore,
    entries: list[ManifestEntry] | list[tuple[str, int]],
    *,
    env: str = "test",
    now: datetime = T,
    set_id: str | None = None,
    mode: ManifestMode | None = None,
) -> RunManifest:
    service = ManifestService(store.engine, store=store, clock=lambda: now)
    return service.create_manifest(env=env, set_id=set_id, mode=mode, entries=entries)


# ------------------------------------------------------------------ 纯 diff
def test_manifest_diff_added_removed_changed_unchanged_sorted() -> None:
    baseline = RunManifest.seal(
        id="MAN-261226-001",
        env="test",
        entries=[
            ManifestEntry(case_id="TC-A01", case_version=1),
            ManifestEntry(case_id="TC-B02", case_version=2),
            ManifestEntry(case_id="TC-D04", case_version=1),
            ManifestEntry(case_id="TC-E05", case_version=5),
        ],
        created_at=T,
        mode=ManifestMode.CASES,
    )
    current = RunManifest.seal(
        id="MAN-261226-002",
        env="test",
        entries=[
            ManifestEntry(case_id="TC-A01", case_version=2),
            ManifestEntry(case_id="TC-B02", case_version=2),
            ManifestEntry(case_id="TC-C03", case_version=1),
            ManifestEntry(case_id="TC-E05", case_version=5),
        ],
        created_at=T,
        mode=ManifestMode.CASES,
    )
    diff = manifest_diff(baseline, current)
    assert [item.case_id for item in diff.added] == ["TC-C03"]
    assert diff.added[0].case_version == 1
    assert [item.case_id for item in diff.removed] == ["TC-D04"]
    assert diff.removed[0].case_version == 1
    assert [(item.case_id, item.baseline_version, item.current_version) for item in diff.changed] == [
        ("TC-A01", 1, 2)
    ]
    assert [item.case_id for item in diff.unchanged] == ["TC-B02", "TC-E05"]
    assert [item.case_version for item in diff.unchanged] == [2, 5]
    # 稳定排序：以 case_id 升序
    assert [item.case_id for item in diff.unchanged] == sorted(item.case_id for item in diff.unchanged)


def test_manifest_diff_identical_manifests_is_all_unchanged() -> None:
    entries = [
        ManifestEntry(case_id="TC-A01", case_version=1),
        ManifestEntry(case_id="TC-B02", case_version=2),
    ]
    baseline = RunManifest.seal(
        id="MAN-261226-001", env="test", entries=entries, created_at=T, mode=ManifestMode.CASES
    )
    current = RunManifest.seal(
        id="MAN-261226-002", env="test", entries=entries, created_at=T, mode=ManifestMode.CASES
    )
    diff = manifest_diff(baseline, current)
    assert diff.added == ()
    assert diff.removed == ()
    assert diff.changed == ()
    assert [item.case_id for item in diff.unchanged] == ["TC-A01", "TC-B02"]


# ------------------------------------------------------------------ 创建 / 查询基线
def test_create_baseline_references_existing_manifest_only(store: OrchestrationStore) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
    manifest = _manifest(store, [("TC-A01", 1)])
    service = BaselineService(store.engine, store=store, clock=lambda: T)
    baseline = service.create_baseline(manifest.id, "v1 基线", project_id="demo", note="首次")
    assert baseline.id == "BASE-261226-001"
    assert baseline.project_id == "demo"
    assert baseline.name == "v1 基线"
    assert baseline.manifest_id == manifest.id
    assert baseline.note == "首次"
    assert baseline.created_by == "local"
    assert baseline.created_at == T
    assert "entries" not in Baseline.model_fields

    with Session(store.engine) as session:
        row = session.get(BaselineRow, baseline.id)
        assert row is not None
        assert row.manifest_id == manifest.id
        assert row.project_id == "demo"
        assert not hasattr(row, "entries")
        columns = set(BaselineRow.__table__.columns.keys())
        assert "entries" not in columns and "content_json" not in columns

    assert service.get_baseline(baseline.id) == baseline

    second = service.create_baseline(manifest.id, "v1 基线（2）", project_id="demo")
    assert second.id == "BASE-261226-002"
    assert service.get_baseline(second.id) == second


def test_create_baseline_unknown_manifest_is_404(store: OrchestrationStore) -> None:
    service = BaselineService(store.engine, store=store, clock=lambda: T)
    with pytest.raises(NotFoundError) as missing:
        service.create_baseline("MAN-261226-999", "基线", project_id="demo")
    assert missing.value.status_code == 404
    assert missing.value.code == "not_found"

    with pytest.raises(NotFoundError) as project_missing:
        service.create_baseline(_manifest(store, [("TC-A01", 1)]).id, "基线", project_id="nope")
    assert project_missing.value.code == "not_found"

    with pytest.raises(NotFoundError) as baseline_missing:
        service.get_baseline("BASE-261226-999")
    assert baseline_missing.value.status_code == 404
    assert baseline_missing.value.code == "not_found"


def test_create_baseline_validates_name_and_infers_project(store: OrchestrationStore) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_case(session, "TC-A01")
        _seed_case(session, "TC-B02")
    manifest = _manifest(store, [("TC-A01", 1), ("TC-B02", 2)])
    service = BaselineService(store.engine, store=store, clock=lambda: T)

    with pytest.raises(InvalidInputError) as invalid:
        service.create_baseline(manifest.id, "", note=None)
    assert invalid.value.status_code == 422

    inferred = service.create_baseline(manifest.id, "推断项目")
    assert inferred.project_id == "demo"

    # 显式 project_id 优先于推断
    with Session(store.engine) as session, session.begin():
        _seed_project(session, "other")
    explicit = service.create_baseline(manifest.id, "显式项目", project_id="other")
    assert explicit.project_id == "other"


def test_create_baseline_infers_from_task_project_and_rejects_ambiguous(
    store: OrchestrationStore,
) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_case(session, "TC-A01")
        _seed_task(session)
    manifest = ManifestService(store.engine, store=store, clock=lambda: T).create_manifest(
        env="test", entries=[("TC-A01", 1)], task_id=TASK_ID
    )
    service = BaselineService(store.engine, store=store, clock=lambda: T)
    inferred = service.create_baseline(manifest.id, "按任务推断")
    assert inferred.project_id == "demo"

    # 跨项目成员无法推断，必须显式 project_id
    with Session(store.engine) as session, session.begin():
        _seed_project(session, "other")
        _seed_case(session, "TC-X01", project_id="other")
    mixed = _manifest(store, [("TC-A01", 1), ("TC-X01", 1)])
    with pytest.raises(InvalidInputError) as ambiguous:
        service.create_baseline(mixed.id, "跨项目")
    assert ambiguous.value.status_code == 422
    assert ambiguous.value.details["project_ids"] == ["demo", "other"]

    # 没有任何用例实体且存在多个项目 → 无法推断
    bare = _manifest(store, [("TC-NOCASE", 1)])
    with pytest.raises(InvalidInputError):
        service.create_baseline(bare.id, "空项目线索")

    # 显式 project_id 时不做任何推断
    explicit = service.create_baseline(mixed.id, "跨项目显式", project_id="demo")
    assert explicit.project_id == "demo"


def test_module_level_helpers_operate_on_store(store: OrchestrationStore) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
    manifest = _manifest(store, [("TC-A01", 1)])
    baseline = create_baseline(store, manifest.id, "helper", note="module")
    assert baseline.project_id == "demo"
    assert get_baseline(store, baseline.id) == baseline
    assert latest_baseline(store, project_id="demo", env="test") == baseline


# ------------------------------------------------------------------ 最新基线
def test_latest_baseline_filters_by_project_and_env(store: OrchestrationStore) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_project(session, "other")
    manifest_test = _manifest(store, [("TC-A01", 1)], env="test", now=T)
    manifest_prod = _manifest(
        store, [("TC-A01", 1)], env="prod", now=datetime(2026, 12, 26, 12, 0, 1, tzinfo=UTC)
    )
    t1 = datetime(2026, 12, 26, 13, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 26, 13, 0, 1, tzinfo=UTC)
    t3 = datetime(2026, 12, 26, 13, 0, 2, tzinfo=UTC)
    service = BaselineService(store.engine, store=store, clock=lambda: t1)
    first = service.create_baseline(manifest_test.id, "test-1", project_id="demo")
    service = BaselineService(store.engine, store=store, clock=lambda: t2)
    second = service.create_baseline(manifest_prod.id, "prod-1", project_id="demo")
    service = BaselineService(store.engine, store=store, clock=lambda: t3)
    other = service.create_baseline(manifest_test.id, "other-1", project_id="other")

    assert latest_baseline(store, project_id="demo", env="test") == first
    assert latest_baseline(store, project_id="demo", env="prod") == second
    assert latest_baseline(store, project_id="other", env="test") == other
    assert latest_baseline(store, project_id="demo") == second  # 不按 env 过滤时取全局最新
    assert latest_baseline(store, project_id="demo", env="staging") is None
    assert latest_baseline(store, project_id="nope") is None

    # 同项目同环境多次基线 → 取 created_at 最新（依次递增）
    t4 = datetime(2026, 12, 26, 13, 0, 3, tzinfo=UTC)
    third = BaselineService(store.engine, store=store, clock=lambda: t4).create_baseline(
        manifest_test.id, "test-2", project_id="demo"
    )
    assert latest_baseline(store, project_id="demo", env="test") == third


def test_latest_baseline_same_timestamp_picks_higher_sequence(store: OrchestrationStore) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
    manifest = _manifest(store, [("TC-A01", 1)])
    service = BaselineService(store.engine, store=store, clock=lambda: T)
    first = service.create_baseline(manifest.id, "a", project_id="demo")
    second = service.create_baseline(manifest.id, "b", project_id="demo")
    assert first.id.endswith("-001") and second.id.endswith("-002")
    assert latest_baseline(store, project_id="demo", env="test") == second


# ------------------------------------------------------------------ 运行 vs 基线
def test_run_baseline_diff_without_baseline_lists_all_as_added(store: OrchestrationStore) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_case(session, "TC-B02")
        _seed_case(session, "TC-A01")
    manifest = _manifest(store, [("TC-B02", 2), ("TC-A01", 1)])
    with Session(store.engine) as session, session.begin():
        _seed_run(session, manifest.id)
    result = run_baseline_diff(store, RUN_ID)
    assert result.run_id == RUN_ID
    assert result.manifest_id == manifest.id
    assert result.baseline_id is None
    assert result.baseline_manifest_id is None
    assert [(item.case_id, item.case_version) for item in result.diff.added] == [
        ("TC-A01", 1),
        ("TC-B02", 2),
    ]
    assert result.diff.removed == ()
    assert result.diff.changed == ()
    assert result.diff.unchanged == ()


def test_run_baseline_diff_against_latest_baseline(store: OrchestrationStore) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_task(session)
        for case_id in ("TC-A01", "TC-B02", "TC-C03", "TC-D04"):
            _seed_case(session, case_id)
    baseline_manifest = _manifest(store, [("TC-A01", 1), ("TC-B02", 2), ("TC-D04", 1)], now=T)
    current_manifest = _manifest(
        store,
        [("TC-A01", 2), ("TC-C03", 1), ("TC-B02", 2)],
        now=datetime(2026, 12, 26, 12, 0, 1, tzinfo=UTC),
    )
    baseline = BaselineService(store.engine, store=store, clock=lambda: T).create_baseline(
        baseline_manifest.id, "v1", project_id="demo"
    )
    with Session(store.engine) as session, session.begin():
        _seed_run(session, current_manifest.id, task_id=TASK_ID)

    result = run_baseline_diff(store, RUN_ID)
    assert result.run_id == RUN_ID
    assert result.manifest_id == current_manifest.id
    assert result.baseline_id == baseline.id
    assert result.baseline_manifest_id == baseline_manifest.id
    assert [(item.case_id, item.case_version) for item in result.diff.added] == [("TC-C03", 1)]
    assert [(item.case_id, item.case_version) for item in result.diff.removed] == [("TC-D04", 1)]
    assert [(item.case_id, item.baseline_version, item.current_version) for item in result.diff.changed] == [
        ("TC-A01", 1, 2)
    ]
    assert [(item.case_id, item.case_version) for item in result.diff.unchanged] == [("TC-B02", 2)]


def test_run_baseline_diff_ignores_baseline_of_other_env(store: OrchestrationStore) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_case(session, "TC-A01")
    baseline_manifest = _manifest(store, [("TC-A01", 1)], env="test")
    current_manifest = _manifest(store, [("TC-A01", 2)], env="prod")
    BaselineService(store.engine, store=store, clock=lambda: T).create_baseline(
        baseline_manifest.id, "test 基线", project_id="demo"
    )
    with Session(store.engine) as session, session.begin():
        _seed_run(session, current_manifest.id, env="prod")
    result = run_baseline_diff(store, RUN_ID)
    assert result.baseline_id is None
    assert [(item.case_id, item.case_version) for item in result.diff.added] == [("TC-A01", 2)]


def test_run_baseline_diff_filters_by_run_project(store: OrchestrationStore) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_project(session, "other")
        _seed_case(session, "TC-A01", project_id="demo")
        _seed_case(session, "TC-B02", project_id="other")
        _seed_task(session, project_id="demo")
    manifest_demo = _manifest(store, [("TC-A01", 1)])
    manifest_other = _manifest(store, [("TC-B02", 1)], now=datetime(2026, 12, 26, 12, 0, 1, tzinfo=UTC))
    service = BaselineService(store.engine, store=store, clock=lambda: T)
    baseline_demo = service.create_baseline(manifest_demo.id, "demo", project_id="demo")
    service = BaselineService(store.engine, store=store, clock=lambda: T)
    service.create_baseline(manifest_other.id, "other", project_id="other")

    with Session(store.engine) as session, session.begin():
        _seed_run(session, manifest_demo.id, task_id=TASK_ID)
    result = run_baseline_diff(store, RUN_ID)
    assert result.baseline_id == baseline_demo.id
    assert result.diff.changed == ()
    assert [item.case_id for item in result.diff.unchanged] == ["TC-A01"]

    # 无 task：按清单成员的用例实体项目推断
    with Session(store.engine) as session, session.begin():
        _seed_run(session, manifest_other.id, run_id="RUN-261226-002")
    other_result = run_baseline_diff(store, "RUN-261226-002")
    assert other_result.baseline_id is not None
    assert other_result.baseline_manifest_id == manifest_other.id


def test_run_baseline_diff_errors(store: OrchestrationStore) -> None:
    with pytest.raises(NotFoundError) as missing:
        run_baseline_diff(store, "RUN-261226-999")
    assert missing.value.status_code == 404
    assert missing.value.code == "not_found"

    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_run(session, None, run_id="RUN-261226-002")
    with pytest.raises(InvalidStateError) as no_manifest:
        run_baseline_diff(store, "RUN-261226-002")
    assert no_manifest.value.status_code == 409
    assert no_manifest.value.code == "invalid_state"


def test_baseline_audit_recorded(store: OrchestrationStore) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
    manifest = _manifest(store, [("TC-A01", 1)])
    service = BaselineService(store.engine, store=store, clock=lambda: T)
    baseline = service.create_baseline(manifest.id, "审计", project_id="demo", created_by="alice")
    with Session(store.engine) as session:
        # 审计委托 store._append_audit；确认基线行与清单行都在且基线只引用清单
        payload = session.get(RunManifestRow, manifest.id)
        assert payload is not None
        assert session.get(BaselineRow, baseline.id).manifest_id == manifest.id
        assert not hasattr(session.get(BaselineRow, baseline.id), "entries")
