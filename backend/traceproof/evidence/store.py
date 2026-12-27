"""Evidence Pack 内容寻址存储、manifest 构建与分层保留（G2-2）。

- 所有证据（截图 / DOM / Network / Console / trace）与 EvidencePack manifest 均以
  `sha256` 内容寻址存放在 `data/evidence/<sha256>`（`<root>/meta/<sha>.json` 存 content_type 等元数据）；
- manifest 的 sha256 即 `content_hash(EvidencePack)`，同时是 `Verdict.evidence_hash` 的取值；
  只要重读 manifest 重新计算即可校验「证据包 sha256 可复算」；
- 分层保留（ADR-24）：全量证据（截图 / DOM / trace）保留 30 天，摘要（Network / Console）180 天，
  manifest / 哈希长期保留（manifest blob 永不删除）。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from traceproof.core.contracts.base import canonical_json, content_hash
from traceproof.core.contracts.enums import EvidenceKind
from traceproof.core.contracts.evidence import EvidenceItem, EvidencePack
from traceproof.evidence.capture import (
    CONTENT_TYPE_BY_KIND,
    FILE_BY_KIND,
    KIND_LABELS,
    OPTIONAL_KINDS,
    REQUIRED_KINDS,
    compute_completeness,
    sanitize_console_entries,
    sanitize_network_entries,
)
from traceproof.evidence.retention import (
    DEFAULT_FULL_RETENTION_DAYS,
    DEFAULT_HASH_RETENTION_DAYS,
    DEFAULT_SUMMARY_RETENTION_DAYS,
    FULL_TIER,
    HASH_TIER,
    SUMMARY_TIER,
    RetentionPolicy,
    build_retention_plan,
)
from traceproof_runner.redact import redact_text

DEFAULT_BODY_MAX_BYTES = 256 * 1024
_SHA256_LEN = 64


class EvidenceBuildError(ValueError):
    """原始证据不完整 / 不可解析，无法构建 EvidencePack。"""


@dataclass(frozen=True)
class BuiltEvidence:
    """一次证据包构建结果：契约模型 + manifest 哈希（= 证据包 sha256）+ raw_result 哈希。"""

    pack: EvidencePack
    manifest_hash: str
    raw_result_hash: str


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _validate_sha(sha: str) -> str:
    if not isinstance(sha, str) or len(sha) != _SHA256_LEN:
        raise ValueError(f"sha256 必须是 64 位十六进制：{sha!r}")
    try:
        int(sha, 16)
    except ValueError as exc:
        raise ValueError(f"sha256 必须是 64 位十六进制：{sha!r}") from exc
    return sha.lower()


class EvidenceStore:
    """本地内容寻址证据库。"""

    def __init__(
        self,
        root: str | Path,
        *,
        body_max_bytes: int = DEFAULT_BODY_MAX_BYTES,
        full_retention_days: int = DEFAULT_FULL_RETENTION_DAYS,
        summary_retention_days: int = DEFAULT_SUMMARY_RETENTION_DAYS,
        hash_retention_days: int = DEFAULT_HASH_RETENTION_DAYS,
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self.meta_root = self.root / "meta"
        self.body_max_bytes = max(1, int(body_max_bytes))
        self.retention_policy = RetentionPolicy(
            full_retention_days=full_retention_days,
            summary_retention_days=summary_retention_days,
            hash_retention_days=hash_retention_days,
        )
        self.full_retention_days = self.retention_policy.full_retention_days
        self.summary_retention_days = self.retention_policy.summary_retention_days
        self.hash_retention_days = self.retention_policy.hash_retention_days
        self.root.mkdir(parents=True, exist_ok=True)
        self.meta_root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ 内容寻址 blob

    def blob_path(self, sha: str) -> Path:
        return self.root / _validate_sha(sha)

    def put_bytes(
        self,
        data: bytes,
        content_type: str = "application/octet-stream",
        *,
        created_at: datetime | None = None,
    ) -> tuple[str, int]:
        """写入内容寻址 blob（已存在则幂等复用），返回 `(sha256, size_bytes)`。"""
        sha = hashlib.sha256(data).hexdigest()
        path = self.root / sha
        if not path.is_file():
            fd, tmp_name = tempfile.mkstemp(prefix=f".tmp-{uuid.uuid4().hex[:8]}-", dir=self.root)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                os.replace(tmp_name, path)
            finally:
                with contextlib.suppress(OSError):
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
        meta_path = self.meta_root / f"{sha}.json"
        if not meta_path.is_file():
            meta = {
                "sha256": sha,
                "size_bytes": len(data),
                "content_type": content_type,
                "created_at": (created_at or _utcnow()).astimezone(UTC).isoformat().replace("+00:00", "Z"),
            }
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        return sha, len(data)

    def put_canonical_json(self, value: Any, *, created_at: datetime | None = None) -> tuple[str, int]:
        """以确定性 JSON 编码写入 content_type=application/json 的 blob，sha 即语义哈希。"""
        return self.put_bytes(
            canonical_json(value).encode("utf-8"), "application/json", created_at=created_at
        )

    def get_bytes(self, sha: str) -> bytes | None:
        path = self.blob_path(sha)
        if not path.is_file():
            return None
        return path.read_bytes()

    def metadata(self, sha: str) -> dict[str, Any] | None:
        meta_path = self.meta_root / f"{_validate_sha(sha)}.json"
        if not meta_path.is_file():
            return None
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def content_type_for(self, sha: str) -> str:
        meta = self.metadata(sha)
        if meta and isinstance(meta.get("content_type"), str):
            return str(meta["content_type"])
        return "application/octet-stream"

    def verify_blob(self, sha: str) -> bool:
        data = self.get_bytes(sha)
        if data is None:
            return False
        return hashlib.sha256(data).hexdigest() == sha.lower()

    # ------------------------------------------------------------ Evidence Pack

    def build_pack(
        self,
        raw_result: dict[str, Any],
        raw_dir: str | Path,
        *,
        pack_id: str,
        attempt: int = 1,
        run_id: str | None = None,
        now: datetime | None = None,
    ) -> BuiltEvidence:
        """从 Runner 原始输出构建 EvidencePack（归一化 + 脱敏 + 上限 + completeness）并入库。"""
        raw_path = Path(raw_dir)
        captured_at = (now or _utcnow()).astimezone(UTC)
        capture = raw_result.get("capture") if isinstance(raw_result.get("capture"), dict) else {}
        items: list[EvidenceItem] = []
        missing_required: list[str] = []
        present: dict[EvidenceKind, bool] = {}
        truncated_required: set[EvidenceKind] = set()
        item_seq = 0

        def add_item(
            kind: EvidenceKind,
            data: bytes,
            *,
            required: bool,
            truncated: bool = False,
            redacted: bool = False,
            label: str | None = None,
        ) -> None:
            nonlocal item_seq
            item_seq += 1
            content_type = CONTENT_TYPE_BY_KIND.get(kind, "application/octet-stream")
            sha, size = self.put_bytes(data, content_type, created_at=captured_at)
            items.append(
                EvidenceItem(
                    key=f"e{item_seq}",
                    kind=kind,
                    sha256=sha,
                    size_bytes=size,
                    content_type=content_type,
                    required=required,
                    truncated=truncated,
                    redacted=redacted,
                    step_key=None,
                    label=label or KIND_LABELS.get(kind),
                )
            )

        for kind in (*REQUIRED_KINDS, *OPTIONAL_KINDS):
            required = kind in REQUIRED_KINDS
            raw_key = {
                EvidenceKind.SCREENSHOT: "screenshot",
                EvidenceKind.DOM_SNAPSHOT: "dom",
                EvidenceKind.NETWORK: "network",
                EvidenceKind.CONSOLE: "console",
                EvidenceKind.TRACE: "trace",
            }.get(kind, kind.value)
            capture_enabled = bool(capture.get(raw_key, kind in REQUIRED_KINDS or kind is EvidenceKind.TRACE))
            file_path = raw_path / FILE_BY_KIND.get(kind, "")
            if kind is EvidenceKind.NETWORK:
                if not capture_enabled or not file_path.is_file():
                    present[EvidenceKind.NETWORK] = False
                    if required:
                        missing_required.append(KIND_LABELS[kind])
                    continue
                try:
                    raw_entries = json.loads(file_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise EvidenceBuildError(f"Network 抓包不可解析：{exc}") from exc
                entries, redacted, truncated = sanitize_network_entries(
                    raw_entries, body_max_bytes=self.body_max_bytes
                )
                present[kind] = True
                if truncated:
                    truncated_required.add(kind)
                    missing_required.append(f"{KIND_LABELS[kind]}（响应体超过上限已截断）")
                add_item(
                    kind,
                    canonical_json(entries).encode("utf-8"),
                    required=True,
                    truncated=truncated,
                    redacted=redacted,
                    label=f"{KIND_LABELS[kind]}（{len(entries)} 条）",
                )
                continue
            if kind is EvidenceKind.CONSOLE:
                if not capture_enabled or not file_path.is_file():
                    present[EvidenceKind.CONSOLE] = False
                    if required:
                        missing_required.append(KIND_LABELS[kind])
                    continue
                try:
                    raw_console = json.loads(file_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise EvidenceBuildError(f"Console 日志不可解析：{exc}") from exc
                entries, redacted = sanitize_console_entries(raw_console)
                present[kind] = True
                add_item(
                    kind,
                    canonical_json(entries).encode("utf-8"),
                    required=True,
                    redacted=redacted,
                    label=f"{KIND_LABELS[kind]}（{len(entries)} 条）",
                )
                continue
            if not file_path.is_file():
                present[kind] = False
                if required:
                    missing_required.append(KIND_LABELS[kind])
                continue
            try:
                data = file_path.read_bytes()
            except OSError:
                if required:
                    present[kind] = False
                    missing_required.append(KIND_LABELS[kind])
                continue
            present[kind] = True
            if not required:
                add_item(kind, data, required=False)
                continue
            redacted = False
            if kind is EvidenceKind.DOM_SNAPSHOT:
                # DOM 中也可能带一次性令牌：做一层文本脱敏后重新寻址
                try:
                    text = data.decode("utf-8", "replace")
                except Exception:  # noqa: BLE001
                    text = ""
                masked, changed = redact_text(text)
                if changed and masked is not None:
                    data = masked.encode("utf-8")
                    redacted = True
            add_item(kind, data, required=True, redacted=redacted)

        completeness = compute_completeness(present, truncated_required)
        if completeness >= 1.0 and (missing_required or truncated_required):
            raise EvidenceBuildError("内部一致性错误：存在缺项 / 截断但 completeness=1")
        pack = EvidencePack(
            id=pack_id,
            run_id=run_id,
            case_id=str(raw_result["case_id"]),
            case_version=int(raw_result.get("case_version", 1)),
            attempt=max(1, int(attempt)),
            items=tuple(items),
            missing_required=tuple(missing_required),
            completeness=completeness,
            captured_at=captured_at,
        )
        manifest_hash = content_hash(pack)
        stored_hash, _ = self.put_canonical_json(pack.model_dump(mode="json"), created_at=captured_at)
        if stored_hash != manifest_hash:
            raise EvidenceBuildError("manifest 存储哈希与 content_hash 不一致")
        raw_result_hash, _ = self.put_canonical_json(raw_result, created_at=captured_at)
        return BuiltEvidence(pack=pack, manifest_hash=manifest_hash, raw_result_hash=raw_result_hash)

    def load_pack(self, manifest_hash: str) -> EvidencePack | None:
        """按 manifest 哈希重读并校验 EvidencePack（sha256 可复算）。"""
        data = self.get_bytes(manifest_hash)
        if data is None:
            return None
        try:
            pack = EvidencePack.model_validate_json(data.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return None
        if content_hash(pack) != manifest_hash.lower():
            return None
        return pack

    def verify_pack(self, pack: EvidencePack) -> dict[str, Any]:
        """校验 manifest 哈希与每个证据项 blob 的 sha256 / size 是否可复算。"""
        manifest_hash = content_hash(pack)
        problems: list[str] = []
        manifest_blob = self.get_bytes(manifest_hash)
        if manifest_blob is None:
            problems.append(f"manifest blob 缺失：{manifest_hash}")
        else:
            try:
                reloaded = EvidencePack.model_validate_json(manifest_blob.decode("utf-8"))
                if content_hash(reloaded) != manifest_hash:
                    problems.append("manifest 重算哈希与存储键不一致")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"manifest 无法解析：{exc}")
        for item in pack.items:
            blob = self.get_bytes(item.sha256)
            if blob is None:
                problems.append(f"证据项 {item.key}（{item.kind.value}）blob 缺失：{item.sha256}")
                continue
            if hashlib.sha256(blob).hexdigest() != item.sha256:
                problems.append(f"证据项 {item.key}（{item.kind.value}）sha256 复算不一致")
            if len(blob) != item.size_bytes:
                problems.append(
                    f"证据项 {item.key}（{item.kind.value}）大小不符：{len(blob)} != {item.size_bytes}"
                )
        return {
            "ok": not problems,
            "pack_id": pack.id,
            "manifest_hash": manifest_hash,
            "completeness": pack.completeness,
            "items": len(pack.items),
            "problems": problems,
        }

    # ------------------------------------------------------------ 分层保留 / 清理

    def retention_days_for(self, kind: EvidenceKind) -> int:
        return self.retention_policy.retention_days_for(kind)

    def apply_retention(
        self, packs: list[EvidencePack], *, now: datetime | None = None, dry_run: bool = False
    ) -> dict[str, Any]:
        """按分层保留清理过期证据 blob；manifest 永不删除；仍被有效证据包引用的 blob 不删。"""
        policy = self.retention_policy
        plan = build_retention_plan(policy, packs, now=now)
        tiers: dict[str, dict[str, Any]] = {
            FULL_TIER: {
                "retention_days": policy.full_retention_days,
                "expired_blobs": 0,
                "expired_bytes": 0,
                "deleted_blobs": 0,
                "freed_bytes": 0,
            },
            SUMMARY_TIER: {
                "retention_days": policy.summary_retention_days,
                "expired_blobs": 0,
                "expired_bytes": 0,
                "deleted_blobs": 0,
                "freed_bytes": 0,
            },
            HASH_TIER: {
                "retention_days": policy.hash_retention_days,
                "retention": policy.hash_retention_mode,
                "deletes_manifests": False,
                "deleted_blobs": 0,
                "kept_manifests": len(plan.manifest_hashes),
            },
        }
        deleted = 0
        freed = 0
        candidate_rows: list[dict[str, Any]] = []
        for sha in sorted(plan.deletable):
            path = self.root / sha
            if not path.is_file():
                continue
            try:
                blob_size = path.stat().st_size
            except OSError:
                continue
            tier = plan.candidate_tiers.get(sha, SUMMARY_TIER)
            candidate_rows.append({"sha256": sha, "size_bytes": blob_size, "tier": tier})
            stats = tiers[tier]
            stats["expired_blobs"] += 1
            stats["expired_bytes"] += blob_size
            if dry_run:
                continue
            try:
                path.unlink()
            except OSError:
                continue
            deleted += 1
            freed += blob_size
            stats["deleted_blobs"] += 1
            stats["freed_bytes"] += blob_size
        return {
            "root": str(self.root),
            "dry_run": bool(dry_run),
            "packs_scanned": len(packs),
            **policy.report_fields(),
            "expired_items": plan.expired_items,
            "unexpired_items": plan.unexpired_items,
            "expired_blobs": len(candidate_rows),
            "expired_bytes": sum(item["size_bytes"] for item in candidate_rows),
            "deleted_blobs": deleted,
            "freed_bytes": freed,
            "kept_blobs": len(plan.keep),
            "kept_manifests": len(plan.manifest_hashes),
            "candidates": candidate_rows,
            "tiers": tiers,
        }


__all__ = [
    "DEFAULT_BODY_MAX_BYTES",
    "DEFAULT_FULL_RETENTION_DAYS",
    "DEFAULT_HASH_RETENTION_DAYS",
    "DEFAULT_SUMMARY_RETENTION_DAYS",
    "BuiltEvidence",
    "EvidenceBuildError",
    "EvidenceStore",
]
