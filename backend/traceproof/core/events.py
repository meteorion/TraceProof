"""事件 / 审计哈希链的校验（MS1 / G1-2，I8）。

写链在存储层（`orchestrator.store`）：追加时取上一条 `hash` 作为新记录的 `prev_hash`；
本模块只负责从数据库行重建契约模型并逐条校验 `prev_hash` 连续性与内容 hash。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pydantic import ValidationError

from traceproof.core.contracts.base import validation_error_lines
from traceproof.core.contracts.orchestration import AuditRecord, Event


@dataclass(frozen=True)
class ChainCheck:
    """一条哈希链的校验结果。"""

    kind: str
    ok: bool
    count: int
    head_hash: str | None
    problems: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "ok": self.ok,
            "count": self.count,
            "head_hash": self.head_hash,
            "problems": list(self.problems),
        }


def event_row_to_record(row: Mapping[str, object]) -> Event:
    """把 `event` 表行重建为契约 `Event`（会触发内容 hash 复算校验）。"""
    return Event.model_validate(
        {
            "id": row["id"],
            "type": row["type"],
            "task_id": row["task_id"],
            "run_id": row["run_id"],
            "actor": row["actor"],
            "payload": row["payload"],
            "created_at": row["created_at"],
            "prev_hash": row["prev_hash"],
            "hash": row["hash"],
        }
    )


def audit_row_to_record(row: Mapping[str, object]) -> AuditRecord:
    """把 `audit_log` 表行重建为契约 `AuditRecord`（会触发内容 hash 复算校验）。"""
    return AuditRecord.model_validate(
        {
            "id": row["id"],
            "actor": row["actor"],
            "action": row["action"],
            "resource": row["resource"],
            "before": row["before"],
            "after": row["after"],
            "evidence_hash": row["evidence_hash"],
            "timestamp": row["timestamp"],
            "prev_hash": row["prev_hash"],
            "hash": row["hash"],
        }
    )


def verify_event_rows(rows: Sequence[Mapping[str, object]]) -> ChainCheck:
    """按 seq 顺序校验事件链：首条 prev_hash 为空、逐条链接、内容 hash 可复算。"""
    problems: list[str] = []
    previous: str | None = None
    last_hash: str | None = None
    for row in rows:
        seq = row.get("seq")
        if row.get("prev_hash") != previous:
            problems.append(f"seq={seq} prev_hash 断链：期望 {previous!r}，实际 {row.get('prev_hash')!r}")
        try:
            event_row_to_record(row)
        except ValidationError as exc:
            problems.append(f"seq={seq} 事件校验失败：{'; '.join(validation_error_lines(exc))}")
        except Exception as exc:  # noqa: BLE001 - 任何解析失败都记为问题
            problems.append(f"seq={seq} 事件解析失败：{type(exc).__name__}: {exc}")
        last_hash = str(row.get("hash") or "") or None
        previous = last_hash
    return ChainCheck(
        kind="event",
        ok=not problems,
        count=len(rows),
        head_hash=last_hash,
        problems=tuple(problems),
    )


def verify_audit_rows(rows: Sequence[Mapping[str, object]]) -> ChainCheck:
    """按 seq 顺序校验审计链。"""
    problems: list[str] = []
    previous: str | None = None
    last_hash: str | None = None
    for row in rows:
        seq = row.get("seq")
        if row.get("prev_hash") != previous:
            problems.append(f"seq={seq} prev_hash 断链：期望 {previous!r}，实际 {row.get('prev_hash')!r}")
        try:
            audit_row_to_record(row)
        except ValidationError as exc:
            problems.append(f"seq={seq} 审计校验失败：{'; '.join(validation_error_lines(exc))}")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"seq={seq} 审计解析失败：{type(exc).__name__}: {exc}")
        last_hash = str(row.get("hash") or "") or None
        previous = last_hash
    return ChainCheck(
        kind="audit",
        ok=not problems,
        count=len(rows),
        head_hash=last_hash,
        problems=tuple(problems),
    )


__all__ = [
    "ChainCheck",
    "audit_row_to_record",
    "event_row_to_record",
    "verify_audit_rows",
    "verify_event_rows",
]
