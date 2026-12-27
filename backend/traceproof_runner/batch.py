"""MS4 Wave 4.1（G4-5a）：Runner 批量执行库能力。

在既有 `traceproof_runner.v0` 单用例执行（`run_case` / `run_cases`）之上，提供：

- **并行分片执行**：`execute_manifest` 按运行清单并发执行（`parallel` 1–8，默认 2），
  结果始终按输入清单顺序返回；
- **重试策略**：仅瞬时错误（超时 / 5xx / 启动错误 / Runner error 等）自动重试至
  `max_retries`（默认 1，即最多 2 次尝试）；断言失败、业务 fail、显式 blocked 不重试；
- **单用例墙钟超时**：`case_timeout_s` 到点后取消该次尝试并隔离，不阻塞并行批；
  超时记为 `error`（`error_code=case_timeout`、`transient_error=true`），走重试策略；
- **flaky 独立重跑**：重试循环收敛为 `fail` 后追加一次 `trigger=flaky_rerun` 的独立
  尝试；若重跑通过则 `flaky=true`（仅输出 `labels=("flaky",)`，不新增 Verdict outcome）；
- **确定性返回结构**：`RunExecutionResult` / `CaseExecutionResult` / `AttemptResult`
  字段与 `models.py` 的 `CaseExecutionRow` / `AttemptRow` 对齐，可被 G4-5b 直接序列化写库；
- **已钉住版本重放**：传入 manifest entries（`case_id + case_version`）与对应版本的
  用例定义后按给定版本执行，绝不回退到“最新版本”。

本模块只做“执行编排 / 尝试记录 / 分类提示”，判定仍以 G2-3 断言引擎与判定引擎为准
（`classify_raw_result` 的 pass/fail 仅用作重试与 flaky 策略的提示，可通过 `classifier` 覆盖）。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import re
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from traceproof_runner.case import CaseDefinition
from traceproof_runner.runner import (
    RunnerOptions,
    _base_result,
    _elapsed_ms,
    _finish,
    _utc_now,
    run_case,
)

OUTCOMES: tuple[str, ...] = ("pass", "fail", "error", "blocked", "cannot_verify")
TRIGGER_INITIAL = "initial"
TRIGGER_RETRY = "retry"
TRIGGER_FLAKY_RERUN = "flaky_rerun"
FLAKY_LABEL = "flaky"
MIN_PARALLEL = 1
MAX_PARALLEL = 8

_CANCEL_GRACE_S = 5.0
_SAFE_NAME_PATTERN = re.compile(r"[^A-Za-z0-9._-]")
_TRANSIENT_BLOCKED_CODES = frozenset(
    {
        "browser_unavailable",
        "env_unreachable",
        "launch_error",
        "launch_failed",
        "network_error",
        "timeout",
        "connection_reset",
    }
)
_TRANSIENT_BLOCKED_KINDS = frozenset({"timeout", "transient", "network"})
_HTTP_5XX_PATTERN = re.compile(r"HTTP\s*5\d\d|\b5\d\d\b")
_FLAKY_RERUN_OUTCOMES = frozenset({"fail", "error"})


# ------------------------------------------------------------------ 尝试 / 用例 / 运行结果


@dataclass
class AttemptResult:
    """一次执行尝试（与 AttemptRow 对齐；`status` 为 Runner 原始状态）。"""

    attempt_no: int
    trigger: str
    status: str
    outcome: str
    transient_error: bool
    error_code: str | None
    duration_ms: int
    started_at: str
    ended_at: str
    evidence_pack_id: str | None = None
    evidence_dir: str | None = None
    raw_result: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempt_no": self.attempt_no,
            "trigger": self.trigger,
            "status": self.status,
            "outcome": self.outcome,
            "transient_error": self.transient_error,
            "error_code": self.error_code,
            "duration_ms": self.duration_ms,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "evidence_pack_id": self.evidence_pack_id,
            "evidence_dir": self.evidence_dir,
            "raw_result": self.raw_result,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AttemptResult:
        if not isinstance(data, Mapping):
            raise ValueError("AttemptResult 必须是对象")
        raw_result = data.get("raw_result", {})
        if raw_result is None:
            raw_result = {}
        if not isinstance(raw_result, Mapping):
            raise ValueError("AttemptResult.raw_result 必须是对象")
        return cls(
            attempt_no=_require_int(data, "attempt_no"),
            trigger=_require_str(data, "trigger"),
            status=_require_str(data, "status"),
            outcome=_require_str(data, "outcome"),
            transient_error=bool(data.get("transient_error", False)),
            error_code=_optional_str(data.get("error_code")),
            duration_ms=_require_int(data, "duration_ms"),
            started_at=_require_str(data, "started_at"),
            ended_at=_require_str(data, "ended_at"),
            evidence_pack_id=_optional_str(data.get("evidence_pack_id")),
            evidence_dir=_optional_str(data.get("evidence_dir")),
            raw_result=dict(raw_result),
        )


@dataclass
class CaseExecutionResult:
    """单用例执行结果（与 CaseExecutionRow 对齐；`status` 为终态分类）。"""

    case_id: str
    case_version: int
    status: str
    attempts: list[AttemptResult] = field(default_factory=list)
    flaky: bool = False
    verdict_id: str | None = None
    evidence_pack_id: str | None = None
    duration_ms: int = 0
    cost_usd: float = 0.0
    labels: tuple[str, ...] = ()
    final_attempt_no: int | None = None
    error_code: str | None = None
    priority: str | None = None

    @property
    def outcome(self) -> str:
        """`status` 的别名（终态分类：pass / fail / error / blocked / cannot_verify）。"""
        return self.status

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "case_version": self.case_version,
            "priority": self.priority,
            "status": self.status,
            "flaky": self.flaky,
            "labels": list(self.labels),
            "verdict_id": self.verdict_id,
            "evidence_pack_id": self.evidence_pack_id,
            "duration_ms": self.duration_ms,
            "cost_usd": self.cost_usd,
            "final_attempt_no": self.final_attempt_no,
            "error_code": self.error_code,
            "attempts": [attempt.to_dict() for attempt in self.attempts],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CaseExecutionResult:
        if not isinstance(data, Mapping):
            raise ValueError("CaseExecutionResult 必须是对象")
        raw_attempts = data.get("attempts", [])
        if not isinstance(raw_attempts, list):
            raise ValueError("CaseExecutionResult.attempts 必须是数组")
        labels_raw = data.get("labels", [])
        if not isinstance(labels_raw, (list, tuple)):
            raise ValueError("CaseExecutionResult.labels 必须是数组")
        return cls(
            case_id=_require_str(data, "case_id"),
            case_version=_require_int(data, "case_version"),
            status=_require_str(data, "status"),
            attempts=[AttemptResult.from_dict(item) for item in raw_attempts],
            flaky=bool(data.get("flaky", False)),
            verdict_id=_optional_str(data.get("verdict_id")),
            evidence_pack_id=_optional_str(data.get("evidence_pack_id")),
            duration_ms=int(data.get("duration_ms", 0)),
            cost_usd=float(data.get("cost_usd", 0.0)),
            labels=tuple(str(label) for label in labels_raw),
            final_attempt_no=_optional_int(data.get("final_attempt_no")),
            error_code=_optional_str(data.get("error_code")),
            priority=_optional_str(data.get("priority")),
        )


@dataclass
class RunExecutionResult:
    """一次运行清单的确定性执行结果（run 级状态 + 各 case_execution）。"""

    status: str
    env: str
    parallel: int
    case_timeout_s: float
    max_retries: int
    duration_ms: int
    case_executions: list[CaseExecutionResult] = field(default_factory=list)
    summary: dict[str, int] = field(default_factory=dict)
    cost_usd: float = 0.0
    manifest_id: str | None = None
    run_id: str | None = None

    def __post_init__(self) -> None:
        if not self.summary:
            self.summary = summarize(self.case_executions)

    @property
    def by_case_id(self) -> dict[str, CaseExecutionResult]:
        """按 case_id 建索引的便捷视图（顺序仍以 `case_executions` 清单顺序为准）。"""
        return {execution.case_id: execution for execution in self.case_executions}

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "env": self.env,
            "manifest_id": self.manifest_id,
            "run_id": self.run_id,
            "parallel": self.parallel,
            "case_timeout_s": self.case_timeout_s,
            "max_retries": self.max_retries,
            "duration_ms": self.duration_ms,
            "cost_usd": self.cost_usd,
            "summary": dict(self.summary),
            "case_executions": [execution.to_dict() for execution in self.case_executions],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RunExecutionResult:
        if not isinstance(data, Mapping):
            raise ValueError("RunExecutionResult 必须是对象")
        raw_executions = data.get("case_executions", [])
        if not isinstance(raw_executions, list):
            raise ValueError("RunExecutionResult.case_executions 必须是数组")
        raw_summary = data.get("summary", {})
        if not isinstance(raw_summary, Mapping):
            raise ValueError("RunExecutionResult.summary 必须是对象")
        summary: dict[str, int] = {}
        for key, value in raw_summary.items():
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"RunExecutionResult.summary.{key} 必须是整数")
            summary[str(key)] = value
        return cls(
            status=_require_str(data, "status"),
            env=_require_str(data, "env"),
            parallel=_require_int(data, "parallel"),
            case_timeout_s=float(data.get("case_timeout_s", 0.0)),
            max_retries=_require_int(data, "max_retries"),
            duration_ms=_require_int(data, "duration_ms"),
            case_executions=[CaseExecutionResult.from_dict(item) for item in raw_executions],
            summary=summary,
            cost_usd=float(data.get("cost_usd", 0.0)),
            manifest_id=_optional_str(data.get("manifest_id")),
            run_id=_optional_str(data.get("run_id")),
        )


def _require_str(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ValueError(f"字段 {key} 必须是字符串")
    return value


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("字段必须是字符串或 null")
    return value


def _require_int(data: Mapping[str, Any], key: str) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"字段 {key} 必须是整数")
    return value


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("字段必须是整数或 null")
    return value


_SUMMARY_KEYS: dict[str, str] = {
    "pass": "passed",
    "fail": "failed",
    "error": "error",
    "blocked": "blocked",
    "cannot_verify": "cannot_verify",
}


def summarize(executions: Sequence[CaseExecutionResult]) -> dict[str, int]:
    """按契约 §3.5 的 summary 键名汇总各 case_execution 终态。"""
    summary = {
        "total": len(executions),
        "passed": 0,
        "failed": 0,
        "error": 0,
        "blocked": 0,
        "cannot_verify": 0,
    }
    for execution in executions:
        key = _SUMMARY_KEYS.get(execution.status)
        if key is None:
            raise ValueError(f"未知的 case_execution 终态：{execution.status!r}")
        summary[key] += 1
    return summary


# ------------------------------------------------------------------ 清单条目 / 已钉住版本


@dataclass(frozen=True)
class ManifestEntry:
    """运行清单中的一条用例引用（已钉住 case_version）。"""

    case_id: str
    case_version: int
    priority: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"case_id": self.case_id, "case_version": self.case_version, "priority": self.priority}


class PinnedCaseNotFoundError(ValueError):
    """清单引用的 pinned `case_version` 未提供（严禁回退到最新版本）。"""

    def __init__(self, message: str, missing: Sequence[ManifestEntry] | None = None) -> None:
        super().__init__(message)
        self.missing: tuple[ManifestEntry, ...] = tuple(missing or ())


def _coerce_version(value: Any, case_id: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"case_version 不合法：{value!r}（case_id={case_id}）")
    if isinstance(value, int):
        version = value
    elif isinstance(value, str) and value.strip().isdigit():
        version = int(value.strip())
    else:
        raise ValueError(f"case_version 必须是正整数：{value!r}（case_id={case_id}）")
    if version < 1:
        raise ValueError(f"case_version 必须 ≥ 1：{version}（case_id={case_id}）")
    return version


def coerce_manifest_entry(entry: Any) -> ManifestEntry:
    """接受 ManifestEntry / Mapping / 带属性对象（如 ManifestEntryRow）/ (id, version) 元组。"""
    if isinstance(entry, ManifestEntry):
        return ManifestEntry(
            entry.case_id, _coerce_version(entry.case_version, entry.case_id), entry.priority
        )
    priority: str | None = None
    if isinstance(entry, Mapping):
        case_id = entry.get("case_id")
        version = entry.get("case_version")
        priority_value = entry.get("priority")
        priority = priority_value if isinstance(priority_value, str) and priority_value else None
    elif isinstance(entry, (tuple, list)) and len(entry) in (2, 3):
        case_id = entry[0]
        version = entry[1]
        priority_value = entry[2] if len(entry) == 3 else None
        priority = priority_value if isinstance(priority_value, str) and priority_value else None
    else:
        case_id = getattr(entry, "case_id", None)
        version = getattr(entry, "case_version", None)
        priority_value = getattr(entry, "priority", None)
        priority = priority_value if isinstance(priority_value, str) and priority_value else None
    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError(f"manifest entry 缺少合法 case_id：{entry!r}")
    normalized = case_id.strip()
    return ManifestEntry(normalized, _coerce_version(version, normalized), priority)


def _iter_case_definitions(cases: Iterable[Any] | Mapping[Any, Any]) -> Iterable[Any]:
    if isinstance(cases, Mapping):
        return list(cases.values())
    return cases


def _index_pinned_cases(
    cases: Iterable[Any] | Mapping[Any, Any],
) -> tuple[dict[tuple[str, int], CaseDefinition], frozenset[str]]:
    """按 `(case_id, case_version)` 建索引；只认给定版本，不做“最新版本”解析。"""
    index: dict[tuple[str, int], CaseDefinition] = {}
    known_ids: set[str] = set()
    for case in _iter_case_definitions(cases):
        case_id = getattr(case, "case_id", None)
        version = getattr(case, "case_version", None)
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError(f"用例定义缺少合法 case_id：{case!r}")
        normalized = case_id.strip()
        version_int = _coerce_version(version, normalized)
        key = (normalized, version_int)
        if key in index:
            raise ValueError(f"用例版本重复提供：{normalized} v{version_int}")
        index[key] = case
        known_ids.add(normalized)
    return index, frozenset(known_ids)


# ------------------------------------------------------------------ 断言分类（G2-3 对齐提示）


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _as_number(value: Any) -> float | None:
    if _is_number(value):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _normalize_text(value: str) -> str:
    return value.strip()


def _compare_values(actual: Any, expected: Any, comparator: str) -> bool:
    """与 `traceproof.evidence.assertions.compare_values` 保持一致的纯比较（避免 Runner 依赖控制面）。"""
    if comparator not in {"eq", "neq", "contains", "not_contains", "regex", "gte", "lte", "exists"}:
        raise ValueError(f"未知比较算子：{comparator}")
    if comparator == "exists":
        return actual is not None
    if comparator == "eq":
        if isinstance(actual, bool) or isinstance(expected, bool):
            return actual is expected
        if _is_number(actual) and _is_number(expected):
            return math.isclose(float(actual), float(expected), rel_tol=0.0, abs_tol=1e-9)
        if isinstance(actual, str) and isinstance(expected, str):
            return _normalize_text(actual) == _normalize_text(expected)
        if actual is None or expected is None:
            return actual is expected
        return bool(actual == expected)
    if comparator == "neq":
        return not _compare_values(actual, expected, "eq")
    if comparator == "contains":
        if actual is None:
            return False
        if isinstance(actual, str):
            return str(expected) in actual
        if isinstance(actual, dict):
            return expected in actual or str(expected) in actual
        if isinstance(actual, (list, tuple)):
            return any(_compare_values(item, expected, "eq") for item in actual)
        return str(expected) in str(actual)
    if comparator == "not_contains":
        if actual is None:
            return True
        if isinstance(actual, str):
            return str(expected) not in actual
        if isinstance(actual, dict):
            return expected not in actual and str(expected) not in actual
        if isinstance(actual, (list, tuple)):
            return not any(_compare_values(item, expected, "eq") for item in actual)
        return str(expected) not in str(actual)
    if comparator == "regex":
        if not isinstance(actual, str):
            return False
        if not isinstance(expected, str):
            raise ValueError("regex 的 expected 必须是字符串")
        try:
            return re.search(expected, actual) is not None
        except re.error as exc:
            raise ValueError(f"正则表达式不合法：{exc}") from exc
    left = _as_number(actual)
    right = _as_number(expected)
    if left is None or right is None:
        return False
    return left >= right if comparator == "gte" else left <= right


def _assertion_hint(record: Mapping[str, Any]) -> str:
    """单条断言记录的提示求值（与 G2-3 `evaluate_assertion_record` 同规则）。"""
    expected = record.get("expected")
    if expected is None:
        return "unresolved"
    resolution = record.get("resolution") or "resolved"
    detail = record.get("resolution_detail")
    if resolution == "missing_evidence" or resolution == "unsupported_kind":
        return "unresolved"
    comparator = record.get("comparator", "eq")
    if not isinstance(comparator, str):
        return "unresolved"
    try:
        if resolution != "resolved":
            if detail and "截断" in str(detail):
                return "unresolved"
            matched = _compare_values(None, expected, comparator)
        else:
            matched = _compare_values(record.get("actual"), expected, comparator)
    except ValueError:
        return "unresolved"
    return "matched" if matched else "mismatched"


def classify_raw_result(raw_result: Mapping[str, Any]) -> str:
    """把一次 `raw_result` 归类为 pass / fail / error / blocked / cannot_verify（重试/flaky 提示）。

    仅作执行层策略提示：`error` / `blocked` 直接取 Runner 状态；`completed` 时逐条断言求值
    （无断言 / 任一 unresolved → cannot_verify；任一 mismatched → fail；全部 matched → pass）。
    证据完整度与最终 Verdict 仍由 G2-3 判定引擎给出（G4-5b）。
    """
    if not isinstance(raw_result, Mapping):
        return "error"
    status = raw_result.get("status")
    if status == "error":
        return "error"
    if status == "blocked":
        return "blocked"
    if status != "completed":
        return "cannot_verify"
    records = raw_result.get("assertions")
    if not isinstance(records, list) or not records:
        return "cannot_verify"
    outcomes = [_assertion_hint(item) for item in records if isinstance(item, Mapping)]
    if not outcomes:
        return "cannot_verify"
    if any(outcome == "unresolved" for outcome in outcomes):
        return "cannot_verify"
    if any(outcome == "mismatched" for outcome in outcomes):
        return "fail"
    return "pass"


def is_transient_failure(raw_result: Mapping[str, Any]) -> bool:
    """判断一次失败是否属于瞬时错误（仅瞬时错误自动重试）。

    - Runner 状态 `error`（脚本异常 / 步骤失败 / 超时）：视为瞬时；
    - Runner 状态 `blocked`：仅启动/环境/网络类错误或消息含 5xx 视为瞬时；
      登录失败 / 显式 blocked（4xx 等）不属于瞬时；
    - 已完成但断言失败（fail）/ cannot_verify：不属于瞬时，不自动重试。
    """
    if not isinstance(raw_result, Mapping):
        return False
    status = raw_result.get("status")
    if status == "error":
        return True
    if status != "blocked":
        return False
    error = raw_result.get("error")
    if not isinstance(error, Mapping):
        return False
    code = str(error.get("code") or "").strip().lower()
    kind = str(error.get("kind") or "").strip().lower()
    message = str(error.get("message") or "")
    if code in _TRANSIENT_BLOCKED_CODES or kind in _TRANSIENT_BLOCKED_KINDS:
        return True
    return _HTTP_5XX_PATTERN.search(message) is not None


# ------------------------------------------------------------------ 单次尝试执行


CaseRunner = Callable[..., Awaitable[Mapping[str, Any]]]
Classifier = Callable[[Mapping[str, Any]], str]


def _safe_name(value: str) -> str:
    cleaned = _SAFE_NAME_PATTERN.sub("_", value).strip("._") or "case"
    return cleaned[:80]


def _raw_error_code(raw_result: Mapping[str, Any]) -> str | None:
    error = raw_result.get("error")
    if isinstance(error, Mapping):
        code = error.get("code")
        if isinstance(code, str) and code:
            return code
    return None


def _raw_cost(raw_result: Mapping[str, Any]) -> float:
    value = raw_result.get("cost_usd")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
        return float(value)
    return 0.0


def _consume_task_result(task: asyncio.Task[Any]) -> None:
    with contextlib.suppress(BaseException):
        task.result()


def _short_error(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text[:500]


def _synthetic_raw_result(
    case: CaseDefinition,
    *,
    env: str,
    attempt: int,
    run_id: str | None,
    base_url: str,
    timeout_s: float,
    options: RunnerOptions,
    code: str,
    message: str,
    kind: str,
    started_at: str,
) -> dict[str, Any]:
    result = _base_result(case, env=env, attempt=attempt, run_id=run_id)
    result["started_at"] = started_at
    result["base_url"] = base_url.rstrip("/")
    result["timeout_s"] = float(timeout_s)
    result["capture"] = options.capture_for(case).to_dict()
    result["status"] = "error"
    result["error"] = {"code": code, "message": message, "kind": kind}
    return result


async def _run_attempt(
    case: CaseDefinition,
    *,
    attempt_no: int,
    trigger: str,
    case_out: Path,
    base_url: str,
    env: str,
    options: RunnerOptions,
    effective_timeout_s: float,
    run_id: str | None,
    runner: CaseRunner,
    classifier: Classifier,
) -> AttemptResult:
    started_at = _utc_now()
    started = time.perf_counter()
    case_out.mkdir(parents=True, exist_ok=True)

    async def invoke() -> Any:
        return await runner(
            case,
            base_url=base_url,
            out_dir=case_out,
            env=env,
            options=options,
            attempt=attempt_no,
            run_id=run_id,
        )

    task = asyncio.create_task(invoke())
    task.add_done_callback(_consume_task_result)
    try:
        done, _pending = await asyncio.wait({task}, timeout=effective_timeout_s)
        if task in done:
            try:
                value = task.result()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                raw = _finish(
                    _synthetic_raw_result(
                        case,
                        env=env,
                        attempt=attempt_no,
                        run_id=run_id,
                        base_url=base_url,
                        timeout_s=effective_timeout_s,
                        options=options,
                        code="runner_exception",
                        message=f"Runner 调用异常：{type(exc).__name__}: {_short_error(exc)}",
                        kind="error",
                        started_at=started_at,
                    ),
                    case_out,
                    started,
                )
            else:
                if isinstance(value, Mapping):
                    raw = dict(value)
                    if not (case_out / "raw_result.json").exists():
                        (case_out / "raw_result.json").write_text(
                            json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8"
                        )
                else:
                    raw = _finish(
                        _synthetic_raw_result(
                            case,
                            env=env,
                            attempt=attempt_no,
                            run_id=run_id,
                            base_url=base_url,
                            timeout_s=effective_timeout_s,
                            options=options,
                            code="runner_exception",
                            message="Runner 返回值不是映射（dict）",
                            kind="error",
                            started_at=started_at,
                        ),
                        case_out,
                        started,
                    )
        else:
            task.cancel()
            await asyncio.wait({task}, timeout=_CANCEL_GRACE_S)
            raw = _finish(
                _synthetic_raw_result(
                    case,
                    env=env,
                    attempt=attempt_no,
                    run_id=run_id,
                    base_url=base_url,
                    timeout_s=effective_timeout_s,
                    options=options,
                    code="case_timeout",
                    message=f"单用例墙钟超时（{effective_timeout_s:g}s），已中止该次尝试",
                    kind="timeout",
                    started_at=started_at,
                ),
                case_out,
                started,
            )
    except asyncio.CancelledError:
        task.cancel()
        raise
    ended_at = _utc_now()
    duration_ms = int(round(_elapsed_ms(started)))
    raw_status_value = raw.get("status")
    raw_status = raw_status_value if isinstance(raw_status_value, str) and raw_status_value else "error"
    outcome = classifier(raw)
    if outcome not in OUTCOMES:
        raise ValueError(f"classifier 返回了非法结果：{outcome!r}（合法值：{', '.join(OUTCOMES)}）")
    return AttemptResult(
        attempt_no=attempt_no,
        trigger=trigger,
        status=raw_status,
        outcome=outcome,
        transient_error=is_transient_failure(raw),
        error_code=_raw_error_code(raw),
        duration_ms=duration_ms,
        started_at=started_at,
        ended_at=ended_at,
        evidence_dir=str(case_out),
        raw_result=raw,
    )


# ------------------------------------------------------------------ 单用例执行（含重试 / flaky）


async def _execute_entry(
    seq: int,
    entry: ManifestEntry,
    case: CaseDefinition | None,
    *,
    missing_code: str | None,
    out_root: Path,
    base_url: str,
    env: str,
    base_options: RunnerOptions,
    case_timeout_s: float,
    max_retries: int,
    flaky_rerun: bool,
    flaky_rerun_outcomes: frozenset[str],
    run_id: str | None,
    runner: CaseRunner,
    classifier: Classifier,
) -> CaseExecutionResult:
    if case is None:
        return CaseExecutionResult(
            case_id=entry.case_id,
            case_version=entry.case_version,
            status="error",
            priority=entry.priority,
            error_code=missing_code or "case_version_missing",
        )
    internal_timeout_s = min(float(base_options.default_timeout_s), case_timeout_s)
    options = replace(base_options, default_timeout_s=internal_timeout_s)
    if case.timeout_s is not None:
        effective_timeout_s = min(float(case.timeout_s), case_timeout_s)
    else:
        effective_timeout_s = internal_timeout_s
    case_out = out_root / f"{seq:03d}_{_safe_name(case.case_id)}_v{case.case_version}"
    attempts: list[AttemptResult] = []
    retries_used = 0
    attempt_no = 1
    trigger = TRIGGER_INITIAL
    while True:
        attempt = await _run_attempt(
            case,
            attempt_no=attempt_no,
            trigger=trigger,
            case_out=case_out / f"attempt-{attempt_no}",
            base_url=base_url,
            env=env,
            options=options,
            effective_timeout_s=effective_timeout_s,
            run_id=run_id,
            runner=runner,
            classifier=classifier,
        )
        attempts.append(attempt)
        if attempt.outcome == "pass":
            break
        if attempt.transient_error and retries_used < max_retries:
            retries_used += 1
            attempt_no += 1
            trigger = TRIGGER_RETRY
            continue
        break
    final = attempts[-1]
    if flaky_rerun and final.outcome in flaky_rerun_outcomes:
        attempt_no += 1
        rerun = await _run_attempt(
            case,
            attempt_no=attempt_no,
            trigger=TRIGGER_FLAKY_RERUN,
            case_out=case_out / f"attempt-{attempt_no}",
            base_url=base_url,
            env=env,
            options=options,
            effective_timeout_s=effective_timeout_s,
            run_id=run_id,
            runner=runner,
            classifier=classifier,
        )
        attempts.append(rerun)
        final = rerun
    flaky = final.trigger == TRIGGER_FLAKY_RERUN and final.outcome == "pass"
    return CaseExecutionResult(
        case_id=case.case_id,
        case_version=case.case_version,
        status=final.outcome,
        attempts=attempts,
        flaky=flaky,
        evidence_pack_id=final.evidence_pack_id,
        duration_ms=sum(attempt.duration_ms for attempt in attempts),
        cost_usd=round(sum(_raw_cost(attempt.raw_result) for attempt in attempts), 6),
        labels=(FLAKY_LABEL,) if flaky else (),
        final_attempt_no=final.attempt_no,
        error_code=final.error_code,
        priority=entry.priority,
    )


# ------------------------------------------------------------------ 参数校验


def _validate_parallel(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"parallel 必须是 {MIN_PARALLEL}–{MAX_PARALLEL} 的整数，收到：{value!r}")
    if not MIN_PARALLEL <= value <= MAX_PARALLEL:
        raise ValueError(f"parallel 必须在 {MIN_PARALLEL}–{MAX_PARALLEL} 之间，收到：{value}")
    return value


def _validate_timeout(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"case_timeout_s 必须是正数，收到：{value!r}")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"case_timeout_s 必须是有限正数，收到：{value!r}")
    return number


def _validate_retries(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"max_retries 必须是非负整数，收到：{value!r}")
    if value < 0:
        raise ValueError(f"max_retries 必须 ≥ 0，收到：{value}")
    return value


def _validate_rerun_outcomes(values: Iterable[str]) -> frozenset[str]:
    if isinstance(values, str):
        items: Iterable[str] = (values,)
    else:
        items = values
    result = frozenset(items)
    invalid = result - _FLAKY_RERUN_OUTCOMES
    if invalid:
        raise ValueError(
            f"flaky_rerun_outcomes 只支持 fail / error（显式 blocked、cannot_verify、pass 不可重跑），"
            f"收到：{sorted(invalid)}"
        )
    return result


async def _gather_tasks(tasks: list[asyncio.Task[Any]]) -> list[Any]:
    try:
        gathered = await asyncio.gather(*tasks, return_exceptions=True)
    except asyncio.CancelledError:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    for item in gathered:
        if isinstance(item, BaseException):
            raise item
    return list(gathered)


# ------------------------------------------------------------------ 主入口


async def execute_manifest(
    entries: Iterable[Any],
    cases: Iterable[Any] | Mapping[Any, Any],
    *,
    base_url: str,
    out_dir: str | Path,
    env: str = "demo",
    options: RunnerOptions | None = None,
    parallel: int = 2,
    case_timeout_s: float = 120.0,
    max_retries: int = 1,
    flaky_rerun: bool = True,
    flaky_rerun_outcomes: Iterable[str] = ("fail",),
    run_id: str | None = None,
    manifest_id: str | None = None,
    case_runner: CaseRunner | None = None,
    classifier: Classifier | None = None,
    missing_case_policy: Literal["raise", "record"] = "raise",
) -> RunExecutionResult:
    """按运行清单并行分片执行已钉住版本的用例，返回确定性结果结构。

    - `entries`：清单条目（`case_id + case_version` 已钉住），支持 ManifestEntry / Mapping /
      带 `case_id`/`case_version` 属性的对象 / `(case_id, case_version[, priority])`；
    - `cases`：可用用例定义集合（需覆盖清单引用的版本）。`missing_case_policy="raise"`
      （默认）在启动前直接抛 `PinnedCaseNotFoundError`，绝不回退到其他版本；
      `"record"` 则把缺失条目记为 `status="error"` 的 case_execution（无 attempt）继续执行其余用例；
    - `parallel`：并发分片数（1–8，默认 2）；结果始终按 `entries` 输入顺序返回；
    - `case_timeout_s`：单用例墙钟超时（秒），超时取消该次尝试并记为 timeout/transient；
    - `max_retries`：瞬时错误自动重试次数（默认 1 → 最多 2 次尝试）；
    - `flaky_rerun`：重试收敛为 `flaky_rerun_outcomes`（默认仅 `fail`）时追加一次独立
      `flaky_rerun` 尝试；重跑通过则 `flaky=true`、`labels=("flaky",)`；
    - `case_runner`：可注入的 async 执行函数（默认 `run_case`），签名与 `run_case` 一致；
    - `classifier`：可注入的结果分类函数（默认 `classify_raw_result`）；
    - `out_dir` 布局：`<out_dir>/{seq:03d}_{case_id}_v{case_version}/attempt-{attempt_no}/`。
    """
    parallel = _validate_parallel(parallel)
    timeout = _validate_timeout(case_timeout_s)
    retries = _validate_retries(max_retries)
    if not isinstance(flaky_rerun, bool):
        raise ValueError(f"flaky_rerun 必须是 bool，收到：{flaky_rerun!r}")
    rerun_outcomes = _validate_rerun_outcomes(flaky_rerun_outcomes)
    if missing_case_policy not in ("raise", "record"):
        raise ValueError(f"missing_case_policy 只支持 raise / record，收到：{missing_case_policy!r}")
    entries_list = [coerce_manifest_entry(entry) for entry in entries]
    index, known_ids = _index_pinned_cases(cases)
    resolved_cases: list[CaseDefinition | None] = []
    missing_codes: list[str | None] = []
    missing: list[ManifestEntry] = []
    for entry in entries_list:
        case = index.get((entry.case_id, entry.case_version))
        if case is None:
            code = "case_version_missing" if entry.case_id in known_ids else "case_not_found"
            missing.append(entry)
            missing_codes.append(code)
        else:
            missing_codes.append(None)
        resolved_cases.append(case)
    if missing and missing_case_policy == "raise":
        details = ", ".join(f"{entry.case_id} v{entry.case_version}" for entry in missing)
        raise PinnedCaseNotFoundError(
            f"manifest 引用的用例版本未提供（不做最新版本回退）：{details}",
            missing=missing,
        )
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    runner: CaseRunner = case_runner or run_case
    judge: Classifier = classifier or classify_raw_result
    base_options = options or RunnerOptions()
    semaphore = asyncio.Semaphore(parallel)
    started = time.perf_counter()

    async def run_slot(
        seq: int,
        entry: ManifestEntry,
        case: CaseDefinition | None,
        missing_code: str | None,
    ) -> CaseExecutionResult:
        async with semaphore:
            return await _execute_entry(
                seq,
                entry,
                case,
                missing_code=missing_code,
                out_root=out_root,
                base_url=base_url,
                env=env,
                base_options=base_options,
                case_timeout_s=timeout,
                max_retries=retries,
                flaky_rerun=flaky_rerun,
                flaky_rerun_outcomes=rerun_outcomes,
                run_id=run_id,
                runner=runner,
                classifier=judge,
            )

    tasks = [
        asyncio.create_task(run_slot(seq, entry, case, code))
        for seq, (entry, case, code) in enumerate(
            zip(entries_list, resolved_cases, missing_codes, strict=True), start=1
        )
    ]
    executions: list[CaseExecutionResult] = await _gather_tasks(tasks)
    return RunExecutionResult(
        status="completed",
        env=env,
        parallel=parallel,
        case_timeout_s=timeout,
        max_retries=retries,
        duration_ms=int(round(_elapsed_ms(started))),
        case_executions=executions,
        summary=summarize(executions),
        cost_usd=round(sum(execution.cost_usd for execution in executions), 6),
        manifest_id=manifest_id,
        run_id=run_id,
    )


__all__ = [
    "FLAKY_LABEL",
    "MAX_PARALLEL",
    "MIN_PARALLEL",
    "OUTCOMES",
    "TRIGGER_FLAKY_RERUN",
    "TRIGGER_INITIAL",
    "TRIGGER_RETRY",
    "AttemptResult",
    "CaseExecutionResult",
    "ManifestEntry",
    "PinnedCaseNotFoundError",
    "RunExecutionResult",
    "classify_raw_result",
    "coerce_manifest_entry",
    "execute_manifest",
    "is_transient_failure",
    "summarize",
]
