"""SQLite 引擎：WAL + busy_timeout + `BEGIN IMMEDIATE` 写事务（MS1 / G1-1）。

每个事务都以 `BEGIN IMMEDIATE` 开始，写锁在事务开始时获取、靠 `busy_timeout` 排队，
避免“先读后写”升级锁导致的 `database is locked`（G1-5 10 并发创建验证）。
所有事务都必须短：阶段执行（慢操作）在事务之外进行，提交结果时再开事务。

注意（Windows 并发踩过的坑）：`PRAGMA journal_mode=WAL` 只在建引擎时用独立连接设一次
（WAL 是持久化在库文件里的）；不要放进每次新连接的 `connect` 钩子——多连接并发新建时
切换 journal mode 需要排他锁，会偶发 `attempt to write a readonly database`。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine

BUSY_TIMEOUT_MS = 15000


def sqlite_url(db_path: str | Path) -> str:
    """绝对路径的 SQLite URL（Windows 盘符也适用）。"""
    return f"sqlite:///{Path(db_path).resolve().as_posix()}"


def _ensure_wal(path: Path) -> None:
    conn = sqlite3.connect(str(path), timeout=BUSY_TIMEOUT_MS / 1000)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    finally:
        conn.close()


def create_sqlite_engine(db_path: str | Path, *, echo: bool = False) -> Engine:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    _ensure_wal(path)
    engine = create_engine(
        sqlite_url(path),
        echo=echo,
        future=True,
        connect_args={
            "timeout": BUSY_TIMEOUT_MS / 1000,
            "check_same_thread": False,
            # 关掉 pysqlite 的隐式事务，由下面的 begin 钩子统一发 BEGIN IMMEDIATE
            "isolation_level": None,
        },
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        try:
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn: object) -> None:
        conn.exec_driver_sql("BEGIN IMMEDIATE")  # type: ignore[attr-defined]

    return engine
