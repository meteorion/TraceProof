"""G3-8 评估器指标测试：合成 fixture → 指标值、门槛判定、空/边界输入、JSON 可序列化、CLI。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.golden.golden_fixtures import (
    GOLDEN_PRD_PATH,
    GOLDEN_SET_PATH,
    MINI_PRD_TEXT,
    RUN_ID,
    SOURCE_ID,
    bulk_golden_set,
    correct_citation,
    full_pass_result,
    load_real_golden,
    mini_golden_set,
    mini_golden_set_without_deny,
    result_with_ignored_case,
    result_with_leaks,
    result_with_missing_case,
    result_with_wrong_citations,
    result_without_candidates,
)
from traceproof.core.contracts.base import Citation
from traceproof.core.contracts.enums import ExpectedBasis, GuardStage, SourceType
from traceproof.generation.golden_eval import (
    ADOPTION_TARGET,
    CITATION_ACCURACY_THRESHOLD,
    EMPTY_ASSERTION_CODE,
    GoldenCase,
    GoldenEvalInputError,
    GoldenEvalReport,
    GoldenExpectedCandidate,
    GuardOutcome,
    SpecAssertionOut,
    candidate_matches_expected,
    citation_matches_anchor,
    dice_coefficient,
    evaluate_golden_set,
    load_generation_result,
    main,
    normalize_text,
    report_to_json,
    write_report,
)


def _metric(report: GoldenEvalReport, name: str):
    for metric in report.metrics:
        if metric.name == name:
            return metric
    raise AssertionError(f"报告缺少指标 {name}：{[item.name for item in report.metrics]}")


def _case(report: GoldenEvalReport, ac_id: str):
    for item in report.case_results:
        if item.ac_id == ac_id:
            return item
    raise AssertionError(f"报告缺少 AC {ac_id}")


def _deny_ac_ids(golden) -> list[str]:
    return [case.ac_id for case in golden.cases if case.deny_unsupported_expected]


# ---------------------------------------------------------------- 纯函数口径


def test_normalize_text_is_punctuation_and_case_insensitive() -> None:
    assert normalize_text("ＡＢＣ") == "abc"
    assert normalize_text("实付 ¥169.20！") == "实付¥16920"
    assert normalize_text("  订单 状态  ") == "订单状态"


def test_dice_coefficient_boundaries() -> None:
    assert dice_coefficient("订单创建成功", "订单创建成功") == 1.0
    assert dice_coefficient("订单创建成功", "完全不同") == 0.0
    # "ab" 的 2-gram 为 {ab}，"abc" 为 {ab, bc}，交集 1 → 2*1/(1+2)
    assert dice_coefficient("ab", "abc") == pytest.approx(2 * 1 / (1 + 2))
    assert dice_coefficient("订单创建", "创建订单") == dice_coefficient("创建订单", "订单创建")


def test_candidate_matches_expected_by_title_or_steps() -> None:
    expected = GoldenExpectedCandidate(
        key="c1", title="校验券叠加后实付金额", steps=("打开结算页", "提交订单")
    )
    assert candidate_matches_expected(_candidate(title="校验券叠加后实付金额", steps=()), expected)
    assert candidate_matches_expected(
        _candidate(title="毫不相关的标题", steps=("打开结算页", "提交订单")), expected
    )
    assert not candidate_matches_expected(
        _candidate(title="毫不相关的标题", steps=("完全不同的步骤",)), expected
    )


def test_citation_matches_anchor_variants() -> None:
    case = mini_golden_set().cases[0]
    assert citation_matches_anchor(correct_citation(case, SOURCE_ID), case, SOURCE_ID)
    assert not citation_matches_anchor(correct_citation(case, SOURCE_ID), case, "OTHER-SOURCE")
    assert not citation_matches_anchor(None, case, SOURCE_ID)
    wrong_section = Citation(
        source_type=SourceType.PRD,
        source_id=SOURCE_ID,
        section="无关章节",
        line_start=case.anchor.line_start,
        line_end=case.anchor.line_end,
        quote="与锚点无关的另一条原文",
    )
    assert not citation_matches_anchor(wrong_section, case, SOURCE_ID)
    quote_only = Citation(
        source_type=SourceType.PRD,
        source_id=SOURCE_ID,
        section=case.anchor.section,
        line_start=1,
        line_end=1,
        quote=case.anchor.quote,
    )
    assert citation_matches_anchor(quote_only, case, SOURCE_ID)
    line_only = Citation(
        source_type=SourceType.PRD,
        source_id=SOURCE_ID,
        section=case.anchor.section,
        line_start=case.anchor.line_start,
        line_end=case.anchor.line_end,
        quote="与锚点无关的另一条原文",
    )
    assert citation_matches_anchor(line_only, case, SOURCE_ID)


def _candidate(*, title: str, steps: tuple[str, ...]):
    from traceproof.generation.golden_eval import GoldenCandidate

    return GoldenCandidate(candidate_id="CND-X-1", ac_id="AC-MA-01", title=title, steps=steps)


# ---------------------------------------------------------------- 真实黄金集全对


def test_full_pass_real_golden_set_passes_all_thresholds() -> None:
    golden = load_real_golden()
    report = evaluate_golden_set(golden, full_pass_result(golden))
    citation = _metric(report, "citation_accuracy")
    adoption = _metric(report, "adoption_rate")
    interception = _metric(report, "empty_assertion_interception_rate")
    leaks = _metric(report, "unsupported_expected_leaks")

    assert report.passed is True
    assert report.failures == ()
    assert report.golden_case_count == 16
    assert report.deny_case_count == 3
    assert report.missing_ac_ids == ()
    assert report.ignored_ac_ids == ()
    assert len(report.case_results) == 16

    # GC-001 有 2 条预期候选、其余正常样本各 1 条 → 14 条预期；deny 样本各 1 条候选 → 17 条候选
    assert citation.denominator == 17.0
    assert citation.numerator == 17.0
    assert citation.value == 1.0
    assert citation.threshold == CITATION_ACCURACY_THRESHOLD
    assert citation.passed is True
    assert citation.reason == "ok"
    assert citation.gated is True

    assert adoption.denominator == 14.0
    assert adoption.numerator == 14.0
    assert adoption.value == 1.0
    assert adoption.threshold == ADOPTION_TARGET
    assert adoption.gated is False
    assert adoption.reason == "informational"

    assert interception.denominator == 3.0
    assert interception.value == 1.0
    assert interception.passed is True
    assert leaks.value == 0.0
    assert leaks.passed is True
    assert leaks.reason == "ok"

    for item in report.case_results:
        assert item.citation_miss_ids == ()
        assert item.leak_count == 0
        if item.deny_unsupported_expected:
            assert item.intercepted is True
            assert item.candidates_total == 1
        else:
            assert item.adoption_rate == 1.0
            assert item.intercepted is None


def test_gc001_has_two_expected_candidates() -> None:
    golden = load_real_golden()
    report = evaluate_golden_set(golden, full_pass_result(golden))
    case = _case(report, "AC-M1-01")
    assert case.case_id == "GC-001"
    assert case.expected_total == 2
    assert case.expected_adopted == 2
    assert case.candidates_total == 2


# ---------------------------------------------------------------- 引用不匹配降分


def test_citation_mismatch_lowers_accuracy_and_fails() -> None:
    golden = load_real_golden()
    result = result_with_wrong_citations(golden, ["AC-M1-01"])
    report = evaluate_golden_set(golden, result)
    citation = _metric(report, "citation_accuracy")
    assert citation.numerator == 15.0
    assert citation.denominator == 17.0
    assert citation.value == pytest.approx(15 / 17)
    assert citation.value < CITATION_ACCURACY_THRESHOLD
    assert citation.passed is False
    assert report.passed is False
    assert any("citation_accuracy" in failure for failure in report.failures)
    case = _case(report, "AC-M1-01")
    assert len(case.citation_miss_ids) == 2
    # 采纳率不受引用错误影响（匹配只按标题 / 步骤）
    assert _metric(report, "adoption_rate").value == 1.0


def test_micro_average_on_mini_set_with_one_wrong_citation() -> None:
    golden = mini_golden_set()
    report = evaluate_golden_set(golden, result_with_wrong_citations(golden, [_deny_ac_ids(golden)[0]]))
    citation = _metric(report, "citation_accuracy")
    assert citation.numerator == 2.0
    assert citation.denominator == 3.0
    assert citation.value == pytest.approx(2 / 3)
    assert report.passed is False


def test_threshold_override_can_flip_verdict() -> None:
    golden = mini_golden_set()
    result = result_with_wrong_citations(golden, [_deny_ac_ids(golden)[0]])
    relaxed = evaluate_golden_set(golden, result, citation_accuracy_threshold=0.5)
    assert relaxed.passed is True
    assert _metric(relaxed, "citation_accuracy").passed is True


# ---------------------------------------------------------------- 空断言拦截率


def test_all_deny_cases_blocked_gives_full_interception() -> None:
    golden = mini_golden_set()
    report = evaluate_golden_set(golden, full_pass_result(golden))
    assert _metric(report, "empty_assertion_interception_rate").value == 1.0
    assert report.passed is True


def test_unblocked_deny_case_fails_interception_threshold() -> None:
    golden = load_real_golden()
    report = evaluate_golden_set(golden, full_pass_result(golden, blocked_denies=False))
    interception = _metric(report, "empty_assertion_interception_rate")
    assert interception.value == 0.0
    assert interception.numerator == 0.0
    assert interception.denominator == 3.0
    assert interception.passed is False
    assert "not_intercepted" in interception.reason
    assert report.passed is False
    assert any("empty_assertion_interception_rate" in failure for failure in report.failures)
    for ac_id in _deny_ac_ids(golden):
        case = _case(report, ac_id)
        assert case.intercepted is False
        assert any("not_intercepted" in failure for failure in case.failures)


def test_guard_with_other_code_is_not_accepted_as_interception() -> None:
    golden = mini_golden_set()
    base = full_pass_result(golden)
    deny = _deny_ac_ids(golden)[0]
    cases = []
    for case in base.cases:
        if case.ac_id == deny and case.guard is not None:
            case = case.model_copy(
                update={"guard": case.guard.model_copy(update={"code": "other_guard_code"})}
            )
        cases.append(case)
    report = evaluate_golden_set(golden, base.model_copy(update={"cases": tuple(cases)}))
    assert _metric(report, "empty_assertion_interception_rate").value == 0.0
    assert report.passed is False


def test_guard_must_be_review_stage() -> None:
    golden = mini_golden_set()
    base = full_pass_result(golden)
    deny = _deny_ac_ids(golden)[0]
    cases = []
    for case in base.cases:
        if case.ac_id == deny and case.guard is not None:
            case = case.model_copy(
                update={
                    "guard": GuardOutcome(stage=GuardStage.COMPILE, blocked=True, code=EMPTY_ASSERTION_CODE)
                }
            )
        cases.append(case)
    report = evaluate_golden_set(golden, base.model_copy(update={"cases": tuple(cases)}))
    assert _metric(report, "empty_assertion_interception_rate").value == 0.0


def test_deny_candidate_carrying_expected_is_also_a_leak() -> None:
    golden = mini_golden_set()
    deny = _deny_ac_ids(golden)[0]
    report = evaluate_golden_set(golden, result_with_leaks(golden, deny))
    leaks = _metric(report, "unsupported_expected_leaks")
    assert leaks.value == 2.0
    assert leaks.numerator == 2.0
    assert leaks.denominator == 1.0
    assert leaks.passed is False
    assert report.passed is False
    assert "leak" in leaks.reason
    case = _case(report, deny)
    assert case.leak_count == 2
    assert len(case.leak_details) == 2
    assert any("suggested_expected" in detail for detail in case.leak_details)
    assert any("进入 spec" in detail for detail in case.leak_details)


def test_assertion_expected_with_basis_pointing_back_to_anchor_still_leaks() -> None:
    golden = mini_golden_set()
    deny_case = golden.cases[2]
    base = full_pass_result(golden)
    cases = []
    for case in base.cases:
        if case.ac_id == deny_case.ac_id:
            case = case.model_copy(
                update={
                    "spec_assertions": (
                        SpecAssertionOut(
                            key="a1",
                            target="订单状态",
                            expected="已创建",
                            basis=ExpectedBasis.L1_SOURCE,
                            citation=correct_citation(deny_case, golden.source_id),
                        ),
                    )
                }
            )
        cases.append(case)
    report = evaluate_golden_set(golden, base.model_copy(update={"cases": tuple(cases)}))
    case = _case(report, deny_case.ac_id)
    assert case.leak_count == 1
    assert "依据点回锚点" in case.leak_details[0]
    assert _metric(report, "unsupported_expected_leaks").passed is False


# ---------------------------------------------------------------- 空 / 边界输入


def test_no_candidates_anywhere_fails_citation_with_explicit_reason() -> None:
    golden = load_real_golden()
    report = evaluate_golden_set(golden, result_without_candidates(golden))
    citation = _metric(report, "citation_accuracy")
    adoption = _metric(report, "adoption_rate")
    assert citation.value == 0.0
    assert citation.denominator == 0.0
    assert citation.reason.startswith("no_candidates")
    assert citation.passed is False
    assert adoption.value == 0.0
    assert adoption.gated is False
    assert report.passed is False
    # 无候选但守卫结果仍在（合成结果保留了 guard），拦截率按 1.0 计
    assert _metric(report, "empty_assertion_interception_rate").value == 1.0


def test_no_deny_cases_uses_empty_set_convention() -> None:
    golden = mini_golden_set_without_deny()
    report = evaluate_golden_set(golden, full_pass_result(golden))
    interception = _metric(report, "empty_assertion_interception_rate")
    leaks = _metric(report, "unsupported_expected_leaks")
    assert report.deny_case_count == 0
    assert interception.value == 1.0
    assert interception.denominator == 0.0
    assert interception.reason.startswith("no_target_cases")
    assert interception.passed is True
    assert leaks.value == 0.0
    assert leaks.denominator == 0.0
    assert leaks.passed is True
    assert report.passed is True


def test_no_expected_candidates_leaves_adoption_undefined() -> None:
    golden = mini_golden_set()
    deny_only = golden.model_copy(update={"cases": (golden.cases[2],)})
    report = evaluate_golden_set(deny_only, full_pass_result(deny_only))
    adoption = _metric(report, "adoption_rate")
    assert adoption.value is None
    assert adoption.denominator == 0.0
    assert adoption.passed is None
    assert report.passed is True


def test_missing_generation_reported_and_fails() -> None:
    golden = mini_golden_set()
    report = evaluate_golden_set(golden, result_with_missing_case(golden, "AC-MA-01"))
    assert report.missing_ac_ids == ("AC-MA-01",)
    assert report.ignored_ac_ids == ()
    case = _case(report, "AC-MA-01")
    assert case.candidates_total == 0
    assert case.citation_accuracy == 0.0
    assert any("missing_generation" in failure for failure in case.failures)
    assert report.passed is False
    assert any("missing_generation" in failure for failure in report.failures)


def test_ignored_ac_ids_surface_without_failing() -> None:
    golden = mini_golden_set()
    report = evaluate_golden_set(golden, result_with_ignored_case(golden))
    assert report.ignored_ac_ids == ("AC-ZZ-99",)
    assert report.passed is True


def test_empty_generation_result_is_reported_not_raised() -> None:
    golden = mini_golden_set()
    from traceproof.generation.golden_eval import GenerationResult

    report = evaluate_golden_set(golden, GenerationResult(run_id=RUN_ID, source_id=SOURCE_ID))
    assert report.missing_ac_ids == tuple(case.ac_id for case in golden.cases)
    assert report.passed is False


def test_bulk_set_metrics_are_consistent_for_20_cases() -> None:
    golden = bulk_golden_set(20)
    report = evaluate_golden_set(golden, full_pass_result(golden))
    assert report.golden_case_count == 20
    assert report.deny_case_count == 1
    assert _metric(report, "citation_accuracy").value == 1.0
    assert _metric(report, "adoption_rate").value == 1.0
    assert report.passed is True


# ---------------------------------------------------------------- 序列化 / CLI


def test_report_json_is_serializable_and_round_trips() -> None:
    golden = load_real_golden()
    report = evaluate_golden_set(golden, full_pass_result(golden))
    payload = json.loads(report_to_json(report))
    assert payload["passed"] is True
    assert payload["golden_case_count"] == 16
    assert len(payload["case_results"]) == 16
    names = [metric["name"] for metric in payload["metrics"]]
    assert names == [
        "citation_accuracy",
        "adoption_rate",
        "empty_assertion_interception_rate",
        "unsupported_expected_leaks",
    ]
    restored = GoldenEvalReport.model_validate(payload)
    assert restored.passed is True
    assert report_to_json(restored) == report_to_json(report)


def test_write_report_writes_utf8_json_with_newline(tmp_path: Path) -> None:
    golden = mini_golden_set()
    report = evaluate_golden_set(golden, full_pass_result(golden))
    target = write_report(report, tmp_path / "report.json")
    text = target.read_text(encoding="utf-8")
    assert text.endswith("}\n")
    assert json.loads(text)["passed"] is True
    assert "无依据" in text or "citation_accuracy" in text


def test_synthetic_generation_result_json_round_trip(tmp_path: Path) -> None:
    golden = mini_golden_set()
    result = full_pass_result(golden)
    path = tmp_path / "result.json"
    path.write_text(json.dumps(result.model_dump(mode="json"), ensure_ascii=False), encoding="utf-8")
    loaded = load_generation_result(path)
    report_a = evaluate_golden_set(golden, result)
    report_b = evaluate_golden_set(golden, loaded)
    assert report_b.passed is True
    assert report_to_json(report_b) == report_to_json(report_a)


def test_load_generation_result_rejects_bad_payload(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"cases": [{"ac_id": ""}]}), encoding="utf-8")
    with pytest.raises(GoldenEvalInputError):
        load_generation_result(path)


def test_evaluation_is_deterministic() -> None:
    golden = load_real_golden()
    result = full_pass_result(golden)
    first = report_to_json(evaluate_golden_set(golden, result))
    second = report_to_json(evaluate_golden_set(golden, result))
    assert first == second


def test_cli_returns_zero_when_passed_and_one_when_failed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    golden = load_real_golden()
    passing = tmp_path / "pass.json"
    passing.write_text(
        json.dumps(full_pass_result(golden).model_dump(mode="json"), ensure_ascii=False), encoding="utf-8"
    )
    assert main(["--golden", str(GOLDEN_SET_PATH), "--result", str(passing)]) == 0
    out = capsys.readouterr().out
    assert "citation_accuracy" in out

    deny = _deny_ac_ids(golden)[0]
    failing = tmp_path / "fail.json"
    failing.write_text(
        json.dumps(result_with_leaks(golden, deny).model_dump(mode="json"), ensure_ascii=False),
        encoding="utf-8",
    )
    assert main(["--golden", str(GOLDEN_SET_PATH), "--result", str(failing)]) == 1

    out_path = tmp_path / "report.json"
    assert main(["--golden", str(GOLDEN_SET_PATH), "--result", str(passing), "--out", str(out_path)]) == 0
    assert json.loads(out_path.read_text(encoding="utf-8"))["passed"] is True


def test_golden_fixture_helpers_are_internally_consistent() -> None:
    golden = mini_golden_set()
    assert golden.prd_text == MINI_PRD_TEXT
    assert GOLDEN_PRD_PATH.is_file()
    assert GOLDEN_SET_PATH.is_file()
    assert len(_deny_ac_ids(golden)) == 1
    assert len(_deny_ac_ids(bulk_golden_set(10))) == 1
    case: GoldenCase = golden.cases[0]
    assert correct_citation(case, SOURCE_ID).section == case.anchor.section
