"""G1-2 事件 / 审计哈希链校验测试：链接完整性、内容篡改、空链。"""

from __future__ import annotations

from datetime import UTC, datetime

from traceproof.core.contracts.base import canonical_json, sha256_hex
from traceproof.core.contracts.enums import EventType
from traceproof.core.contracts.orchestration import AuditRecord, Event
from traceproof.core.events import verify_audit_rows, verify_event_rows

T0 = datetime(2026, 12, 26, 8, 0, 0, tzinfo=UTC)


def _event_dict(event: Event, seq: int) -> dict[str, object]:
    payload = event.model_dump(mode="json")
    payload["seq"] = seq
    return payload


def _seal_events() -> list[dict[str, object]]:
    rows: list[Event] = []
    prev = None
    for index, event_type in enumerate(
        (EventType.TASK_CREATED, EventType.TASK_CONFIRMED, EventType.TASK_QUEUED), start=1
    ):
        event = Event.seal(
            id=f"EVT-261226-{index:03d}",
            type=event_type,
            task_id="TASK-261226-001",
            actor="local",
            payload={"n": index, "note": "中文 payload"},
            created_at=T0,
            prev_hash=prev,
        )
        rows.append(event)
        prev = event.hash
    return [_event_dict(item, seq=index) for index, item in enumerate(rows, start=1)]


def test_valid_event_chain_passes() -> None:
    rows = _seal_events()
    check = verify_event_rows(rows)
    assert check.ok and check.count == 3 and not check.problems
    assert check.head_hash == rows[-1]["hash"]


def test_empty_chain_passes() -> None:
    check = verify_event_rows([])
    assert check.ok and check.count == 0 and check.head_hash is None
    audit = verify_audit_rows([])
    assert audit.ok and audit.count == 0


def test_event_payload_tamper_is_detected() -> None:
    rows = _seal_events()
    rows[1]["payload"] = {"n": 99, "note": "篡改"}
    check = verify_event_rows(rows)
    assert not check.ok
    assert any("seq=2" in problem for problem in check.problems)


def test_event_prev_hash_break_is_detected() -> None:
    rows = _seal_events()
    broken = rows[2]
    broken["prev_hash"] = "0" * 64
    # 即使重算 hash 使其自洽，链接也断
    body = {key: value for key, value in broken.items() if key not in ("seq", "hash")}
    broken["hash"] = sha256_hex(canonical_json(body))
    check = verify_event_rows(rows)
    assert not check.ok
    assert any("prev_hash 断链" in problem for problem in check.problems)


def test_deleting_middle_event_is_detected() -> None:
    rows = _seal_events()
    del rows[1]
    check = verify_event_rows(rows)
    assert not check.ok
    assert any("断链" in problem for problem in check.problems)


def test_audit_chain_roundtrip_and_tamper() -> None:
    first = AuditRecord.seal(
        id="AUD-261226-001",
        actor="local",
        action="task.create",
        resource="task:TASK-261226-001",
        before=None,
        after={"status": "draft"},
        timestamp=T0,
        prev_hash=None,
    )
    second = AuditRecord.seal(
        id="AUD-261226-002",
        actor="tester",
        action="human.resolve",
        resource="human_task:HT-261226-001",
        before={"status": "pending"},
        after={"status": "resolved", "decision": "confirm"},
        evidence_hash=None,
        timestamp=T0,
        prev_hash=first.hash,
    )
    rows = [
        {**first.model_dump(mode="json"), "seq": 1},
        {**second.model_dump(mode="json"), "seq": 2},
    ]
    check = verify_audit_rows(rows)
    assert check.ok and check.count == 2 and check.head_hash == second.hash
    rows[0]["after"] = {"status": "resolved"}
    tampered = verify_audit_rows(rows)
    assert not tampered.ok and any("seq=1" in problem for problem in tampered.problems)
