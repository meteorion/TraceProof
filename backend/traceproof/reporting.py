"""MS4 报告指标与 JUnit XML 纯函数。

本模块不读数据库、不访问文件系统，供 `orchestrator.ms2_store.build_report`
与 `api.report_routes` 的报告 / JUnit 导出共用，便于单测直接构造数据验证。

断言级证据映射（`AssertionKind` → 所需 `EvidenceKind` 与中文标签，顺序固定）：

| 断言 kind | 所需证据（kind / 标签） |
| --- | --- |
| `ui_text` / `ui_state` | `screenshot`（截图）、`dom_snapshot`（DOM） |
| `network` / `api_json` | `network`（Network 抓包） |
| `db` | `db_snapshot`（DB 快照） |
| `log` | `log`（日志） |
| `visual` | `screenshot`（截图） |
| 其他 / 未知 kind | 无所需证据（要求 0，`required_evidence=[]`） |

单条所需证据的满足规则：

1. 当前判定（`case_results[].verdict`）对应的证据包必须存在（`evidence_pack` 非空；
   缺失证据包时全部不满足）；
2. 证据包的 `missing_required` 中不得包含该证据的 `kind` 或中文标签（任一出现即不满足）；
3. 证据包 `items` 中至少存在一条 `kind` 相同且 `truncated` 为假的条目即满足；条目的
   `required` 字段不参与该条所需证据的满足判断（非截断存在即可）；
4. 未知 kind 无所需证据，不产生任何 required/satisfied 计数。

报告扩展口径（只追加字段，不删除或改名已有字段）：

- `case_results[].evaluations[]` 与 run 顶层 `evaluations[]`（单用例即该用例的评估，多用例
  为按 `case_results` 顺序拼接的当前判定评估）增加 `required_evidence`、
  `evidence_required`、`evidence_satisfied`；历史 `verdict_history[].evaluations[]` 保持原样。
- 指标只统计当前判定且带 `evaluations` 的项；`effective_pass_rate =
  pass / (pass + fail + error + cannot_verify + blocked)`，分母为 0 时为 `None`（JSON `null`）。
- `assertion_evidence = {"required", "satisfied", "rate"}`，`rate = satisfied / required`，
  `required == 0` 时为 `None`；run 级汇总只计该 run 当前用例评估，任务级汇总只计当前判定。
- `build_junit_xml(report, run_id=None)` 从已聚合报告生成 JUnit XML；`run_id` 过滤指定 run，
  每个 run 生成一个 `<testsuite>`，root 汇总 tests/failures/errors/skipped/time。
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any
from xml.sax.saxutils import escape

from traceproof.core.contracts.enums import (
    AssertionKind,
    EvidenceKind,
    VerdictLabel,
    VerdictOutcome,
)

_REQUIRED_EVIDENCE: dict[str, tuple[tuple[str, str], ...]] = {
    AssertionKind.UI_TEXT.value: (
        (EvidenceKind.SCREENSHOT.value, "截图"),
        (EvidenceKind.DOM_SNAPSHOT.value, "DOM"),
    ),
    AssertionKind.UI_STATE.value: (
        (EvidenceKind.SCREENSHOT.value, "截图"),
        (EvidenceKind.DOM_SNAPSHOT.value, "DOM"),
    ),
    AssertionKind.NETWORK.value: ((EvidenceKind.NETWORK.value, "Network 抓包"),),
    AssertionKind.API_JSON.value: ((EvidenceKind.NETWORK.value, "Network 抓包"),),
    AssertionKind.DB.value: ((EvidenceKind.DB_SNAPSHOT.value, "DB 快照"),),
    AssertionKind.LOG.value: ((EvidenceKind.LOG.value, "日志"),),
    AssertionKind.VISUAL.value: ((EvidenceKind.SCREENSHOT.value, "截图"),),
}

_XML_ILLEGAL_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def assertion_evidence_requirements(assertion_kind: str | None) -> list[dict[str, str]]:
    """返回断言 kind 所需的证据列表（`[{"kind", "label"}]`）；未知 kind 返回 `[]`。"""

    key = assertion_kind if isinstance(assertion_kind, str) else ""
    requirements = _REQUIRED_EVIDENCE.get(key, ())
    return [{"kind": kind, "label": label} for kind, label in requirements]


def _as_sequence(value: Any) -> list[Any]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return list(value)
    return []


def _as_count(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _pack_satisfies(evidence_pack: Mapping[str, Any] | None, kind: str, label: str) -> bool:
    """判断证据包是否满足某条所需证据（详见模块 docstring 的满足规则）。"""

    if not isinstance(evidence_pack, Mapping):
        return False
    missing_raw = evidence_pack.get("missing_required")
    if isinstance(missing_raw, str):
        missing = [missing_raw]
    else:
        missing = [str(item) for item in _as_sequence(missing_raw)]
    if kind in missing or label in missing:
        return False
    for item in _as_sequence(evidence_pack.get("items")):
        if not isinstance(item, Mapping):
            continue
        if str(item.get("kind")) != kind:
            continue
        if bool(item.get("truncated")):
            continue
        return True
    return False


def annotate_evaluation(
    evaluation: Mapping[str, Any], evidence_pack: Mapping[str, Any] | None
) -> dict[str, Any]:
    """给单条断言评估追加证据映射字段，返回新字典（不修改入参）。

    追加字段：`required_evidence`（`[{kind,label,satisfied}]`，仅所需证据）、
    `evidence_required`（所需证据数）、`evidence_satisfied`（满足证据数）。
    """

    annotated = dict(evaluation) if isinstance(evaluation, Mapping) else {}
    required_evidence = [
        {
            **requirement,
            "satisfied": _pack_satisfies(evidence_pack, requirement["kind"], requirement["label"]),
        }
        for requirement in assertion_evidence_requirements(annotated.get("kind"))
    ]
    annotated["required_evidence"] = required_evidence
    annotated["evidence_required"] = len(required_evidence)
    annotated["evidence_satisfied"] = sum(1 for item in required_evidence if item["satisfied"] is True)
    return annotated


def annotate_evaluations(
    evaluations: Sequence[Mapping[str, Any]] | Any,
    evidence_pack: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """批量标注评估列表；非列表输入返回空列表。"""

    return [annotate_evaluation(item, evidence_pack) for item in _as_sequence(evaluations)]


def effective_pass_rate(by_outcome: Mapping[str, Any] | None) -> float | None:
    """有效通过率：pass / (pass+fail+error+cannot_verify+blocked)；分母 0 返回 None。"""

    if not isinstance(by_outcome, Mapping):
        return None
    counts = {outcome.value: _as_count(by_outcome.get(outcome.value, 0)) for outcome in VerdictOutcome}
    denominator = sum(counts.values())
    if denominator <= 0:
        return None
    return counts[VerdictOutcome.PASS.value] / denominator


def summarize_assertion_evidence(
    evaluations: Sequence[Mapping[str, Any]] | Any,
) -> dict[str, Any]:
    """汇总已标注评估的断言证据要求与满足数。

    返回 `{"required": int, "satisfied": int, "rate": float | None}`；
    `required == 0` 时 `rate` 为 `None`。未标注的评估按 0 计。
    """

    required = 0
    satisfied = 0
    for evaluation in _as_sequence(evaluations):
        if not isinstance(evaluation, Mapping):
            continue
        required_items = evaluation.get("required_evidence")
        if isinstance(required_items, Sequence) and not isinstance(required_items, (str, bytes, bytearray)):
            for item in required_items:
                required += 1
                if isinstance(item, Mapping) and item.get("satisfied") is True:
                    satisfied += 1
        else:
            required += _as_count(evaluation.get("evidence_required"))
            satisfied += _as_count(evaluation.get("evidence_satisfied"))
    return {
        "required": required,
        "satisfied": satisfied,
        "rate": satisfied / required if required > 0 else None,
    }


def _clean_xml(value: Any) -> str:
    text = "" if value is None else str(value)
    return _XML_ILLEGAL_CONTROL.sub("", text)


def _xml_text(value: Any) -> str:
    return escape(_clean_xml(value))


def _xml_attr(value: Any) -> str:
    escaped = escape(
        _clean_xml(value),
        {'"': "&quot;", "'": "&apos;", "\n": "&#10;", "\r": "&#13;", "\t": "&#9;"},
    )
    return f'"{escaped}"'


def _duration_seconds(duration_ms: Any) -> float:
    try:
        milliseconds = float(duration_ms)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(milliseconds) or milliseconds <= 0:
        return 0.0
    return milliseconds / 1000.0


def _format_seconds(seconds: float) -> str:
    if not math.isfinite(seconds) or seconds <= 0:
        return "0"
    return f"{seconds:.3f}".rstrip("0").rstrip(".") or "0"


def _format_rate(rate: float | None) -> str:
    if rate is None:
        return "null"
    return f"{rate:.6f}".rstrip("0").rstrip(".") or "0"


def _verdict_reason(verdict: Mapping[str, Any] | None, fallback: str) -> str:
    if not isinstance(verdict, Mapping):
        return fallback
    summary = _clean_xml(verdict.get("summary")).strip()
    if summary:
        return summary
    codes_raw = verdict.get("reason_codes")
    if isinstance(codes_raw, str):
        codes = [codes_raw.strip()] if codes_raw.strip() else []
    else:
        codes = [str(code).strip() for code in _as_sequence(codes_raw) if str(code).strip()]
    if codes:
        return ", ".join(codes)
    return fallback


def _is_flaky(case_result: Mapping[str, Any], verdict: Mapping[str, Any] | None) -> bool:
    if bool(case_result.get("flaky")):
        return True
    if not isinstance(verdict, Mapping):
        return False
    labels_raw = verdict.get("labels")
    if isinstance(labels_raw, str):
        labels = [label.strip() for label in labels_raw.split(",")]
    else:
        labels = [str(label) for label in _as_sequence(labels_raw)]
    return VerdictLabel.FLAKY.value in labels


def _testcase_xml(
    case_result: Mapping[str, Any],
    *,
    classname: str,
    outcome_counts: dict[str, int],
) -> tuple[str, float, bool]:
    verdict_raw = case_result.get("verdict")
    verdict = verdict_raw if isinstance(verdict_raw, Mapping) else None
    raw_outcome = verdict.get("outcome") if verdict is not None else None
    outcome = str(raw_outcome) if raw_outcome is not None else ""
    flaky = _is_flaky(case_result, verdict)

    case_id = _clean_xml(case_result.get("case_id")).strip()
    if not case_id and verdict is not None:
        case_id = _clean_xml(verdict.get("case_id")).strip()
    if not case_id:
        case_id = "unknown"
    seconds = _duration_seconds(case_result.get("duration_ms"))
    attrs = (
        f"classname={_xml_attr(classname)} name={_xml_attr(case_id)} "
        f"time={_xml_attr(_format_seconds(seconds))}"
    )

    children: list[str] = []
    if flaky:
        children.extend(
            [
                "      <properties>",
                '        <property name="traceproof.flaky" value="true"/>',
                "      </properties>",
            ]
        )

    if outcome == VerdictOutcome.PASS.value:
        outcome_counts[VerdictOutcome.PASS.value] += 1
    elif outcome == VerdictOutcome.FAIL.value:
        outcome_counts[VerdictOutcome.FAIL.value] += 1
        message = _verdict_reason(verdict, "断言未通过")
        children.append(
            f'      <failure type="AssertionFailed" message={_xml_attr(message)}>'
            f"{_xml_text(message)}</failure>"
        )
    elif outcome == VerdictOutcome.ERROR.value:
        outcome_counts[VerdictOutcome.ERROR.value] += 1
        message = _verdict_reason(verdict, "执行异常")
        children.append(
            f'      <error type="ExecutionError" message={_xml_attr(message)}>{_xml_text(message)}</error>'
        )
    elif outcome == VerdictOutcome.CANNOT_VERIFY.value:
        outcome_counts[VerdictOutcome.CANNOT_VERIFY.value] += 1
        message = f"cannot_verify · {_verdict_reason(verdict, '无法验证')}"
        children.append(f"      <skipped message={_xml_attr(message)}/>")
    elif outcome == VerdictOutcome.BLOCKED.value:
        outcome_counts[VerdictOutcome.BLOCKED.value] += 1
        message = f"blocked · {_verdict_reason(verdict, '执行被阻断')}"
        children.append(f"      <skipped message={_xml_attr(message)}/>")
    else:
        if verdict is None:
            message = "no_verdict · 尚未产生判定"
        else:
            message = f"{outcome or 'unknown'} · {_verdict_reason(verdict, '未知判定')}"
        children.append(f"      <skipped message={_xml_attr(message)}/>")

    if not children:
        return f"    <testcase {attrs}/>", seconds, flaky
    lines = [f"    <testcase {attrs}>", *children, "    </testcase>"]
    return "\n".join(lines), seconds, flaky


def _suite_assertion_evaluations(run: Mapping[str, Any]) -> list[Any]:
    case_results_raw = run.get("case_results")
    if isinstance(case_results_raw, Sequence) and not isinstance(case_results_raw, (str, bytes, bytearray)):
        evaluations: list[Any] = []
        for case_result in _as_sequence(case_results_raw):
            if isinstance(case_result, Mapping):
                evaluations.extend(_as_sequence(case_result.get("evaluations")))
        return evaluations
    return _as_sequence(run.get("evaluations"))


def _build_suite(run: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    case_results = [
        case_result
        for case_result in _as_sequence(run.get("case_results"))
        if isinstance(case_result, Mapping)
    ]
    run_id = _clean_xml(run.get("run_id")).strip()
    env = _clean_xml(run.get("env")).strip() or "unknown"
    classname = f"traceproof.{env}"
    suite_name = " · ".join(part for part in (run_id, env) if part) or "run"

    outcome_counts = {outcome.value: 0 for outcome in VerdictOutcome}
    case_xmls: list[str] = []
    flaky_count = 0
    total_seconds = 0.0
    for case_result in case_results:
        case_xml, seconds, flaky = _testcase_xml(
            case_result, classname=classname, outcome_counts=outcome_counts
        )
        case_xmls.append(case_xml)
        total_seconds += seconds
        if flaky:
            flaky_count += 1

    tests = len(case_results)
    failures = outcome_counts[VerdictOutcome.FAIL.value]
    errors = outcome_counts[VerdictOutcome.ERROR.value]
    skipped = tests - outcome_counts[VerdictOutcome.PASS.value] - failures - errors
    effective_rate = effective_pass_rate(outcome_counts)
    assertion_summary = summarize_assertion_evidence(_suite_assertion_evaluations(run))

    properties = [
        ("traceproof.run", run_id),
        ("traceproof.pass", str(outcome_counts[VerdictOutcome.PASS.value])),
        ("traceproof.fail", str(failures)),
        ("traceproof.error", str(errors)),
        ("traceproof.cannot_verify", str(outcome_counts[VerdictOutcome.CANNOT_VERIFY.value])),
        ("traceproof.blocked", str(outcome_counts[VerdictOutcome.BLOCKED.value])),
        ("traceproof.flaky_tag", str(flaky_count)),
        ("traceproof.effective_pass_rate", _format_rate(effective_rate)),
        ("traceproof.assertion_evidence_rate", _format_rate(assertion_summary["rate"])),
    ]

    lines = [
        (
            f"  <testsuite name={_xml_attr(suite_name)} tests={_xml_attr(str(tests))} "
            f"failures={_xml_attr(str(failures))} errors={_xml_attr(str(errors))} "
            f"skipped={_xml_attr(str(skipped))} "
            f"time={_xml_attr(_format_seconds(total_seconds))}>"
        ),
        "    <properties>",
    ]
    for name, value in properties:
        lines.append(f'      <property name="{name}" value={_xml_attr(value)}/>')
    lines.append("    </properties>")
    lines.extend(case_xmls)
    lines.append("  </testsuite>")
    stats = {
        "tests": tests,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "seconds": total_seconds,
    }
    return "\n".join(lines), stats


def build_junit_xml(report: Mapping[str, Any], run_id: str | None = None) -> str:
    """从 `build_report` 聚合结果生成 JUnit XML 字符串。

    - `run_id` 不为 None 时只输出该 run 的 `<testsuite>`；找不到时生成空 root；
    - 每个 `case_results[]` 生成一个 `<testcase>`：pass 为空（flaky 时仅写属性），
      fail 写 `<failure type="AssertionFailed">`，error 写 `<error type="ExecutionError">`，
      cannot_verify/blocked 写 `<skipped message="{outcome} · {reason}">`；
      无判定或未知 outcome 也写 `<skipped>`（无判定为 `no_verdict · 尚未产生判定`）；
    - 每个 suite 的 `<properties>` 含 `traceproof.run`、五个判定计数
      `traceproof.pass|fail|error|cannot_verify|blocked`、`traceproof.flaky_tag`、
      `traceproof.effective_pass_rate`、`traceproof.assertion_evidence_rate`；
      比率分母为 0 时写 `null`；
    - flaky 用例（case_result.flaky 为真或 verdict.labels 含 `flaky`）在 testcase 内写
      `<properties><property name="traceproof.flaky" value="true"/></properties>`。
    """

    runs_raw = report.get("runs") if isinstance(report, Mapping) else None
    selected_runs: list[Mapping[str, Any]] = []
    for run in _as_sequence(runs_raw):
        if not isinstance(run, Mapping):
            continue
        if run_id is not None and str(run.get("run_id")) != str(run_id):
            continue
        selected_runs.append(run)

    suite_xmls: list[str] = []
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "seconds": 0.0}
    for run in selected_runs:
        suite_xml, stats = _build_suite(run)
        suite_xmls.append(suite_xml)
        for key in ("tests", "failures", "errors", "skipped"):
            totals[key] += stats[key]
        totals["seconds"] += stats["seconds"]

    lines = [
        (
            f'<testsuites name="TraceProof" tests={_xml_attr(str(totals["tests"]))} '
            f"failures={_xml_attr(str(totals['failures']))} "
            f"errors={_xml_attr(str(totals['errors']))} "
            f"skipped={_xml_attr(str(totals['skipped']))} "
            f"time={_xml_attr(_format_seconds(totals['seconds']))}>"
        ),
        *suite_xmls,
        "</testsuites>",
    ]
    return "\n".join(lines)
