"""G5-0 证据分层保留策略与清理规划（full 30d / summary 180d / hash 长期保留）。

- 全量证据（截图 / DOM / trace / video）保留 `full_retention_days` 天（默认 30）；
- 摘要证据（Network / Console / DB / log）保留 `summary_retention_days` 天（默认 180）；
- manifest / 哈希与审计链长期保留：`hash_retention_days=0`（不清理）。manifest blob 永不删除；
  即使配置了正数 `hash_retention_days`，清理也只记录并给出警告，不删除 manifest，因为在无法确认
  审计 / Verdict 引用的情况下删除 manifest 会破坏哈希可校验性与审计链；
- 清理只删除「已过期且不再被任何未过期证据包引用」的内容寻址 blob；
- 判定边界为 `age_days >= retention_days`（即满 30 天清理 full，满 180 天清理 summary）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.enums import EvidenceKind
from traceproof.core.contracts.evidence import EvidencePack
from traceproof.evidence.capture import FULL_RETENTION_KINDS, SUMMARY_RETENTION_KINDS

DEFAULT_FULL_RETENTION_DAYS = 30
DEFAULT_SUMMARY_RETENTION_DAYS = 180
DEFAULT_HASH_RETENTION_DAYS = 0

FULL_TIER = "full"
SUMMARY_TIER = "summary"
HASH_TIER = "hash"


def _validate_days(name: str, value: object, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数，收到 {value!r}")
    if value < minimum:
        raise ValueError(f"{name} 不能小于 {minimum}，收到 {value}")
    return value


@dataclass(frozen=True)
class RetentionPolicy:
    """分层保留参数（不可变；构造时校验）。"""

    full_retention_days: int = DEFAULT_FULL_RETENTION_DAYS
    summary_retention_days: int = DEFAULT_SUMMARY_RETENTION_DAYS
    hash_retention_days: int = DEFAULT_HASH_RETENTION_DAYS

    def __post_init__(self) -> None:
        _validate_days("full_retention_days", self.full_retention_days, minimum=1)
        _validate_days("summary_retention_days", self.summary_retention_days, minimum=1)
        _validate_days("hash_retention_days", self.hash_retention_days, minimum=0)
        if self.summary_retention_days < self.full_retention_days:
            raise ValueError("summary_retention_days 不能小于 full_retention_days")

    @classmethod
    def from_config(cls, evidence_config: Any) -> RetentionPolicy:
        """从 `AppConfig.evidence`（或同名字段对象）构造策略。"""
        return cls(
            full_retention_days=evidence_config.full_retention_days,
            summary_retention_days=evidence_config.summary_retention_days,
            hash_retention_days=evidence_config.hash_retention_days,
        )

    @property
    def hash_retention_long_term(self) -> bool:
        """manifest / 哈希始终长期保留：清理永不删除 manifest blob（与配置值无关）。"""
        return True

    @property
    def hash_retention_mode(self) -> str:
        return "long_term" if self.hash_retention_days == 0 else "long_term_requested_positive"

    def tier_for(self, kind: EvidenceKind) -> str:
        if kind in FULL_RETENTION_KINDS:
            return FULL_TIER
        if kind in SUMMARY_RETENTION_KINDS:
            return SUMMARY_TIER
        # 未知类型按保留更久的 summary 处理，避免误删
        return SUMMARY_TIER

    def retention_days_for(self, kind: EvidenceKind) -> int:
        if self.tier_for(kind) == FULL_TIER:
            return self.full_retention_days
        return self.summary_retention_days

    def warnings(self) -> tuple[str, ...]:
        if self.hash_retention_days == 0:
            return ()
        return (
            f"hash_retention_days={self.hash_retention_days} 不会被执行为删除：manifest / 哈希与审计链"
            "长期保留，清理命令永不删除 manifest blob（配置 0 表示长期保留）。",
        )

    def report_fields(self) -> dict[str, Any]:
        """清理报告中的策略字段（分层与长期保留说明）。"""
        return {
            "full_retention_days": self.full_retention_days,
            "summary_retention_days": self.summary_retention_days,
            "hash_retention_days": self.hash_retention_days,
            "hash_retention_long_term": self.hash_retention_long_term,
            "hash_retention_mode": self.hash_retention_mode,
            "warnings": list(self.warnings()),
        }


def normalize_now(now: datetime | None) -> datetime:
    """规范化清理时刻为 UTC；拒绝无时区时间（避免误判过期）。"""
    current = datetime.now(UTC) if now is None else now
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now 必须带时区")
    return current.astimezone(UTC)


@dataclass(frozen=True)
class RetentionPlan:
    """清理前的只读计划：`keep` 内的 sha 永不删除。"""

    now: datetime
    policy: RetentionPolicy
    manifest_hashes: frozenset[str]
    keep: frozenset[str]
    candidates: dict[str, int]
    candidate_tiers: dict[str, str]
    expired_items: int
    unexpired_items: int

    @property
    def deletable(self) -> dict[str, int]:
        """过期且不被任何未过期证据包 / manifest 引用的 blob（sha -> 声明字节数）。"""
        return {sha: size for sha, size in self.candidates.items() if sha not in self.keep}


def build_retention_plan(
    policy: RetentionPolicy,
    packs: list[EvidencePack] | tuple[EvidencePack, ...],
    *,
    now: datetime | None = None,
) -> RetentionPlan:
    """根据策略与证据包计算 keep / candidates（不触碰文件系统）。"""
    current = normalize_now(now)
    manifest_hashes = frozenset(content_hash(pack) for pack in packs)
    keep: set[str] = set(manifest_hashes)
    candidates: dict[str, int] = {}
    candidate_tiers: dict[str, str] = {}
    expired_items = 0
    unexpired_items = 0
    for pack in packs:
        age_days = (current - pack.captured_at).total_seconds() / 86400.0
        for item in pack.items:
            retention_days = policy.retention_days_for(item.kind)
            if age_days < retention_days:
                keep.add(item.sha256)
                unexpired_items += 1
                continue
            expired_items += 1
            candidates.setdefault(item.sha256, item.size_bytes)
            tier = policy.tier_for(item.kind)
            previous = candidate_tiers.get(item.sha256)
            # 同一 blob 同时作为 full 与 summary 引用时，按保留更久的 summary 归属
            if previous is None or (previous == FULL_TIER and tier == SUMMARY_TIER):
                candidate_tiers[item.sha256] = tier
    return RetentionPlan(
        now=current,
        policy=policy,
        manifest_hashes=manifest_hashes,
        keep=frozenset(keep),
        candidates=candidates,
        candidate_tiers=candidate_tiers,
        expired_items=expired_items,
        unexpired_items=unexpired_items,
    )


__all__ = [
    "DEFAULT_FULL_RETENTION_DAYS",
    "DEFAULT_HASH_RETENTION_DAYS",
    "DEFAULT_SUMMARY_RETENTION_DAYS",
    "FULL_TIER",
    "HASH_TIER",
    "SUMMARY_TIER",
    "RetentionPlan",
    "RetentionPolicy",
    "build_retention_plan",
    "normalize_now",
]
