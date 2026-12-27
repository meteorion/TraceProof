"""MS2 报告存储 mixin（G2-4）：运行清单 / 证据包 / 追加式 Verdict / 人工确认与改判 / 报告聚合。

以 mixin 形式并入 `OrchestrationStore`，复用同一套 `_session` / `_append_event` / `_append_audit`
（保证事件链与审计链同一事务追加、`audit verify` 连续可校验）。

- `verdict` 表 append-only：原判定不可修改；改判追加新记录并写 `verdict.override` 审计；
- 确认 / 否决写 `verdict.confirm` / `verdict.reject` 审计（确认人 actor、证据 hash、时间）；
- 报告只读聚合：`build_report(task_id, run_id=...)` 输出 UI / API 所需的全部信息。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from traceproof.core.contracts.base import content_hash, validation_error_lines
from traceproof.core.contracts.enums import (
    EventType,
    ManifestMode,
    VerdictOutcome,
    to_api_case_execution_status,
)
from traceproof.core.contracts.evidence import EvidencePack
from traceproof.core.contracts.manifest import ManifestEntry, RunManifest
from traceproof.core.contracts.verdict import Verdict
from traceproof.core.events import audit_row_to_record
from traceproof.db.models import (
    ArtifactRow,
    AuditRow,
    CaseExecutionRow,
    EventRow,
    EvidencePackRow,
    HumanTaskRow,
    ManifestEntryRow,
    RunManifestRow,
    RunRow,
    StageRow,
    TaskRow,
    VerdictRow,
)
from traceproof.evidence.verdict import evaluate_and_judge
from traceproof.orchestrator.errors import (
    InvalidInputError,
    InvalidStateError,
    NotFoundError,
)
from traceproof.reporting import (
    annotate_evaluations,
    effective_pass_rate,
    summarize_assertion_evidence,
)

HUMAN_OVERRIDE_ENGINE_VERSION = "human_override.v0"

#: CaseExecution.status → Run 摘要字段（与 run_routes 的现有统计口径保持一致）。
_SUMMARY_FIELD_BY_STATUS: dict[str, str] = {
    "pass": "passed",
    "passed": "passed",
    "fail": "failed",
    "failed": "failed",
    "error": "error",
    "blocked": "blocked",
    "cannot_verify": "cannot_verify",
}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=_json_default)


def _json_default(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return str(obj)


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _next_id(session: Session, column: Any, prefix: str, now: datetime) -> str:
    stamp = now.astimezone(UTC).strftime("%y%m%d")
    head = f"{prefix}-{stamp}-"
    last = session.scalar(select(column).where(column.like(f"{head}%")).order_by(column.desc()).limit(1))
    seq = 1
    if isinstance(last, str) and last.startswith(head):
        tail = last[len(head) :]
        if tail.isdigit():
            seq = int(tail) + 1
    return f"{head}{seq:03d}"


class EvidenceReportMixin:
    """为 OrchestrationStore 提供 MS2 报告能力。

    宿主须实现 `_session` / `_append_event` / `_append_audit` / `now`。
    """

    # 这些方法由 OrchestrationStore 提供；仅用于类型提示
    if False:  # pragma: no cover
        _session: Any
        _append_event: Any
        _append_audit: Any

        def now(self) -> datetime: ...

    # ------------------------------------------------------------ 运行清单

    def create_manifest(
        self,
        task_id: str,
        entries: Sequence[tuple[str, int]],
        env: str,
        *,
        mode: ManifestMode | str = ManifestMode.CASES,
        created_by: str = "system",
        actor: str = "system",
    ) -> RunManifest:
        """为任务生成并固化运行清单（同一任务幂等复用）；写 `run.manifest.created` 事件。"""
        if not entries:
            raise InvalidInputError("运行清单必须至少包含 1 条用例")
        manifest_mode = ManifestMode(mode)
        with self._session() as session:
            task_row = session.get(TaskRow, task_id)
            if task_row is None:
                raise NotFoundError("task", task_id)
            existing = session.scalars(
                select(RunManifestRow)
                .where(RunManifestRow.task_id == task_id)
                .order_by(RunManifestRow.created_at.desc(), RunManifestRow.id.desc())
                .limit(1)
            ).first()
            if existing is not None:
                return RunManifest.model_validate_json(existing.content_json)
            at = self.now()
            manifest_id = _next_id(session, RunManifestRow.id, "MAN", at)
            manifest = RunManifest.seal(
                id=manifest_id,
                env=env,
                entries=[
                    ManifestEntry(case_id=case_id, case_version=version) for case_id, version in entries
                ],
                created_at=at,
                mode=manifest_mode,
                set_id=None,
                created_by=created_by,
            )
            session.add(
                RunManifestRow(
                    id=manifest.id,
                    task_id=task_id,
                    mode=manifest.mode.value,
                    content_hash=manifest.hash,
                    content_json=manifest.model_dump_json(),
                    created_at=at,
                )
            )
            session.flush()
            for seq, entry in enumerate(manifest.entries):
                session.add(
                    ManifestEntryRow(
                        manifest_id=manifest.id,
                        seq=seq,
                        case_id=entry.case_id,
                        case_version=entry.case_version,
                    )
                )
            session.flush()
            self._append_event(
                session,
                event_type=EventType.RUN_MANIFEST_CREATED,
                actor=actor,
                now=at,
                task_id=task_id,
                payload={
                    "manifest_id": manifest.id,
                    "hash": manifest.hash,
                    "mode": manifest.mode.value,
                    "env": env,
                    "entries": [entry.ref for entry in manifest.entries],
                },
            )
            return manifest

    def get_manifest(self, manifest_id: str) -> RunManifest:
        with self._session() as session:
            row = session.get(RunManifestRow, manifest_id)
            if row is None:
                raise NotFoundError("manifest", manifest_id)
            return RunManifest.model_validate_json(row.content_json)

    def get_task_manifest(self, task_id: str) -> RunManifest | None:
        """取任务最近一条运行清单（不存在返回 None）。"""
        with self._session() as session:
            row = session.scalars(
                select(RunManifestRow)
                .where(RunManifestRow.task_id == task_id)
                .order_by(RunManifestRow.created_at.desc(), RunManifestRow.id.desc())
                .limit(1)
            ).first()
            if row is None:
                return None
            return RunManifest.model_validate_json(row.content_json)

    # ------------------------------------------------------------ 证据包

    def allocate_evidence_pack_id(self) -> str:
        """分配下一个证据包 ID（`EP-YYMMDD-NNN`；执行器构建证据包前调用）。"""
        with self._session() as session:
            return _next_id(session, EvidencePackRow.id, "EP", self.now())

    def record_evidence_pack(
        self,
        pack: EvidencePack,
        *,
        task_id: str,
        raw_result: dict[str, Any],
        raw_result_hash: str | None,
        actor: str = "system",
    ) -> dict[str, Any]:
        """落库证据包记录（幂等：同 pack.id 已存在则直接返回）。"""
        with self._session() as session:
            existing = session.get(EvidencePackRow, pack.id)
            if existing is not None:
                return self._pack_row_to_dict(existing)
            row = self._persist_evidence_pack_in_session(
                session,
                pack=pack,
                manifest_hash=content_hash(pack),
                raw_result=raw_result,
                raw_result_hash=raw_result_hash,
                task_id=task_id,
                run_id=pack.run_id,
                at=self.now(),
                actor=actor,
            )
            return self._pack_row_to_dict(row)

    def _persist_evidence_pack_in_session(
        self,
        session: Session,
        *,
        pack: EvidencePack,
        manifest_hash: str,
        raw_result: dict[str, Any],
        raw_result_hash: str | None,
        task_id: str,
        run_id: str | None,
        at: datetime,
        actor: str = "system",
    ) -> EvidencePackRow:
        row = EvidencePackRow(
            id=pack.id,
            task_id=task_id,
            run_id=run_id,
            case_id=pack.case_id,
            case_version=pack.case_version,
            attempt=pack.attempt,
            manifest_hash=manifest_hash,
            manifest_json=pack.model_dump_json(),
            raw_result_hash=raw_result_hash,
            raw_result_json=_json(raw_result),
            completeness=pack.completeness,
            captured_at=pack.captured_at,
            created_at=at,
        )
        session.add(row)
        session.flush()
        self._append_event(
            session,
            event_type=EventType.ARTIFACT_PRODUCED,
            actor=actor,
            now=at,
            task_id=task_id,
            run_id=run_id,
            payload={
                "kind": "evidence_pack",
                "pack_id": pack.id,
                "case_id": pack.case_id,
                "case_version": pack.case_version,
                "manifest_hash": manifest_hash,
                "completeness": pack.completeness,
                "items": len(pack.items),
                "missing_required": list(pack.missing_required),
            },
        )
        return row

    def get_evidence_pack(self, pack_id: str) -> dict[str, Any]:
        with self._session() as session:
            row = session.get(EvidencePackRow, pack_id)
            if row is None:
                raise NotFoundError("evidence_pack", pack_id)
            return {
                "pack": EvidencePack.model_validate_json(row.manifest_json),
                "manifest_hash": row.manifest_hash,
                "raw_result": _loads(row.raw_result_json, {}),
                "raw_result_hash": row.raw_result_hash,
                "task_id": row.task_id,
                "run_id": row.run_id,
            }

    def list_evidence_packs(self, *, task_id: str | None = None) -> list[EvidencePack]:
        """列出已落库证据包（供分层保留清理 / 证据校验 CLI 使用）。"""
        with self._session() as session:
            stmt = select(EvidencePackRow).order_by(EvidencePackRow.captured_at, EvidencePackRow.id)
            if task_id is not None:
                stmt = stmt.where(EvidencePackRow.task_id == task_id)
            return [EvidencePack.model_validate_json(row.manifest_json) for row in session.scalars(stmt)]

    def list_evidence_pack_records(self, *, task_id: str | None = None) -> list[dict[str, Any]]:
        """列出证据包记录（含 run_id 关联；供判定阶段 / 报告 / CLI 使用）。"""
        with self._session() as session:
            stmt = select(EvidencePackRow).order_by(EvidencePackRow.captured_at, EvidencePackRow.id)
            if task_id is not None:
                stmt = stmt.where(EvidencePackRow.task_id == task_id)
            return [self._pack_row_to_dict(row) for row in session.scalars(stmt)]

    def get_run_task_id(self, run_id: str) -> str:
        with self._session() as session:
            row = session.get(RunRow, run_id)
            if row is None:
                raise NotFoundError("run", run_id)
            return row.task_id

    def link_pack_to_run(self, pack_id: str, run_id: str) -> None:
        with self._session() as session:
            row = session.get(EvidencePackRow, pack_id)
            if row is not None and row.run_id is None:
                row.run_id = run_id

    @staticmethod
    def _pack_row_to_dict(row: EvidencePackRow) -> dict[str, Any]:
        return {
            "id": row.id,
            "task_id": row.task_id,
            "run_id": row.run_id,
            "case_id": row.case_id,
            "case_version": row.case_version,
            "attempt": row.attempt,
            "manifest_hash": row.manifest_hash,
            "completeness": row.completeness,
            "captured_at": _iso(row.captured_at),
        }

    # ------------------------------------------------------------ Verdict（追加式）

    def record_computed_verdict(
        self,
        *,
        task_id: str,
        run_id: str,
        manifest_id: str,
        pack_id: str,
        raw_result: dict[str, Any],
        actor: str = "verifier",
    ) -> dict[str, Any]:
        """用判定引擎计算 Verdict 并追加落库（同一 run 已计算过则幂等返回）。"""
        with self._session() as session:
            existing = session.scalars(
                select(VerdictRow)
                .where(VerdictRow.run_id == run_id, VerdictRow.supersedes_id.is_(None))
                .order_by(VerdictRow.seq)
                .limit(1)
            ).first()
            if existing is not None:
                return self._verdict_row_to_dict(existing)
            pack_row = session.get(EvidencePackRow, pack_id)
            if pack_row is None:
                raise NotFoundError("evidence_pack", pack_id)
            run_row = session.get(RunRow, run_id)
            if run_row is None:
                raise NotFoundError("run", run_id)
            pack = EvidencePack.model_validate_json(pack_row.manifest_json)
            at = self.now()
            verdict_id = _next_id(session, VerdictRow.id, "VRD", at)
            verdict, evaluations = evaluate_and_judge(
                raw_result,
                pack,
                verdict_id=verdict_id,
                run_id=run_id,
                manifest_id=manifest_id,
                case_id=pack.case_id,
                case_version=pack.case_version,
                attempt=pack.attempt,
                now=at,
            )
            manifest_hash = content_hash(pack)
            if pack_row.manifest_hash != manifest_hash:
                raise InvalidStateError(
                    "证据包 manifest 哈希与落库记录不一致", code="evidence_hash_mismatch", status_code=500
                )
            row = VerdictRow(
                id=verdict.id,
                task_id=task_id,
                run_id=run_id,
                case_id=verdict.case_id,
                case_version=verdict.case_version,
                attempt=verdict.attempt,
                outcome=verdict.outcome.value,
                evidence_pack_id=verdict.evidence_pack_id,
                evidence_hash=verdict.evidence_hash,
                engine_version=verdict.engine_version,
                verdict_json=verdict.model_dump_json(),
                evaluations_json=_json(evaluations),
                supersedes_id=None,
                actor=actor,
                created_at=at,
            )
            session.add(row)
            if pack_row.run_id is None:
                pack_row.run_id = run_id
            if run_row.manifest_id is None:
                run_row.manifest_id = manifest_id
            run_summary = _loads(run_row.summary_json, {})
            if not isinstance(run_summary, dict):
                run_summary = {}
            run_summary.update(
                {
                    "case_id": verdict.case_id,
                    "case_version": verdict.case_version,
                    "attempt": verdict.attempt,
                    "verdicts": {verdict.outcome.value: 1},
                    "evidence_pack_id": verdict.evidence_pack_id,
                    "evidence_completeness": verdict.evidence_completeness,
                }
            )
            run_row.status = verdict.outcome.value
            run_row.summary_json = _json(run_summary)
            session.flush()
            self._append_event(
                session,
                event_type=EventType.VERDICT_COMPUTED,
                actor=actor,
                now=at,
                task_id=task_id,
                run_id=run_id,
                payload={
                    "verdict_id": verdict.id,
                    "case_id": verdict.case_id,
                    "case_version": verdict.case_version,
                    "outcome": verdict.outcome.value,
                    "evidence_pack_id": verdict.evidence_pack_id,
                    "evidence_hash": verdict.evidence_hash,
                    "completeness": verdict.evidence_completeness,
                    "reason_codes": list(verdict.reason_codes),
                },
            )
            return self._verdict_row_to_dict(row)

    @staticmethod
    def _verdict_row_to_dict(row: VerdictRow) -> dict[str, Any]:
        return {
            "seq": row.seq,
            "verdict_id": row.id,
            "task_id": row.task_id,
            "run_id": row.run_id,
            "case_id": row.case_id,
            "case_version": row.case_version,
            "attempt": row.attempt,
            "outcome": row.outcome,
            "evidence_pack_id": row.evidence_pack_id,
            "evidence_hash": row.evidence_hash,
            "engine_version": row.engine_version,
            "supersedes_id": row.supersedes_id,
            "actor": row.actor,
            "verdict": _loads(row.verdict_json, {}),
            "evaluations": _loads(row.evaluations_json, []),
            "is_override": row.supersedes_id is not None,
            "created_at": _iso(row.created_at),
        }

    def get_verdict(self, verdict_id: str) -> dict[str, Any]:
        with self._session() as session:
            row = session.scalar(select(VerdictRow).where(VerdictRow.id == verdict_id))
            if row is None:
                raise NotFoundError("verdict", verdict_id)
            return self._verdict_row_to_dict(row)

    def list_verdicts(self, *, task_id: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
        with self._session() as session:
            stmt = select(VerdictRow).order_by(VerdictRow.seq)
            if task_id is not None:
                stmt = stmt.where(VerdictRow.task_id == task_id)
            if run_id is not None:
                stmt = stmt.where(VerdictRow.run_id == run_id)
            return [self._verdict_row_to_dict(row) for row in session.scalars(stmt)]

    def _current_verdict_row(self, run_id: str) -> VerdictRow | None:
        with self._session() as session:
            return session.scalars(
                select(VerdictRow).where(VerdictRow.run_id == run_id).order_by(VerdictRow.seq.desc()).limit(1)
            ).first()

    def confirm_verdict(
        self,
        verdict_id: str,
        *,
        decision: str,
        comment: str | None = None,
        actor: str = "local",
    ) -> dict[str, Any]:
        """人工确认 / 否决当前 Verdict：只追加审计，不修改原 Verdict（I6）。"""
        if decision not in ("confirm", "reject"):
            raise InvalidInputError(f"decision 只能是 confirm 或 reject（收到 {decision!r}）")
        with self._session() as session:
            row = session.scalar(select(VerdictRow).where(VerdictRow.id == verdict_id))
            if row is None:
                raise NotFoundError("verdict", verdict_id)
            latest = session.scalars(
                select(VerdictRow)
                .where(
                    VerdictRow.run_id == row.run_id,
                    VerdictRow.case_id == row.case_id,
                    VerdictRow.attempt == row.attempt,
                )
                .order_by(VerdictRow.seq.desc())
                .limit(1)
            ).first()
            if latest is not None and latest.id != row.id:
                raise InvalidStateError(
                    f"判定 {verdict_id} 已被 {latest.id} 取代，请对当前判定操作",
                    code="verdict_superseded",
                    details={"verdict_id": verdict_id, "current_verdict_id": latest.id},
                )
            at = self.now()
            audit = self._append_verdict_confirmation_in_session(
                session, row=row, decision=decision, comment=comment, actor=actor, at=at
            )
            return {
                "verdict_id": row.id,
                "run_id": row.run_id,
                "outcome": row.outcome,
                "decision": decision,
                "comment": comment,
                "actor": actor,
                "evidence_hash": row.evidence_hash,
                "audit_id": audit.id,
                "action": audit.action,
                "timestamp": _iso(audit.timestamp),
            }

    def _append_verdict_confirmation_in_session(
        self,
        session: Session,
        *,
        row: VerdictRow,
        decision: str,
        comment: str | None,
        actor: str,
        at: datetime,
    ) -> Any:
        action = "verdict.confirm" if decision == "confirm" else "verdict.reject"
        audit = self._append_audit(
            session,
            actor=actor,
            action=action,
            resource=f"verdict:{row.id}",
            now=at,
            before={"outcome": row.outcome, "verdict_id": row.id},
            after={
                "decision": decision,
                "comment": comment,
                "verdict_id": row.id,
                "run_id": row.run_id,
                "case_id": row.case_id,
            },
            evidence_hash=row.evidence_hash,
        )
        return audit

    def _confirm_from_human_in_session(
        self,
        session: Session,
        *,
        payload: dict[str, Any],
        decision: str,
        comment: str | None,
        actor: str,
        at: datetime,
    ) -> Any | None:
        """人工确认节点 resolve(confirm/reject) 时，同时对当前判定追加 verdict.confirm/reject 审计。"""
        if decision not in ("confirm", "reject"):
            return None
        row: VerdictRow | None = None
        run_id = payload.get("run_id")
        if isinstance(run_id, str):
            row = session.scalars(
                select(VerdictRow).where(VerdictRow.run_id == run_id).order_by(VerdictRow.seq.desc()).limit(1)
            ).first()
        if row is None:
            verdict_id = payload.get("verdict_id")
            if isinstance(verdict_id, str):
                row = session.scalar(select(VerdictRow).where(VerdictRow.id == verdict_id))
        if row is None:
            return None
        return self._append_verdict_confirmation_in_session(
            session, row=row, decision=decision, comment=comment, actor=actor, at=at
        )

    def override_verdict(
        self,
        verdict_id: str,
        *,
        outcome: str,
        comment: str,
        actor: str = "local",
    ) -> dict[str, Any]:
        """改判：追加新 Verdict（supersedes_id 指向旧判定）+ 写审计；原判定保持不变（I6）。"""
        try:
            new_outcome = VerdictOutcome(outcome)
        except ValueError:
            allowed = ", ".join(item.value for item in VerdictOutcome)
            raise InvalidInputError(f"未知判定结果 {outcome!r}（可选：{allowed}）") from None
        if not comment or not comment.strip():
            raise InvalidInputError("改判必须填写原因（comment）")
        with self._session() as session:
            row = session.scalar(select(VerdictRow).where(VerdictRow.id == verdict_id))
            if row is None:
                raise NotFoundError("verdict", verdict_id)
            latest = session.scalars(
                select(VerdictRow)
                .where(
                    VerdictRow.run_id == row.run_id,
                    VerdictRow.case_id == row.case_id,
                    VerdictRow.attempt == row.attempt,
                )
                .order_by(VerdictRow.seq.desc())
                .limit(1)
            ).first()
            if latest is not None and latest.id != row.id:
                raise InvalidStateError(
                    f"判定 {verdict_id} 已被 {latest.id} 取代，请对当前判定改判",
                    code="verdict_superseded",
                    details={"verdict_id": verdict_id, "current_verdict_id": latest.id},
                )
            at = self.now()
            execution = session.scalar(
                select(CaseExecutionRow).where(
                    CaseExecutionRow.run_id == row.run_id,
                    CaseExecutionRow.case_id == row.case_id,
                )
            )
            pointer_resolved = False
            if execution is not None and execution.verdict_id:
                pointer_resolved = (
                    session.scalar(
                        select(VerdictRow.id).where(
                            VerdictRow.run_id == row.run_id,
                            VerdictRow.case_id == row.case_id,
                            VerdictRow.id == execution.verdict_id,
                        )
                    )
                    is not None
                )
            execution_was_current = execution is not None and (
                not pointer_resolved or execution.verdict_id == row.id
            )
            new_id = _next_id(session, VerdictRow.id, "VRD", at)
            old_data = _loads(row.verdict_json, {})
            new_data = dict(old_data)
            new_data.update(
                {
                    "id": new_id,
                    "outcome": new_outcome.value,
                    "labels": list(old_data.get("labels") or []),
                    "reason_codes": ["human_override"],
                    "summary": comment.strip()[:2000],
                    "engine_version": HUMAN_OVERRIDE_ENGINE_VERSION,
                    "computed_at": _iso(at),
                }
            )
            try:
                verdict = Verdict.model_validate(new_data)
            except Exception as exc:  # noqa: BLE001 - 契约校验失败转 422
                lines = validation_error_lines(exc) if hasattr(exc, "errors") else [str(exc)]
                raise InvalidInputError("改判后的 Verdict 不符合契约：\n" + "\n".join(lines)) from None
            new_row = VerdictRow(
                id=verdict.id,
                task_id=row.task_id,
                run_id=row.run_id,
                case_id=row.case_id,
                case_version=row.case_version,
                attempt=row.attempt,
                outcome=verdict.outcome.value,
                evidence_pack_id=verdict.evidence_pack_id,
                evidence_hash=verdict.evidence_hash,
                engine_version=verdict.engine_version,
                verdict_json=verdict.model_dump_json(),
                evaluations_json=row.evaluations_json,
                supersedes_id=row.id,
                actor=actor,
                created_at=at,
            )
            session.add(new_row)
            session.flush()
            self._append_event(
                session,
                event_type=EventType.VERDICT_COMPUTED,
                actor=actor,
                now=at,
                task_id=row.task_id,
                run_id=row.run_id,
                payload={
                    "verdict_id": verdict.id,
                    "outcome": verdict.outcome.value,
                    "supersedes_id": row.id,
                    "override": True,
                    "actor": actor,
                    "comment": comment.strip(),
                },
            )
            self._append_audit(
                session,
                actor=actor,
                action="verdict.override",
                resource=f"verdict:{row.id}",
                now=at,
                before={"outcome": row.outcome, "verdict_id": row.id},
                after={
                    "outcome": verdict.outcome.value,
                    "verdict_id": verdict.id,
                    "comment": comment.strip(),
                    "run_id": row.run_id,
                    "case_id": row.case_id,
                },
                evidence_hash=row.evidence_hash,
            )
            if execution_was_current and execution is not None:
                execution.verdict_id = new_row.id
                execution.status = new_outcome.value
                execution.updated_at = at
                self._refresh_run_summary_in_session(session, row.run_id)
            return self._verdict_row_to_dict(new_row)

    def _refresh_run_summary_in_session(self, session: Session, run_id: str) -> None:
        """当前判定变化后，刷新 Run 已存摘要的状态计数与五态 verdict 计数。"""
        run_row = session.get(RunRow, run_id)
        if run_row is None:
            return
        executions = list(
            session.scalars(
                select(CaseExecutionRow)
                .where(CaseExecutionRow.run_id == run_id)
                .order_by(CaseExecutionRow.id)
            )
        )
        if not executions:
            return
        verdicts_by_case: dict[str, list[VerdictRow]] = {}
        for verdict_row in session.scalars(
            select(VerdictRow).where(VerdictRow.run_id == run_id).order_by(VerdictRow.seq)
        ):
            verdicts_by_case.setdefault(verdict_row.case_id, []).append(verdict_row)
        summary = _loads(run_row.summary_json, {})
        if not isinstance(summary, dict):
            summary = {}
        counts = {
            "total": len(executions),
            "passed": 0,
            "failed": 0,
            "error": 0,
            "blocked": 0,
            "cannot_verify": 0,
        }
        verdict_counts = {outcome.value: 0 for outcome in VerdictOutcome}
        for execution in executions:
            field = _SUMMARY_FIELD_BY_STATUS.get(execution.status or "")
            if field is not None:
                counts[field] += 1
            case_verdicts = verdicts_by_case.get(execution.case_id, [])
            current_row: VerdictRow | None = None
            if execution.verdict_id:
                current_row = next(
                    (verdict for verdict in case_verdicts if verdict.id == execution.verdict_id),
                    None,
                )
            if current_row is None:
                current_row = case_verdicts[-1] if case_verdicts else None
            if current_row is not None and current_row.outcome in verdict_counts:
                verdict_counts[current_row.outcome] += 1
        summary.update(counts)
        summary["verdicts"] = verdict_counts
        run_row.summary_json = _json(summary)

    # ------------------------------------------------------------ 报告聚合

    def build_report(self, task_id: str, *, run_id: str | None = None) -> dict[str, Any]:
        """聚合任务（或单个 run）的报告：Verdict 历史 / 断言求值 / 证据包 / 确认审计 / 人工待办。"""
        with self._session() as session:
            task_row = session.get(TaskRow, task_id)
            if task_row is None:
                raise NotFoundError("task", task_id)
            run_stmt = select(RunRow).where(RunRow.task_id == task_id).order_by(RunRow.id)
            if run_id is not None:
                if session.get(RunRow, run_id) is None:
                    raise NotFoundError("run", run_id)
                run_stmt = run_stmt.where(RunRow.id == run_id)
            run_rows = list(session.scalars(run_stmt))
            pack_rows = list(
                session.scalars(
                    select(EvidencePackRow)
                    .where(EvidencePackRow.task_id == task_id)
                    .order_by(EvidencePackRow.id)
                )
            )
            pack_by_id = {row.id: row for row in pack_rows}
            verdict_rows = list(
                session.scalars(
                    select(VerdictRow).where(VerdictRow.task_id == task_id).order_by(VerdictRow.seq)
                )
            )
            verdict_ids = [row.id for row in verdict_rows]
            audit_rows: list[AuditRow] = []
            if verdict_ids:
                resources = [f"verdict:{vid}" for vid in verdict_ids]
                audit_rows = list(
                    session.scalars(
                        select(AuditRow).where(AuditRow.resource.in_(resources)).order_by(AuditRow.seq)
                    )
                )
            audits_by_verdict: dict[str, list[dict[str, Any]]] = {}
            for audit_row in audit_rows:
                record = audit_row_to_record(
                    {
                        "id": audit_row.id,
                        "actor": audit_row.actor,
                        "action": audit_row.action,
                        "resource": audit_row.resource,
                        "before": _loads(audit_row.before_json, None),
                        "after": _loads(audit_row.after_json, None),
                        "evidence_hash": audit_row.evidence_hash,
                        "timestamp": audit_row.timestamp,
                        "prev_hash": audit_row.prev_hash,
                        "hash": audit_row.hash,
                    }
                ).model_dump(mode="json")
                record["decision"] = _decision_of(record.get("action"), record.get("after"))
                verdict_key = str(record.get("resource", "")).removeprefix("verdict:")
                audits_by_verdict.setdefault(verdict_key, []).append(record)
            human_rows = list(
                session.scalars(
                    select(HumanTaskRow)
                    .where(HumanTaskRow.task_id == task_id)
                    .order_by(HumanTaskRow.created_at, HumanTaskRow.id)
                )
            )
            manifest_rows = {
                row.id: row
                for row in session.scalars(select(RunManifestRow).where(RunManifestRow.task_id == task_id))
            }
            stage_rows = list(
                session.scalars(select(StageRow).where(StageRow.task_id == task_id).order_by(StageRow.seq))
            )
            artifact_rows = list(
                session.scalars(
                    select(ArtifactRow).where(ArtifactRow.task_id == task_id).order_by(ArtifactRow.id)
                )
            )
            event_count = len(list(session.scalars(select(EventRow.id).where(EventRow.task_id == task_id))))
            case_exec_rows: list[CaseExecutionRow] = []
            if run_rows:
                case_exec_rows = list(
                    session.scalars(
                        select(CaseExecutionRow)
                        .where(CaseExecutionRow.run_id.in_([row.id for row in run_rows]))
                        .order_by(CaseExecutionRow.run_id, CaseExecutionRow.case_id, CaseExecutionRow.id)
                    )
                )
            case_execs_by_run: dict[str, list[CaseExecutionRow]] = {}
            for ce_row in case_exec_rows:
                case_execs_by_run.setdefault(ce_row.run_id, []).append(ce_row)

            runs_out: list[dict[str, Any]] = []
            current_outcomes: list[str] = []
            completeness_values: list[float] = []
            issues: list[dict[str, Any]] = []
            for run_row in run_rows:
                run_verdicts = [row for row in verdict_rows if row.run_id == run_row.id]
                verdicts_by_case: dict[str, list[VerdictRow]] = {}
                for verdict_row in run_verdicts:
                    verdicts_by_case.setdefault(verdict_row.case_id, []).append(verdict_row)
                manifest_info: dict[str, Any] | None = None
                if run_row.manifest_id and run_row.manifest_id in manifest_rows:
                    manifest_row = manifest_rows[run_row.manifest_id]
                    manifest = _loads(manifest_row.content_json, {})
                    manifest_info = {
                        "id": manifest_row.id,
                        "hash": manifest_row.content_hash,
                        "mode": manifest_row.mode,
                        "env": manifest.get("env"),
                        "entries": manifest.get("entries", []),
                        "created_at": _iso(manifest_row.created_at),
                    }
                case_specs: list[tuple[CaseExecutionRow | None, str, int]] = []
                ce_rows = case_execs_by_run.get(run_row.id) or []
                if ce_rows:
                    case_specs = [(ce_row, ce_row.case_id, ce_row.case_version) for ce_row in ce_rows]
                elif verdicts_by_case:
                    case_specs = [
                        (None, case_id, case_verdicts[0].case_version)
                        for case_id, case_verdicts in verdicts_by_case.items()
                    ]

                case_results: list[dict[str, Any]] = []
                run_outcomes: list[str] = []
                for ce_row, case_id, case_version in case_specs:
                    case_verdicts = verdicts_by_case.get(case_id, [])
                    current_row: VerdictRow | None
                    if ce_row is not None and ce_row.verdict_id:
                        current_row = next(
                            (row for row in case_verdicts if row.id == ce_row.verdict_id), None
                        )
                        if current_row is None:
                            current_row = case_verdicts[-1] if case_verdicts else None
                    else:
                        current_row = case_verdicts[-1] if case_verdicts else None
                    pack_info: dict[str, Any] | None = None
                    raw_result: dict[str, Any] | None = None
                    evaluations: list[dict[str, Any]] = []
                    confirmations: list[dict[str, Any]] = []
                    if current_row is not None:
                        current_pack_row = pack_by_id.get(current_row.evidence_pack_id)
                        if current_pack_row is not None:
                            pack_info = self._report_pack(current_pack_row)
                            raw_result = _loads(current_pack_row.raw_result_json, {})
                        evaluations = annotate_evaluations(
                            _loads(current_row.evaluations_json, []), pack_info
                        )
                        for verdict_row in case_verdicts:
                            confirmations.extend(audits_by_verdict.get(verdict_row.id, []))
                    history: list[dict[str, Any]] = []
                    for verdict_row in case_verdicts:
                        history.append(
                            {
                                "verdict": _loads(verdict_row.verdict_json, {}),
                                "evaluations": _loads(verdict_row.evaluations_json, []),
                                "supersedes_id": verdict_row.supersedes_id,
                                "is_current": current_row is not None and verdict_row.id == current_row.id,
                                "is_override": verdict_row.supersedes_id is not None,
                                "actor": verdict_row.actor,
                                "engine_version": verdict_row.engine_version,
                                "created_at": _iso(verdict_row.created_at),
                            }
                        )
                    current_verdict = (
                        _loads(current_row.verdict_json, {}) if current_row is not None else None
                    )
                    if current_row is not None:
                        current_outcomes.append(current_row.outcome)
                        run_outcomes.append(current_row.outcome)
                        ev = _loads(current_row.verdict_json, {})
                        completeness_values.append(float(ev.get("evidence_completeness", 0.0)))
                    case_results.append(
                        {
                            "case_execution_id": ce_row.id if ce_row is not None else None,
                            "case_id": case_id,
                            "case_version": case_version,
                            "status": (
                                to_api_case_execution_status(ce_row.status) if ce_row is not None else None
                            ),
                            "flaky": ce_row.flaky if ce_row is not None else None,
                            "priority": ce_row.priority if ce_row is not None else None,
                            "cost_usd": ce_row.cost_usd if ce_row is not None else None,
                            "duration_ms": ce_row.duration_ms if ce_row is not None else None,
                            "verdict": current_verdict,
                            "verdict_history": history,
                            "evaluations": evaluations,
                            "evidence_pack": pack_info,
                            "raw_result": raw_result,
                            "confirmations": confirmations,
                        }
                    )
                    if (
                        current_verdict is not None
                        and current_verdict.get("outcome") != VerdictOutcome.PASS.value
                    ):
                        failed = [item for item in evaluations if item.get("status") != "matched"]
                        issues.append(
                            {
                                "run_id": run_row.id,
                                "case_execution_id": ce_row.id if ce_row is not None else None,
                                "verdict_id": current_verdict.get("id"),
                                "outcome": current_verdict.get("outcome"),
                                "case_id": current_verdict.get("case_id"),
                                "case_version": current_verdict.get("case_version"),
                                "reason_codes": current_verdict.get("reason_codes", []),
                                "summary": current_verdict.get("summary"),
                                "evidence_pack_id": current_verdict.get("evidence_pack_id"),
                                "assertions": failed,
                            }
                        )

                if len(case_results) == 1:
                    only_case = case_results[0]
                    current_verdict = only_case["verdict"]
                    history = only_case["verdict_history"]
                    evaluations = only_case["evaluations"]
                    pack_info = only_case["evidence_pack"]
                    raw_result = only_case["raw_result"]
                    confirmations = only_case["confirmations"]
                elif len(case_results) > 1:
                    current_verdict = None
                    history = [
                        item for case_result in case_results for item in case_result["verdict_history"]
                    ]
                    evaluations = [
                        item for case_result in case_results for item in case_result["evaluations"]
                    ]
                    pack_info = None
                    raw_result = None
                    confirmations = [
                        item for case_result in case_results for item in case_result["confirmations"]
                    ]
                else:
                    current_verdict = None
                    history = []
                    evaluations = []
                    pack_info = None
                    raw_result = None
                    confirmations = []
                run_outcome_counts = {outcome.value: 0 for outcome in VerdictOutcome}
                for outcome in run_outcomes:
                    run_outcome_counts[outcome] = run_outcome_counts.get(outcome, 0) + 1
                run_evaluations = [
                    evaluation for case_result in case_results for evaluation in case_result["evaluations"]
                ]
                run_summary = _loads(run_row.summary_json, {})
                if not isinstance(run_summary, dict):
                    run_summary = {}
                run_summary.update(
                    {
                        "effective_pass_rate": effective_pass_rate(run_outcome_counts),
                        "assertion_evidence": summarize_assertion_evidence(run_evaluations),
                    }
                )
                run_entry = {
                    "run_id": run_row.id,
                    "status": run_row.status,
                    "env": run_row.env,
                    "manifest_id": run_row.manifest_id,
                    "manifest": manifest_info,
                    "cost_usd": run_row.cost_usd,
                    "summary": run_summary,
                    "created_at": _iso(run_row.created_at),
                    "ended_at": _iso(run_row.ended_at),
                    "verdict": current_verdict,
                    "verdict_history": history,
                    "evaluations": evaluations,
                    "evidence_pack": pack_info,
                    "raw_result": raw_result,
                    "confirmations": confirmations,
                    "case_results": case_results,
                }
                runs_out.append(run_entry)

            by_outcome = {item.value: 0 for item in VerdictOutcome}
            for outcome in current_outcomes:
                by_outcome[outcome] = by_outcome.get(outcome, 0) + 1
            confirm_actions = {"verdict.confirm": 0, "verdict.reject": 0, "verdict.override": 0}
            for audit_row in audit_rows:
                if audit_row.action in confirm_actions:
                    confirm_actions[audit_row.action] += 1
            total_cost_usd = round(sum(float(row.cost_usd or 0.0) for row in run_rows), 6)
            case_verdicts = [
                case_result["verdict"]
                for run_entry in runs_out
                for case_result in run_entry["case_results"]
                if case_result["verdict"] is not None
            ]
            case_evaluations = [
                evaluation
                for run_entry in runs_out
                for case_result in run_entry["case_results"]
                for evaluation in case_result["evaluations"]
            ]
            summary = {
                "total_runs": len(runs_out),
                "total_verdicts": len(case_verdicts),
                "total_cost_usd": total_cost_usd,
                "by_outcome": by_outcome,
                "flaky": sum(1 for verdict in case_verdicts if "flaky" in (verdict.get("labels") or [])),
                "effective_pass_rate": effective_pass_rate(by_outcome),
                "assertion_evidence": summarize_assertion_evidence(case_evaluations),
                "min_evidence_completeness": min(completeness_values) if completeness_values else None,
                "issues": len(issues),
                "confirmations": confirm_actions,
                "human_tasks_pending": sum(1 for row in human_rows if row.status == "pending"),
            }
            return {
                "task": {
                    "id": task_row.id,
                    "type": task_row.type,
                    "status": task_row.status,
                    "entry": task_row.entry,
                    "goal": task_row.goal,
                    "env": task_row.env,
                    "project_id": task_row.project_id,
                    "priority": task_row.priority,
                    "source": task_row.source,
                    "current_stage": task_row.current_stage,
                    "created_at": _iso(task_row.created_at),
                    "ended_at": _iso(task_row.ended_at),
                    "updated_at": _iso(task_row.updated_at),
                },
                "structured_summary": {
                    "stages": [
                        {
                            "key": row.key,
                            "name": row.name,
                            "status": row.status,
                            "attempt": row.attempt,
                        }
                        for row in stage_rows
                    ],
                    "artifacts": [
                        {
                            "id": row.id,
                            "kind": row.kind,
                            "name": row.name,
                            "sha256": row.sha256,
                            "status": row.status,
                            "meta": _loads(row.meta_json, {}),
                            "created_at": _iso(row.created_at),
                        }
                        for row in artifact_rows
                    ],
                    "events": event_count,
                },
                "generated_at": _iso(self.now()),
                "focus_run_id": run_id,
                "total_cost_usd": total_cost_usd,
                "summary": summary,
                "runs": runs_out,
                "issues": issues,
                "human_tasks": [
                    {
                        "id": row.id,
                        "status": row.status,
                        "kind": row.kind,
                        "title": row.title,
                        "options": _loads(row.options_json, []),
                        "payload": _loads(row.payload_json, {}),
                        "decision": row.decision,
                        "comment": row.comment,
                        "created_at": _iso(row.created_at),
                        "resolved_at": _iso(row.resolved_at),
                        "resolved_by": row.resolved_by,
                    }
                    for row in human_rows
                ],
            }

    @staticmethod
    def _report_pack(row: EvidencePackRow) -> dict[str, Any]:
        manifest = _loads(row.manifest_json, {})
        items = []
        for item in manifest.get("items", []):
            item_view = dict(item)
            sha = item_view.get("sha256", "")
            item_view["url"] = f"/api/evidence/{sha}"
            items.append(item_view)
        return {
            "id": row.id,
            "manifest_hash": row.manifest_hash,
            "completeness": row.completeness,
            "missing_required": manifest.get("missing_required", []),
            "captured_at": manifest.get("captured_at") or _iso(row.captured_at),
            "items": items,
            "raw_result_hash": row.raw_result_hash,
        }


def _decision_of(action: Any, after: Any) -> str:
    if action == "verdict.override":
        return "override"
    if action == "verdict.confirm":
        return "confirm"
    if action == "verdict.reject":
        return "reject"
    if isinstance(after, dict) and after.get("decision"):
        return str(after["decision"])
    return ""


__all__ = ["HUMAN_OVERRIDE_ENGINE_VERSION", "EvidenceReportMixin"]
