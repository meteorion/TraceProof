"""S4 spike：SQLite WAL + 租约恢复 + 阶段幂等提交（同时充当 S3 的内嵌 worker 原型）。

验证执行计划 §8.3 S4 成功标准：杀掉控制进程重启后任务恢复，且不重复提交已完成阶段。

表与语义：
- `spike_tasks`：任务 `pending → running → done`，带 `lease_owner` / `lease_until`；
  认领用 `BEGIN IMMEDIATE` 抢占 `pending` 或租约已过期的 `running` 任务；
- `spike_stage_runs`：每次阶段执行尝试一行（`started` → `committed` / `duplicate` / `abandoned`）；
- `spike_stage_commits`：主键 `(task_id, stage_key)`，重复提交被 `INSERT OR IGNORE` 吞掉（幂等）；
- `spike_effects`：阶段副作用表，同样只写一次，用来证明“已完成阶段不重复生效”。

提交阶段时校验租约仍归自己（fencing）：租约过期或被抢走 → `LeaseLostError`，不写任何提交。
进程被杀后新 worker 等旧租约过期再认领，已提交阶段直接跳过、从第一个未提交阶段继续。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sqlite3
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS spike_tasks (
    task_id TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'done')),
    stages_json TEXT NOT NULL,
    stage_cursor INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_owner TEXT,
    lease_until REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS spike_stage_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    stage_key TEXT NOT NULL,
    owner TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    started_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS spike_stage_commits (
    task_id TEXT NOT NULL,
    stage_key TEXT NOT NULL,
    committed_by TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    committed_at REAL NOT NULL,
    PRIMARY KEY (task_id, stage_key)
);
CREATE TABLE IF NOT EXISTS spike_effects (
    task_id TEXT NOT NULL,
    stage_key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (task_id, stage_key)
);
"""


class LeaseLostError(RuntimeError):
    """提交阶段时租约已不属于当前 worker（fencing 生效，未写入提交）。"""


@dataclass(frozen=True)
class ClaimedTask:
    task_id: str
    stages: list[str]
    attempt: int
    lease_owner: str
    lease_until: float


def _ts(now: float) -> float:
    return round(float(now), 6)


class LeaseStore:
    """SQLite WAL 状态库。单连接 + RLock（进程内并发安全），跨进程靠 SQLite 锁 + 租约。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(
            str(self.db_path),
            timeout=10.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def journal_mode(self) -> str:
        with self._lock:
            row = self.conn.execute("PRAGMA journal_mode").fetchone()
            return str(row[0]).lower()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    def create_task(
        self,
        task_id: str,
        stages: Sequence[str],
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        stage_list = [str(stage) for stage in stages]
        if not stage_list:
            raise ValueError("stages 不能为空")
        if len(set(stage_list)) != len(stage_list):
            raise ValueError("stages 不能重复")
        if any(not stage or not stage.replace("_", "").isalnum() for stage in stage_list):
            raise ValueError("stage 只能包含字母、数字、下划线")
        current = _ts(time.time() if now is None else now)
        with self._tx() as conn:
            try:
                conn.execute(
                    "INSERT INTO spike_tasks"
                    " (task_id, status, stages_json, stage_cursor, attempts, created_at, updated_at)"
                    " VALUES (?, 'pending', ?, 0, 0, ?, ?)",
                    (task_id, json.dumps(stage_list, ensure_ascii=False), current, current),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"任务已存在：{task_id}") from exc
        snapshot = self.get_task(task_id)
        assert snapshot is not None
        return snapshot

    def has_active_work(self, *, now: float | None = None) -> bool:
        """是否还有 pending 或 running（含租约未过期）的任务。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT 1 FROM spike_tasks WHERE status IN ('pending', 'running') LIMIT 1"
            ).fetchone()
            return row is not None

    def claim(self, owner: str, lease_ttl: float, *, now: float | None = None) -> ClaimedTask | None:
        """抢占一个可执行任务：pending，或 running 且租约已过期。"""
        current = _ts(time.time() if now is None else now)
        with self._tx() as conn:
            row = conn.execute(
                "SELECT task_id, stages_json, attempts FROM spike_tasks"
                " WHERE status = 'pending' OR (status = 'running' AND lease_until IS NOT NULL"
                " AND lease_until < ?)"
                " ORDER BY created_at, task_id LIMIT 1",
                (current,),
            ).fetchone()
            if row is None:
                return None
            attempt = int(row["attempts"]) + 1
            lease_until = _ts(current + lease_ttl)
            conn.execute(
                "UPDATE spike_stage_runs SET outcome = 'abandoned' WHERE task_id = ? AND outcome = 'started'",
                (row["task_id"],),
            )
            conn.execute(
                "UPDATE spike_tasks SET status = 'running', lease_owner = ?, lease_until = ?,"
                " attempts = ?, updated_at = ? WHERE task_id = ?",
                (owner, lease_until, attempt, current, row["task_id"]),
            )
            return ClaimedTask(
                task_id=str(row["task_id"]),
                stages=list(json.loads(row["stages_json"])),
                attempt=attempt,
                lease_owner=owner,
                lease_until=lease_until,
            )

    def committed_stages(self, task_id: str) -> list[str]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT stage_key FROM spike_stage_commits WHERE task_id = ? ORDER BY rowid",
                (task_id,),
            ).fetchall()
            return [str(row["stage_key"]) for row in rows]

    def record_stage_start(
        self,
        task_id: str,
        stage_key: str,
        owner: str,
        attempt: int,
        *,
        now: float | None = None,
    ) -> int:
        current = _ts(time.time() if now is None else now)
        with self._tx() as conn:
            cursor = conn.execute(
                "INSERT INTO spike_stage_runs"
                " (task_id, stage_key, owner, attempt, outcome, started_at)"
                " VALUES (?, ?, ?, ?, 'started', ?)",
                (task_id, stage_key, owner, attempt, current),
            )
            return int(cursor.lastrowid or 0)

    def commit_stage(
        self,
        task_id: str,
        stage_key: str,
        owner: str,
        attempt: int,
        value: str,
        lease_ttl: float,
        *,
        now: float | None = None,
        run_id: int | None = None,
    ) -> bool:
        """幂等提交一个阶段；返回 True 表示本次新提交，False 表示之前已提交（重复被吞掉）。"""
        current = _ts(time.time() if now is None else now)
        with self._tx() as conn:
            task = conn.execute("SELECT * FROM spike_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if task is None:
                raise KeyError(f"任务不存在：{task_id}")
            lease_until = task["lease_until"]
            if (
                task["status"] != "running"
                or task["lease_owner"] != owner
                or lease_until is None
                or float(lease_until) < current
            ):
                raise LeaseLostError(
                    f"任务 {task_id} 的租约不归 {owner}（status={task['status']}，"
                    f"owner={task['lease_owner']}，lease_until={lease_until}，now={current}）"
                )
            cursor = conn.execute(
                "INSERT OR IGNORE INTO spike_stage_commits"
                " (task_id, stage_key, committed_by, attempt, committed_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (task_id, stage_key, owner, attempt, current),
            )
            newly = cursor.rowcount == 1
            if newly:
                conn.execute(
                    "INSERT OR IGNORE INTO spike_effects (task_id, stage_key, value) VALUES (?, ?, ?)",
                    (task_id, stage_key, value),
                )
            if run_id is not None:
                conn.execute(
                    "UPDATE spike_stage_runs SET outcome = ? WHERE id = ? AND outcome = 'started'",
                    ("committed" if newly else "duplicate", run_id),
                )
            stages = list(json.loads(task["stages_json"]))
            committed_now = {
                str(row["stage_key"])
                for row in conn.execute(
                    "SELECT stage_key FROM spike_stage_commits WHERE task_id = ?", (task_id,)
                )
            }
            done = all(stage in committed_now for stage in stages)
            cursor_value = sum(1 for stage in stages if stage in committed_now)
            if done:
                conn.execute(
                    "UPDATE spike_tasks SET status = 'done', stage_cursor = ?, lease_owner = NULL,"
                    " lease_until = NULL, updated_at = ? WHERE task_id = ?",
                    (cursor_value, current, task_id),
                )
            else:
                conn.execute(
                    "UPDATE spike_tasks SET stage_cursor = ?, lease_until = ?, updated_at = ?"
                    " WHERE task_id = ?",
                    (cursor_value, _ts(current + lease_ttl), current, task_id),
                )
            return newly

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            task = self.conn.execute("SELECT * FROM spike_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if task is None:
                return None
            commits = self.conn.execute(
                "SELECT stage_key, committed_by, attempt, committed_at FROM spike_stage_commits"
                " WHERE task_id = ? ORDER BY rowid",
                (task_id,),
            ).fetchall()
            effects = self.conn.execute(
                "SELECT stage_key, value FROM spike_effects WHERE task_id = ? ORDER BY rowid",
                (task_id,),
            ).fetchall()
            runs = self.conn.execute(
                "SELECT id, stage_key, owner, attempt, outcome, started_at FROM spike_stage_runs"
                " WHERE task_id = ? ORDER BY id",
                (task_id,),
            ).fetchall()
            return {
                "task_id": task["task_id"],
                "status": task["status"],
                "stages": list(json.loads(task["stages_json"])),
                "stage_cursor": int(task["stage_cursor"]),
                "attempts": int(task["attempts"]),
                "lease_owner": task["lease_owner"],
                "lease_until": task["lease_until"],
                "created_at": task["created_at"],
                "updated_at": task["updated_at"],
                "committed": [dict(row) for row in commits],
                "effects": [dict(row) for row in effects],
                "stage_runs": [dict(row) for row in runs],
            }


EventSink = Callable[[dict[str, Any]], None]
NowFn = Callable[[], float]
SleepFn = Callable[[float], None]


def run_worker_once(
    store: LeaseStore,
    *,
    owner: str,
    lease_ttl: float,
    stage_delay: float = 0.0,
    emit: EventSink | None = None,
    sleep: SleepFn = time.sleep,
    now_fn: NowFn = time.time,
) -> bool:
    """认领并处理一个任务（同步，供 S4 子进程用）。没有可认领任务返回 False。"""
    sink: EventSink = emit or (lambda _event: None)
    claimed = store.claim(owner, lease_ttl, now=now_fn())
    if claimed is None:
        return False
    sink(
        {
            "event": "task_claimed",
            "task_id": claimed.task_id,
            "owner": owner,
            "attempt": claimed.attempt,
            "lease_until": claimed.lease_until,
        }
    )
    committed = set(store.committed_stages(claimed.task_id))
    for stage_key in claimed.stages:
        if stage_key in committed:
            sink(
                {
                    "event": "stage_skipped",
                    "task_id": claimed.task_id,
                    "stage_key": stage_key,
                    "reason": "already_committed",
                }
            )
            continue
        run_id = store.record_stage_start(claimed.task_id, stage_key, owner, claimed.attempt, now=now_fn())
        sink(
            {
                "event": "stage_started",
                "task_id": claimed.task_id,
                "stage_key": stage_key,
                "owner": owner,
                "attempt": claimed.attempt,
            }
        )
        if stage_delay > 0:
            sleep(stage_delay)
        newly = store.commit_stage(
            claimed.task_id,
            stage_key,
            owner,
            claimed.attempt,
            f"{stage_key}:{owner}:{claimed.attempt}",
            lease_ttl,
            now=now_fn(),
            run_id=run_id,
        )
        committed.add(stage_key)
        sink(
            {
                "event": "stage_committed" if newly else "stage_duplicate_ignored",
                "task_id": claimed.task_id,
                "stage_key": stage_key,
                "owner": owner,
                "attempt": claimed.attempt,
            }
        )
    sink({"event": "task_finished", "task_id": claimed.task_id, "owner": owner})
    return True


def run_worker_loop(
    store: LeaseStore,
    *,
    owner: str,
    lease_ttl: float,
    stage_delay: float = 0.0,
    poll_interval: float = 0.2,
    once: bool = False,
    max_wait_s: float = 60.0,
    emit: EventSink | None = None,
    sleep: SleepFn = time.sleep,
    now_fn: NowFn = time.time,
    clock: NowFn = time.time,
) -> int:
    """worker 主循环。`once=True`：处理到没有 pending / running 任务后退出（会等未过期租约）。

    返回处理过的任务数。
    """
    sink: EventSink = emit or (lambda _event: None)
    processed = 0
    idle_since = clock()
    while True:
        if run_worker_once(
            store,
            owner=owner,
            lease_ttl=lease_ttl,
            stage_delay=stage_delay,
            emit=sink,
            sleep=sleep,
            now_fn=now_fn,
        ):
            processed += 1
            idle_since = clock()
            continue
        if once:
            if not store.has_active_work():
                return processed
            if clock() - idle_since > max_wait_s:
                sink(
                    {
                        "event": "worker_wait_timeout",
                        "owner": owner,
                        "waited_s": round(clock() - idle_since, 2),
                    }
                )
                return processed
            sleep(poll_interval)
            continue
        sleep(poll_interval)


def _print_event(event: dict[str, Any]) -> None:
    print(json.dumps(event, ensure_ascii=False, sort_keys=True), flush=True)


def worker_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="traceproof-spike-s4", description="S4 租约 worker")
    parser.add_argument("--db", required=True, type=Path, help="SQLite 数据库路径")
    parser.add_argument("--owner", default=f"worker-{os.getpid()}", help="worker 标识（写进租约）")
    parser.add_argument("--lease-ttl", type=float, default=5.0, help="租约时长（秒）")
    parser.add_argument("--stage-delay", type=float, default=0.0, help="每个阶段模拟耗时（秒）")
    parser.add_argument("--poll-interval", type=float, default=0.2, help="空转 / 等租约时的轮询间隔（秒）")
    parser.add_argument("--max-wait-s", type=float, default=60.0, help="--once 等租约过期的上限（秒）")
    parser.add_argument("--once", action="store_true", help="处理完当前任务后退出")
    parser.add_argument("--enqueue", nargs="*", default=None, help="先创建这些阶段的任务，再运行")
    parser.add_argument("--task-id", default=None, help="配合 --enqueue 使用的任务 ID（默认自动生成）")
    args = parser.parse_args(argv)
    store = LeaseStore(args.db)
    try:
        if args.enqueue is not None:
            task_id = args.task_id or f"ST-{uuid.uuid4().hex[:8]}"
            store.create_task(task_id, args.enqueue)
            _print_event({"event": "task_created", "task_id": task_id, "stages": args.enqueue})
        processed = run_worker_loop(
            store,
            owner=args.owner,
            lease_ttl=args.lease_ttl,
            stage_delay=args.stage_delay,
            poll_interval=args.poll_interval,
            once=args.once,
            max_wait_s=args.max_wait_s,
            emit=_print_event,
        )
    finally:
        store.close()
    _print_event({"event": "worker_exit", "owner": args.owner, "processed": processed})
    return 0


class SpikeWorker:
    """S3 内嵌 worker：在控制进程的事件循环里轮询 SQLite 并推进任务。"""

    def __init__(
        self,
        db_path: str | Path,
        *,
        owner: str = "embedded",
        lease_ttl: float = 30.0,
        stage_delay: float = 0.15,
        poll_interval: float = 0.05,
    ) -> None:
        self.store = LeaseStore(db_path)
        self.owner = owner
        self.lease_ttl = lease_ttl
        self.stage_delay = max(0.0, float(stage_delay))
        self.poll_interval = poll_interval
        self._stopping = False
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stopping = False
        self._task = asyncio.create_task(self._loop(), name="traceproof-spike-worker")

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self.store.close()

    async def _loop(self) -> None:
        while not self._stopping:
            try:
                processed = await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - worker 单轮失败不让循环退出
                _print_event({"event": "worker_tick_failed", "error": f"{type(exc).__name__}: {exc}"})
                processed = False
            if not processed:
                await asyncio.sleep(self.poll_interval)

    async def tick(self) -> bool:
        claimed = await asyncio.to_thread(self.store.claim, self.owner, self.lease_ttl)
        if claimed is None:
            return False
        committed = set(await asyncio.to_thread(self.store.committed_stages, claimed.task_id))
        for stage_key in claimed.stages:
            if stage_key in committed:
                continue
            if self.stage_delay > 0:
                await asyncio.sleep(self.stage_delay)
            run_id = await asyncio.to_thread(
                self.store.record_stage_start,
                claimed.task_id,
                stage_key,
                self.owner,
                claimed.attempt,
            )
            await asyncio.to_thread(
                self.store.commit_stage,
                claimed.task_id,
                stage_key,
                self.owner,
                claimed.attempt,
                f"{stage_key}:{self.owner}:{claimed.attempt}",
                self.lease_ttl,
                run_id=run_id,
            )
            committed.add(stage_key)
        return True


if __name__ == "__main__":
    raise SystemExit(worker_main(sys.argv[1:]))
