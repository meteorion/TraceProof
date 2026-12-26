"""Wave 3.3 黄金集真实标定入口：真实拆解 → GenerationResult → golden_eval 报告。

流程（单个来源 / 一次模型调用，不写 SQLite、不依赖 keyring 之外的配置）：

1. 读 `examples/golden/golden_set.json`，按 `prd_text` 现场解析锚点（与 T3-2 来源入库的
   `parse_anchors` 一致），构造 `SourceContext`；
2. 用与 T3-6 相同的 `build_decompose_messages` / `DecomposeOutput` 经 `ModelGateway` 调模型，
   再经 `normalize_decompose_output` 归一（引用一律取锚点原文，无锚点 expected 清空）；
3. 按 citation（回退 anchor_key / ac_refs / 标题相似度）把候选挂到黄金 AC，导出
   `GenerationResult` JSON；
4. 调 `evaluate_golden_set` 输出报告 JSON。

校准口径（写入结果 `notes`，报告回填时请一并说明）：
- 模型候选的 `status` 统一记为 `adopted`：这是“假设人审全部采纳”的上限校准，
  不代表真实人工采纳率；
- 每条候选按其 `suggested_expected` 映射成一条 spec 断言后过 review 守卫：
  任一候选 expected 为空即 `guard.blocked=true, code=empty_assertion`，
  因而无依据样本（GC-005/GC-011/GC-016）能否被拦截取决于模型是否按要求留空。
- 未配置模型（base_url/model/key 缺失）→ `GatewayNotConfiguredError`，退出码 2。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import unicodedata
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from traceproof.config import load_config
from traceproof.core.contracts.base import Citation
from traceproof.core.contracts.enums import GuardStage, SourceType
from traceproof.gateway.contracts import (
    GatewayNotConfiguredError,
    ModelGateway,
    ModelGatewayError,
)
from traceproof.gateway.runtime import gateway_runtime
from traceproof.generation.candidates import SourceAnchorView, SourceContext
from traceproof.generation.decompose import (
    SCHEMA_NAME,
    DecomposeOutput,
    build_decompose_messages,
    normalize_decompose_output,
)
from traceproof.generation.golden_eval import (
    EMPTY_ASSERTION_CODE,
    CaseGeneration,
    GenerationResult,
    GoldenCandidate,
    GoldenCase,
    GoldenEvalReport,
    GoldenSet,
    GuardOutcome,
    SpecAssertionOut,
    evaluate_golden_set,
    load_golden_set,
    write_report,
)
from traceproof.generation.sources import parse_anchors

GOLDEN_SOURCE_TITLE = "G3-8 黄金集 PRD（golden_prd.md）"
GOLDEN_SOURCE_KIND = "prd"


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
    """把归一后的候选草稿导出为 golden_eval 期望的 GenerationResult（纯函数）。"""
    ctx = context or build_golden_source_context(golden)
    buckets: dict[str, list[GoldenCandidate]] = {case.ac_id: [] for case in golden.cases}
    index = 0
    for draft in drafts:
        case = _case_for_draft(golden, ctx, draft)
        if case is None:
            continue
        index += 1
        buckets[case.ac_id].append(_candidate_out(draft, case, index))
    default_notes = (
        "校准口径：候选 status 统一记为 adopted（假设人审全部采纳的上限校准）；"
        "每条候选的 suggested_expected 映射为一条 spec 断言后过 review 守卫。"
    )
    return GenerationResult(
        run_id=run_id,
        project_id=golden.project_id,
        source_id=golden.source_id,
        model=model,
        notes=notes or default_notes,
        cases=tuple(_case_generation(case, buckets[case.ac_id]) for case in golden.cases),
    )


async def run_golden_generation(
    golden: GoldenSet,
    gateway: ModelGateway,
    *,
    run_id: str | None = None,
    model: str | None = None,
    task_scope: str | None = None,
) -> GenerationResult:
    """真实拆解一次 PRD 并导出 GenerationResult（不落 SQLite）。"""
    context = build_golden_source_context(golden)
    messages = build_decompose_messages(context)
    resolved_run_id = run_id or f"RUN-GOLDEN-{datetime.now(UTC).strftime('%y%m%d-%H%M%S')}"
    output = await gateway.complete(
        task_scope or f"golden:{golden.source_id}",
        DecomposeOutput,
        messages,
        None,
    )
    if not isinstance(output, DecomposeOutput):
        raise ModelGatewayError(f"模型返回类型不符：期望 {SCHEMA_NAME}，实际 {type(output).__name__}")
    drafts = normalize_decompose_output(output, context)
    return build_generation_result(
        golden,
        drafts,
        run_id=resolved_run_id,
        model=model,
        context=context,
    )


def generation_result_to_json(result: GenerationResult, *, indent: int = 2) -> str:
    return json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=indent)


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
) -> GoldenEvalReport:
    report = evaluate_golden_set(golden, result, generated_at=datetime.now(UTC))
    if report_path is not None:
        write_report(report, report_path)
    return report


async def run_calibration(
    golden: GoldenSet,
    gateway: ModelGateway,
    *,
    result_path: str | Path,
    report_path: str | Path | None,
    run_id: str | None = None,
    model: str | None = None,
) -> tuple[GenerationResult, GoldenEvalReport]:
    result = await run_golden_generation(golden, gateway, run_id=run_id, model=model)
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
    args = parser.parse_args(argv)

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
    print(f"标定完成：passed={report.passed} result={args.result_out} report={args.report_out}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
