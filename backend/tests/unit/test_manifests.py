"""运行清单单测（T4-7 / G4-4）：哈希确定性 / 有序去重 / 不可变 / 历史重放 / 三来源。

DB 用临时 SQLite（`OrchestrationStore` 自动迁移），不写共享 `data/`。
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from traceproof.assets.manifests import (
    ManifestService,
    create_manifest_for_cases,
    create_manifest_from_manifest,
    create_manifest_from_set,
    get_manifest,
    list_manifests,
)
from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.enums import ManifestMode
from traceproof.core.contracts.manifest import ManifestEntry, RunManifest, manifest_digest
from traceproof.db.models import (
    CaseEntityRow,
    CaseVersionRow,
    ManifestEntryRow,
    ProjectRow,
    RunManifestRow,
    TaskRow,
)
from traceproof.orchestrator.errors import InvalidInputError, NotFoundError, OrchestrationError
from traceproof.orchestrator.store import OrchestrationStore

FIXED = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
TASK_ID = "TASK-261226-001"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[OrchestrationStore]:
    store = OrchestrationStore(tmp_path / "manifests.db")
    yield store
    store.close()


def _seed_project(session: Session, project_id: str = "demo") -> None:
    session.add(ProjectRow(id=project_id, name="Demo Project", created_at=FIXED, updated_at=FIXED))


def _spec_data(
    fixtures_dir: Path,
    case_id: str,
    *,
    version: int = 1,
    assertions: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    data = json.loads((fixtures_dir / "sample_spec_draft.json").read_text(encoding="utf-8"))
    data["case_id"] = case_id
    data["version"] = version
    data["status"] = "draft"
    if assertions is not None:
        data["assertions"] = list(assertions)
    return data


def _seed_case(
    session: Session,
    fixtures_dir: Path,
    case_id: str,
    *,
    version: int = 1,
    project_id: str = "demo",
    assertions: Sequence[dict[str, Any]] | None = None,
    entity_version: int | None = None,
) -> None:
    """写入用例实体 + 指定版本的 CaseVersionRow（spec_json 直接落库）。"""
    data = _spec_data(fixtures_dir, case_id, version=version, assertions=assertions)
    spec = CaseSpec.model_validate(data)
    entity = session.get(CaseEntityRow, case_id)
    current = entity_version or version
    if entity is None:
        session.add(
            CaseEntityRow(
                id=case_id,
                project_id=project_id,
                title=spec.title,
                priority=spec.priority,
                scenario_type=spec.scenario_type.value,
                status="active",
                current_version=current,
                created_at=FIXED,
                updated_at=FIXED,
            )
        )
    else:
        entity.current_version = max(entity.current_version, current)
    session.add(
        CaseVersionRow(
            id=f"CV-{case_id}-{version}",
            case_id=case_id,
            version=version,
            status="draft",
            review_status="pending",
            spec_json=spec.model_dump_json(),
            spec_hash=content_hash(spec),
            stale=False,
            stale_reason=None,
            created_by="alice",
            created_at=FIXED,
            updated_at=FIXED,
        )
    )


def _seed_task(session: Session, project_id: str = "demo") -> None:
    session.add(
        TaskRow(
            id=TASK_ID,
            type="run",
            goal="生成运行清单",
            project_id=project_id,
            env="test",
            status="open",
            created_by="alice",
            created_at=FIXED,
            updated_at=FIXED,
        )
    )


def _seed_db(store: OrchestrationStore, fixtures_dir: Path, *, cases: Sequence[str] = ()) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        for case_id in cases:
            _seed_case(session, fixtures_dir, case_id)


# ------------------------------------------------------------------ 排序 / 去重 / 哈希
def test_entries_sorted_dedup_and_hash_matches_contract(
    store: OrchestrationStore, fixtures_dir: Path
) -> None:
    _seed_db(store, fixtures_dir)
    service = ManifestService(store.engine, store=store, clock=lambda: FIXED)
    raw = [
        ManifestEntry(case_id="TC-B02", case_version=2, priority="P2"),
        ("TC-A01", 1),
        {"case_id": "TC-A01", "case_version": 1, "priority": "P0"},
        ManifestEntry(case_id="TC-C03", case_version=3),
    ]
    manifest = service.create_manifest(env="test", entries=raw)
    assert [entry.case_id for entry in manifest.entries] == ["TC-A01", "TC-B02", "TC-C03"]
    assert [entry.case_version for entry in manifest.entries] == [1, 2, 3]
    assert len({entry.case_id for entry in manifest.entries}) == 3
    assert manifest.mode is ManifestMode.CASES
    assert manifest.env == "test"
    assert manifest.set_id is None
    assert manifest.id.startswith("MAN-")
    assert manifest.hash == manifest_digest(None, "test", manifest.entries)

    with Session(store.engine) as session:
        rows = list(
            session.scalars(
                select(ManifestEntryRow)
                .where(ManifestEntryRow.manifest_id == manifest.id)
                .order_by(ManifestEntryRow.seq)
            )
        )
        assert [(row.seq, row.case_id, row.case_version) for row in rows] == [
            (0, "TC-A01", 1),
            (1, "TC-B02", 2),
            (2, "TC-C03", 3),
        ]
    fetched = service.get_manifest(manifest.id)
    assert fetched == manifest


def test_manifest_hash_is_deterministic_and_order_independent(
    store: OrchestrationStore, tmp_path: Path
) -> None:
    service = ManifestService(store.engine, store=store, clock=lambda: datetime(2026, 12, 26, 13, tzinfo=UTC))
    first = service.create_manifest(env="staging", entries=[("TC-B02", 2), ("TC-A01", 1)])
    second = service.create_manifest(env="staging", entries=[("TC-A01", 1), ("TC-B02", 2), ("TC-B02", 2)])
    assert first.id != second.id
    assert first.hash == second.hash
    assert first.entries == second.entries
    assert first.hash == manifest_digest(None, "staging", first.entries)

    other_env = service.create_manifest(env="prod", entries=[("TC-A01", 1), ("TC-B02", 2)])
    assert other_env.hash != first.hash

    # set_id 参与哈希（契约 §1 manifest_digest(set_id, env, entries)）
    assert manifest_digest("core", "staging", first.entries) != first.hash
    assert manifest_digest("core", "staging", first.entries) == manifest_digest(
        "core", "staging", first.entries
    )


def test_manifest_rejects_empty_entries_and_conflicting_versions(store: OrchestrationStore) -> None:
    service = ManifestService(store.engine, store=store, clock=lambda: FIXED)
    with pytest.raises(InvalidInputError) as empty:
        service.create_manifest(env="test", entries=[])
    assert empty.value.status_code == 422

    with pytest.raises(InvalidInputError) as conflict:
        service.create_manifest(env="test", entries=[("TC-A01", 1), ("TC-A01", 2)])
    assert conflict.value.status_code == 422
    assert conflict.value.details["case_id"] == "TC-A01"

    with pytest.raises(InvalidInputError):
        service.create_manifest(entries=[("TC-A01", 1)])
    with pytest.raises(InvalidInputError):
        service.create_manifest(env="test", entries=[("TC-A01", 1)], set_id="core", case_ids=["TC-A01"])


def test_manifest_entries_are_schema_validated(store: OrchestrationStore) -> None:
    service = ManifestService(store.engine, store=store, clock=lambda: FIXED)
    with pytest.raises(InvalidInputError):
        service.create_manifest(env="test", entries=[{"case_id": "not-valid", "case_version": 1}])
    with pytest.raises(InvalidInputError):
        service.create_manifest(env="test", entries=[object()])
    with pytest.raises(PydanticValidationError):
        RunManifest.model_validate(
            {
                "id": "MAN-261226-001",
                "mode": "cases",
                "env": "test",
                "entries": [
                    {"case_id": "TC-B02", "case_version": 1},
                    {"case_id": "TC-A01", "case_version": 1},
                ],
                "hash": "0" * 64,
                "created_at": "2026-12-26T12:00:00Z",
            }
        )


# ------------------------------------------------------------------ 查询 / 不可变 / 篡改
def test_get_manifest_unknown_is_404_and_tamper_detected(
    store: OrchestrationStore, fixtures_dir: Path
) -> None:
    _seed_db(store, fixtures_dir)
    service = ManifestService(store.engine, store=store, clock=lambda: FIXED)
    with pytest.raises(NotFoundError) as missing:
        service.get_manifest("MAN-261226-999")
    assert missing.value.status_code == 404
    assert missing.value.code == "not_found"

    manifest = service.create_manifest(env="test", entries=[("TC-A01", 1), ("TC-B02", 1)])

    for method in ("update_manifest", "delete_manifest", "patch_manifest", "remove_manifest"):
        assert not hasattr(service, method)

    with Session(store.engine) as session, session.begin():
        row = session.get(RunManifestRow, manifest.id)
        assert row is not None
        row.content_json = row.content_json.replace('"env":"test"', '"env":"tampered"')
    with pytest.raises(OrchestrationError) as tampered:
        service.get_manifest(manifest.id)
    assert tampered.value.status_code == 409
    assert tampered.value.code == "manifest_integrity_error"


def test_get_manifest_detects_entry_row_mismatch(store: OrchestrationStore, fixtures_dir: Path) -> None:
    _seed_db(store, fixtures_dir)
    service = ManifestService(store.engine, store=store, clock=lambda: FIXED)
    manifest = service.create_manifest(env="test", entries=[("TC-A01", 1), ("TC-B02", 1)])
    with Session(store.engine) as session, session.begin():
        row = session.get(ManifestEntryRow, (manifest.id, 0))
        assert row is not None
        row.case_version = 9
    with pytest.raises(OrchestrationError) as mismatch:
        service.get_manifest(manifest.id)
    assert mismatch.value.code == "manifest_integrity_error"
    assert mismatch.value.status_code == 409


def test_manifest_persists_only_insert_and_audit(store: OrchestrationStore, fixtures_dir: Path) -> None:
    _seed_db(store, fixtures_dir)
    service = ManifestService(store.engine, store=store, clock=lambda: FIXED)
    before = len(list(service.list_manifests(limit=500)))
    first = service.create_manifest(env="test", entries=[("TC-A01", 1)])
    second = service.create_manifest(env="test", entries=[("TC-A01", 1)])
    assert first.hash == second.hash
    assert first.id != second.id
    assert len(list(service.list_manifests(limit=500))) == before + 2
    with Session(store.engine) as session:
        rows = list(session.scalars(select(RunManifestRow).order_by(RunManifestRow.id)))
        assert [row.id for row in rows] == [first.id, second.id]
        assert rows[0].content_hash == first.hash
        assert rows[0].content_json == first.model_dump_json()


# ------------------------------------------------------------------ 用例来源
def test_manifest_from_cases_pins_current_version_and_task(
    store: OrchestrationStore, fixtures_dir: Path
) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_case(session, fixtures_dir, "TC-B02", version=1)
        _seed_case(session, fixtures_dir, "TC-B02", version=2)
        _seed_case(session, fixtures_dir, "TC-A01", version=3)
        _seed_task(session)
    manifest = create_manifest_for_cases(
        store, ["TC-B02", "TC-A01", "TC-B02"], env="test", task_id=TASK_ID, created_by="alice"
    )
    assert manifest.mode is ManifestMode.CASES
    assert manifest.set_id is None
    assert [(entry.case_id, entry.case_version) for entry in manifest.entries] == [
        ("TC-A01", 3),
        ("TC-B02", 2),
    ]
    assert manifest.created_by == "alice"
    with Session(store.engine) as session:
        row = session.get(RunManifestRow, manifest.id)
        assert row is not None and row.task_id == TASK_ID
    assert [m.id for m in list_manifests(store, task_id=TASK_ID)] == [manifest.id]


def test_manifest_from_cases_unknown_case_is_404(store: OrchestrationStore, fixtures_dir: Path) -> None:
    _seed_db(store, fixtures_dir)
    with pytest.raises(NotFoundError) as missing:
        create_manifest_for_cases(store, ["TC-NOPE"], env="test")
    assert missing.value.status_code == 404
    assert missing.value.code == "not_found"

    with pytest.raises(InvalidInputError):
        create_manifest_for_cases(store, [], env="test")

    service = ManifestService(store.engine, store=store, clock=lambda: FIXED)
    with pytest.raises(NotFoundError) as missing_task:
        service.create_manifest(env="test", entries=[("TC-A01", 1)], task_id="TASK-261226-999")
    assert missing_task.value.code == "not_found"


def test_manifest_from_cases_missing_version_row_is_404(
    store: OrchestrationStore, fixtures_dir: Path
) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_case(session, fixtures_dir, "TC-A01", version=1, entity_version=2)
    with pytest.raises(NotFoundError) as missing:
        create_manifest_for_cases(store, ["TC-A01"], env="test")
    assert missing.value.code == "not_found"


def test_manifest_empty_assertions_is_409_with_stage(store: OrchestrationStore, fixtures_dir: Path) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_case(session, fixtures_dir, "TC-EMPTY01", version=1, assertions=[])
        _seed_case(session, fixtures_dir, "TC-OK01", version=1)
    with pytest.raises(OrchestrationError) as blocked:
        create_manifest_for_cases(store, ["TC-EMPTY01"], env="test")
    assert blocked.value.status_code == 409
    assert blocked.value.code == "empty_assertion"
    assert blocked.value.details["stage"] == "manifest"
    assert blocked.value.details["case_id"] == "TC-EMPTY01"
    assert blocked.value.details["version"] == 1
    assert blocked.value.details["has_assertions"] is False

    # 占位断言（有断言但 expected 为空）同样被拦
    placeholder = [{"key": "a1", "kind": "ui_text", "target": "结算页.实付金额", "step_key": "s3"}]
    with Session(store.engine) as session, session.begin():
        _seed_case(session, fixtures_dir, "TC-PLACE", version=1, assertions=placeholder)
    with pytest.raises(OrchestrationError) as blocked_placeholder:
        create_manifest_for_cases(store, ["TC-PLACE"], env="test")
    assert blocked_placeholder.value.code == "empty_assertion"
    assert blocked_placeholder.value.details["has_assertions"] is True
    assert blocked_placeholder.value.details["missing_assertions"] == ["a1"]

    # 正常用例仍可生成
    ok = create_manifest_for_cases(store, ["TC-OK01"], env="test")
    assert ok.entries[0].case_id == "TC-OK01"


# ------------------------------------------------------------------ 集合来源（T4-6 对接）
def test_manifest_from_set_skips_non_executable_and_injects_session(
    store: OrchestrationStore, fixtures_dir: Path
) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_case(session, fixtures_dir, "TC-B02", version=2)
    seen: dict[str, Any] = {}

    def resolve_set(set_id: str, session: Session, store: Any, now: datetime) -> dict[str, Any]:
        seen.update(set_id=set_id, session=session, store=store, now=now)
        return {
            "set_id": set_id,
            "members": [
                {"case_id": "TC-A01", "current_version": 1, "executable": False},
                {"case_id": "TC-B02", "current_version": 2, "priority": "P2", "executable": True},
                {"case_id": "TC-B02", "current_version": 2, "priority": "P2", "executable": True},
            ],
        }

    manifest = create_manifest_from_set(store, "core", env="test", resolver=resolve_set)
    assert seen["set_id"] == "core"
    assert isinstance(seen["session"], Session)
    assert seen["store"] is store
    assert seen["now"].tzinfo is not None
    assert manifest.mode is ManifestMode.SET
    assert manifest.set_id == "core"
    assert [(entry.case_id, entry.case_version, entry.priority) for entry in manifest.entries] == [
        ("TC-B02", 2, "P2")
    ]
    assert manifest.hash == manifest_digest("core", "test", manifest.entries)


def test_manifest_from_set_all_skipped_is_422(store: OrchestrationStore, fixtures_dir: Path) -> None:
    _seed_db(store, fixtures_dir)
    manifest = ManifestService(
        store.engine,
        store=store,
        clock=lambda: FIXED,
        resolver=lambda set_id: {
            "set_id": set_id,
            "members": [{"case_id": "TC-A01", "current_version": 1, "executable": False}],
        },
    )
    with pytest.raises(InvalidInputError) as empty:
        manifest.create_manifest(env="test", set_id="core")
    assert empty.value.status_code == 422


def test_manifest_set_member_missing_assertions_is_409(store: OrchestrationStore, fixtures_dir: Path) -> None:
    with Session(store.engine) as session, session.begin():
        _seed_project(session)
        _seed_case(session, fixtures_dir, "TC-EMPTY01", version=1, assertions=[])
    service = ManifestService(
        store.engine,
        store=store,
        clock=lambda: FIXED,
        resolver=lambda set_id: {
            "set_id": set_id,
            "members": [{"case_id": "TC-EMPTY01", "current_version": 1, "executable": True}],
        },
    )
    with pytest.raises(OrchestrationError) as blocked:
        service.create_manifest(env="test", set_id="core")
    assert blocked.value.status_code == 409
    assert blocked.value.code == "empty_assertion"


def test_manifest_from_set_uses_real_sets_service_by_default(
    store: OrchestrationStore, fixtures_dir: Path
) -> None:
    """不注入 resolver 时，默认对接 T4-6 的 SetsService.resolve_set。"""
    sets_module = pytest.importorskip("traceproof.assets.sets")
    _seed_db(store, fixtures_dir, cases=["TC-A01"])
    sets_module.SetsService(store.engine, store=store, clock=lambda: FIXED).create_set(
        sets_module.SetCreateInput(
            id="core",
            name="核心集合",
            project_id="demo",
            kind="static",
            refs=[{"case_id": "TC-A01"}],
        )
    )

    manifest = create_manifest_from_set(store, "core", env="test")
    assert manifest.mode is ManifestMode.SET
    assert manifest.set_id == "core"
    assert [(entry.case_id, entry.case_version) for entry in manifest.entries] == [("TC-A01", 1)]


# ------------------------------------------------------------------ 历史重放 / 列表
def test_replay_creates_new_manifest_and_preserves_history(
    store: OrchestrationStore, fixtures_dir: Path, tmp_path: Path
) -> None:
    _seed_db(store, fixtures_dir, cases=["TC-A01", "TC-B02"])
    t1 = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 26, 12, 0, 1, tzinfo=UTC)
    service = ManifestService(store.engine, store=store, clock=lambda: t1)
    with Session(store.engine) as session, session.begin():
        _seed_case(session, fixtures_dir, "TC-B02", version=2)
    source = service.create_manifest(
        env="staging",
        set_id="core",
        mode=ManifestMode.SET,
        resolution={
            "set_id": "core",
            "members": [
                {"case_id": "TC-A01", "current_version": 1, "priority": "P0"},
                {"case_id": "TC-B02", "current_version": 2, "priority": "P3"},
            ],
        },
    )
    # 当前版本前进了，但历史清单重放不应重新求值 / 校验当前版本
    with Session(store.engine) as session, session.begin():
        entity = session.get(CaseEntityRow, "TC-B02")
        assert entity is not None
        entity.current_version = 5

    replayer = ManifestService(store.engine, store=store, clock=lambda: t2)
    replayed = replayer.create_manifest(manifest_id=source.id, created_by="bob")
    assert replayed.id != source.id
    assert replayed.mode is ManifestMode.REPLAY
    assert replayed.set_id == "core"
    assert replayed.env == "staging"
    assert replayed.entries == source.entries
    assert replayed.hash == source.hash
    assert replayed.created_by == "bob"

    # 新 env 的清单 hash 不同，但条目钉版本不变
    other_env = replayer.create_manifest(manifest_id=source.id, env="prod")
    assert other_env.env == "prod"
    assert other_env.entries == source.entries
    assert other_env.hash != source.hash

    # 历史清单本身没有任何变化；不重新求值集合 / 不校验当前用例版本
    assert service.get_manifest(source.id) == source
    with Session(store.engine) as session:
        assert session.get(ProjectRow, "demo") is not None
    assert get_manifest(store, source.id).hash == source.hash

    with pytest.raises(NotFoundError):
        create_manifest_from_manifest(store, "MAN-261226-999")


def test_list_manifests_filters_and_orders_newest_first(
    store: OrchestrationStore, fixtures_dir: Path
) -> None:
    _seed_db(store, fixtures_dir, cases=["TC-B02"])
    times = [datetime(2026, 12, 26, 12, 0, i, tzinfo=UTC) for i in range(1, 5)]
    created: list[RunManifest] = []
    for index, now in enumerate(times):
        service = ManifestService(store.engine, store=store, clock=lambda now=now: now)
        if index == 0:
            created.append(service.create_manifest(env="test", entries=[("TC-A01", 1)]))
        elif index == 1:
            created.append(service.create_manifest(env="prod", entries=[("TC-A01", 1), ("TC-B02", 1)]))
        elif index == 2:
            created.append(
                service.create_manifest(
                    env="test",
                    set_id="core",
                    resolution={
                        "set_id": "core",
                        "members": [{"case_id": "TC-B02", "current_version": 1}],
                    },
                )
            )
        else:
            created.append(service.create_manifest(env="test", entries=[("TC-B02", 2)]))

    listed = list_manifests(store)
    assert [item.id for item in listed] == [item.id for item in reversed(created)]

    test_only = list_manifests(store, env="test")
    assert [item.id for item in test_only] == [created[3].id, created[2].id, created[0].id]

    assert [item.id for item in list_manifests(store, set_id="core")] == [created[2].id]
    assert [item.id for item in list_manifests(store, mode=ManifestMode.SET)] == [created[2].id]
    paged = list_manifests(store, limit=2, offset=1)
    assert [item.id for item in paged] == [created[2].id, created[1].id]

    with pytest.raises(InvalidInputError):
        list_manifests(store, limit=0)
    with pytest.raises(InvalidInputError):
        list_manifests(store, offset=-1)


def test_service_without_store_does_not_write_audit(tmp_path: Path) -> None:
    """直接传 Engine 时仍可生成清单（store=None 时审计为 no-op）。"""
    store = OrchestrationStore(tmp_path / "auditless.db")
    try:
        svc = ManifestService(store.engine, clock=lambda: FIXED)
        manifest = svc.create_manifest(env="test", entries=[("TC-A01", 1)])
        assert svc.get_manifest(manifest.id) == manifest
    finally:
        store.close()
