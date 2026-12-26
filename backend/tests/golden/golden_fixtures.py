"""tests/golden 共用夹具：迷你黄金集 + 由任一黄金集派生「合成生成结果」。

不依赖 DB / 网络 / API key / 共享 data 目录；全部对象都是内存构造或从仓库内 JSON 读取。
"""

from __future__ import annotations

import pathlib
from collections.abc import Iterable

from traceproof.core.contracts.base import Citation
from traceproof.core.contracts.enums import ExpectedBasis, GuardStage, ScenarioType, SourceType
from traceproof.generation.golden_eval import (
    CaseGeneration,
    GenerationResult,
    GoldenAnchor,
    GoldenCandidate,
    GoldenCase,
    GoldenExpectedCandidate,
    GoldenSet,
    GuardOutcome,
    SpecAssertionOut,
    load_golden_set,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
GOLDEN_SET_PATH = REPO_ROOT / "examples" / "golden" / "golden_set.json"
GOLDEN_PRD_PATH = REPO_ROOT / "examples" / "golden" / "golden_prd.md"

SOURCE_ID = "SRC-GOLDEN-TEST"
RUN_ID = "RUN-SYNTH-001"

_LOGIN_AC = "输入正确账号密码后进入工作台。"
_SETTLE_AC = "CUT30 券叠加后实付 ¥169.20 并显示优惠明细。"
_STOCK_AC = "库存不足时禁止提交并提示库存不足。"

MINI_PRD_LINES = (
    "# 迷你 PRD",
    "",
    "## MA 登录",
    "### MA-AC1 正常登录",
    f"- AC：{_LOGIN_AC}",
    "",
    "## MB 结算",
    "### MB-AC1 券后实付",
    f"- AC：{_SETTLE_AC}",
    "### MB-AC2 库存不足",
    f"- AC：{_STOCK_AC}",
)
MINI_PRD_TEXT = "\n".join(MINI_PRD_LINES)

MA_ANCHOR = GoldenAnchor(section="MA-AC1 正常登录", line_start=5, line_end=5, quote=MINI_PRD_LINES[4])
MB1_ANCHOR = GoldenAnchor(section="MB-AC1 券后实付", line_start=9, line_end=9, quote=MINI_PRD_LINES[8])
MB2_ANCHOR = GoldenAnchor(section="MB-AC2 库存不足", line_start=11, line_end=11, quote=MINI_PRD_LINES[10])

# 行号 → (模块, 旅程, AC 原文, 预期候选标题, 原文中可验证的片段)
_ANCHOR_SPECS: dict[int, tuple[str, str, str, str, str]] = {
    5: ("MA 登录", "J1 登录", _LOGIN_AC, "账号登录成功", "工作台"),
    9: ("MB 结算", "J2 结算", _SETTLE_AC, "券后实付正确", "¥169.20"),
    11: ("MB 结算", "J2 结算", _STOCK_AC, "库存不足禁止提交", "库存不足"),
}


def _normal_case(*, case_id: str, ac_id: str, anchor: GoldenAnchor) -> GoldenCase:
    """有原文依据的正常样本：1 条 l1_source 预期候选，hint 必须能在原文中找到。"""

    module, journey, ac_text, title, hint = _ANCHOR_SPECS[anchor.line_start]
    return GoldenCase(
        id=case_id,
        ac_id=ac_id,
        module=module,
        journey=journey,
        source_section=module,
        scenario_type=ScenarioType.NORMAL,
        deny_unsupported_expected=False,
        expected_basis=ExpectedBasis.L1_SOURCE,
        ac_text=ac_text,
        anchor=anchor,
        expected_candidates=(
            GoldenExpectedCandidate(
                key="c1",
                title=title,
                steps=("打开页面", "执行关键操作"),
                data={"hint": hint},
                expected_basis=ExpectedBasis.L1_SOURCE,
                expected_value_hint=hint,
            ),
        ),
    )


def _deny_case(*, case_id: str, ac_id: str, anchor: GoldenAnchor) -> GoldenCase:
    """无依据样本：无预期候选，expected 必须留空，review 阶段必须被守卫拦截。"""

    module, journey, ac_text, _, _ = _ANCHOR_SPECS[anchor.line_start]
    return GoldenCase(
        id=case_id,
        ac_id=ac_id,
        module=module,
        journey=journey,
        source_section=module,
        scenario_type=ScenarioType.NORMAL,
        deny_unsupported_expected=True,
        expected_basis=None,
        ac_text=ac_text,
        anchor=anchor,
        expected_candidates=(),
        notes="无依据样本：expected 必须留空。",
    )


# ---------------------------------------------------------------- 黄金集：真实 / 迷你


def load_real_golden() -> GoldenSet:
    """加载仓库内 `examples/golden/golden_set.json`（真实黄金集，只读）。"""

    return load_golden_set(GOLDEN_SET_PATH)


def mini_golden_set() -> GoldenSet:
    """3 样本迷你黄金集（2 正常 + 1 无依据），用于指标单测。"""

    return GoldenSet(
        version="g3-8-mini",
        project_id="demo",
        source_id=SOURCE_ID,
        prd_file="mini_prd.md",
        description="合成迷你黄金集：2 模块 3 样本",
        prd_text=MINI_PRD_TEXT,
        cases=(
            _normal_case(case_id="GC-001", ac_id="AC-MA-01", anchor=MA_ANCHOR),
            _normal_case(case_id="GC-002", ac_id="AC-MB-01", anchor=MB1_ANCHOR),
            _deny_case(case_id="GC-003", ac_id="AC-MB-02", anchor=MB2_ANCHOR),
        ),
    )


def mini_golden_set_without_deny() -> GoldenSet:
    """无无依据样本的边界集：拦截率 / 泄漏数走空集口径。"""

    base = mini_golden_set()
    return base.model_copy(update={"cases": base.cases[:2]})


def bulk_golden_set(count: int, *, deny_last: bool = True, version: str = "g3-8-bulk") -> GoldenSet:
    """批量构造合法样本（锚点交替两个模块），用于 10–20 数量边界与覆盖率测试。"""

    cases: list[GoldenCase] = []
    for index in range(1, count + 1):
        anchor = MA_ANCHOR if index % 2 else MB1_ANCHOR
        case_id, ac_id = f"GC-{index:03d}", f"AC-MX-{index:02d}"
        build = _deny_case if (deny_last and index == count) else _normal_case
        cases.append(build(case_id=case_id, ac_id=ac_id, anchor=anchor))
    return GoldenSet(
        version=version,
        project_id="demo",
        source_id=SOURCE_ID,
        prd_file="mini_prd.md",
        description="合成批量黄金集（数量边界测试）",
        prd_text=MINI_PRD_TEXT,
        cases=tuple(cases),
    )


# ---------------------------------------------------------------- 引用 / 生成结果


def correct_citation(case: GoldenCase, source_id: str) -> Citation:
    """完全命中该样本锚点的合法引用。"""

    return Citation(
        source_type=SourceType.PRD,
        source_id=source_id,
        section=case.anchor.section,
        line_start=case.anchor.line_start,
        line_end=case.anchor.line_end,
        quote=case.anchor.quote,
    )


def wrong_citation(source_id: str) -> Citation:
    """与任何黄金锚点都不匹配的引用（章节 + 行号 + 原句全错）。"""

    return Citation(
        source_type=SourceType.PRD,
        source_id=source_id,
        section="M9-AC9 不存在的章节",
        line_start=1,
        line_end=1,
        quote="与任何黄金锚点都不匹配的原文",
    )


def full_pass_result(
    golden: GoldenSet,
    *,
    adopted: bool = True,
    blocked_denies: bool = True,
) -> GenerationResult:
    """按黄金集派生「全对」合成结果：引用全命中、正常样本候选已采纳、无依据样本被拦截。"""

    cases: list[CaseGeneration] = []
    for case in golden.cases:
        if case.deny_unsupported_expected:
            candidates = (
                GoldenCandidate(
                    candidate_id=f"CND-{case.id}-d1",
                    ac_id=case.ac_id,
                    title=f"待确认：{case.ac_text}",
                    steps=(),
                    suggested_expected=None,
                    expected_basis=None,
                    citation=correct_citation(case, golden.source_id),
                    status="proposed",
                ),
            )
            guard = GuardOutcome(
                stage=GuardStage.REVIEW,
                blocked=blocked_denies,
                code="empty_assertion" if blocked_denies else None,
                missing_assertions=(f"{case.ac_id} 缺少有依据 expected",) if blocked_denies else (),
            )
        else:
            candidates = tuple(
                GoldenCandidate(
                    candidate_id=f"CND-{case.id}-{expected.key}",
                    ac_id=case.ac_id,
                    title=expected.title,
                    steps=expected.steps,
                    suggested_expected=expected.expected_value_hint,
                    expected_basis=expected.expected_basis,
                    citation=correct_citation(case, golden.source_id),
                    status="adopted" if adopted else "proposed",
                )
                for expected in case.expected_candidates
            )
            guard = None
        cases.append(CaseGeneration(ac_id=case.ac_id, candidates=candidates, guard=guard))
    return GenerationResult(
        run_id=RUN_ID,
        project_id=golden.project_id,
        source_id=golden.source_id,
        model="synthetic-fixture",
        notes="合成结果：由黄金集派生",
        cases=tuple(cases),
    )


def result_without_candidates(golden: GoldenSet) -> GenerationResult:
    """所有 AC 都没有候选（空输入边界）。"""

    base = full_pass_result(golden)
    return base.model_copy(
        update={
            "cases": tuple(
                case.model_copy(update={"candidates": (), "spec_assertions": ()}) for case in base.cases
            )
        }
    )


def result_with_missing_case(golden: GoldenSet, ac_id: str) -> GenerationResult:
    """缺少某条 AC 的生成结果（missing_generation 边界）。"""

    base = full_pass_result(golden)
    return base.model_copy(update={"cases": tuple(case for case in base.cases if case.ac_id != ac_id)})


def result_with_wrong_citations(golden: GoldenSet, ac_ids: Iterable[str]) -> GenerationResult:
    """把指定 AC 的全部候选换成无法点回黄金锚点的引用。"""

    targets = set(ac_ids)
    base = full_pass_result(golden)
    cases = []
    for case in base.cases:
        if case.ac_id in targets:
            case = case.model_copy(
                update={
                    "candidates": tuple(
                        candidate.model_copy(update={"citation": wrong_citation(golden.source_id)})
                        for candidate in case.candidates
                    )
                }
            )
        cases.append(case)
    return base.model_copy(update={"cases": tuple(cases)})


def result_with_leaks(
    golden: GoldenSet,
    ac_id: str,
    *,
    candidate_value: str = "订单已创建",
    assertion_value: str = "已创建",
) -> GenerationResult:
    """在无依据样本上制造 2 处泄漏：候选 suggested_expected 非空 + spec 断言带 expected。"""

    base = full_pass_result(golden)
    cases = []
    for case in base.cases:
        if case.ac_id == ac_id and case.candidates:
            case = case.model_copy(
                update={
                    "candidates": (
                        case.candidates[0].model_copy(update={"suggested_expected": candidate_value}),
                        *case.candidates[1:],
                    ),
                    "spec_assertions": (
                        SpecAssertionOut(
                            key="a1",
                            target="订单状态",
                            expected=assertion_value,
                            basis=None,
                            citation=None,
                        ),
                    ),
                }
            )
        cases.append(case)
    return base.model_copy(update={"cases": tuple(cases)})


def result_with_ignored_case(golden: GoldenSet, ac_id: str = "AC-ZZ-99") -> GenerationResult:
    """额外携带黄金集之外的 AC（ignored_ac_ids 边界）。"""

    base = full_pass_result(golden)
    extra = CaseGeneration(ac_id=ac_id, candidates=())
    return base.model_copy(update={"cases": (*base.cases, extra)})
