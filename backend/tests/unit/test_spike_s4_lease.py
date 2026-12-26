"""S4 spike 单元测试：SQLite WAL、租约抢占 / 过期接管、fencing、阶段幂等。"""

from __future__ import annotations

from pathlib import Path

import pytest

from traceproof.spikes.s4_lease import (
    LeaseLostError,
    LeaseStore,
    run_worker_loop,
    run_worker_once,
)


def _store(tmp_path: Path) -> LeaseStore:
    return LeaseStore(tmp_path / "spike.db")


def test_wal_mode_enabled(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        assert store.journal_mode() == "wal"
    finally:
        store.close()


def test_create_task_validation(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        with pytest.raises(ValueError, match="不能为空"):
            store.create_task("ST-1", [])
        with pytest.raises(ValueError, match="重复"):
            store.create_task("ST-1", ["s1", "s1"])
        with pytest.raises(ValueError, match="字母"):
            store.create_task("ST-1", ["stage-1!"])
        store.create_task("ST-1", ["s1", "s2"])
        with pytest.raises(ValueError, match="已存在"):
            store.create_task("ST-1", ["s1"])
        snap = store.get_task("ST-1")
        assert snap is not None
        assert snap["status"] == "pending"
        assert snap["attempts"] == 0
        assert snap["stage_runs"] == []
    finally:
        store.close()


def test_claim_and_commit_flow(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        store.create_task("ST-1", ["s1", "s2"], now=100.0)
        assert store.claim("w1", 10.0, now=101.0) is not None
        # 租约未过期：其他 worker 抢不到
        assert store.claim("w2", 10.0, now=105.0) is None

        run1 = store.record_stage_start("ST-1", "s1", "w1", 1, now=102.0)
        assert store.commit_stage("ST-1", "s1", "w1", 1, "v1", 10.0, now=103.0, run_id=run1) is True
        # 重复提交同一阶段：被幂等吞掉，副作用只生效一次
        run_dup = store.record_stage_start("ST-1", "s1", "w1", 1, now=103.2)
        assert store.commit_stage("ST-1", "s1", "w1", 1, "v2", 10.0, now=103.5, run_id=run_dup) is False
        snap = store.get_task("ST-1")
        assert snap is not None
        assert snap["status"] == "running"
        assert snap["stage_cursor"] == 1
        assert [item["value"] for item in snap["effects"]] == ["v1"]
        outcomes = [(run["stage_key"], run["outcome"]) for run in snap["stage_runs"]]
        assert outcomes == [("s1", "committed"), ("s1", "duplicate")]

        run2 = store.record_stage_start("ST-1", "s2", "w1", 1, now=104.0)
        assert store.commit_stage("ST-1", "s2", "w1", 1, "v3", 10.0, now=105.0, run_id=run2) is True
        snap = store.get_task("ST-1")
        assert snap is not None
        assert snap["status"] == "done"
        assert snap["stage_cursor"] == 2
        assert snap["lease_owner"] is None and snap["lease_until"] is None
        assert store.committed_stages("ST-1") == ["s1", "s2"]
    finally:
        store.close()


def test_expired_lease_takeover_and_fencing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        store.create_task("ST-1", ["s1"], now=100.0)
        first = store.claim("w1", 5.0, now=100.0)
        assert first is not None and first.attempt == 1 and first.lease_until == 105.0
        run1 = store.record_stage_start("ST-1", "s1", "w1", 1, now=101.0)

        assert store.claim("w2", 5.0, now=105.0) is None  # 恰好到期不算过期（lease_until < now）
        second = store.claim("w2", 5.0, now=105.1)
        assert second is not None and second.attempt == 2 and second.lease_owner == "w2"

        # w1 的租约已被接管：fencing 拒绝提交，也不留下任何副作用
        with pytest.raises(LeaseLostError):
            store.commit_stage("ST-1", "s1", "w1", 1, "from-w1", 5.0, now=105.2, run_id=run1)
        snap = store.get_task("ST-1")
        assert snap is not None
        assert snap["committed"] == []
        assert snap["effects"] == []
        assert snap["stage_runs"][0]["outcome"] == "abandoned"

        run2 = store.record_stage_start("ST-1", "s1", "w2", 2, now=105.3)
        assert store.commit_stage("ST-1", "s1", "w2", 2, "from-w2", 5.0, now=105.4, run_id=run2) is True
        snap = store.get_task("ST-1")
        assert snap is not None
        assert snap["status"] == "done"
        assert [(c["stage_key"], c["committed_by"], c["attempt"]) for c in snap["committed"]] == [
            ("s1", "w2", 2)
        ]
        assert [e["value"] for e in snap["effects"]] == ["from-w2"]
    finally:
        store.close()


def test_commit_rejects_expired_lease_even_without_takeover(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        store.create_task("ST-1", ["s1"], now=100.0)
        store.claim("w1", 2.0, now=100.0)
        run_id = store.record_stage_start("ST-1", "s1", "w1", 1, now=100.1)
        with pytest.raises(LeaseLostError):
            store.commit_stage("ST-1", "s1", "w1", 1, "late", 2.0, now=103.0, run_id=run_id)
        snap = store.get_task("ST-1")
        assert snap is not None and snap["committed"] == []
    finally:
        store.close()


def test_run_worker_once_processes_task_and_stops(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        store.create_task("ST-1", ["s1", "s2"], now=100.0)
        events: list[dict[str, object]] = []
        handled = run_worker_once(
            store,
            owner="w1",
            lease_ttl=10.0,
            stage_delay=0.5,
            emit=events.append,
            sleep=lambda _s: None,
            now_fn=lambda: 101.0,
        )
        assert handled is True
        snap = store.get_task("ST-1")
        assert snap is not None and snap["status"] == "done"
        assert [e["event"] for e in events] == [
            "task_claimed",
            "stage_started",
            "stage_committed",
            "stage_started",
            "stage_committed",
            "task_finished",
        ]
        # 没有任务时返回 False
        assert (
            run_worker_once(store, owner="w1", lease_ttl=10.0, emit=events.append, sleep=lambda _s: None)
            is False
        )
    finally:
        store.close()


def test_worker_once_skips_committed_stage_after_takeover(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        store.create_task("ST-1", ["s1", "s2", "s3"], now=100.0)
        store.claim("w1", 2.0, now=100.0)
        run1 = store.record_stage_start("ST-1", "s1", "w1", 1, now=100.1)
        store.commit_stage("ST-1", "s1", "w1", 1, "s1:w1:1", 2.0, now=100.2, run_id=run1)
        store.record_stage_start("ST-1", "s2", "w1", 1, now=100.3)  # 在 s2 中途“崩溃”

        clock = {"t": 102.5}
        events: list[dict[str, object]] = []
        processed = run_worker_loop(
            store,
            owner="w2",
            lease_ttl=2.0,
            stage_delay=0.01,
            poll_interval=0.1,
            once=True,
            emit=events.append,
            sleep=lambda s: clock.__setitem__("t", clock["t"] + s),
            now_fn=lambda: clock["t"],
            clock=lambda: clock["t"],
        )
        assert processed == 1
        names = [str(e["event"]) for e in events]
        assert "stage_skipped" in names
        skipped = next(e for e in events if e["event"] == "stage_skipped")
        assert skipped["stage_key"] == "s1"
        assert names.count("stage_committed") == 2  # s2、s3

        snap = store.get_task("ST-1")
        assert snap is not None
        assert snap["status"] == "done"
        assert snap["attempts"] == 2
        assert [(c["stage_key"], c["committed_by"]) for c in snap["committed"]] == [
            ("s1", "w1"),
            ("s2", "w2"),
            ("s3", "w2"),
        ]
        assert [e["value"] for e in snap["effects"]] == ["s1:w1:1", "s2:w2:2", "s3:w2:2"]
        s1_runs = [run for run in snap["stage_runs"] if run["stage_key"] == "s1"]
        assert len(s1_runs) == 1  # 已完成阶段不会被执行第二次
    finally:
        store.close()


def test_worker_once_waits_for_lease_to_expire(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        store.create_task("ST-1", ["s1"], now=100.0)
        claimed = store.claim("w1", 3.0, now=100.0)
        assert claimed is not None and claimed.lease_until == 103.0

        clock = {"t": 100.0}
        sleeps: list[float] = []

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            clock["t"] += seconds

        events: list[dict[str, object]] = []
        processed = run_worker_loop(
            store,
            owner="w2",
            lease_ttl=3.0,
            poll_interval=0.25,
            once=True,
            emit=events.append,
            sleep=fake_sleep,
            now_fn=lambda: clock["t"],
            clock=lambda: clock["t"],
        )
        assert processed == 1
        assert sleeps, "应至少等待一次租约过期"
        assert clock["t"] >= 103.0
        snap = store.get_task("ST-1")
        assert snap is not None
        assert snap["status"] == "done"
        assert snap["attempts"] == 2
        assert [(c["stage_key"], c["committed_by"]) for c in snap["committed"]] == [("s1", "w2")]
    finally:
        store.close()
