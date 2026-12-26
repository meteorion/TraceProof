"""MS3 共享测试夹具：隔离临时 DB / evidence 目录与 FastAPI TestClient。

测试禁止写仓库内共享 `data/`：用 `temp_storage`（或直接 `tmp_path`）注入环境变量，
再通过 `create_app()` / `load_config()` 读取。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from traceproof.api.app import create_app

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


@dataclass(frozen=True)
class TempStorage:
    db_path: Path
    evidence_dir: Path


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture
def temp_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TempStorage:
    """每个测试独立的 SQLite 文件与证据目录（通过环境变量覆盖 config）。"""

    db_path = tmp_path / "traceproof.db"
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(db_path))
    monkeypatch.setenv("TRACEPROOF_EVIDENCE__ROOT", str(evidence_dir))
    return TempStorage(db_path=db_path, evidence_dir=evidence_dir)


@pytest.fixture
def temp_db_path(temp_storage: TempStorage) -> str:
    return str(temp_storage.db_path)


@pytest.fixture
def temp_evidence_dir(temp_storage: TempStorage) -> Path:
    return temp_storage.evidence_dir


@pytest.fixture
def api_client(temp_storage: TempStorage) -> Iterator[TestClient]:
    """带 lifespan 的 TestClient：自动迁移临时 DB 并挂载全部已注册路由。"""

    with TestClient(create_app()) as client:
        yield client
