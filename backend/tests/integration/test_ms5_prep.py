"""T5-P0：MS5 迁移 / 评测路由 501 桩 / CLI / Makefile 接线。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from typer.testing import CliRunner

from traceproof import cli
from traceproof.db.engine import create_sqlite_engine
from traceproof.db.migrate import current_revision, downgrade_db, head_revision, upgrade_db

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
MS5_TABLES = {"seed_defect", "eval_run", "eval_metric"}


def test_ms5_migration_roundtrip(tmp_path: Path) -> None:
    db = tmp_path / "ms5.db"
    upgrade_db(db)
    assert current_revision(db) == "0006_ms5_prep" == head_revision()
    engine = create_sqlite_engine(db)
    try:
        with engine.connect() as conn:
            inspector = inspect(conn)
            assert MS5_TABLES <= set(inspector.get_table_names())
            assert {"switch", "benchmark", "label", "requirement"} <= {
                col["name"] for col in inspector.get_columns("seed_defect")
            }
            assert {"benchmark", "status", "model", "image_digest", "metrics_json"} <= {
                col["name"] for col in inspector.get_columns("eval_run")
            }
            assert {"eval_run_id", "name", "value", "unit"} <= {
                col["name"] for col in inspector.get_columns("eval_metric")
            }
            fks = inspector.get_foreign_keys("eval_metric")
            assert any(fk["referred_table"] == "eval_run" for fk in fks)
            uniques = [set(uq["column_names"]) for uq in inspector.get_unique_constraints("eval_metric")]
            assert {"eval_run_id", "name"} in uniques
    finally:
        engine.dispose()
    downgrade_db(db, "0005_ms4_prep")
    engine = create_sqlite_engine(db)
    try:
        with engine.connect() as conn:
            assert not (MS5_TABLES & set(inspect(conn).get_table_names()))
    finally:
        engine.dispose()
    upgrade_db(db)
    assert current_revision(db) == "0006_ms5_prep"


def test_seed_catalog_matches_demo_sut_defect_switches() -> None:
    catalog = json.loads((REPO_ROOT / "examples" / "benchmark" / "catalog.json").read_text(encoding="utf-8"))
    demo_sut_dir = REPO_ROOT / "examples" / "demo-sut"
    if str(demo_sut_dir) not in sys.path:
        sys.path.insert(0, str(demo_sut_dir))
    from demo_sut.defects import DEFECT_IDS

    catalog_switches = {item["switch"] for item in catalog["items"]}
    assert catalog_switches == set(DEFECT_IDS)
    assert len(catalog_switches) == 8


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/evals"),
        ("GET", "/api/evals"),
        ("GET", "/api/evals/model-info"),
        ("GET", "/api/evals/EVAL-261227-001"),
    ],
)
def test_ms5_eval_routes_are_registered_stubs(api_client: TestClient, method: str, path: str) -> None:
    response = api_client.request(method, path, json={"benchmark": "seed-demo"} if method == "POST" else None)
    assert response.status_code == 501, response.text
    error = response.json()["error"]
    assert error["code"] == "ms5_not_implemented"
    assert error["details"]["work_package"] == "T5-5"


def test_ms5_cli_stubs_and_makefile_bench() -> None:
    runner = CliRunner()
    env = {"COLUMNS": "200", "NO_COLOR": "1"}
    result = runner.invoke(cli.app, ["eval", "--benchmark", "seed-demo", "--start"], env=env)
    assert result.exit_code == 2
    assert "MS5" in result.output and "G5-3" in result.output

    cleanup = runner.invoke(cli.app, ["evidence", "cleanup", "--help"], env=env)
    assert cleanup.exit_code == 0
    assert "--dry-run" in cleanup.output

    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    bench_block = makefile.split("bench:", 1)[1].split("eval-golden:", 1)[0]
    assert "not implemented yet" not in bench_block
    assert "traceproof eval" in bench_block and "seed-demo" not in bench_block
    assert "G5-3 / MS5" in makefile
