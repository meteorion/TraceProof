"""AI 拆解（T3-6 / G3-3）：来源锚点 → 候选卡草稿 → 确认点。

契约依据 `docs/contracts/ms3-api-contract.md` §1.3 / §3 与 `docs/plan/multi-agent-execution-plan.md` T3-6：

- 模型调用只经 `ModelGateway` 结构化输出（schema 名 `decompose`，模块导入时登记真实
  `DecomposeOutput` 模型；`gateway/schemas.py` 的 `DecomposeOutput` 透传占位保留给
  `/api/internal/model` 的通用调用方，避免破坏 T3-1 的透传契约测试）。
- 按 AC / 章节产出候选卡：`title / preconditions / steps / data / suggested_expected`；
  生成阶段只产出 `scenario_type="normal"`，`source_type` 跟随来源（PRD 文档为 `prd`），
  `status="proposed"`，`authority_level` 有原文锚点可回点时 `L1`、否则 `L3`。
- `suggested_expected` 无原文依据时必须为 `null` 且 `expected_basis=null`（不得编造 expected）；
  有依据时 `expected_basis="l1_source"` 且必须带可回点的 `citation`（source_id + 锚点 section /
  行号 / quote，quote 取锚点原文而非模型自述）。模型给出的 `expected_basis` 不可信，一律由
  锚点可回点性重新裁决。
- `dedupe_key` 为确定性去重键（规范化标题 + 步骤序列的 sha256，见 `compute_dedupe_key`）。
- 同批输出中相同 `dedupe_key` 且同锚点 / 同 AC 的重复项折叠为一条；同 `dedupe_key` 命中多个
  锚点 / 多条 AC 时保留并标记 `meta.multi_match=true`（批量采用时按 `multi_match` 跳过）。
- 已覆盖场景（同项目同 `dedupe_key` 已有 adopted/merged 候选）只建议补断言：落库时由
  `CandidateService.create_proposed` 标记 `meta.covered_scenario=true` / `meta.covered_by` /
  `meta.suggestion="add_assertion"`，不自动入池。
- 预算触顶（`BudgetExceeded`）与未配置（`GatewayNotConfiguredError`）直接透传为 409 / 503，
  本模块不做任何重试；密钥不进入日志 / 响应。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from pydantic import Field, ValidationError

from traceproof.config import AppConfig, BudgetConfig
from traceproof.core.contracts.base import Citation, ContractModel
from traceproof.core.contracts.enums import (
    AuthorityLevel,
    ExpectedBasis,
    ScenarioType,
)
from traceproof.core.contracts.ms3 import (
    CandidateStep,
    DecomposeRequest,
    DecomposeResponse,
    ModelMessage,
)
from traceproof.gateway.contracts import ModelGateway, ModelOutputError
from traceproof.gateway.schemas import register_schema
from traceproof.gateway.usage import UsageStore, check_budget
from traceproof.generation.candidates import (
    CandidateDraft,
    CandidateService,
    SourceAnchorView,
    SourceContext,
    compute_dedupe_key,
    is_blank_expected,
)
from traceproof.orchestrator.store import OrchestrationStore

SCHEMA_NAME = "decompose"
MAX_PROMPT_ANCHOR_CHARS = 60_000
MAX_TITLE_LENGTH = 200

# 模型返回的 meta 中由服务端掌控的键：不允许模型自设，服务端按锚点/去重结果重算。
_SERVER_META_KEYS = frozenset(
    {
        "multi_match",
        "matched_anchor_ids",
        "matched_anchor_keys",
        "ac_refs",
        "anchor_key",
        "covered_scenario",
        "covered_by",
        "suggestion",
        "expected_edited",
    }
)

DECOMPOSE_SYSTEM_PROMPT = """你是 TraceProof 的测试需求拆解助手。
根据 PRD 来源与原文锚点，产出候选测试卡（JSON）。
规则：
1. 每条候选卡对应一个 AC / 可独立验证的需求点，只产出 scenario_type="normal" 的正常路径场景，
   不要宣称覆盖边界 / 异常场景。
2. 输出 JSON 对象 {"candidates": [...]}，且只输出该对象，不要额外字段或解释。
3. 每个候选字段：
   - title：≤200 字的简洁标题；
   - preconditions：字符串数组（无则 []）；
   - steps：[{"action": "动作", "target": "目标（可省）", "input": {}}]，至少一步，action 必填；
   - data：对象（无则 {}）；
   - suggested_expected：仅当锚点原文直接给出可验证的预期结果时填原文值，否则必须为 null；
   - expected_basis：有原文依据填 "l1_source"，否则必须为 null；
   - anchor_key：必须取自下方给出的 anchor_key（候选依据的原文锚点）；
   - quote：逐字摘自该锚点原文的可回点片段，不得改写；
   - ac_refs：该候选命中的 AC / 章节标识（如 ["R2"]）。
4. 严禁编造原文没有的预期；没有原文依据时 suggested_expected 与 expected_basis 必须为 null。
5. 同一场景不要重复输出；只需保留最贴近原文的一条。"""


class DecomposedCandidate(ContractModel):
    """模型输出的单张候选草稿（`DecomposeOutput.candidates[]`）。"""

    title: str = Field(min_length=1, max_length=200)
    scenario_type: ScenarioType = ScenarioType.NORMAL
    preconditions: tuple[str, ...] = ()
    steps: tuple[CandidateStep, ...] = ()
    data: dict[str, Any] = Field(default_factory=dict)
    suggested_expected: Any = None
    expected_basis: ExpectedBasis | None = None
    anchor_key: str | None = Field(default=None, max_length=80)
    quote: str | None = Field(default=None, max_length=2000)
    ac_refs: tuple[str, ...] = ()
    meta: dict[str, Any] = Field(default_factory=dict)


class DecomposeOutput(ContractModel):
    """拆解结构化输出契约（以 schema 名 `decompose` 注册到 gateway 白名单）。"""

    candidates: tuple[DecomposedCandidate, ...] = ()


register_schema(DecomposeOutput, name=SCHEMA_NAME, override=True)


# ---------------------------------------------------------------- Prompt
def build_decompose_messages(context: SourceContext) -> tuple[ModelMessage, ...]:
    """按来源锚点构造结构化输出消息（不包含密钥，不截断到超出消息上限）。"""
    header = [
        f"项目：{context.project_id}",
        f"来源：{context.source_title}（kind={context.source_kind}，source_id={context.source_id}）",
        "",
        "原文锚点（anchor_key | section | 行号 | 原文）：",
    ]
    lines = list(header)
    used = sum(len(line) for line in lines)
    truncated = False
    for anchor in context.anchors:
        span = f"{anchor.line_start if anchor.line_start is not None else '?'}"
        if anchor.line_end is not None and anchor.line_end != anchor.line_start:
            span = f"{span}-{anchor.line_end}"
        snippet = f"- {anchor.anchor_key} | {anchor.section or '-'} | L{span} | {anchor.quote}"
        if used + len(snippet) > MAX_PROMPT_ANCHOR_CHARS:
            truncated = True
            break
        lines.append(snippet)
        used += len(snippet)
    if truncated:
        lines.append("…（锚点过多，已截断；请优先依据已列出的锚点）")
    if not context.anchors:
        lines.append("- （该来源未解析出锚点，请按正文谨慎拆解，无法回点的 expected 必须留空）")
        lines.append(context.content[:MAX_PROMPT_ANCHOR_CHARS])
    return (
        ModelMessage(role="system", content=DECOMPOSE_SYSTEM_PROMPT),
        ModelMessage(role="user", content="\n".join(lines)),
    )


# ---------------------------------------------------------------- 锚点 / 引用解析
def _resolve_anchor(
    item: DecomposedCandidate, anchors: Sequence[SourceAnchorView]
) -> SourceAnchorView | None:
    """把模型声明的 anchor_key / quote 解析到真实锚点；无法回点返回 None。"""
    if not anchors:
        return None
    if item.anchor_key:
        key = item.anchor_key.strip()
        for anchor in anchors:
            if anchor.anchor_key == key:
                return anchor
    if item.quote:
        wanted = " ".join(item.quote.split())
        if len(wanted) >= 4:
            normalized_wanted = wanted.casefold()
            for anchor in anchors:
                if " ".join(anchor.quote.split()).casefold() == normalized_wanted:
                    return anchor
            for anchor in anchors:
                if normalized_wanted in " ".join(anchor.quote.split()).casefold():
                    return anchor
    return None


def _citation_for(anchor: SourceAnchorView, context: SourceContext) -> Citation:
    """引用一律取锚点原文（保证可回点），不采信模型自述 quote。"""
    return Citation(
        source_type=context.source_type,
        source_id=context.source_id,
        section=anchor.section,
        line_start=anchor.line_start,
        line_end=anchor.line_end,
        quote=anchor.quote,
    )


def _clean_strings(values: Sequence[str]) -> tuple[str, ...]:
    cleaned: list[str] = []
    for value in values:
        text = " ".join(str(value).split())
        if text:
            cleaned.append(text)
    return tuple(cleaned)


def _ac_refs(item: DecomposedCandidate) -> tuple[str, ...]:
    cleaned: list[str] = []
    for ref in item.ac_refs:
        text = " ".join(str(ref).split())
        if text and text not in cleaned:
            cleaned.append(text)
    return tuple(cleaned)


def draft_from_item(item: DecomposedCandidate, context: SourceContext) -> CandidateDraft | None:
    """模型单项 → 候选草稿；无法成立的项（空标题等）返回 None。"""
    title = " ".join(item.title.split())[:MAX_TITLE_LENGTH]
    if not title:
        return None
    anchor = _resolve_anchor(item, context.anchors)
    citation = _citation_for(anchor, context) if anchor is not None else None
    expected = None if is_blank_expected(item.suggested_expected) else item.suggested_expected
    if citation is None:
        # 无原文锚点可回点：expected 必须留空、权威级降到 L3（推断）。
        expected = None
        basis: ExpectedBasis | None = None
        authority = AuthorityLevel.L3
    else:
        authority = AuthorityLevel.L1
        basis = ExpectedBasis.L1_SOURCE if expected is not None else None
    meta = {key: value for key, value in item.meta.items() if key not in _SERVER_META_KEYS}
    ac_refs = _ac_refs(item)
    if ac_refs:
        meta["ac_refs"] = list(ac_refs)
    if anchor is not None:
        meta["anchor_key"] = anchor.anchor_key
        if anchor.anchor_id:
            meta["matched_anchor_ids"] = [anchor.anchor_id]
    elif item.anchor_key:
        meta["anchor_key"] = item.anchor_key.strip()
    steps = tuple(item.steps)
    return CandidateDraft(
        title=title,
        scenario_type=ScenarioType.NORMAL,
        authority_level=authority,
        preconditions=_clean_strings(item.preconditions),
        steps=steps,
        data=dict(item.data),
        suggested_expected=expected,
        expected_basis=basis,
        citation=citation,
        source_type=context.source_type,
        origin_anchor_id=anchor.anchor_id if anchor is not None else None,
        dedupe_key=compute_dedupe_key(title, steps),
        meta=meta,
    )


def _meta_list(meta: dict[str, Any], key: str) -> tuple[str, ...]:
    raw = meta.get(key)
    if not isinstance(raw, list):
        return ()
    return tuple(str(item) for item in raw if item is not None and str(item).strip())


def _draft_signature(draft: CandidateDraft) -> tuple[Any, ...]:
    return (
        draft.origin_anchor_id,
        draft.meta.get("anchor_key"),
        _meta_list(draft.meta, "ac_refs"),
    )


def normalize_decompose_output(output: DecomposeOutput, context: SourceContext) -> tuple[CandidateDraft, ...]:
    """模型输出 → 候选草稿列表：折叠完全重复、标记多匹配（multi_match）。"""
    drafts: list[CandidateDraft] = []
    for item in output.candidates:
        draft = draft_from_item(item, context)
        if draft is not None:
            drafts.append(draft)
    if not drafts:
        return ()
    grouped: dict[str, list[CandidateDraft]] = {}
    for draft in drafts:
        grouped.setdefault(draft.dedupe_key, []).append(draft)
    result: list[CandidateDraft] = []
    for group in grouped.values():
        unique: list[CandidateDraft] = []
        seen: set[tuple[Any, ...]] = set()
        for draft in group:
            signature = _draft_signature(draft)
            if signature in seen:
                continue
            seen.add(signature)
            unique.append(draft)
        if len(unique) == 1:
            result.append(unique[0])
            continue
        anchor_ids = sorted({d.origin_anchor_id for d in unique if d.origin_anchor_id})
        anchor_keys = sorted({str(d.meta.get("anchor_key")) for d in unique if d.meta.get("anchor_key")})
        ac_refs = sorted({ref for d in unique for ref in _meta_list(d.meta, "ac_refs")})
        for draft in unique:
            meta = dict(draft.meta)
            meta["multi_match"] = True
            if anchor_ids:
                meta["matched_anchor_ids"] = anchor_ids
            if anchor_keys:
                meta["matched_anchor_keys"] = anchor_keys
            if ac_refs:
                meta["ac_refs"] = ac_refs
            result.append(replace(draft, meta=meta))
    return tuple(result)


# ---------------------------------------------------------------- 拆解服务
@dataclass(frozen=True)
class DecomposeService:
    """拆解用例：加载来源 → 调 ModelGateway → 归一 → 落库（候选 + 确认点）。"""

    candidates: CandidateService
    gateway: ModelGateway
    config: AppConfig | None = None
    store: OrchestrationStore | None = None
    usage_store: UsageStore | None = None

    def _budget_for(self, payload: DecomposeRequest) -> BudgetConfig | None:
        """有 task_id 时以任务预算（缺省为全局任务上限）构造预算，单日上限恒取全局值。"""
        if self.config is None:
            return None
        task_limit = self.config.budget.task_usd
        if payload.task_id is not None and self.store is not None:
            detail = self.store.get_task_detail(payload.task_id)
            task = detail.get("task") if isinstance(detail, dict) else None
            raw_budget = task.get("budget") if isinstance(task, dict) else None
            if isinstance(raw_budget, dict) and raw_budget.get("limit_usd") is not None:
                task_limit = float(raw_budget["limit_usd"])
        day_limit = self.config.budget.day_usd
        try:
            return BudgetConfig(task_usd=task_limit, day_usd=day_limit)
        except ValidationError:
            return BudgetConfig.model_construct(task_usd=task_limit, day_usd=day_limit)

    def _usage_store(self) -> UsageStore | None:
        if self.usage_store is not None:
            return self.usage_store
        if self.config is None:
            return None
        if self.store is not None:
            return UsageStore.from_config(self.config, engine=self.store.engine)
        return UsageStore.from_config(self.config)

    async def decompose(self, payload: DecomposeRequest) -> DecomposeResponse:
        context = self.candidates.load_source_context(
            payload.project_id, payload.source_id, task_id=payload.task_id
        )
        messages = build_decompose_messages(context)
        # 无 task_id 时用来源作用域的记账 key（≤24 字符，避免污染任务预算）。
        task_scope = payload.task_id or f"decompose:{payload.source_id}"
        budget = self._budget_for(payload)
        usage_store = self._usage_store()
        if budget is not None and self.config is not None:
            # 调用网关前先做任务 / 单日预算预检；网关内部另有原子预留检查。
            check_budget(usage_store, task_scope, budget, self.config)
        try:
            output = await self.gateway.complete(task_scope, DecomposeOutput, messages, budget)
        except ValidationError as exc:
            raise ModelOutputError(
                f"模型输出未通过 {SCHEMA_NAME} 校验（{exc.error_count()} 处错误）"
            ) from None
        if not isinstance(output, DecomposeOutput):
            raise ModelOutputError(f"模型返回类型不符：期望 {SCHEMA_NAME}，实际 {type(output).__name__}")
        drafts = normalize_decompose_output(output, context)
        candidate_items, point_items = self.candidates.create_proposed(
            payload.project_id,
            task_id=payload.task_id,
            source_id=context.source_id,
            drafts=drafts,
        )
        return DecomposeResponse(
            task_id=payload.task_id,
            project_id=payload.project_id,
            source_id=context.source_id,
            candidates=candidate_items,
            confirmation_points=point_items,
        )


__all__ = [
    "DECOMPOSE_SYSTEM_PROMPT",
    "SCHEMA_NAME",
    "DecomposeOutput",
    "DecomposeService",
    "DecomposedCandidate",
    "build_decompose_messages",
    "draft_from_item",
    "normalize_decompose_output",
]
