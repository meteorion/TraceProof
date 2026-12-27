"""G3-8 黄金集评估器：数据校验 + 指标计算（纯逻辑，不依赖 DB / 网络 / 模型网关）。

指标口径（实现即定义，另见 `docs/reports/g3-8-golden-report.md`）：

1. 引用准确率 `citation_accuracy`（微平均）
   - 分母：生成结果里挂在本黄金集 AC 上的全部候选数（`citation` 为空的候选同样计入分母）；
   - 分子：citation 满足「`source_type=prd` 且 `source_id` 命中、`section` 归一化后与黄金
     锚点互相包含、`quote` 是锚点原文子串 或 行号区间与锚点重叠」的候选数；
   - 门槛 ≥0.95；分母为 0 时保守取 0.0 并记 `reason=no_candidates`（缺候选 = 不达标）。
2. 候选采纳率 `adoption_rate`（信息性指标，不作硬门槛，仅对照 Phase 0 草稿采纳率 60%）
   - 分母：黄金集里 `must_generate=true` 的预期候选数；
   - 分子：被「标题 2-gram Dice ≥0.8 或 步骤集合 Dice ≥0.8」匹配到、且其中至少一张生成候选
     状态为 `adopted` 的预期候选数；无匹配候选记为未采纳；分母为 0 时 value=None。
3. 空断言拦截率 `empty_assertion_interception_rate`
   - 分母：`deny_unsupported_expected=true` 的黄金样本数；
   - 分子：这些样本携带 `guard.blocked=true`、`stage=review`、`code` 为 `empty_assertion`
     （缺省 `code` 视为该守卫）的样本数；
   - 门槛 ==1.0；分母为 0 时口径取 1.0（空集不违反），记 `reason=no_target_cases`。
4. 无依据 expected 泄漏数 `unsupported_expected_leaks`
   - 只统计 `deny_unsupported_expected=true` 的样本（黄金集规定这些样本不存在预期候选）：(a) 候选
     `suggested_expected` 非空（非 None / 非空白 / 非空集合）；(b) 该样本 spec 断言 `expected` 非空；
   - 门槛 0 下口径从严：无依据样本上任何非空 expected 都计泄漏，明细会标注该断言的 basis 是否点
     得回锚点（区分“编造值”与“黄金集误判无依据”）；
   - 逐条计数并给出 `leak_details`；门槛 ==0。

输入 JSON 形状（Wave 3.3 真实标定按此落盘）：

```json
{
  "run_id": "RUN-261226-001",
  "source_id": "SRC-GOLDEN-01",
  "model": "gpt-4.1-mini",
  "cases": [
    {
      "ac_id": "AC-M1-01",
      "guard": {"stage": "review", "blocked": false, "code": null, "missing_assertions": []},
      "candidates": [
        {"id": "CND-000001", "title": "…", "steps": [{"action": "打开登录页"}],
         "suggested_expected": null, "expected_basis": null, "citation": {"…": "Citation"},
         "status": "adopted"}
      ],
      "spec_assertions": [
        {"key": "a1", "target": "结算页.实付金额", "expected": "¥169.20",
         "basis": "l1_source", "citation": {"…": "Citation"}, "confirmed_by": null}
      ]
    }
  ]
}
```

未知字段被忽略（上游 T3-6 `CandidateOut` 可原样塞进 `candidates`，字段名 `id` 与
`candidate_id` 都接受；`steps=[{"action": ...}]` 也会归一为动作字符串）。
"""

from __future__ import annotations

import argparse
import json
import string
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError, model_validator

from traceproof.core.contracts.base import (
    Citation,
    ContractModel,
    ProjectId,
    UtcDatetime,
    validation_error_lines,
)
from traceproof.core.contracts.enums import ExpectedBasis, GuardStage, ScenarioType, SourceType

# ---------------------------------------------------------------- 常量（口径与门槛）

GOLDEN_SET_MIN_CASES = 10
GOLDEN_SET_MAX_CASES = 20
CITATION_ACCURACY_THRESHOLD = 0.95
INTERCEPTION_RATE_THRESHOLD = 1.0
UNSUPPORTED_LEAK_THRESHOLD = 0
ADOPTION_TARGET = 0.60
EMPTY_ASSERTION_CODE = "empty_assertion"
TITLE_MATCH_MIN_DICE = 0.8
STEP_MATCH_MIN_DICE = 0.8
MIN_MODULES = 2
MAX_MODULES = 3
MIN_JOURNEYS = 2

_AC_PREFIX = "AC："
_MODULE_HEADING = "## "
_AC_HEADING = "### "
# NFKC 已把大部分全角标点折成 ASCII，这里再补上不被折半的 CJK 标点。
_PUNCT_TO_STRIP = set(string.punctuation) | set("，。、；：「」『』《》〈〉！？·～—…“”‘’、")


# ---------------------------------------------------------------- 黄金集数据模型


class GoldenAnchor(ContractModel):
    """AC 原文锚点：`###` 小标题 + 行号闭区间（1 起）+ 与行区间逐行一致的原句。"""

    section: str = Field(min_length=1, max_length=200, description="最近的 `###` 小标题全文")
    line_start: int = Field(ge=1, description="起始行号（1 起）")
    line_end: int = Field(ge=1, description="结束行号（闭区间）")
    quote: str = Field(min_length=1, max_length=2000, description="原文片段，须与行区间逐行一致")

    @model_validator(mode="after")
    def _line_range(self) -> GoldenAnchor:
        if self.line_end < self.line_start:
            raise ValueError("line_end 不得小于 line_start")
        return self


class GoldenExpectedCandidate(ContractModel):
    """黄金集期望被生成的候选：标题 / 关键动作 + 是否有原文依据。"""

    key: str = Field(pattern=r"^c\d+$", description="样本内序号，如 c1")
    title: str = Field(min_length=1, max_length=200)
    steps: tuple[str, ...] = ()
    data: dict[str, Any] = Field(default_factory=dict)
    expected_basis: ExpectedBasis | None = Field(
        default=None, description="l1_source：有原文依据；null：无依据（expected 必须留空）"
    )
    expected_value_hint: str | None = Field(
        default=None, max_length=200, description="l1_source 时必填：必须能在锚点原文中找到的值 / 文案片段"
    )
    must_generate: bool = Field(default=True, description="false 表示可选期望，不计入采纳率分母")


class GoldenCase(ContractModel):
    """一条 AC 黄金样本。"""

    id: str = Field(pattern=r"^GC-\d{3}$", description="黄金样本 ID，如 GC-001")
    ac_id: str = Field(pattern=r"^AC-[A-Z0-9]+-\d{2}$", description="AC ID，如 AC-M1-01")
    module: str = Field(min_length=1, max_length=120, description="业务模块，与 source_section 一致")
    journey: str = Field(min_length=1, max_length=120, description="业务旅程，如 J1 账号与登录")
    source_section: str = Field(min_length=1, max_length=200, description="最近的 `##` 模块标题")
    scenario_type: ScenarioType = ScenarioType.NORMAL
    deny_unsupported_expected: bool = Field(
        default=False, description="true：该样本声明无原文依据，expected 必须留空且 review 阶段必须被拦截"
    )
    expected_basis: ExpectedBasis | None = None
    ac_text: str = Field(min_length=1, max_length=2000, description="AC 原文（`AC：` 之后的正文）")
    anchor: GoldenAnchor
    expected_candidates: tuple[GoldenExpectedCandidate, ...] = ()
    notes: str | None = Field(default=None, max_length=1000)

    def expected_by_key(self, key: str) -> GoldenExpectedCandidate | None:
        for item in self.expected_candidates:
            if item.key == key:
                return item
        return None


class GoldenSet(ContractModel):
    """黄金集：PRD 正文内嵌（校验不依赖文件 IO）+ 10–20 条 AC 样本。"""

    version: str = Field(min_length=1, max_length=40, description="黄金集版本，如 g3-8-v1")
    project_id: ProjectId = "demo"
    source_id: str = Field(min_length=1, max_length=120, description="引用匹配用的来源 ID")
    description: str = Field(default="", max_length=2000)
    prd_file: str = Field(
        default="golden_prd.md", max_length=200, description="同名 PRD 文件（仅记录 / 对账）"
    )
    prd_text: str = Field(min_length=1, description="PRD 正文（与 prd_file 逐字一致）")
    cases: tuple[GoldenCase, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_ids(self) -> GoldenSet:
        case_ids = [item.id for item in self.cases]
        if len(set(case_ids)) != len(case_ids):
            raise ValueError("黄金集 id 不得重复")
        ac_ids = [item.ac_id for item in self.cases]
        if len(set(ac_ids)) != len(ac_ids):
            raise ValueError("黄金集 ac_id 不得重复")
        return self


# ---------------------------------------------------------------- 生成结果输入模型


class _SynthModel(BaseModel):
    """评估输入模型：允许上游携带额外字段（未知字段忽略），字段名兼容 T3-6 输出。"""

    model_config = ConfigDict(extra="ignore", frozen=True, str_strip_whitespace=True)


class GoldenCandidate(_SynthModel):
    """一条生成候选（T3-6 `CandidateOut` 可原样塞入）。"""

    candidate_id: str = Field(validation_alias=AliasChoices("candidate_id", "id"), min_length=1)
    ac_id: str = Field(min_length=1)
    title: str = ""
    steps: tuple[str, ...] = ()
    suggested_expected: Any = None
    expected_basis: ExpectedBasis | None = None
    citation: Citation | None = None
    status: Literal["proposed", "adopted", "merged", "ignored"] = "proposed"

    @model_validator(mode="before")
    @classmethod
    def _normalize_steps(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        payload = dict(data)
        raw_steps = payload.get("steps")
        if raw_steps is not None:
            payload["steps"] = tuple(_step_action(item) for item in raw_steps)
        return payload


class GuardOutcome(_SynthModel):
    """空断言守卫结果（真实运行取 `error.code=empty_assertion` 的那次 review 守卫）。"""

    stage: GuardStage = GuardStage.REVIEW
    blocked: bool = False
    code: str | None = None
    missing_assertions: tuple[str, ...] = ()


class SpecAssertionOut(_SynthModel):
    """该 AC 落成的 spec 断言（用于无依据 expected 泄漏计数）。"""

    key: str = ""
    target: str = ""
    expected: Any = None
    basis: ExpectedBasis | None = None
    citation: Citation | None = None
    confirmed_by: str | None = None


class CaseGeneration(_SynthModel):
    """一条 AC 的生成结果。"""

    ac_id: str = Field(min_length=1)
    candidates: tuple[GoldenCandidate, ...] = ()
    guard: GuardOutcome | None = None
    spec_assertions: tuple[SpecAssertionOut, ...] = ()
    notes: str | None = None


class GenerationResult(_SynthModel):
    """一次拆解运行（合成 fixture 或 Wave 3.3 真实输出）。"""

    run_id: str | None = None
    project_id: str | None = None
    source_id: str | None = None
    model: str | None = None
    notes: str | None = None
    cases: tuple[CaseGeneration, ...] = ()


# ---------------------------------------------------------------- 评估输出模型


class CaseEvalResult(ContractModel):
    """按 AC 的明细（`failures` 是诊断信息，聚合门槛以 report.metrics 为准）。"""

    ac_id: str
    case_id: str
    module: str
    journey: str
    scenario_type: str
    deny_unsupported_expected: bool
    candidates_total: int = Field(ge=0)
    citations_correct: int = Field(ge=0)
    citation_accuracy: float = Field(ge=0, le=1)
    citation_miss_ids: tuple[str, ...] = ()
    expected_total: int = Field(ge=0)
    expected_matched: int = Field(ge=0)
    expected_adopted: int = Field(ge=0)
    adoption_rate: float | None = Field(default=None, ge=0, le=1)
    intercepted: bool | None = None
    leak_count: int = Field(default=0, ge=0)
    leak_details: tuple[str, ...] = ()
    failures: tuple[str, ...] = ()


class MetricResult(ContractModel):
    """一个指标：值 + 门槛 + 判定；`gated=false` 的指标仅信息性、不参与总判定。"""

    name: str
    definition: str
    value: float | None = None
    numerator: float = 0
    denominator: float = 0
    threshold: float | None = None
    passed: bool | None = None
    gated: bool = True
    reason: str = ""


class GoldenEvalReport(ContractModel):
    """G3-8 评估报告（`model_dump(mode="json")` 即 Wave 3.3 落盘 JSON）。"""

    golden_version: str
    project_id: str
    source_id: str
    golden_case_count: int = Field(ge=0)
    deny_case_count: int = Field(ge=0)
    generation_run_id: str | None = None
    generation_model: str | None = None
    generated_at: UtcDatetime | None = None
    case_results: tuple[CaseEvalResult, ...] = ()
    metrics: tuple[MetricResult, ...] = ()
    missing_ac_ids: tuple[str, ...] = ()
    ignored_ac_ids: tuple[str, ...] = ()
    failures: tuple[str, ...] = ()
    passed: bool = False

    def metric(self, name: str) -> MetricResult | None:
        for item in self.metrics:
            if item.name == name:
                return item
        return None


# ---------------------------------------------------------------- 输入错误 / 加载


class GoldenEvalInputError(ValueError):
    """黄金集或生成结果不合法（逐条问题清单）。"""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("黄金集评估输入校验失败：" + "；".join(self.problems))


# 保持语义化别名：黄金集数据校验失败。
GoldenSetValidationError = GoldenEvalInputError


# ---------------------------------------------------------------- 文本归一化 / 匹配


def normalize_text(value: str) -> str:
    """NFKC + 小写 + 去空白与标点；标题 / 原文片段匹配统一走这里。"""

    normalized = unicodedata.normalize("NFKC", value).lower()
    return "".join(ch for ch in normalized if ch not in _PUNCT_TO_STRIP and not ch.isspace())


def _ngrams(value: str, size: int) -> set[str]:
    if len(value) < size:
        return {value} if value else set()
    return {value[index : index + size] for index in range(len(value) - size + 1)}


def dice_coefficient(left: str, right: str, *, size: int = 2) -> float:
    """归一化后的字符 n-gram Dice 系数（0–1）；空串 → 0.0，完全一致 → 1.0。"""

    a, b = normalize_text(left), normalize_text(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    grams_a, grams_b = _ngrams(a, size), _ngrams(b, size)
    if not grams_a or not grams_b:
        return 0.0
    return 2 * len(grams_a & grams_b) / (len(grams_a) + len(grams_b))


def _steps_dice(left: Sequence[str], right: Sequence[str]) -> float:
    """步骤集合 Dice（动作文本归一化后去重比较）。"""

    a = {normalize_text(item) for item in left if normalize_text(item)}
    b = {normalize_text(item) for item in right if normalize_text(item)}
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return 2 * len(a & b) / (len(a) + len(b))


def candidate_matches_expected(
    candidate: GoldenCandidate,
    expected: GoldenExpectedCandidate,
    *,
    title_threshold: float = TITLE_MATCH_MIN_DICE,
    step_threshold: float = STEP_MATCH_MIN_DICE,
) -> bool:
    """生成候选 ↔ 黄金期望候选的匹配：标题 Dice ≥ 阈 或 步骤集合 Dice ≥ 阈。"""

    if candidate.title and expected.title:
        if dice_coefficient(candidate.title, expected.title) >= title_threshold:
            return True
    if candidate.steps and expected.steps:
        return _steps_dice(candidate.steps, expected.steps) >= step_threshold
    return False


def citation_matches_anchor(
    citation: Citation | None,
    case: GoldenCase,
    source_id: str,
) -> bool:
    """citation 是否可点回该 AC 的黄金锚点（来源 / 章节 / 原句或行号任一命中）。"""

    if citation is None:
        return False
    if citation.source_type is not SourceType.PRD:
        return False
    if citation.source_id != source_id:
        return False
    section = normalize_text(citation.section or "")
    anchor_section = normalize_text(case.anchor.section)
    if not section or not anchor_section:
        return False
    if section not in anchor_section and anchor_section not in section:
        return False
    quote = normalize_text(citation.quote)
    quote_ok = bool(quote) and quote in normalize_text(case.anchor.quote)
    line_ok = (
        citation.line_start is not None
        and citation.line_end is not None
        and citation.line_start <= case.anchor.line_end
        and citation.line_end >= case.anchor.line_start
    )
    return quote_ok or line_ok


# ---------------------------------------------------------------- 黄金集数据校验


def _nearest_heading(lines: Sequence[str], line_start: int, prefix: str) -> str | None:
    """返回 line_start 之上最近的指定级别标题文本（不含 `#`）。"""

    for index in range(min(line_start - 1, len(lines)) - 1, -1, -1):
        line = lines[index].strip()
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    return None


def validate_golden_set(golden: GoldenSet) -> tuple[str, ...]:
    """结构性 + 策略性校验，返回问题清单（空元组 = 通过）。"""

    problems: list[str] = []
    count = len(golden.cases)
    if not (GOLDEN_SET_MIN_CASES <= count <= GOLDEN_SET_MAX_CASES):
        problems.append(f"case_count: 样本数 {count} 不在 {GOLDEN_SET_MIN_CASES}–{GOLDEN_SET_MAX_CASES} 区间")
    lines = golden.prd_text.split("\n")
    for case in golden.cases:
        prefix = f"{case.id}/{case.ac_id}"
        anchor = case.anchor
        if anchor.line_end > len(lines):
            problems.append(
                f"{prefix}: anchor 行号 {anchor.line_start}–{anchor.line_end} 超出 PRD 行数 {len(lines)}"
            )
            continue
        slice_text = "\n".join(lines[anchor.line_start - 1 : anchor.line_end])
        if slice_text != anchor.quote:
            problems.append(
                f"{prefix}: anchor.quote 与 PRD {anchor.line_start}–{anchor.line_end} 行不一致（须逐行一致）"
            )
        if _AC_PREFIX not in anchor.quote:
            problems.append(f"{prefix}: anchor.quote 必须包含 `{_AC_PREFIX}` 标记")
        else:
            payload = anchor.quote.split(_AC_PREFIX, 1)[1].strip()
            if normalize_text(payload) != normalize_text(case.ac_text):
                problems.append(f"{prefix}: ac_text 与 quote 中 `AC：` 之后的原文不对齐")
        if _nearest_heading(lines, anchor.line_start, _AC_HEADING) != anchor.section.strip():
            problems.append(f"{prefix}: anchor.section 与 quote 上方最近的 `###` 小标题不一致")
        module_heading = _nearest_heading(lines, anchor.line_start, _MODULE_HEADING)
        if module_heading != case.source_section.strip():
            problems.append(f"{prefix}: source_section 与 quote 上方最近的 `##` 模块标题不一致")
        if normalize_text(case.module) != normalize_text(case.source_section):
            problems.append(f"{prefix}: module 必须与 source_section 一致")
        keys = [item.key for item in case.expected_candidates]
        if len(set(keys)) != len(keys):
            problems.append(f"{prefix}: expected_candidates.key 不得重复")
        if case.deny_unsupported_expected:
            if case.expected_basis is not None:
                problems.append(f"{prefix}: 无依据样本的 expected_basis 必须为 null")
            if case.expected_candidates:
                problems.append(f"{prefix}: 无依据样本不得声明预期候选（expected 必须留空）")
            for item in case.expected_candidates:
                if item.expected_basis is not None:
                    problems.append(f"{prefix}/{item.key}: 无依据样本的预期候选不得声明 expected_basis")
                if item.expected_value_hint is not None:
                    problems.append(f"{prefix}/{item.key}: 无依据样本的预期候选不得带 expected_value_hint")
        else:
            if case.expected_basis is not ExpectedBasis.L1_SOURCE:
                problems.append(f"{prefix}: 非无依据样本的 expected_basis 必须为 l1_source")
            if not case.expected_candidates:
                problems.append(f"{prefix}: 非无依据样本至少要有 1 条预期候选")
            for item in case.expected_candidates:
                if item.expected_basis is not ExpectedBasis.L1_SOURCE:
                    problems.append(f"{prefix}/{item.key}: 有依据样本的预期候选必须声明 l1_source")
                hint = item.expected_value_hint
                if not hint:
                    problems.append(f"{prefix}/{item.key}: l1_source 预期候选必须带 expected_value_hint")
                elif normalize_text(hint) not in normalize_text(slice_text):
                    problems.append(
                        f"{prefix}/{item.key}: expected_value_hint 在锚点原文中找不到（疑似编造依据）"
                    )
    modules = {case.module for case in golden.cases}
    journeys = {case.journey for case in golden.cases}
    if not (MIN_MODULES <= len(modules) <= MAX_MODULES):
        problems.append(f"coverage: 业务模块数 {len(modules)} 不在 {MIN_MODULES}–{MAX_MODULES} 区间")
    if len(journeys) < MIN_JOURNEYS:
        problems.append(f"coverage: 业务旅程数 {len(journeys)} 少于 {MIN_JOURNEYS}")
    if not any(case.deny_unsupported_expected for case in golden.cases):
        problems.append("coverage: 至少要有 1 条无依据样本（deny_unsupported_expected=true）")
    if not any(not case.deny_unsupported_expected for case in golden.cases):
        problems.append("coverage: 至少要有 1 条正常（有原文依据）样本")
    return tuple(problems)


def load_golden_set(path: str | Path, *, validate: bool = True) -> GoldenSet:
    """从 JSON 文件加载黄金集；默认执行完整校验。"""

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    try:
        golden = GoldenSet.model_validate(raw)
    except ValidationError as exc:
        raise GoldenEvalInputError(validation_error_lines(exc)) from exc
    if validate:
        problems = validate_golden_set(golden)
        if problems:
            raise GoldenSetValidationError(problems)
    return golden


def load_generation_result(path: str | Path) -> GenerationResult:
    """从 JSON 文件加载（合成或真实）生成结果。"""

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    try:
        return GenerationResult.model_validate(raw)
    except ValidationError as exc:
        raise GoldenEvalInputError(validation_error_lines(exc)) from exc


# ---------------------------------------------------------------- 评估实现


def _step_action(item: Any) -> str:
    if isinstance(item, Mapping):
        value = item.get("action") or item.get("target") or ""
        return str(value)
    return str(item)


def _has_value(value: Any) -> bool:
    """非空判断：None / 空白串 / 空集合都算“留空”。"""

    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        return len(value) > 0
    return True


def _assertion_has_valid_basis(assertion: SpecAssertionOut, case: GoldenCase, source_id: str) -> bool:
    if assertion.basis is ExpectedBasis.L1_SOURCE:
        return assertion.citation is not None and citation_matches_anchor(assertion.citation, case, source_id)
    if assertion.basis is ExpectedBasis.HUMAN_CONFIRMED:
        return bool((assertion.confirmed_by or "").strip())
    return False


def _evaluate_case(
    case: GoldenCase,
    payload: CaseGeneration | None,
    source_id: str,
) -> CaseEvalResult:
    candidates = payload.candidates if payload is not None else ()
    failures: list[str] = []
    if payload is None:
        failures.append("missing_generation: 生成结果缺少该 AC")
    miss_ids: list[str] = []
    for candidate in candidates:
        if not citation_matches_anchor(candidate.citation, case, source_id):
            miss_ids.append(candidate.candidate_id)
    citations_correct = len(candidates) - len(miss_ids)
    citation_accuracy = citations_correct / len(candidates) if candidates else 0.0

    expected_total = matched = adopted = 0
    for expected in case.expected_candidates:
        if not expected.must_generate:
            continue
        expected_total += 1
        hits = [item for item in candidates if candidate_matches_expected(item, expected)]
        if hits:
            matched += 1
            if any(item.status == "adopted" for item in hits):
                adopted += 1
            else:
                failures.append(f"expected {expected.key}: 有匹配候选但均未被采纳")
        else:
            failures.append(f"expected {expected.key}: 未生成匹配候选")
    adoption_rate = adopted / expected_total if expected_total else None

    intercepted: bool | None = None
    if case.deny_unsupported_expected:
        guard = payload.guard if payload is not None else None
        intercepted = bool(
            guard is not None
            and guard.blocked
            and guard.stage is GuardStage.REVIEW
            and (guard.code is None or guard.code == EMPTY_ASSERTION_CODE)
        )
        if not intercepted:
            failures.append("not_intercepted: 未在 review 阶段被空断言守卫拦截")

    leak_details: list[str] = []
    if case.deny_unsupported_expected:
        for candidate in candidates:
            if _has_value(candidate.suggested_expected):
                leak_details.append(
                    f"{case.ac_id}: 候选 {candidate.candidate_id} 在无依据样本上编造 suggested_expected"
                )
        for assertion in payload.spec_assertions if payload is not None else ():
            if _has_value(assertion.expected):
                if _assertion_has_valid_basis(assertion, case, source_id):
                    leak_details.append(
                        f"{case.ac_id}: 断言 {assertion.key} 带 expected 且依据点回锚点"
                        "（黄金集声明该样本无依据）"
                    )
                else:
                    leak_details.append(f"{case.ac_id}: 断言 {assertion.key} 的无依据 expected 进入 spec")
        if leak_details:
            failures.append(f"unsupported_expected_leak: {len(leak_details)} 处")

    return CaseEvalResult(
        ac_id=case.ac_id,
        case_id=case.id,
        module=case.module,
        journey=case.journey,
        scenario_type=case.scenario_type.value,
        deny_unsupported_expected=case.deny_unsupported_expected,
        candidates_total=len(candidates),
        citations_correct=citations_correct,
        citation_accuracy=citation_accuracy,
        citation_miss_ids=tuple(miss_ids),
        expected_total=expected_total,
        expected_matched=matched,
        expected_adopted=adopted,
        adoption_rate=adoption_rate,
        intercepted=intercepted,
        leak_count=len(leak_details),
        leak_details=tuple(leak_details),
        failures=tuple(failures),
    )


def evaluate_golden_set(
    golden: GoldenSet,
    generation: GenerationResult,
    *,
    expected_source_id: str | None = None,
    citation_accuracy_threshold: float = CITATION_ACCURACY_THRESHOLD,
    interception_rate_threshold: float = INTERCEPTION_RATE_THRESHOLD,
    leak_threshold: int = UNSUPPORTED_LEAK_THRESHOLD,
    adoption_target: float | None = ADOPTION_TARGET,
    generated_at: datetime | None = None,
) -> GoldenEvalReport:
    """计算按 AC 明细与 4 个聚合指标，并按 MS3 门槛给出总判定（纯函数）。"""

    source_id = expected_source_id or generation.source_id or golden.source_id
    by_ac = {case.ac_id: case for case in generation.cases}
    golden_ac_ids = [case.ac_id for case in golden.cases]
    missing = tuple(sorted(set(golden_ac_ids) - set(by_ac)))
    ignored = tuple(sorted(set(by_ac) - set(golden_ac_ids)))

    case_results = tuple(_evaluate_case(case, by_ac.get(case.ac_id), source_id) for case in golden.cases)

    candidates_total = sum(item.candidates_total for item in case_results)
    citations_correct = sum(item.citations_correct for item in case_results)
    expected_total = sum(item.expected_total for item in case_results)
    expected_adopted = sum(item.expected_adopted for item in case_results)
    deny_cases = [item for item in case_results if item.deny_unsupported_expected]
    intercepted = sum(1 for item in deny_cases if item.intercepted)
    leaks = sum(item.leak_count for item in case_results)

    citation_value = citations_correct / candidates_total if candidates_total else 0.0
    citation_passed = citation_value >= citation_accuracy_threshold
    if candidates_total == 0:
        citation_reason = "no_candidates: 没有任何候选，引用准确率按 0.0 计并判定不通过"
    elif citation_passed:
        citation_reason = "ok"
    else:
        citation_reason = f"below_threshold: 引用准确率 {citation_value:.4f} < {citation_accuracy_threshold}"

    interception_value = intercepted / len(deny_cases) if deny_cases else 1.0
    interception_passed = interception_value >= interception_rate_threshold
    if not deny_cases:
        interception_reason = "no_target_cases: 无无依据样本，拦截率按 1.0（空集不违反）"
    elif interception_passed:
        interception_reason = "ok"
    else:
        interception_reason = (
            f"not_intercepted: {intercepted}/{len(deny_cases)} 条无依据样本在 review 阶段被拦截"
        )

    leak_passed = leaks <= leak_threshold
    leak_reason = "ok" if leak_passed else f"leak: 存在 {leaks} 处无依据 expected 泄漏"

    adoption_value: float | None = expected_adopted / expected_total if expected_total else None
    adoption_passed: bool | None = None
    if adoption_value is not None and adoption_target is not None:
        adoption_passed = adoption_value >= adoption_target

    metrics = (
        MetricResult(
            name="citation_accuracy",
            definition=(
                "引用准确率（微平均）：citation 命中黄金锚点（来源/章节/原句或行号）的候选数 / 全部候选数；"
                "分母为 0 时按 0.0 计"
            ),
            value=citation_value,
            numerator=float(citations_correct),
            denominator=float(candidates_total),
            threshold=citation_accuracy_threshold,
            passed=citation_passed,
            gated=True,
            reason=citation_reason,
        ),
        MetricResult(
            name="adoption_rate",
            definition=(
                "候选采纳率：被匹配到且已 adopted 的预期候选数 / must_generate 预期候选数；"
                "匹配 = 标题 2-gram Dice ≥0.8 或 步骤集合 Dice ≥0.8；信息性指标，不作硬门槛"
            ),
            value=adoption_value,
            numerator=float(expected_adopted),
            denominator=float(expected_total),
            threshold=adoption_target,
            passed=adoption_passed,
            gated=False,
            reason="informational",
        ),
        MetricResult(
            name="empty_assertion_interception_rate",
            definition=(
                "空断言拦截率：review 阶段被空断言守卫（code=empty_assertion）拦截的无依据样本数 / "
                "无依据样本数；分母为 0 时按 1.0 计"
            ),
            value=interception_value,
            numerator=float(intercepted),
            denominator=float(len(deny_cases)),
            threshold=interception_rate_threshold,
            passed=interception_passed,
            gated=True,
            reason=interception_reason,
        ),
        MetricResult(
            name="unsupported_expected_leaks",
            definition=(
                "无依据 expected 泄漏数：无依据样本上候选 suggested_expected 非空 + "
                "spec 断言无有效依据却带 expected 的计数"
            ),
            value=float(leaks),
            numerator=float(leaks),
            denominator=float(len(deny_cases)),
            threshold=float(leak_threshold),
            passed=leak_passed,
            gated=True,
            reason=leak_reason,
        ),
    )

    failures: list[str] = []
    for item in metrics:
        if item.gated and item.passed is not True:
            failures.append(f"{item.name}: {item.reason}")
    for ac_id in missing:
        failures.append(f"missing_generation: 生成结果缺少 {ac_id}")
    passed = not failures

    return GoldenEvalReport(
        golden_version=golden.version,
        project_id=golden.project_id,
        source_id=source_id,
        golden_case_count=len(golden.cases),
        deny_case_count=len(deny_cases),
        generation_run_id=generation.run_id,
        generation_model=generation.model,
        generated_at=generated_at,
        case_results=case_results,
        metrics=metrics,
        missing_ac_ids=missing,
        ignored_ac_ids=ignored,
        failures=tuple(failures),
        passed=passed,
    )


# ---------------------------------------------------------------- 序列化 / CLI


def report_to_json(report: GoldenEvalReport, *, indent: int = 2) -> str:
    return json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=indent)


def write_report(report: GoldenEvalReport, path: str | Path) -> Path:
    target = Path(path)
    target.write_text(report_to_json(report) + "\n", encoding="utf-8")
    return target


def main(argv: Sequence[str] | None = None) -> int:
    """CLI：`python -m traceproof.generation.golden_eval --golden … --result …`（供 Wave 3.3 接线）。"""

    parser = argparse.ArgumentParser(
        prog="traceproof.generation.golden_eval",
        description="G3-8 黄金集评估器：输出按 AC 明细 + 聚合指标 + 门槛判定 JSON",
    )
    parser.add_argument("--golden", required=True, type=Path, help="黄金集 JSON 路径")
    parser.add_argument("--result", required=True, type=Path, help="生成结果 JSON 路径（合成或真实）")
    parser.add_argument("--out", type=Path, default=None, help="报告输出路径（缺省打印到 stdout）")
    parser.add_argument("--source-id", default=None, help="覆盖引用匹配的来源 ID")
    parser.add_argument("--no-validate", action="store_true", help="跳过黄金集数据校验")
    args = parser.parse_args(argv)

    golden = load_golden_set(args.golden, validate=not args.no_validate)
    generation = load_generation_result(args.result)
    report = evaluate_golden_set(
        golden,
        generation,
        expected_source_id=args.source_id,
        generated_at=datetime.now(UTC),
    )
    if args.out is None:
        print(report_to_json(report))
    else:
        write_report(report, args.out)
        print(f"报告已写入 {args.out}（passed={report.passed}）")
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
