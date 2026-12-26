"""G2-2 证据捕获与 Evidence Pack 单元测试（内容寻址 / 脱敏 / 截断 / 校验 / 分层保留）。"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from traceproof.core.contracts.base import content_hash
from traceproof.evidence import EvidenceStore, sanitize_console_entries, sanitize_network_entries

_NOW = datetime(2026, 12, 26, 8, 0, 0, tzinfo=UTC)

_SENSITIVE_NETWORK = [
    {
        "seq": 1,
        "method": "POST",
        "url": "https://demo.local/api/orders?token=abc123&a=1#frag",
        "path": "/api/orders",
        "resource_type": "fetch",
        "status": 201,
        "request": {
            "headers": {
                "Authorization": "Bearer secret-token",
                "Cookie": "sid=super-secret",
                "Content-Type": "application/json",
            },
            "body": '{"email":"buyer@demo.local","coupon":"CUT30"}',
        },
        "response": {
            "status": 201,
            "headers": {"Set-Cookie": "sid=super-secret", "Content-Type": "application/json"},
            "content_type": "application/json",
            "body": '{"order":{"id":"ORD-1","payable_amount":169.2}}',
            "body_bytes": 49,
        },
    }
]


def _raw_result(*, network: bool = True, console: bool = True) -> dict:
    return {
        "case_id": "TC-TEST-01",
        "case_version": 1,
        "status": "completed",
        "error": None,
        "capture": {
            "screenshot": True,
            "dom": True,
            "network": network,
            "console": console,
            "trace": True,
        },
    }


def _write_raw(
    directory: Path,
    *,
    screenshot: bytes = b"\x89PNG\r\n\x1a\nscreenshot-bytes",
    dom: bytes = b"<html><body>buyer@demo.local</body></html>",
    network_entries: list | None = None,
    console_entries: list | None = None,
    trace: bytes = b"PK\x03\x04trace-bytes",
    network: bool = True,
    console: bool = True,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "screenshot.png").write_bytes(screenshot)
    (directory / "dom.html").write_bytes(dom)
    (directory / "network.json").write_text(
        json.dumps(
            network_entries if network_entries is not None else _SENSITIVE_NETWORK, ensure_ascii=False
        ),
        encoding="utf-8",
    )
    (directory / "console.json").write_text(
        json.dumps(
            console_entries
            if console_entries is not None
            else [{"seq": 1, "type": "log", "text": "联系 buyer@demo.local 或 13800138000"}],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (directory / "trace.zip").write_bytes(trace)
    if not network:
        (directory / "network.json").unlink()
    if not console:
        (directory / "console.json").unlink()
    return directory


# ---------------------------------------------------------------- 内容寻址


def test_content_addressed_blob_store(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    sha, size = store.put_bytes(b"hello", "text/plain", created_at=_NOW)
    assert sha == hashlib.sha256(b"hello").hexdigest()
    assert size == 5
    assert store.get_bytes(sha) == b"hello"
    assert store.content_type_for(sha) == "text/plain"
    assert store.verify_blob(sha) is True
    assert store.verify_blob("0" * 64) is False

    # 相同内容幂等复用，不重复写
    again_sha, again_size = store.put_bytes(b"hello", "text/plain")
    assert (again_sha, again_size) == (sha, 5)

    # 非 sha 形式的输入直接拒绝
    with pytest.raises(ValueError):
        store.get_bytes("not-a-sha")
    assert store.get_bytes("f" * 64) is None
    assert store.metadata("f" * 64) is None


# ---------------------------------------------------------------- 证据包构建


def test_build_pack_complete_manifest_and_verify(tmp_path: Path) -> None:
    root = tmp_path / "evidence"
    store = EvidenceStore(root)
    raw = _raw_result()
    raw_dir = _write_raw(tmp_path / "raw")
    built = store.build_pack(raw, raw_dir, pack_id="EP-261226-001", attempt=1, now=_NOW)

    pack = built.pack
    assert pack.case_id == "TC-TEST-01"
    assert pack.attempt == 1
    assert pack.completeness == 1.0
    assert pack.missing_required == ()
    assert [item.kind.value for item in pack.items] == [
        "screenshot",
        "dom_snapshot",
        "network",
        "console",
        "trace",
    ]
    assert [item.key for item in pack.items] == ["e1", "e2", "e3", "e4", "e5"]
    assert pack.items[4].required is False
    assert built.manifest_hash == content_hash(pack)

    # manifest 与 raw_result 均内容寻址可复算
    assert store.get_bytes(built.manifest_hash) is not None
    assert store.get_bytes(built.raw_result_hash) is not None
    reloaded = store.load_pack(built.manifest_hash)
    assert reloaded == pack
    assert store.load_pack("0" * 64) is None

    verification = store.verify_pack(pack)
    assert verification["ok"] is True, verification["problems"]
    assert verification["manifest_hash"] == built.manifest_hash
    assert verification["items"] == 5


def test_sanitized_network_blob_has_no_sensitive_headers_or_raw_secrets(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    raw = _raw_result()
    raw_dir = _write_raw(tmp_path / "raw")
    built = store.build_pack(raw, raw_dir, pack_id="EP-261226-002", now=_NOW)

    network_item = next(item for item in built.pack.items if item.kind.value == "network")
    assert network_item.redacted is True
    network_text = store.get_bytes(network_item.sha256).decode("utf-8")
    lowered = network_text.lower()
    for forbidden in ("authorization", "cookie", "set-cookie", "secret-token", "super-secret", "abc123"):
        assert forbidden not in lowered, forbidden
    entries = json.loads(network_text)
    assert set(entries[0]["request"]["headers"]) == {"Content-Type"}
    assert set(entries[0]["response"]["headers"]) == {"Content-Type"}
    assert "#frag" not in entries[0]["url"]
    assert "token=%2A%2A%2A" in entries[0]["url"]
    assert "buyer@demo.local" not in network_text

    dom_item = next(item for item in built.pack.items if item.kind.value == "dom_snapshot")
    assert dom_item.redacted is True
    dom_text = store.get_bytes(dom_item.sha256).decode("utf-8")
    assert "buyer@demo.local" not in dom_text
    assert "<email>" in dom_text

    console_item = next(item for item in built.pack.items if item.kind.value == "console")
    console_text = store.get_bytes(console_item.sha256).decode("utf-8")
    assert "buyer@demo.local" not in console_text
    assert "13800138000" not in console_text
    assert "<email>" in console_text and "<phone>" in console_text


def test_missing_network_capture_lowers_completeness(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence")
    raw = _raw_result(network=False)
    raw_dir = _write_raw(tmp_path / "raw", network=False)
    built = store.build_pack(raw, raw_dir, pack_id="EP-261226-003", now=_NOW)
    pack = built.pack
    assert pack.completeness == 0.75
    assert pack.missing_required == ("Network 抓包",)
    assert "network" not in [item.kind.value for item in pack.items]
    assert len(pack.items) == 4
    # completeness < 1 且说明缺项，契约校验通过
    assert store.verify_pack(pack)["ok"] is True


def test_truncated_response_body_marks_item_and_missing_required(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "evidence", body_max_bytes=64)
    big_body = json.dumps({"order": {"payload": "x" * 500}})
    entries = [
        {
            "seq": 1,
            "method": "POST",
            "url": "https://demo.local/api/orders",
            "path": "/api/orders",
            "status": 201,
            "request": {"headers": {}, "body": None},
            "response": {
                "status": 201,
                "headers": {"Content-Type": "application/json"},
                "content_type": "application/json",
                "body": big_body,
                "body_bytes": len(big_body.encode("utf-8")),
            },
        }
    ]
    raw = _raw_result()
    raw_dir = _write_raw(tmp_path / "raw", network_entries=entries)
    built = store.build_pack(raw, raw_dir, pack_id="EP-261226-004", now=_NOW)
    pack = built.pack
    network_item = next(item for item in pack.items if item.kind.value == "network")
    assert network_item.truncated is True
    assert pack.completeness == 0.75
    assert any("截断" in label for label in pack.missing_required)
    blob = json.loads(store.get_bytes(network_item.sha256).decode("utf-8"))
    assert blob[0]["response"]["truncated"] is True
    assert blob[0]["response"]["body_bytes"] == len(big_body.encode("utf-8"))
    assert len(blob[0]["response"]["body"].encode("utf-8")) <= 64
    assert store.verify_pack(pack)["ok"] is True


def test_verify_pack_detects_tampered_blob(tmp_path: Path) -> None:
    root = tmp_path / "evidence"
    store = EvidenceStore(root)
    raw = _raw_result()
    raw_dir = _write_raw(tmp_path / "raw")
    built = store.build_pack(raw, raw_dir, pack_id="EP-261226-005", now=_NOW)
    shot = next(item for item in built.pack.items if item.kind.value == "screenshot")
    (root / shot.sha256).write_bytes(b"tampered")

    verification = store.verify_pack(built.pack)
    assert verification["ok"] is False
    assert any("sha256 复算不一致" in problem for problem in verification["problems"])
    assert store.load_pack(built.manifest_hash) == built.pack


# ---------------------------------------------------------------- 分层保留


def test_retention_keeps_manifest_and_summary_evidence(tmp_path: Path) -> None:
    root = tmp_path / "evidence"
    store = EvidenceStore(root, full_retention_days=30, summary_retention_days=180)
    old_time = _NOW - timedelta(days=40)

    old_raw = _raw_result()
    old_dir = _write_raw(
        tmp_path / "old",
        screenshot=b"\x89PNGold",
        dom=b"<html>old</html>",
        trace=b"PKold",
    )
    old_pack = store.build_pack(old_raw, old_dir, pack_id="EP-261226-010", now=old_time).pack

    new_raw = _raw_result()
    new_dir = _write_raw(
        tmp_path / "new",
        screenshot=b"\x89PNGnew",
        dom=b"<html>new</html>",
        trace=b"PKnew",
    )
    new_pack = store.build_pack(new_raw, new_dir, pack_id="EP-261226-011", now=_NOW).pack

    networks = [item for item in old_pack.items if item.kind.value == "network"]
    assert networks
    network_sha = networks[0].sha256
    old_manifests = {content_hash(old_pack), content_hash(new_pack)}

    dry = store.apply_retention([old_pack, new_pack], now=_NOW, dry_run=True)
    assert dry["dry_run"] is True
    assert dry["expired_blobs"] == 3  # screenshot / dom_snapshot / trace
    assert dry["deleted_blobs"] == 0
    assert all((root / item["sha256"]).is_file() for item in dry["candidates"])

    applied = store.apply_retention([old_pack, new_pack], now=_NOW)
    assert applied["deleted_blobs"] == 3
    assert applied["freed_bytes"] > 0
    for item in applied["candidates"]:
        assert not (root / item["sha256"]).exists()
    # 摘要类证据（Network / Console）保留，manifest blob 永不删
    assert (root / network_sha).is_file()
    assert all((root / sha).is_file() for sha in old_manifests)
    assert store.load_pack(content_hash(old_pack)) is not None
    # 新证据包完整保留
    assert store.verify_pack(new_pack)["ok"] is True


def test_sanitize_functions_handle_bad_shapes() -> None:
    entries, redacted, truncated = sanitize_network_entries("not-a-list", body_max_bytes=1024)
    assert entries == [] and redacted is True and truncated is False
    console, console_redacted = sanitize_console_entries({"bad": 1})
    assert console == [] and console_redacted is True
