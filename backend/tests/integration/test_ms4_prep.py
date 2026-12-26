"""T4-P0：MS4 迁移 / 路由登记 / 统一错误信封。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from traceproof.api.app import create_app
from traceproof.db.engine import create_sqlite_engine
from traceproof.db.migrate import current_revision, downgrade_db, head_revision, upgrade_db
from traceproof.orchestrator.store import OrchestrationStore

pytestmark = pytest.mark.integration

MS4_TABLES = {
    "assertion_def",
    "locator",
    "test_set",
    "test_set_ref",
    "test_set_rule",
    "baseline",
    "case_execution",
    "attempt",
    "human_confirmation",
}


def test_ms4_migration_roundtrip_and_case_entity_columns(tmp_path: Path) -> None:
    db = tmp_path / "ms4.db"
    upgrade_db(db)
    assert current_revision(db) == "0005_ms4_prep" == head_revision()
    engine = create_sqlite_engine(db)
    try:
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
            assert MS4_TABLES <= tables
            columns = {col["name"] for col in inspect(conn).get_columns("case_entity")}
            assert {"tags_json", "owner", "journey"} <= columns
            fks = inspect(conn).get_foreign_keys("baseline")
            assert any(fk["referred_table"] == "run_manifest" for fk in fks)
    finally:
        engine.dispose()
    downgrade_db(db, "0004_ms3_case_source_task")
    engine = create_sqlite_engine(db)
    try:
        with engine.connect() as conn:
            assert not (MS4_TABLES & set(inspect(conn).get_table_names()))
            columns = {col["name"] for col in inspect(conn).get_columns("case_entity")}
            assert "tags_json" not in columns
    finally:
        engine.dispose()
    upgrade_db(db)
    assert current_revision(db) == "0005_ms4_prep"


@pytest.mark.parametrize(
    ("method", "path", "work_package"),
    [
        ("GET", "/api/sets", "T4-6"),
        ("POST", "/api/sets", "T4-6"),
        ("PATCH", "/api/sets/core", "T4-6"),
        ("GET", "/api/sets/core/resolve", "T4-6"),
        ("POST", "/api/runs", "T4-8"),
        ("GET", "/api/runs/RUN-261226-001", "T4-8"),
    ],
)
def test_ms4_stub_routes_return_501_envelope(
    tmp_path: Path, method: str, path: str, work_package: str
) -> None:
    store = OrchestrationStore(tmp_path / "stub.db")
    app = create_app()
    app.state.store = store
    try:
        client = TestClient(app)
        response = client.request(method, path, json={} if method != "GET" else None)
        assert response.status_code == 501
        body = response.json()
        assert body["error"]["code"] == "ms4_not_implemented"
        assert body["error"]["details"]["work_package"] == work_package
    finally:
        store.close()


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/cases"),
        ("GET", "/api/cases/TC-0142"),
        ("GET", "/api/cases/TC-0142/sets"),
        ("GET", "/api/assertions"),
        ("POST", "/api/assertions"),
        ("GET", "/api/locators"),
        ("POST", "/api/locators"),
        ("POST", "/api/baselines"),
        ("GET", "/api/baselines/BASE-261226-001"),
        ("GET", "/api/runs/RUN-261226-001/baseline-diff"),
    ],
)
def test_ms4_implemented_routes_are_no_longer_stubs(tmp_path: Path, method: str, path: str) -> None:
    """Wave 4.1/4.2 已接入路由：空库上可返回 2xx/4xx，但不得再是 501 桩。"""

    store = OrchestrationStore(tmp_path / "implemented.db")
    app = create_app()
    app.state.store = store
    try:
        client = TestClient(app)
        response = client.request(method, path, json={} if method != "GET" else None)
        assert response.status_code != 501
        assert response.json().get("error", {}).get("code") != "ms4_not_implemented"
    finally:
        store.close()
