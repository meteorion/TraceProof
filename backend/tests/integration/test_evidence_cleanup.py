"""G5-0 证据清理命令 CLI 集成测试（gc / cleanup 等价、幂等、审计链不变）。"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

import traceproof.cli as cli
from traceproof.core.contracts.base import content_hash
from traceproof.evidence import EvidenceStore
from traceproof.orchestrator.store import OrchestrationStore

pytestmark = pytest.mark.integration

runner = CliRunner()
ENV = {"COLUMNS": "240", "NO_COLOR": "1"}
FULL_KINDS = {"screenshot", "dom_snapshot", "trace"}
SUMMARY_KINDS = {"network", "console"}


def _raw_result() -> dict:
    return {
        "case_id": "TC-CLI-01",
        "case_version": 1,
        "status": "completed",
        "error": None,
        "capture": {"screenshot": True, "dom": True, "network": True, "console": True, "trace": True},
    }


def _write_raw(directory: Path, tag: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "screenshot.png").write_bytes(f"\x89PNG-{tag}".encode())
    (directory / "dom.html").write_bytes(f"<html><body>{tag}</body></html>".encode())
    network = [
        {
            "seq": 1,
            "method": "GET",
            "url": f"https://demo.local/{tag}?token=abc123",
            "path": f"/{tag}",
            "resource_type": "fetch",
            "status": 200,
            "request": {"headers": {}, "body": None},
            "response": {
                "status": 200,
                "headers": {"Content-Type": "application/json"},
                "content_type": "application/json",
                "body": "{}",
                "body_bytes": 2,
            },
        }
    ]
    (directory / "network.json").write_text(json.dumps(network), encoding="utf-8")
    (directory / "console.json").write_text(
        json.dumps([{"seq": 1, "type": "log", "text": f"log-{tag}"}]), encoding="utf-8"
    )
    (directory / "trace.zip").write_bytes(f"PK-{tag}".encode())
    return directory


def _build_and_record(
    orch: OrchestrationStore,
    store: EvidenceStore,
    tmp_path: Path,
    *,
    tag: str,
    pack_id: str,
    task_id: str,
    captured_at: datetime,
):
    raw = _raw_result()
    raw_dir = _write_raw(tmp_path / f"raw-{tag}", tag)
    built = store.build_pack(raw, raw_dir, pack_id=pack_id, now=captured_at)
    orch.record_evidence_pack(
        built.pack,
        task_id=task_id,
        raw_result=raw,
        raw_result_hash=built.raw_result_hash,
        actor="test",
    )
    return built.pack


def _write_config(path: Path, *, db: Path, root: Path, hash_days: int) -> Path:
    path.write_text(
        "[storage]\n"
        f"db_path = {json.dumps(str(db))}\n"
        "[evidence]\n"
        f"root = {json.dumps(str(root))}\n"
        "full_retention_days = 30\n"
        "summary_retention_days = 180\n"
        f"hash_retention_days = {hash_days}\n",
        encoding="utf-8",
    )
    return path


def _invoke(config: Path, *args: str):
    return runner.invoke(cli.app, ["--config", str(config), *args], env=ENV)


def test_evidence_cleanup_cli_tiers_idempotent_and_audit_intact(tmp_path: Path) -> None:
    base = datetime.now(UTC).replace(microsecond=0)
    root = tmp_path / "evidence"
    db = tmp_path / "state.db"
    store = EvidenceStore(root, full_retention_days=30, summary_retention_days=180)
    orch = OrchestrationStore(db)
    try:
        created = orch.create_task(task_type="regression", env="demo", project_id="demo")
        task_id = created.task.id
        ancient = _build_and_record(
            orch,
            store,
            tmp_path,
            tag="ancient",
            pack_id="EP-261226-001",
            task_id=task_id,
            captured_at=base - timedelta(days=200),
        )
        old = _build_and_record(
            orch,
            store,
            tmp_path,
            tag="old",
            pack_id="EP-261226-002",
            task_id=task_id,
            captured_at=base - timedelta(days=40),
        )
        new = _build_and_record(
            orch,
            store,
            tmp_path,
            tag="new",
            pack_id="EP-261226-003",
            task_id=task_id,
            captured_at=base,
        )
        before = orch.verify_chains()
    finally:
        orch.close()
    assert before["ok"] is True

    ancient_full = {item.sha256 for item in ancient.items if item.kind.value in FULL_KINDS}
    ancient_summary = {item.sha256 for item in ancient.items if item.kind.value in SUMMARY_KINDS}
    old_full = {item.sha256 for item in old.items if item.kind.value in FULL_KINDS}
    old_summary = {item.sha256 for item in old.items if item.kind.value in SUMMARY_KINDS}
    new_all = {item.sha256 for item in new.items}
    expected_candidates = ancient_full | ancient_summary | old_full
    manifests = [content_hash(pack) for pack in (ancient, old, new)]
    assert len(expected_candidates) == 8
    config = _write_config(tmp_path / "config.toml", db=db, root=root, hash_days=7)

    # 1) dry-run：gc 与 cleanup 输出完全一致，列出 8 个候选但不删除
    dry_gc = _invoke(config, "evidence", "gc", "--dry-run", "--json")
    assert dry_gc.exit_code == 0, dry_gc.stdout + dry_gc.stderr
    dry_payload = json.loads(dry_gc.stdout)
    assert dry_payload["dry_run"] is True
    assert dry_payload["full_retention_days"] == 30
    assert dry_payload["summary_retention_days"] == 180
    assert dry_payload["hash_retention_days"] == 7
    assert dry_payload["hash_retention_long_term"] is True
    assert dry_payload["warnings"]
    assert dry_payload["expired_blobs"] == 8
    assert dry_payload["deleted_blobs"] == 0
    assert dry_payload["tiers"]["full"]["expired_blobs"] == 6
    assert dry_payload["tiers"]["full"]["deleted_blobs"] == 0
    assert dry_payload["tiers"]["summary"]["expired_blobs"] == 2
    assert dry_payload["tiers"]["summary"]["deleted_blobs"] == 0
    assert dry_payload["tiers"]["hash"]["deleted_blobs"] == 0
    assert dry_payload["tiers"]["hash"]["deletes_manifests"] is False
    assert dry_payload["tiers"]["hash"]["kept_manifests"] == 3
    assert {row["sha256"] for row in dry_payload["candidates"]} == expected_candidates
    assert all((root / sha).is_file() for sha in expected_candidates)
    assert all((root / manifest).is_file() for manifest in manifests)

    dry_cleanup = _invoke(config, "evidence", "cleanup", "--dry-run", "--json")
    assert dry_cleanup.exit_code == 0, dry_cleanup.stdout + dry_cleanup.stderr
    assert json.loads(dry_cleanup.stdout) == dry_payload

    # 2) 文本输出体现三层策略与候选分层
    text_dry = _invoke(config, "evidence", "cleanup", "--dry-run")
    assert text_dry.exit_code == 0, text_dry.stdout + text_dry.stderr
    for needle in ("full", "summary", "hash", "30", "180", "长期保留", "[full]", "[summary]"):
        assert needle in text_dry.stdout, text_dry.stdout
    assert "hash_retention_days=7" in text_dry.stderr

    # 3) 真正执行 gc：删除 8 个过期且无引用 blob，摘要与 manifest 保留
    applied = _invoke(config, "evidence", "gc", "--json")
    assert applied.exit_code == 0, applied.stdout + applied.stderr
    applied_payload = json.loads(applied.stdout)
    assert applied_payload["dry_run"] is False
    assert applied_payload["expired_blobs"] == 8
    assert applied_payload["deleted_blobs"] == 8
    assert applied_payload["freed_bytes"] == dry_payload["expired_bytes"]
    assert applied_payload["tiers"]["full"]["deleted_blobs"] == 6
    assert applied_payload["tiers"]["summary"]["deleted_blobs"] == 2
    for sha in ancient_full | ancient_summary | old_full:
        assert not (root / sha).exists()
    for sha in old_summary | new_all:
        assert (root / sha).is_file()
    for manifest in manifests:
        assert (root / manifest).is_file()

    # 4) cleanup 重放：幂等，不再删除任何内容
    replay = _invoke(config, "evidence", "cleanup", "--json")
    assert replay.exit_code == 0, replay.stdout + replay.stderr
    replay_payload = json.loads(replay.stdout)
    assert replay_payload["expired_blobs"] == 0
    assert replay_payload["deleted_blobs"] == 0
    assert replay_payload["candidates"] == []
    for manifest in manifests:
        assert (root / manifest).is_file()

    # 5) manifest 哈希仍可复算，未过期证据仍可完整校验
    check_store = EvidenceStore(root)
    for pack in (ancient, old, new):
        manifest = content_hash(pack)
        reloaded = check_store.load_pack(manifest)
        assert reloaded is not None
        assert content_hash(reloaded) == manifest
    assert check_store.verify_pack(new)["ok"] is True
    for sha in old_summary:
        assert hashlib.sha256((root / sha).read_bytes()).hexdigest() == sha

    # 6) 默认 hash_retention_days=0 路径：报告与文本明确长期保留且无警告
    zero_config = _write_config(tmp_path / "config-zero.toml", db=db, root=root, hash_days=0)
    zero_json = _invoke(zero_config, "evidence", "cleanup", "--dry-run", "--json")
    assert zero_json.exit_code == 0, zero_json.stdout + zero_json.stderr
    zero_payload = json.loads(zero_json.stdout)
    assert zero_payload["hash_retention_days"] == 0
    assert zero_payload["hash_retention_mode"] == "long_term"
    assert zero_payload["warnings"] == []
    assert zero_payload["tiers"]["hash"]["retention"] == "long_term"
    zero_text = _invoke(zero_config, "evidence", "cleanup", "--dry-run")
    assert zero_text.exit_code == 0, zero_text.stdout + zero_text.stderr
    assert "hash_retention_days=0" in zero_text.stdout

    # 7) 审计 / 事件哈希链与证据包记录不被清理命令改动
    orch = OrchestrationStore(db)
    try:
        after = orch.verify_chains()
        records = orch.list_evidence_pack_records()
    finally:
        orch.close()
    assert after["ok"] is True
    assert after["event"]["count"] == before["event"]["count"]
    assert after["event"]["head_hash"] == before["event"]["head_hash"]
    assert after["audit"]["count"] == before["audit"]["count"]
    assert after["audit"]["head_hash"] == before["audit"]["head_hash"]
    assert sorted(record["id"] for record in records) == sorted([ancient.id, old.id, new.id])
