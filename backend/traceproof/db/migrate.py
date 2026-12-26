"""Alembic 迁移调用入口（MS1 / G1-1）。

迁移脚本位于 `backend/migrations/`，`env.py` 从 `alembic Config` 的 `sqlalchemy.url` 读取数据库；程序内
调用统一走这里（`traceproof db upgrade`、`start` 启动前自动升级、测试）。
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError

from traceproof.db.engine import sqlite_url

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"
MIGRATIONS_DIR = BACKEND_ROOT / "migrations"


def alembic_config(db_path: str | Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", sqlite_url(db_path))
    return cfg


def head_revision() -> str:
    script = ScriptDirectory.from_config(alembic_config(BACKEND_ROOT / "unused.db"))
    head = script.get_current_head()
    if head is None:
        raise CommandError("migrations 目录为空：找不到 head revision")
    return head


def _ensure_parent(db_path: str | Path) -> None:
    # alembic 的 env.py 直接 connect，不会像 create_sqlite_engine 那样建父目录
    Path(db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


def upgrade_db(db_path: str | Path, revision: str = "head") -> None:
    _ensure_parent(db_path)
    command.upgrade(alembic_config(db_path), revision)


def downgrade_db(db_path: str | Path, revision: str = "base") -> None:
    _ensure_parent(db_path)
    command.downgrade(alembic_config(db_path), revision)


def stamp_db(db_path: str | Path, revision: str = "head") -> None:
    _ensure_parent(db_path)
    command.stamp(alembic_config(db_path), revision)


def current_revision(db_path: str | Path) -> str | None:
    """当前库的版本号；未迁移或空库返回 None。"""
    from sqlalchemy import inspect

    from traceproof.db.engine import create_sqlite_engine

    engine = create_sqlite_engine(db_path)
    try:
        if not inspect(engine).has_table("alembic_version"):
            return None
        from alembic.runtime.migration import MigrationContext

        with engine.connect() as conn:
            return MigrationContext.configure(conn).get_current_revision()
    finally:
        engine.dispose()
