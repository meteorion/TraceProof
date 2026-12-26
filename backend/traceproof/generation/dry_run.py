"""dry-run（T3-8 / G3-6）：复用 MS2 Runner 在 demo SUT 上执行编译产物。

- 执行对象 = cases-repo 里编译产物 `test_case.py` 内嵌的 Runner 用例（`compiler.extract_runner_case`）；
- 每次尝试调用 `traceproof_runner.runner.run_cases`（真实浏览器；测试可 monkeypatch）；
- 判定复用 MS2 证据链路：`evaluate_assertions` + `EvidenceStore.build_pack` +
  `evaluate_and_judge`（证据包写入内容寻址证据库；`evidence=None` 时走等价的轻量判定，供单测）；
- 尝试次数 1–2：默认取 `config.dry_run.attempts`，请求可覆盖（clamp 到 1–2）；
- attempt 级 status：verdict `pass` → `passed`，`fail` → `failed`，其余（error / blocked /
  cannot_verify）→ `error`；整体全 passed 才 `passed`，否则 `needs_revision=true`；
- 两次结果不一致 → `flaky=true`（仅标签，不改变 status 语义）；
- dry-run 不修改 spec（失败只标 needs_revision，回到修订）。
"""

from __future__ import annotations

import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from traceproof.evidence.assertions import evaluate_assertions
from traceproof.evidence.store import EvidenceStore
from traceproof.evidence.verdict import evaluate_and_judge
from traceproof.generation.cases_repo import ArtifactFiles
from traceproof.generation.compiler import CompileError, extract_runner_case
from traceproof_runner.case import CaseLoadError, load_case_data
from traceproof_runner.runner import RunnerOptions, run_cases

MIN_ATTEMPTS = 1
MAX_ATTEMPTS = 2
PASSED = "passed"
FAILED = "failed"
ERROR = "error"


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


class IdSequence:
    """进程内 ID 序列（`<PREFIX>-YYMMDD-NNN`；dry-run 的临时 run / evidence / verdict / manifest id）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, str], int] = {}

    def next(self, prefix: str, moment: datetime) -> str:
        day = moment.astimezone(UTC).strftime("%y%m%d")
        with self._lock:
            key = (prefix, day)
            self._counters[key] = self._counters.get(key, 0) + 1
            sequence = self._counters[key]
        return f"{prefix}-{day}-{sequence:03d}"


_DEFAULT_SEQUENCE = IdSequence()


def next_id(prefix: str, moment: datetime) -> str:
    """分配一个符合契约 ID 形状的序号（`RUN-261226-001` / `EP-...` / `VRD-...` / `MAN-...`）。"""
    return _DEFAULT_SEQUENCE.next(prefix, moment)


@dataclass(frozen=True)
class DryRunAttemptResult:
    """一次 dry-run 尝试的结果（对应契约 `DryRunAttempt`）。"""

    attempt: int
    status: str
    duration_ms: int
    summary: dict[str, Any] = field(default_factory=dict)
    run_id: str | None = None


@dataclass(frozen=True)
class DryRunOutcome:
    """一次 dry-run（1–2 次尝试）的汇总，对应契约 `DryRunResponse` 的核心字段。"""

    status: str
    attempts: tuple[DryRunAttemptResult, ...]
    flaky: bool
    needs_revision: bool

    def to_dict(self, *, base_url: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": self.status,
            "attempts": [
                {
                    "attempt": item.attempt,
                    "status": item.status,
                    "duration_ms": item.duration_ms,
                    "summary": dict(item.summary),
                }
                for item in self.attempts
            ],
            "flaky": self.flaky,
            "needs_revision": self.needs_revision,
        }
        if base_url is not None:
            payload["base_url"] = base_url
        return payload


def resolve_attempts(requested: int | None, *, configured: int = MIN_ATTEMPTS) -> int:
    """解析尝试次数：默认取配置，请求可覆盖，clamp 到 1–2。"""
    value = configured if requested is None else requested
    return max(MIN_ATTEMPTS, min(MAX_ATTEMPTS, int(value)))


def runner_case_from_artifact(artifact: ArtifactFiles) -> dict[str, Any]:
    """从编译产物 `test_case.py` 取回内嵌 Runner 用例并重新校验。"""
    try:
        data = extract_runner_case(artifact.test_source)
    except CompileError as exc:
        raise CompileError(
            f"编译产物无法读取 Runner 用例：{exc}",
            details={"case_id": artifact.case_id, "version": artifact.version},
        ) from exc
    try:
        load_case_data(data, source=artifact.test_path)
    except (CaseLoadError, ValueError) as exc:
        raise CompileError(
            f"编译产物未通过 Runner 用例校验：{exc}",
            details={"case_id": artifact.case_id, "version": artifact.version},
        ) from exc
    return data


def _attempt_status(outcome: str) -> str:
    if outcome == "pass":
        return PASSED
    if outcome == "fail":
        return FAILED
    return ERROR


def _count_evaluations(evaluations: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"total": len(evaluations), "matched": 0, "mismatched": 0, "unresolved": 0, "other": 0}
    for item in evaluations:
        status = str(item.get("status", ""))
        if status in ("matched", "mismatched", "unresolved"):
            counts[status] += 1
        else:
            counts["other"] += 1
    return counts


def _compact_evaluations(evaluations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "key": item.get("key"),
            "target": item.get("target"),
            "status": item.get("status"),
            "reason_code": item.get("reason_code"),
        }
        for item in evaluations
    ]


def _lightweight_judgment(
    raw_result: dict[str, Any], evaluations: list[dict[str, Any]]
) -> tuple[str, str, list[str]]:
    """无 EvidenceStore 时的等价判定（不构建证据包，仅按 Runner 阶段与断言结果）。"""
    raw_status = raw_result.get("status")
    if raw_status == "error":
        return ERROR, "Runner 执行出错", ["runner_error"]
    if raw_status == "blocked":
        return ERROR, "Runner 被阻塞（如浏览器不可用 / SUT 未就绪）", ["runner_blocked"]
    if raw_status != "completed":
        return ERROR, f"Runner 未完成（status={raw_status!r}）", ["runner_incomplete"]
    if not evaluations:
        return ERROR, "没有可求值断言（I1）", ["no_assertions"]
    statuses = {str(item.get("status")) for item in evaluations}
    if "unresolved" in statuses:
        return ERROR, "存在无法求值的断言（证据缺失）", ["evidence_missing"]
    if "mismatched" in statuses:
        return FAILED, "断言不匹配", ["assertion_mismatch"]
    if statuses != {"matched"}:
        return ERROR, "断言结果包含未知状态", ["assertion_unknown"]
    return PASSED, "全部断言匹配", []


def _judge_attempt(
    raw_result: dict[str, Any],
    *,
    raw_dir: Path,
    evidence: EvidenceStore | None,
    case_id: str,
    case_version: int,
    attempt: int,
    run_id: str,
    now: datetime,
) -> tuple[str, dict[str, Any]]:
    """把一次 Runner raw_result 转成（attempt status, summary）。"""
    evaluations = evaluate_assertions(raw_result)
    summary: dict[str, Any] = {
        "run_id": run_id,
        "runner_status": raw_result.get("status"),
        "error": raw_result.get("error"),
        "assertions": _count_evaluations(evaluations),
        "evaluations": _compact_evaluations(evaluations),
    }
    if evidence is None:
        status, text, reason_codes = _lightweight_judgment(raw_result, evaluations)
        summary.update(
            {
                "verdict_outcome": "pass" if status == PASSED else "fail" if status == FAILED else "error",
                "reason_codes": reason_codes,
                "verdict_summary": text,
                "evidence_pack_id": None,
            }
        )
        return status, summary

    pack_id = next_id("EP", now)
    built = evidence.build_pack(raw_result, raw_dir, pack_id=pack_id, attempt=attempt, run_id=run_id, now=now)
    verdict, judged = evaluate_and_judge(
        raw_result,
        built.pack,
        verdict_id=next_id("VRD", now),
        run_id=run_id,
        manifest_id=next_id("MAN", now),
        case_id=case_id,
        case_version=case_version,
        attempt=attempt,
        now=now,
    )
    status = _attempt_status(verdict.outcome.value)
    summary.update(
        {
            "verdict_id": verdict.id,
            "verdict_outcome": verdict.outcome.value,
            "reason_codes": list(verdict.reason_codes),
            "verdict_summary": verdict.summary,
            "evidence_pack_id": built.pack.id,
            "evidence_hash": built.manifest_hash,
            "raw_result_hash": built.raw_result_hash,
            "assertions": _count_evaluations(judged),
            "evaluations": _compact_evaluations(judged),
        }
    )
    return status, summary


def _failure_summary(*, run_id: str, raw: dict[str, Any] | None, code: str, message: str) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "runner_status": (raw or {}).get("status", "error"),
        "error": (raw or {}).get("error") or {"code": code, "message": message},
        "verdict_outcome": "error",
        "reason_codes": [code],
        "verdict_summary": message,
    }


async def run_dry_run_attempt(
    *,
    runner_case: dict[str, Any],
    case_id: str,
    case_version: int,
    base_url: str,
    attempt: int,
    evidence: EvidenceStore | None = None,
    env: str = "demo",
    timeout_s: float = 120.0,
    now: Callable[[], datetime] | None = None,
) -> DryRunAttemptResult:
    """执行一次 dry-run 尝试：Runner 跑编译产物 → 证据包 → 判定（异常降级为 attempt=error）。"""
    clock = now or _utcnow
    started = clock()
    run_id = next_id("RUN", started)
    definition = load_case_data(dict(runner_case), source=f"{case_id}@v{case_version}")
    t0 = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix="traceproof-dryrun-") as out_dir_name:
            out_dir = Path(out_dir_name)
            raw_results = await run_cases(
                [definition],
                base_url=base_url,
                out_dir=out_dir,
                env=env,
                options=RunnerOptions(default_timeout_s=timeout_s),
                attempt=attempt,
                run_id=run_id,
            )
            raw = (
                raw_results[0]
                if raw_results
                else {
                    "status": "error",
                    "error": {"code": "runner_no_result", "message": "Runner 未返回结果"},
                }
            )
            try:
                status, summary = _judge_attempt(
                    raw,
                    raw_dir=out_dir / case_id,
                    evidence=evidence,
                    case_id=case_id,
                    case_version=case_version,
                    attempt=attempt,
                    run_id=run_id,
                    now=started,
                )
            except Exception as exc:  # noqa: BLE001 - 证据构建 / 判定失败降级为 attempt=error
                status = ERROR
                summary = _failure_summary(
                    run_id=run_id,
                    raw=raw,
                    code="evidence_build_failed",
                    message=f"证据包构建 / 判定失败：{exc}",
                )
    except Exception as exc:  # noqa: BLE001 - Runner 崩溃转成 attempt=error，不抛 500
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        return DryRunAttemptResult(
            attempt=attempt,
            status=ERROR,
            duration_ms=elapsed_ms,
            summary=_failure_summary(
                run_id=run_id, raw=None, code="runner_exception", message=f"Runner 异常：{exc}"
            ),
            run_id=run_id,
        )

    elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
    duration_ms = raw.get("duration_ms")
    if not isinstance(duration_ms, int) or isinstance(duration_ms, bool) or duration_ms < 0:
        duration_ms = elapsed_ms
    return DryRunAttemptResult(
        attempt=attempt, status=status, duration_ms=duration_ms, summary=summary, run_id=run_id
    )


async def execute_dry_run(
    *,
    runner_case: dict[str, Any],
    case_id: str,
    case_version: int,
    base_url: str,
    attempts: int | None = None,
    configured_attempts: int = MIN_ATTEMPTS,
    evidence: EvidenceStore | None = None,
    env: str = "demo",
    timeout_s: float = 120.0,
    now: Callable[[], datetime] | None = None,
) -> DryRunOutcome:
    """执行 1–2 次 dry-run 尝试并汇总（flaky=两次结果不一致；非 passed → needs_revision）。"""
    count = resolve_attempts(attempts, configured=configured_attempts)
    results: list[DryRunAttemptResult] = []
    for index in range(1, count + 1):
        results.append(
            await run_dry_run_attempt(
                runner_case=runner_case,
                case_id=case_id,
                case_version=case_version,
                base_url=base_url,
                attempt=index,
                evidence=evidence,
                env=env,
                timeout_s=timeout_s,
                now=now,
            )
        )
    statuses = [item.status for item in results]
    if all(item == PASSED for item in statuses):
        overall = PASSED
    elif FAILED in statuses:
        overall = FAILED
    else:
        overall = ERROR
    return DryRunOutcome(
        status=overall,
        attempts=tuple(results),
        flaky=len(set(statuses)) > 1,
        needs_revision=overall != PASSED,
    )


__all__ = [
    "ERROR",
    "FAILED",
    "MAX_ATTEMPTS",
    "MIN_ATTEMPTS",
    "PASSED",
    "DryRunAttemptResult",
    "DryRunOutcome",
    "IdSequence",
    "execute_dry_run",
    "next_id",
    "resolve_attempts",
    "run_dry_run_attempt",
    "runner_case_from_artifact",
]
