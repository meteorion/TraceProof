"""Alembic 运行环境：数据库 URL 来自 `alembic Config` 的 `sqlalchemy.url`，缺省回退到 `config.toml`。"""

from __future__ import annotations

import logging
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from traceproof.db import models  # noqa: E402,F401 - 注册所有 ORM 表
from traceproof.db.base import Base  # noqa: E402

config = context.config
if config.config_file_name is not None:
    try:
        fileConfig(config.config_file_name, disable_existing_loggers=False)
    except KeyError:  # 自定义 ini 缺少 logger 段时忽略
        pass
if config.attributes.get("quiet", True):
    # 程序内调用（traceproof start / db upgrade / 测试）不把 alembic 的 INFO 行打到 stderr，
    # 日志统一走 traceproof 的 JSON logger。
    logging.getLogger("alembic").setLevel(logging.WARNING)

target_metadata = Base.metadata


def _database_url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if url:
        return url
    from traceproof.config import load_config

    cfg = load_config()
    return f"sqlite:///{Path(cfg.storage.db_path).resolve().as_posix()}"


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(_database_url(), poolclass=pool.NullPool, future=True)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
