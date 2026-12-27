"""G5-0 证据分层保留策略与清理（full 30d / summary 180d / hash 长期）单元测试。"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.enums import EvidenceKind
from traceproof.core.contracts.evidence import EvidencePack
from traceproof.evidence import EvidenceStore
from traceproof.evidence.retention import (
    DEFAULT_FULL_RETENTION_DAYS,
    DEFAULT_HASH_RETENTION_DAYS,
    DEFAULT_SUMMARY_RETENTION_DAYS,
    RetentionPolicy,
)

_NOW = datetime(2026, 12, 26, 8, 0, 0, tzinfo=UTC)
FULL_KINDS = {EvidenceKind.SCREENSHOT, EvidenceKind.DOM_SNAPSHOT, EvidenceKind.TRACE}
SUMMARY_KINDS = {EvidenceKind.NETWORK, EvidenceKind.CONSOLE}


def _raw_result() -> dict:
    return {
        "case_id": "TC-RET-01",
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


def _build(store: EvidenceStore, tmp_path: Path, tag: str, *, captured_at: datetime) -> EvidencePack:
    raw = _raw_result()
    raw_dir = _write_raw(tmp_path / f"raw-{tag}", tag)
    suffix = int(hashlib.sha256(f"{tag}:{captured_at.isoformat()}".encode()).hexdigest()[:6], 16) % 1000
    built = store.build_pack(raw, raw_dir, pack_id=f"EP-261226-{suffix:03d}", now=captured_at)
    return built.pack


def _shas(pack: EvidencePack, kinds: set[EvidenceKind]) -> set[str]:
    return {item.sha256 for item in pack.items if item.kind in kinds}


def _candidate_shas(result: dict) -> set[str]:
    return {item["sha256"] for item in result["candidates"]}


def test_policy_defaults_tier_classification_and_from_config() -> None:
    policy = RetentionPolicy()
    assert policy.full_retention_days == DEFAULT_FULL_RETENTION_DAYS == 30
    assert policy.summary_retention_days == DEFAULT_SUMMARY_RETENTION_DAYS == 180
    assert policy.hash_retention_days == DEFAULT_HASH_RETENTION_DAYS == 0
    assert policy.hash_retention_long_term is True
    assert policy.hash_retention_mode == "long_term"
    assert policy.warnings() == ()
    for kind in FULL_KINDS:
        assert policy.tier_for(kind) == "full"
        assert policy.retention_days_for(kind) == 30
    for kind in SUMMARY_KINDS:
        assert policy.tier_for(kind) == "summary"
        assert policy.retention_days_for(kind) == 180
    assert policy.tier_for(EvidenceKind.VIDEO) == "full"
    assert policy.tier_for(EvidenceKind.LOG) == "summary"
    report = policy.report_fields()
    assert report["full_retention_days"] == 30
    assert report["summary_retention_days"] == 180
    assert report["hash_retention_days"] == 0
    assert report["hash_retention_long_term"] is True
    assert report["hash_retention_mode"] == "long_term"
    assert report["warnings"] == []

    cfg = SimpleNamespace(full_retention_days=14, summary_retention_days=90, hash_retention_days=0)
    assert RetentionPolicy.from_config(cfg) == RetentionPolicy(
        full_retention_days=14, summary_retention_days=90, hash_retention_days=0
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"full_retention_days": 0},
        {"summary_retention_days": 0},
        {"full_retention_days": -1},
        {"summary_retention_days": -180},
        {"hash_retention_days": -1},
        {"full_retention_days": 100, "summary_retention_days": 99},
        {"full_retention_days": "30"},
        {"full_retention_days": True},
        {"summary_retention_days": 30.0},
        {"hash_retention_days": None},
    ],
)
def test_policy_rejects_invalid_parameters(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        RetentionPolicy(**kwargs)


def test_store_rejects_invalid_retention_settings(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        EvidenceStore(tmp_path / "e1", full_retention_days=0)
    with pytest.raises(ValueError):
        EvidenceStore(tmp_path / "e2", full_retention_days=100, summary_retention_days=50)
    with pytest.raises(ValueError):
        EvidenceStore(tmp_path / "e3", hash_retention_days=-1)


def test_positive_hash_retention_is_reported_but_never_deletes_manifests(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence", hash_retention_days=7)
    assert store.hash_retention_days == 7
    old = _build(store, tmp_path, "old", captured_at=_NOW - timedelta(days=400))
    result = store.apply_retention([old], now=_NOW)

    assert result["hash_retention_days"] == 7
    assert result["hash_retention_long_term"] is True
    assert result["hash_retention_mode"] == "long_term_requested_positive"
    assert result["warnings"]
    assert "hash_retention_days=7" in result["warnings"][0]
    assert result["tiers"]["hash"]["deleted_blobs"] == 0
    assert result["tiers"]["hash"]["deletes_manifests"] is False
    assert result["deleted_blobs"] == len(old.items)
    manifest = content_hash(old)
    assert (store.root / manifest).is_file()
    assert store.load_pack(manifest) == old


def test_apply_retention_rejects_naive_now(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    with pytest.raises(ValueError, match="时区"):
        store.apply_retention([], now=datetime(2026, 1, 1))


def test_apply_retention_with_no_packs(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    result = store.apply_retention([])
    assert result["packs_scanned"] == 0
    assert result["expired_blobs"] == 0
    assert result["deleted_blobs"] == 0
    assert result["candidates"] == []
    assert result["kept_manifests"] == 0


def test_full_tier_boundary_29_days_kept_30_days_expired(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    old = _build(store, tmp_path, "old", captured_at=_NOW - timedelta(days=30))
    young = _build(store, tmp_path, "young", captured_at=_NOW - timedelta(days=29))

    result = store.apply_retention([old, young], now=_NOW)

    old_full = _shas(old, FULL_KINDS)
    old_summary = _shas(old, SUMMARY_KINDS)
    young_full = _shas(young, FULL_KINDS)
    assert _candidate_shas(result) == old_full
    assert result["expired_blobs"] == 3
    assert result["deleted_blobs"] == 3
    for sha in old_full:
        assert not (store.root / sha).exists()
    for sha in young_full | old_summary:
        assert (store.root / sha).is_file()
    for pack in (old, young):
        manifest = content_hash(pack)
        assert (store.root / manifest).is_file()
        reloaded = store.load_pack(manifest)
        assert reloaded is not None
        assert content_hash(reloaded) == manifest


def test_summary_tier_boundary_179_days_kept_180_days_expired(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    old = _build(store, tmp_path, "old", captured_at=_NOW - timedelta(days=180))
    mid = _build(store, tmp_path, "mid", captured_at=_NOW - timedelta(days=179))

    result = store.apply_retention([old, mid], now=_NOW)

    old_all = _shas(old, FULL_KINDS | SUMMARY_KINDS)
    mid_full = _shas(mid, FULL_KINDS)
    mid_summary = _shas(mid, SUMMARY_KINDS)
    assert _candidate_shas(result) == old_all | mid_full
    assert result["expired_blobs"] == 8
    assert result["deleted_blobs"] == 8
    for sha in old_all | mid_full:
        assert not (store.root / sha).exists()
    for sha in mid_summary:
        assert (store.root / sha).is_file()
    for pack in (old, mid):
        manifest = content_hash(pack)
        assert (store.root / manifest).is_file()
        assert store.load_pack(manifest) == pack


def test_expired_blob_shared_with_unexpired_pack_is_kept(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    old = _build(store, tmp_path, "shared", captured_at=_NOW - timedelta(days=40))
    new = _build(store, tmp_path, "shared", captured_at=_NOW - timedelta(days=1))
    shared = {item.sha256 for item in old.items}
    assert shared == {item.sha256 for item in new.items}

    result = store.apply_retention([old, new], now=_NOW)

    assert result["deleted_blobs"] == 0
    assert result["expired_blobs"] == 0
    assert result["candidates"] == []
    # 旧包 full 项逻辑上已过期，但因仍被未过期的新包引用而保留
    assert result["expired_items"] == 3
    assert result["unexpired_items"] == 7
    for sha in shared:
        assert (store.root / sha).is_file()
    assert store.verify_pack(new)["ok"] is True


def test_expired_unreferenced_deleted_missing_tolerated_and_idempotent(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    old = _build(store, tmp_path, "old", captured_at=_NOW - timedelta(days=40))
    full = sorted(_shas(old, FULL_KINDS))
    summary = _shas(old, SUMMARY_KINDS)
    missing_sha = full[0]
    (store.root / missing_sha).unlink()

    first = store.apply_retention([old], now=_NOW)
    assert first["expired_blobs"] == 2
    assert first["deleted_blobs"] == 2
    assert _candidate_shas(first) == set(full[1:])

    second = store.apply_retention([old], now=_NOW)
    assert second["expired_blobs"] == 0
    assert second["deleted_blobs"] == 0
    assert second["candidates"] == []

    for sha in summary:
        assert (store.root / sha).is_file()
    manifest = content_hash(old)
    assert (store.root / manifest).is_file()
    assert store.load_pack(manifest) == old


def test_dry_run_lists_candidates_without_deleting_and_repeat_is_idempotent(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    old = _build(store, tmp_path, "old", captured_at=_NOW - timedelta(days=200))
    item_shas = {item.sha256 for item in old.items}

    dry = store.apply_retention([old], now=_NOW, dry_run=True)
    assert dry["dry_run"] is True
    assert dry["expired_blobs"] == 5
    assert dry["deleted_blobs"] == 0
    assert dry["freed_bytes"] == 0
    assert dry["expired_bytes"] > 0
    assert _candidate_shas(dry) == item_shas
    for sha in item_shas:
        assert (store.root / sha).is_file()

    applied = store.apply_retention([old], now=_NOW)
    assert applied["dry_run"] is False
    assert applied["expired_blobs"] == 5
    assert applied["deleted_blobs"] == 5
    assert applied["freed_bytes"] == dry["expired_bytes"]
    for sha in item_shas:
        assert not (store.root / sha).exists()
    assert (store.root / content_hash(old)).is_file()

    again = store.apply_retention([old], now=_NOW)
    assert again["expired_blobs"] == 0
    assert again["deleted_blobs"] == 0
    assert again["candidates"] == []


def test_report_fields_tiers_and_candidate_tier_labels(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    old = _build(store, tmp_path, "old", captured_at=_NOW - timedelta(days=40))

    result = store.apply_retention([old], now=_NOW, dry_run=True)

    assert result["full_retention_days"] == 30
    assert result["summary_retention_days"] == 180
    assert result["hash_retention_days"] == 0
    assert result["hash_retention_long_term"] is True
    assert result["warnings"] == []
    assert result["tiers"]["full"]["retention_days"] == 30
    assert result["tiers"]["summary"]["retention_days"] == 180
    assert result["tiers"]["hash"]["retention_days"] == 0
    assert result["tiers"]["hash"]["deletes_manifests"] is False
    assert result["tiers"]["full"]["expired_blobs"] == 3
    assert result["tiers"]["summary"]["expired_blobs"] == 0
    assert result["tiers"]["full"]["deleted_blobs"] == 0
    assert result["tiers"]["hash"]["kept_manifests"] == 1
    assert result["kept_manifests"] == 1
    assert result["expired_items"] == 3
    assert result["unexpired_items"] == 2
    assert all(item["tier"] == "full" for item in result["candidates"])
