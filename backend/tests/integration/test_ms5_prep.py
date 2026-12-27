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


def test_ms5_eval_routes_are_wired(api_client: TestClient) -> None:
    listed = api_client.get("/api/evals")
    assert listed.status_code == 200, listed.text
    assert listed.json() == {"items": []}

    info = api_client.get("/api/evals/model-info")
    assert info.status_code == 200, info.text
    assert info.json()["image"]

    missing = api_client.get("/api/evals/EVAL-261227-001")
    assert missing.status_code == 404, missing.text
    assert missing.json()["error"]["code"] == "not_found"

    bad = api_client.post("/api/evals", json={"benchmark": "not-a-benchmark"})
    assert bad.status_code == 422, bad.text
    assert bad.json()["error"]["code"] == "validation_error"


def test_ms5_cli_stubs_and_makefile_bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(tmp_path / "prep.db"))
    monkeypatch.setenv("TRACEPROOF_EVIDENCE__ROOT", str(tmp_path / "evidence"))
    runner = CliRunner()
    env = {"COLUMNS": "200", "NO_COLOR": "1"}

    help_result = runner.invoke(cli.app, ["eval", "--help"], env=env)
    assert help_result.exit_code == 0
    assert "--start" in help_result.output and "--repeat" in help_result.output

    pending = runner.invoke(cli.app, ["eval", "--benchmark", "seed-demo"], env=env)
    assert pending.exit_code == 0, pending.output
    assert "status=pending" in pending.output

    invalid = runner.invoke(cli.app, ["eval", "--benchmark", "nope", "--start"], env=env)
    assert invalid.exit_code == 2
    assert "评测参数不符合契约" in invalid.output

    cleanup = runner.invoke(cli.app, ["evidence", "cleanup", "--help"], env=env)
    assert cleanup.exit_code == 0
    assert "--dry-run" in cleanup.output

    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    bench_block = makefile.split("bench:", 1)[1].split("eval-golden:", 1)[0]
    assert "not implemented yet" not in bench_block
    assert "traceproof eval" in bench_block and "seed-demo" not in bench_block
    assert "G5-3 / MS5" in makefile
