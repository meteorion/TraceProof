"""Wave 3.3 黄金集真实标定入口：真实拆解 → GenerationResult → golden_eval 报告。

流程（单个来源 / 一次模型调用；真实 gateway 会写 `model_usage` SQLite，fake gateway 不写）：

1. 读 `examples/golden/golden_set.json`，按 `prd_text` 现场解析锚点（与 T3-2 来源入库的
   `parse_anchors` 一致），构造 `SourceContext`；
2. 用与 T3-6 相同的 `build_decompose_messages` / `DecomposeOutput` 经 `ModelGateway` 调模型，
   再经 `normalize_decompose_output` 归一（引用一律取锚点原文，无锚点 expected 清空）；
3. 按 citation（回退 anchor_key / ac_refs / 标题相似度）把候选挂到黄金 AC，导出
   `GenerationResult` JSON；无法映射到任何黄金 AC 的候选不进入按 AC 的 `cases`，但以
   `unmatched_candidates`（数量）和 `unmatched_candidate_details`（原始序号 / 标题 /
   引用摘要）附加在结果上，并计入 `GoldenRunReport` 的全候选口径分母；
4. 调 `evaluate_golden_set` 得到评估结果，再包装为 `GoldenRunReport`（全候选口径 +
   本次 usage 汇总）输出报告 JSON。

口径与预算（详见 `docs/reports/g3-8-golden-report.md`）：
- 模型候选的 `status` 统一记为 `adopted`：这是“假设人审全部采纳”的上限校准，
  不代表真实人工采纳率；
- 每条候选按其 `suggested_expected` 映射成一条 spec 断言后过 review 守卫：
  任一候选 expected 为空即 `guard.blocked=true, code=empty_assertion`，
  因而无依据样本（GC-005/GC-011/GC-016）能否被拦截取决于模型是否按要求留空；
- 未映射候选计数：`GoldenRunReport.metrics` 的 `citation_accuracy` 采用全候选口径
  （分母 = 已映射 + 未映射），并新增 `candidate_adoption_rate`；`golden_eval` 原生
  可映射口径值保留在 `mapped_citation_accuracy` / `mapped_candidate_adoption_rate` 供对照；
- 预算作用域：每次运行使用独立 `task_scope =
  golden:{sha256(source_id)[:8]}:{sha256(run_id)[:8]}`（24 字符，对齐
  `model_usage.task_id` 的 String(24)），避免多次标定在同一任务上累计撞 $1 任务上限；
  单日预算仍按 UTC 自然日跨任务共享。`--task-budget` / `task_budget_usd` 可显式指定本次
  任务上限，缺省沿用 config（默认 $1/任务、$10/日）；
- 记账：真实 `OpenAICompatibleGateway` 的每次上游尝试写入 `model_usage` SQLite，
  报告的 `usage` 汇总本次作用域由 SQLite 读回的记录数与费用；fake gateway 不写
  SQLite（`calls=1` 但 `recorded_calls=0`、`cost_usd=0.0`）；
- 未配置模型（base_url/model/key 缺失）→ `GatewayNotConfiguredError`，退出码 2。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import unicodedata
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from traceproof.config import BudgetConfig, load_config
from traceproof.core.contracts.base import Citation, ContractModel
from traceproof.core.contracts.enums import GuardStage, SourceType
from traceproof.db.models import ModelUsageRow
from traceproof.gateway.contracts import (
    GatewayNotConfiguredError,
    ModelGateway,
    ModelGatewayError,
)
from traceproof.gateway.runtime import gateway_runtime
from traceproof.gateway.usage import UsageStore
from traceproof.generation.candidates import SourceAnchorView, SourceContext
from traceproof.generation.decompose import (
    SCHEMA_NAME,
    DecomposeOutput,
    build_decompose_messages,
    normalize_decompose_output,
)
from traceproof.generation.golden_eval import (
    ADOPTION_TARGET,
    CITATION_ACCURACY_THRESHOLD,
    EMPTY_ASSERTION_CODE,
    CaseGeneration,
    GenerationResult,
    GoldenCandidate,
    GoldenCase,
    GoldenEvalReport,
    GoldenSet,
    GuardOutcome,
    MetricResult,
    SpecAssertionOut,
    evaluate_golden_set,
    load_golden_set,
    write_report,
)
from traceproof.generation.sources import parse_anchors

GOLDEN_SOURCE_TITLE = "G3-8 黄金集 PRD（golden_prd.md）"
GOLDEN_SOURCE_KIND = "prd"
TASK_SCOPE_MAX_LEN = 24
_UNMATCHED_TITLE_MAX = 200
_UNMATCHED_QUOTE_MAX = 200
_RUN_METADATA_ATTRS = ("unmatched_candidates", "unmatched_candidate_details", "task_scope", "usage")


class UnmatchedCandidate(ContractModel):
    """未映射到任何黄金 AC 的模型候选摘要（保留原始序号与引用截断信息）。"""

    draft_index: int = Field(ge=0, description="归一化后候选在原始输出序列中的 0 起序号")
    title: str = Field(default="", max_length=_UNMATCHED_TITLE_MAX)
    citation_section: str | None = Field(default=None, max_length=200)
    citation_quote: str | None = Field(default=None, max_length=_UNMATCHED_QUOTE_MAX)
    ac_refs: tuple[str, ...] = Field(default=(), description="模型自报的 AC 引用（未命中黄金 AC 时仅留档）")
    reason: str = Field(default="no_golden_ac_match", max_length=80)


class GoldenRunUsage(ContractModel):
    """本次标定作用域的 usage 汇总（真实 gateway 从 SQLite 读回；fake 不记账为 0）。"""

    task_scope: str = Field(min_length=1, max_length=TASK_SCOPE_MAX_LEN)
    calls: int = Field(ge=0, description="对 ModelGateway.complete 的调用次数（单次标定为 1）")
    recorded_calls: int = Field(
        default=0,
        ge=0,
        description="usage SQLite 中本次 task scope 的记账行数（含网关内部重试尝试；fake gateway 为 0）",
    )
    cost_usd: float = Field(
        default=0.0,
        ge=0,
        description="usage SQLite 中本次 task scope 的费用合计（USD；fake gateway 为 0）",
    )


class GoldenRunReport(GoldenEvalReport):
    """golden_run 报告：GoldenEvalReport + 全候选口径指标 + 本次 usage 汇总。

    `metrics.citation_accuracy` 使用全候选口径（分母含未映射候选），是推荐判定口径；
    可映射口径（golden_eval 原生口径）保留在 `mapped_citation_accuracy` 等字段供对照。
    """

    mapped_candidates: int = Field(
        default=0, ge=0, description="成功映射到黄金 AC 的候选数（可映射口径分母）"
    )
    unmatched_candidates: int = Field(
        default=0, ge=0, description="未能映射到任何黄金 AC 的候选数（全候选口径额外分母）"
    )
    total_candidates: int = Field(
        default=0, ge=0, description="全部候选数 = mapped_candidates + unmatched_candidates"
    )
    unmatched_candidate_details: tuple[UnmatchedCandidate, ...] = ()
    mapped_citation_accuracy: float = Field(
        default=0.0, ge=0, le=1, description="可映射口径引用准确率（golden_eval 原生口径）"
    )
    citation_accuracy_all_candidates: float = Field(
        default=0.0, ge=0, le=1, description="全候选口径引用准确率（metrics.citation_accuracy 同值）"
    )
    candidate_adopted: int = Field(default=0, ge=0, description="映射到黄金 AC 且 status=adopted 的候选数")
    candidate_adoption_rate: float | None = Field(
        default=None,
        ge=0,
        le=1,
        description="全候选口径生成候选采纳率 = candidate_adopted / total_candidates",
    )
    mapped_candidate_adoption_rate: float | None = Field(
        default=None,
        ge=0,
        le=1,
        description="可映射口径生成候选采纳率 = candidate_adopted / mapped_candidates",
    )
    task_scope: str = Field(
        default="",
        max_length=TASK_SCOPE_MAX_LEN,
        description="本次标定的 usage.task_id 作用域（model_usage.task_id 列宽 24）",
    )
    usage: GoldenRunUsage | None = Field(
        default=None,
        description="本次标定 usage 汇总（真实 gateway 取自 SQLite；fake/不记账 gateway 记录数为 0）",
    )


def normalize_text(value: str) -> str:
    return "".join(
        ch
        for ch in unicodedata.normalize("NFKC", value or "").casefold()
        if not ch.isspace() and ch not in "，。、；：「」『』《》〈〉！？·～—…“”‘’、,.;:!?()（）[]【】"
    )


def build_golden_source_context(golden: GoldenSet) -> SourceContext:
    """黄金集 → 拆解用 SourceContext（锚点按 PRD 原文现场解析）。"""
    anchors = tuple(
        SourceAnchorView(
            anchor_id=None,
            anchor_key=parsed.anchor_key,
            section=parsed.section,
            line_start=parsed.line_start,
            line_end=parsed.line_end,
            quote=parsed.quote,
        )
        for parsed in parse_anchors(golden.prd_text)
    )
    if not anchors:
        raise ValueError("黄金集 PRD 未解析出任何锚点，无法构造拆解上下文")
    return SourceContext(
        project_id=golden.project_id,
        source_id=golden.source_id,
        source_kind=GOLDEN_SOURCE_KIND,
        source_title=GOLDEN_SOURCE_TITLE,
        content=golden.prd_text,
        source_type=SourceType.PRD,
        task_id=None,
        anchors=anchors,
    )


def golden_task_scope(source_id: str, run_id: str) -> str:
    """本次标定的独立任务作用域：`golden:{source 哈希 8}:{run 哈希 8}`（24 字符）。

    使用哈希摘要而非原始 source_id / run_id，保证任意输入下长度都不超过
    `model_usage.task_id` 的 String(24)，同时每次运行（run_id 不同）作用域不同。
    """
    source_key = hashlib.sha256(source_id.encode("utf-8")).hexdigest()[:8]
    run_key = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:8]
    return f"golden:{source_key}:{run_key}"


def _resolve_task_scope(source_id: str, run_id: str, task_scope: str | None) -> str:
    if task_scope is None:
        return golden_task_scope(source_id, run_id)
    scope = task_scope.strip()
    if not scope or len(scope) > TASK_SCOPE_MAX_LEN:
        raise ValueError(f"task_scope 必须为 1–{TASK_SCOPE_MAX_LEN} 字符（对齐 model_usage.task_id 列宽）")
    return scope


def _build_task_budget(task_budget_usd: float | None) -> BudgetConfig | None:
    """显式任务预算（可选）：仅收紧单任务上限；单日上限仍由 config 与网关约束。"""
    if task_budget_usd is None:
        return None
    if task_budget_usd <= 0:
        raise ValueError("task_budget_usd 必须大于 0")
    return BudgetConfig(task_usd=float(task_budget_usd), day_usd=max(10.0, float(task_budget_usd)))


def _unmatched_candidate(draft: Any, draft_index: int) -> UnmatchedCandidate:
    meta = getattr(draft, "meta", {}) or {}
    citation = getattr(draft, "citation", None)
    quotation = getattr(citation, "quote", None) if citation is not None else None
    section = getattr(citation, "section", None) if citation is not None else None
    raw_refs = meta.get("ac_refs") if isinstance(meta, dict) else None
    refs: tuple[str, ...] = ()
    if isinstance(raw_refs, (list, tuple)):
        refs = tuple(str(item)[:120] for item in raw_refs)[:8]
    return UnmatchedCandidate(
        draft_index=draft_index,
        title=str(getattr(draft, "title", "") or "")[:_UNMATCHED_TITLE_MAX],
        citation_section=str(section)[:200] if section else None,
        citation_quote=str(quotation)[:_UNMATCHED_QUOTE_MAX] if quotation else None,
        ac_refs=refs,
    )


def _attach_run_metadata(result: GenerationResult, **fields: Any) -> GenerationResult:
    """把标定扩展字段挂到 GenerationResult 实例上（不改 golden_eval 的模型定义）。

    `GenerationResult` 是 golden_eval 的宽松输入模型（`extra="ignore"`、frozen），不能增字段；
    这里用 `object.__setattr__` 附加实例属性，不参与 pydantic 相等比较（既有
    `load_generation_result(...) == result` 语义不变）。`generation_result_to_json` 会把这些
    字段一并写入结果 JSON；`load_generation_result` 按宽松模型忽略它们。
    """
    for key, value in fields.items():
        object.__setattr__(result, key, value)
    return result


def _result_run_metadata(
    result: GenerationResult,
) -> tuple[int, tuple[UnmatchedCandidate, ...], str, GoldenRunUsage | None]:
    raw_details = getattr(result, "unmatched_candidate_details", ()) or ()
    details = tuple(
        item if isinstance(item, UnmatchedCandidate) else UnmatchedCandidate.model_validate(item)
        for item in raw_details
    )
    raw_count = getattr(result, "unmatched_candidates", None)
    count = int(raw_count) if raw_count is not None else len(details)
    scope = str(getattr(result, "task_scope", "") or "")
    raw_usage = getattr(result, "usage", None)
    usage = (
        raw_usage
        if raw_usage is None or isinstance(raw_usage, GoldenRunUsage)
        else GoldenRunUsage.model_validate(raw_usage)
    )
    return count, details, scope, usage


def _usage_store_for(gateway: Any) -> UsageStore | None:
    for attr in ("_store", "usage_store", "store"):
        candidate = getattr(gateway, attr, None)
        if isinstance(candidate, UsageStore):
            return candidate
    return None


def _collect_usage(gateway: Any, scope: str, *, calls: int) -> GoldenRunUsage:
    store = _usage_store_for(gateway)
    if store is None:
        return GoldenRunUsage(task_scope=scope, calls=calls, recorded_calls=0, cost_usd=0.0)
    with Session(store.engine, expire_on_commit=False) as session:
        count, cost = session.execute(
            select(
                func.count(ModelUsageRow.id),
                func.coalesce(func.sum(ModelUsageRow.cost_usd), 0.0),
            ).where(ModelUsageRow.task_id == scope)
        ).one()
    return GoldenRunUsage(
        task_scope=scope,
        calls=calls,
        recorded_calls=int(count or 0),
        cost_usd=float(cost or 0.0),
    )


def _section_matches(citation_section: str | None, case: GoldenCase) -> bool:
    section = normalize_text(citation_section or "")
    anchor_section = normalize_text(case.anchor.section)
    if not section or not anchor_section:
        return False
    return section in anchor_section or anchor_section in section


def _line_matches(citation: Citation, case: GoldenCase) -> bool:
    if citation.line_start is None or citation.line_end is None:
        return False
    return citation.line_start <= case.anchor.line_end and citation.line_end >= case.anchor.line_start


def _citation_hits_case(citation: Citation | None, case: GoldenCase, source_id: str) -> bool:
    if citation is None or citation.source_type is not SourceType.PRD or citation.source_id != source_id:
        return False
    if not _section_matches(citation.section, case):
        return False
    quote = normalize_text(citation.quote)
    quote_ok = bool(quote) and quote in normalize_text(case.anchor.quote)
    return quote_ok or _line_matches(citation, case)


def _case_for_draft(
    golden: GoldenSet,
    context: SourceContext,
    draft: Any,
) -> GoldenCase | None:
    """把候选归到黄金 AC：citation → anchor_key 行号 → ac_refs → 标题相似度。"""
    for case in golden.cases:
        if _citation_hits_case(draft.citation, case, golden.source_id):
            return case
    anchor_key = str(draft.meta.get("anchor_key") or "")
    if anchor_key:
        anchor = context.anchor_by_key(anchor_key)
        if anchor is not None and anchor.line_start is not None and anchor.line_end is not None:
            for case in golden.cases:
                if anchor.line_start <= case.anchor.line_end and anchor.line_end >= case.anchor.line_start:
                    return case
    ac_refs = {str(item) for item in (draft.meta.get("ac_refs") or [])}
    for case in golden.cases:
        if case.ac_id in ac_refs:
            return case
    title = normalize_text(str(draft.title))
    if title:
        scored = [
            (len(set(title) & set(normalize_text(case.anchor.quote))), index, case)
            for index, case in enumerate(golden.cases)
        ]
        scored.sort(key=lambda item: (-item[0], item[1]))
        if scored and scored[0][0] > 0:
            return scored[0][2]
    return None


def _candidate_out(
    draft: Any,
    case: GoldenCase,
    index: int,
) -> GoldenCandidate:
    return GoldenCandidate(
        candidate_id=f"CND-{index:06d}",
        ac_id=case.ac_id,
        title=draft.title,
        steps=tuple(step.action for step in draft.steps),
        suggested_expected=draft.suggested_expected,
        expected_basis=draft.expected_basis,
        citation=draft.citation,
        status="adopted",
    )


def _has_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        return len(value) > 0
    return True


def _case_generation(case: GoldenCase, candidates: Sequence[GoldenCandidate]) -> CaseGeneration:
    assertions = tuple(
        SpecAssertionOut(
            key=f"a{index}",
            target=candidate.title,
            expected=candidate.suggested_expected,
            basis=candidate.expected_basis,
            citation=candidate.citation,
            confirmed_by=None,
        )
        for index, candidate in enumerate(candidates, start=1)
    )
    missing = tuple(assertion.key for assertion in assertions if not _has_value(assertion.expected))
    if not assertions:
        guard = GuardOutcome(
            stage=GuardStage.REVIEW,
            blocked=True,
            code=EMPTY_ASSERTION_CODE,
            missing_assertions=(),
        )
    elif missing:
        guard = GuardOutcome(
            stage=GuardStage.REVIEW,
            blocked=True,
            code=EMPTY_ASSERTION_CODE,
            missing_assertions=missing,
        )
    else:
        guard = GuardOutcome(stage=GuardStage.REVIEW, blocked=False, code=None, missing_assertions=())
    return CaseGeneration(
        ac_id=case.ac_id,
        candidates=tuple(candidates),
        guard=guard,
        spec_assertions=assertions,
    )


def build_generation_result(
    golden: GoldenSet,
    drafts: Sequence[Any],
    *,
    run_id: str,
    model: str | None,
    context: SourceContext | None = None,
    notes: str | None = None,
) -> GenerationResult:
    """把归一后的候选草稿导出为 golden_eval 期望的 GenerationResult（纯函数）。

    无法映射到任何黄金 AC 的候选不写入 `cases`，但计入扩展属性 `unmatched_candidates`
    与 `unmatched_candidate_details`（随后由 `GoldenRunReport` 纳入全候选口径）。
    """
    ctx = context or build_golden_source_context(golden)
    buckets: dict[str, list[GoldenCandidate]] = {case.ac_id: [] for case in golden.cases}
    index = 0
    unmatched_details: list[UnmatchedCandidate] = []
    for draft_index, draft in enumerate(drafts):
        case = _case_for_draft(golden, ctx, draft)
        if case is None:
            unmatched_details.append(_unmatched_candidate(draft, draft_index))
            continue
        index += 1
        buckets[case.ac_id].append(_candidate_out(draft, case, index))
    default_notes = (
        "校准口径：候选 status 统一记为 adopted（假设人审全部采纳的上限校准）；"
        "每条候选的 suggested_expected 映射为一条 spec 断言后过 review 守卫；"
        "无法映射到任何黄金 AC 的候选计入 unmatched_candidates（不进入按 AC 的 cases），"
        "全候选口径下计入引用准确率与 candidate_adoption_rate 的分母。"
    )
    result = GenerationResult(
        run_id=run_id,
        project_id=golden.project_id,
        source_id=golden.source_id,
        model=model,
        notes=notes or default_notes,
        cases=tuple(_case_generation(case, buckets[case.ac_id]) for case in golden.cases),
    )
    return _attach_run_metadata(
        result,
        unmatched_candidates=len(unmatched_details),
        unmatched_candidate_details=tuple(unmatched_details),
    )


async def run_golden_generation(
    golden: GoldenSet,
    gateway: ModelGateway,
    *,
    run_id: str | None = None,
    model: str | None = None,
    task_scope: str | None = None,
    task_budget_usd: float | None = None,
) -> GenerationResult:
    """真实拆解一次 PRD 并导出 GenerationResult。

    每次运行使用独立任务作用域（默认 `golden_task_scope(source_id, run_id)`），不跨次累计
    单任务预算；真实 `OpenAICompatibleGateway` 会把本次调用写入 `model_usage` SQLite，
    fake gateway 不记账。返回对象仍是 `GenerationResult`，额外挂载 `unmatched_candidates`
    / `unmatched_candidate_details` / `task_scope` / `usage` 扩展属性（见
    `generation_result_to_json`）。
    """
    context = build_golden_source_context(golden)
    messages = build_decompose_messages(context)
    resolved_run_id = run_id or (
        f"RUN-GOLDEN-{datetime.now(UTC).strftime('%y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    )
    resolved_scope = _resolve_task_scope(golden.source_id, resolved_run_id, task_scope)
    budget = _build_task_budget(task_budget_usd)
    output = await gateway.complete(
        resolved_scope,
        DecomposeOutput,
        messages,
        budget,
    )
    if not isinstance(output, DecomposeOutput):
        raise ModelGatewayError(f"模型返回类型不符：期望 {SCHEMA_NAME}，实际 {type(output).__name__}")
    drafts = normalize_decompose_output(output, context)
    result = build_generation_result(
        golden,
        drafts,
        run_id=resolved_run_id,
        model=model,
        context=context,
    )
    usage = _collect_usage(gateway, resolved_scope, calls=1)
    return _attach_run_metadata(result, task_scope=resolved_scope, usage=usage)


def generation_result_to_json(result: GenerationResult, *, indent: int = 2) -> str:
    payload = result.model_dump(mode="json")
    for key in _RUN_METADATA_ATTRS:
        value = getattr(result, key, None)
        if value is None:
            continue
        if hasattr(value, "model_dump"):
            payload[key] = value.model_dump(mode="json")
        elif isinstance(value, tuple):
            payload[key] = [
                item.model_dump(mode="json") if hasattr(item, "model_dump") else item for item in value
            ]
        else:
            payload[key] = value
    return json.dumps(payload, ensure_ascii=False, indent=indent)


def write_generation_result(result: GenerationResult, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(generation_result_to_json(result) + "\n", encoding="utf-8")
    return target


def evaluate_and_write(
    golden: GoldenSet,
    result: GenerationResult,
    *,
    report_path: str | Path | None = None,
) -> GoldenRunReport:
    """评估并输出 `GoldenRunReport`（全候选口径 + 本次 usage 汇总）。"""
    eval_report = evaluate_golden_set(golden, result, generated_at=datetime.now(UTC))
    report = build_golden_run_report(golden, eval_report, result)
    if report_path is not None:
        write_report(report, report_path)
    return report


def build_golden_run_report(
    golden: GoldenSet,
    eval_report: GoldenEvalReport,
    result: GenerationResult,
) -> GoldenRunReport:
    """把 golden_eval 报告包装为全候选口径的 GoldenRunReport（纯函数）。"""
    unmatched_count, unmatched_details, task_scope, usage = _result_run_metadata(result)
    base_citation = eval_report.metric("citation_accuracy")
    mapped_candidates = (
        int(base_citation.denominator)
        if base_citation is not None
        else sum(item.candidates_total for item in eval_report.case_results)
    )
    citations_correct = (
        int(base_citation.numerator)
        if base_citation is not None
        else sum(item.citations_correct for item in eval_report.case_results)
    )
    mapped_accuracy = (
        float(base_citation.value or 0.0)
        if base_citation is not None
        else (citations_correct / mapped_candidates if mapped_candidates else 0.0)
    )
    total_candidates = mapped_candidates + unmatched_count
    full_accuracy = citations_correct / total_candidates if total_candidates else 0.0
    threshold = (
        float(base_citation.threshold)
        if base_citation is not None and base_citation.threshold is not None
        else CITATION_ACCURACY_THRESHOLD
    )

    golden_ids = {case.ac_id for case in golden.cases}
    candidate_adopted = sum(
        1
        for case in result.cases
        if case.ac_id in golden_ids
        for candidate in case.candidates
        if candidate.status == "adopted"
    )
    candidate_adoption_rate = candidate_adopted / total_candidates if total_candidates else None
    mapped_adoption_rate = candidate_adopted / mapped_candidates if mapped_candidates else None

    full_passed = total_candidates > 0 and full_accuracy >= threshold
    if total_candidates == 0:
        full_reason = "no_candidates: 没有任何候选，引用准确率按 0.0 计并判定不通过"
    elif full_passed:
        full_reason = (
            "ok" if unmatched_count == 0 else f"ok: 全候选口径（未映射候选 {unmatched_count} 条计入分母）"
        )
    else:
        full_reason = (
            f"below_threshold: 全候选引用准确率 {full_accuracy:.4f} < {threshold}"
            f"（未映射候选 {unmatched_count} 条计入分母）"
        )
    citation_metric = MetricResult(
        name="citation_accuracy",
        definition=(
            "引用准确率（全候选口径，微平均）：citation 命中黄金锚点的候选数 / 全部候选数"
            "（已映射到黄金 AC 的候选 + 未映射候选）；分母为 0 时按 0.0 计"
        ),
        value=full_accuracy,
        numerator=float(citations_correct),
        denominator=float(total_candidates),
        threshold=threshold,
        passed=full_passed,
        gated=True,
        reason=full_reason,
    )
    candidate_metric = MetricResult(
        name="candidate_adoption_rate",
        definition=(
            "生成候选采纳率（全候选口径）：映射到黄金 AC 且 status=adopted 的候选数 / 全部候选数"
            "（含未映射候选）；信息性指标，不作硬门槛"
        ),
        value=candidate_adoption_rate,
        numerator=float(candidate_adopted),
        denominator=float(total_candidates),
        threshold=ADOPTION_TARGET,
        passed=(
            candidate_adoption_rate >= ADOPTION_TARGET
            if candidate_adoption_rate is not None and ADOPTION_TARGET is not None
            else None
        ),
        gated=False,
        reason="informational" if total_candidates else "no_candidates: 没有任何候选",
    )
    metrics: list[MetricResult] = []
    for metric in eval_report.metrics:
        if metric.name == "citation_accuracy":
            metrics.append(citation_metric)
            continue
        metrics.append(metric)
        if metric.name == "adoption_rate":
            metrics.append(candidate_metric)
    if not any(item.name == "candidate_adoption_rate" for item in metrics):
        metrics.append(candidate_metric)

    failures = [item for item in eval_report.failures if not item.startswith("citation_accuracy:")]
    if not full_passed:
        failures.insert(0, f"citation_accuracy: {full_reason}")
    payload: dict[str, Any] = eval_report.model_dump()
    payload.update(
        metrics=tuple(metrics),
        failures=tuple(failures),
        passed=not failures,
        mapped_candidates=mapped_candidates,
        unmatched_candidates=unmatched_count,
        total_candidates=total_candidates,
        unmatched_candidate_details=unmatched_details,
        mapped_citation_accuracy=mapped_accuracy,
        citation_accuracy_all_candidates=full_accuracy,
        candidate_adopted=candidate_adopted,
        candidate_adoption_rate=candidate_adoption_rate,
        mapped_candidate_adoption_rate=mapped_adoption_rate,
        task_scope=task_scope,
        usage=usage,
    )
    return GoldenRunReport(**payload)


async def run_calibration(
    golden: GoldenSet,
    gateway: ModelGateway,
    *,
    result_path: str | Path,
    report_path: str | Path | None,
    run_id: str | None = None,
    model: str | None = None,
    task_scope: str | None = None,
    task_budget_usd: float | None = None,
) -> tuple[GenerationResult, GoldenRunReport]:
    result = await run_golden_generation(
        golden,
        gateway,
        run_id=run_id,
        model=model,
        task_scope=task_scope,
        task_budget_usd=task_budget_usd,
    )
    write_generation_result(result, result_path)
    report = evaluate_and_write(golden, result, report_path=report_path)
    return result, report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="traceproof.generation.golden_run",
        description="G3-8 黄金集真实标定：调 ModelGateway 拆解 PRD 并评估（需要已配置模型）",
    )
    parser.add_argument("--golden", required=True, type=Path, help="黄金集 JSON 路径")
    parser.add_argument("--result-out", type=Path, default=Path("../data/golden-generation.json"))
    parser.add_argument("--report-out", type=Path, default=Path("../data/golden-report.json"))
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--model", default=None, help="展示用模型名（缺省取配置）")
    parser.add_argument(
        "--task-budget",
        type=float,
        default=None,
        help="本次标定任务预算上限 USD（可选；缺省沿用 config budget，默认 $1/任务、$10/日）",
    )
    args = parser.parse_args(argv)
    if args.task_budget is not None and not args.task_budget > 0:
        parser.error("--task-budget 必须大于 0")

    golden = load_golden_set(args.golden)
    config = load_config()
    gateway = gateway_runtime(config)
    model = args.model or (config.model.model or config.model.provider)
    try:
        _, report = asyncio.run(
            run_calibration(
                golden,
                gateway,
                result_path=args.result_out,
                report_path=args.report_out,
                run_id=args.run_id,
                model=model,
                task_budget_usd=args.task_budget,
            )
        )
    except GatewayNotConfiguredError as exc:
        print(f"模型未配置，无法真实标定：{exc.message}", file=sys.stderr)
        return 2
    except ModelGatewayError as exc:
        print(f"模型调用失败，真实标定中止：{exc.code}: {exc.message}", file=sys.stderr)
        return 1
    finally:
        close = getattr(gateway, "close", None)
        if callable(close):
            close()
    usage_text = "usage=none"
    if report.usage is not None:
        usage_text = (
            f"usage_calls={report.usage.calls} usage_recorded_calls={report.usage.recorded_calls} "
            f"usage_cost_usd={report.usage.cost_usd:.6f}"
        )
    print(
        f"标定完成：passed={report.passed} result={args.result_out} report={args.report_out} "
        f"task_scope={report.task_scope} unmatched_candidates={report.unmatched_candidates} "
        f"total_candidates={report.total_candidates} {usage_text}"
    )
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
