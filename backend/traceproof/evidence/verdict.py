"""`Verdict` 判定规则（G2-3，恰 5 态；flaky 仅标签不进枚举）。

| 条件 | outcome | reason_code |
|---|---|---|
| Runner 状态 = error（脚本异常 / 超时） | `error` | script_error / step_failed / case_timeout |
| Runner 状态 = blocked（环境 / 登录 / 浏览器不可用） | `blocked` | env_unreachable / login_failed / … |
| Runner 未完成且非 error / blocked | `cannot_verify` | runner_incomplete |
| 无断言 | `cannot_verify` | no_assertions |
| 任一断言 unresolved | `cannot_verify` | expected_missing / evidence_missing / unsupported_assertion_kind |
| 证据完整度 < 1（缺必需证据 / 截断） | `cannot_verify` | evidence_incomplete（+ evidence_missing…） |
| 任一断言 mismatched | `fail` | assertion_mismatch |
| 全部断言 matched 且证据完整 | `pass` | — |

PASS 不变量（I5）：`outcome=pass` 必须 `completeness == 1`、无 `evidence_missing`、全部断言 matched；
`compute_verdict` 在违反时直接抛错（防御性兜底）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.enums import VerdictOutcome
from traceproof.core.contracts.evidence import EvidencePack
from traceproof.core.contracts.verdict import Verdict
from traceproof.evidence.assertions import evaluate_assertions

VERIFIER_ENGINE_VERSION = "verifier.v0"
_BLOCKED_STATUSES = frozenset({"blocked"})
_ERROR_STATUSES = frozenset({"error"})


@dataclass(frozen=True)
class VerdictDecision:
    """规则表输出（纯结果，不含 ID / 时间 / 证据哈希等落库字段）。"""

    outcome: VerdictOutcome
    reason_codes: tuple[str, ...]
    summary: str


def _unique(items: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return tuple(ordered)


def decide_verdict(
    raw_result: dict[str, Any],
    pack: EvidencePack,
    evaluations: list[dict[str, Any]],
) -> VerdictDecision:
    """规则表：输入原始结果、证据包与断言求值，输出 outcome + reason_codes + summary。"""
    status = str(raw_result.get("status") or "error")
    error = raw_result.get("error") if isinstance(raw_result.get("error"), dict) else {}
    error_code = str(error.get("code") or status)
    error_message = str(error.get("message") or "")

    if status in _ERROR_STATUSES:
        return VerdictDecision(
            outcome=VerdictOutcome.ERROR,
            reason_codes=_unique(
                [error_code, "script_error"] if error_code != "script_error" else ["script_error"]
            ),
            summary=error_message or f"Runner 状态 {status}（{error_code}）",
        )
    if status in _BLOCKED_STATUSES:
        return VerdictDecision(
            outcome=VerdictOutcome.BLOCKED,
            reason_codes=_unique([error_code, "blocked"] if error_code != "blocked" else ["blocked"]),
            summary=error_message or f"环境 / 登录失败（{error_code}）",
        )
    if status != "completed":
        return VerdictDecision(
            outcome=VerdictOutcome.CANNOT_VERIFY,
            reason_codes=("runner_incomplete",),
            summary=f"Runner 未完成（status={status}）",
        )

    unresolved = [item for item in evaluations if item.get("status") == "unresolved"]
    mismatched = [item for item in evaluations if item.get("status") == "mismatched"]
    if not evaluations:
        return VerdictDecision(
            outcome=VerdictOutcome.CANNOT_VERIFY,
            reason_codes=("no_assertions",),
            summary="用例没有任何断言，无法判定通过（I1）",
        )
    if unresolved:
        reasons = [str(item.get("reason_code") or "unresolved") for item in unresolved]
        keys = ", ".join(str(item.get("key")) for item in unresolved)
        return VerdictDecision(
            outcome=VerdictOutcome.CANNOT_VERIFY,
            reason_codes=_unique(reasons),
            summary=f"断言 {keys} 无法求值（缺 expected / 缺证据），不得判 pass",
        )
    truncated_items = [item for item in pack.items if item.truncated]
    if pack.completeness < 1.0 or pack.missing_required or truncated_items:
        reasons: list[str] = ["evidence_incomplete"]
        if pack.missing_required:
            reasons.append("evidence_missing")
        if truncated_items:
            reasons.append("evidence_truncated")
        missing = "、".join(pack.missing_required) if pack.missing_required else "（见截断证据项）"
        return VerdictDecision(
            outcome=VerdictOutcome.CANNOT_VERIFY,
            reason_codes=_unique(reasons),
            summary=f"证据不完整（completeness={pack.completeness:.2f}，缺：{missing}），不得判 pass（I5）",
        )
    if mismatched:
        keys = ", ".join(str(item.get("key")) for item in mismatched)
        return VerdictDecision(
            outcome=VerdictOutcome.FAIL,
            reason_codes=("assertion_mismatch",),
            summary=f"断言未通过：{keys}（共 {len(mismatched)} 条不匹配）",
        )
    return VerdictDecision(
        outcome=VerdictOutcome.PASS,
        reason_codes=(),
        summary=f"全部 {len(evaluations)} 条断言匹配且证据完整（completeness=1.0）",
    )


def compute_verdict(
    raw_result: dict[str, Any],
    pack: EvidencePack,
    evaluations: list[dict[str, Any]],
    *,
    verdict_id: str,
    run_id: str,
    manifest_id: str,
    case_id: str | None = None,
    case_version: int | None = None,
    attempt: int | None = None,
    engine_version: str = VERIFIER_ENGINE_VERSION,
    labels: tuple[str, ...] = (),
    now: datetime | None = None,
) -> Verdict:
    """按规则表生成不可变 `Verdict` 契约对象（evidence_hash = EvidencePack 清单 sha256）。"""
    decision = decide_verdict(raw_result, pack, evaluations)
    if decision.outcome is VerdictOutcome.PASS and (
        pack.completeness < 1.0 or any(item.get("status") != "matched" for item in evaluations)
    ):
        raise RuntimeError("内部一致性错误：缺证 / 断言未全部匹配时不允许 PASS（I5）")
    evidence_hash = content_hash(pack)
    computed_at = (now or datetime.now(UTC)).astimezone(UTC)
    verdict = Verdict(
        id=verdict_id,
        run_id=run_id,
        manifest_id=manifest_id,
        case_id=case_id or pack.case_id,
        case_version=case_version if case_version is not None else pack.case_version,
        attempt=attempt if attempt is not None else pack.attempt,
        outcome=decision.outcome,
        evidence_pack_id=pack.id,
        evidence_hash=evidence_hash,
        evidence_completeness=pack.completeness,
        labels=tuple(labels),
        reason_codes=decision.reason_codes,
        summary=decision.summary,
        engine_version=engine_version,
        computed_at=computed_at,
    )
    return verdict


def evaluate_and_judge(
    raw_result: dict[str, Any],
    pack: EvidencePack,
    *,
    verdict_id: str,
    run_id: str,
    manifest_id: str,
    case_id: str | None = None,
    case_version: int | None = None,
    attempt: int | None = None,
    engine_version: str = VERIFIER_ENGINE_VERSION,
    labels: tuple[str, ...] = (),
    now: datetime | None = None,
) -> tuple[Verdict, list[dict[str, Any]]]:
    """一步完成：断言求值 + 判定。返回 `(Verdict, evaluations)`。"""
    evaluations = evaluate_assertions(raw_result)
    verdict = compute_verdict(
        raw_result,
        pack,
        evaluations,
        verdict_id=verdict_id,
        run_id=run_id,
        manifest_id=manifest_id,
        case_id=case_id,
        case_version=case_version,
        attempt=attempt,
        engine_version=engine_version,
        labels=labels,
        now=now,
    )
    return verdict, evaluations


__all__ = [
    "VERIFIER_ENGINE_VERSION",
    "VerdictDecision",
    "compute_verdict",
    "decide_verdict",
    "evaluate_and_judge",
]
