"""G3-8 黄金集数据校验测试：字段 / 数量 / 锚点自洽 / 覆盖率 / 边界。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from tests.golden.golden_fixtures import (
    GOLDEN_PRD_PATH,
    GOLDEN_SET_PATH,
    MINI_PRD_TEXT,
    SOURCE_ID,
    bulk_golden_set,
    mini_golden_set,
)
from traceproof.core.contracts.enums import ExpectedBasis
from traceproof.generation.golden_eval import (
    GOLDEN_SET_MAX_CASES,
    GOLDEN_SET_MIN_CASES,
    GoldenEvalInputError,
    GoldenExpectedCandidate,
    GoldenSet,
    load_golden_set,
    validate_golden_set,
)


def _nearest_heading(lines: list[str], line_start: int, prefix: str) -> str | None:
    for index in range(line_start - 2, -1, -1):
        line = lines[index].strip()
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    return None


def test_real_golden_set_file_exists_in_repo() -> None:
    assert GOLDEN_SET_PATH.is_file(), f"缺少黄金集文件：{GOLDEN_SET_PATH}"
    assert GOLDEN_PRD_PATH.is_file(), f"缺少黄金集 PRD：{GOLDEN_PRD_PATH}"


def test_real_golden_set_loads_and_validates_clean() -> None:
    golden = load_golden_set(GOLDEN_SET_PATH)
    assert golden.version == "g3-8-v1"
    assert golden.source_id == "SRC-GOLDEN-01"
    assert len(golden.cases) == 16
    assert GOLDEN_SET_MIN_CASES <= len(golden.cases) <= GOLDEN_SET_MAX_CASES
    assert validate_golden_set(golden) == ()


def test_real_golden_set_prd_text_matches_prd_file() -> None:
    golden = load_golden_set(GOLDEN_SET_PATH)
    file_text = GOLDEN_PRD_PATH.read_text(encoding="utf-8").rstrip("\n")
    assert golden.prd_text == file_text
    assert len(golden.prd_text.split("\n")) == 61


def test_real_golden_set_ids_unique_and_coverage() -> None:
    golden = load_golden_set(GOLDEN_SET_PATH)
    assert len({case.id for case in golden.cases}) == len(golden.cases)
    assert len({case.ac_id for case in golden.cases}) == len(golden.cases)
    modules = {case.module for case in golden.cases}
    journeys = {case.journey for case in golden.cases}
    deny_cases = [case for case in golden.cases if case.deny_unsupported_expected]
    assert 2 <= len(modules) <= 3, f"业务模块数应在 2–3，实际 {len(modules)}"
    assert len(journeys) >= 2, f"业务旅程数应 ≥2，实际 {len(journeys)}"
    assert len(deny_cases) >= 1, "至少要有 1 条无依据样本"
    assert any(not case.deny_unsupported_expected for case in golden.cases)
    for case in golden.cases:
        if case.deny_unsupported_expected:
            assert case.expected_candidates == (), f"{case.id} 无依据样本不得有预期候选"
            assert case.expected_basis is None


def test_real_golden_set_anchors_are_self_consistent() -> None:
    golden = load_golden_set(GOLDEN_SET_PATH)
    lines = golden.prd_text.split("\n")
    for case in golden.cases:
        anchor = case.anchor
        assert "\n".join(lines[anchor.line_start - 1 : anchor.line_end]) == anchor.quote, case.id
        assert anchor.quote.startswith("- AC："), case.id
        assert anchor.quote.split("AC：", 1)[1].strip() == case.ac_text, case.id
        assert _nearest_heading(lines, anchor.line_start, "### ") == anchor.section, case.id
        assert _nearest_heading(lines, anchor.line_start, "## ") == case.source_section, case.id
        assert case.module == case.source_section, case.id
        for expected in case.expected_candidates:
            if expected.expected_basis is ExpectedBasis.L1_SOURCE:
                hint = expected.expected_value_hint or ""
                assert hint in anchor.quote, f"{case.id}/{expected.key}: hint 必须在锚点原文中"


def test_case_count_boundaries_10_and_20_pass() -> None:
    assert validate_golden_set(bulk_golden_set(10)) == ()
    assert validate_golden_set(bulk_golden_set(20)) == ()


def test_case_count_boundaries_9_and_21_rejected() -> None:
    for count in (9, 21):
        problems = validate_golden_set(bulk_golden_set(count))
        assert any("case_count" in problem for problem in problems), f"count={count}: {problems}"


def test_duplicate_ids_rejected_by_model() -> None:
    golden = mini_golden_set()
    case = golden.cases[0]
    with pytest.raises(ValidationError, match="id 不得重复"):
        GoldenSet(
            version="dup", project_id="demo", source_id=SOURCE_ID, prd_text=MINI_PRD_TEXT, cases=(case, case)
        )
    other = case.model_copy(update={"id": "GC-099"})
    with pytest.raises(ValidationError, match="ac_id 不得重复"):
        GoldenSet(
            version="dup", project_id="demo", source_id=SOURCE_ID, prd_text=MINI_PRD_TEXT, cases=(case, other)
        )


def test_anchor_quote_mismatch_detected() -> None:
    base = mini_golden_set()
    case = base.cases[0].model_copy(
        update={"anchor": base.cases[0].anchor.model_copy(update={"quote": "- AC：被篡改的原文。"})}
    )
    problems = validate_golden_set(base.model_copy(update={"cases": (case, *base.cases[1:])}))
    assert any("anchor.quote" in problem for problem in problems), problems


def test_anchor_section_and_module_mismatch_detected() -> None:
    base = mini_golden_set()
    case = base.cases[0].model_copy(
        update={"anchor": base.cases[0].anchor.model_copy(update={"section": "不存在的标题"})}
    )
    problems = validate_golden_set(base.model_copy(update={"cases": (case, *base.cases[1:])}))
    assert any("anchor.section" in problem for problem in problems), problems

    case = base.cases[0].model_copy(update={"source_section": "MB 结算"})
    problems = validate_golden_set(base.model_copy(update={"cases": (case, *base.cases[1:])}))
    assert any("source_section" in problem for problem in problems), problems
    assert any("module 必须与 source_section 一致" in problem for problem in problems), problems


def test_ac_text_mismatch_detected() -> None:
    base = mini_golden_set()
    case = base.cases[0].model_copy(update={"ac_text": "与原文不对齐的 AC。"})
    problems = validate_golden_set(base.model_copy(update={"cases": (case, *base.cases[1:])}))
    assert any("ac_text 与 quote" in problem for problem in problems), problems


def test_l1_source_hint_must_exist_in_anchor_quote() -> None:
    base = mini_golden_set()
    case = base.cases[0]
    bad_candidate = case.expected_candidates[0].model_copy(update={"expected_value_hint": "原文根本没有的值"})
    bad_case = case.model_copy(update={"expected_candidates": (bad_candidate,)})
    problems = validate_golden_set(base.model_copy(update={"cases": (bad_case, *base.cases[1:])}))
    assert any("expected_value_hint" in problem for problem in problems), problems


def test_l1_source_candidate_requires_hint() -> None:
    base = mini_golden_set()
    case = base.cases[0]
    no_hint = case.expected_candidates[0].model_copy(update={"expected_value_hint": None})
    bad_case = case.model_copy(update={"expected_candidates": (no_hint,)})
    problems = validate_golden_set(base.model_copy(update={"cases": (bad_case, *base.cases[1:])}))
    assert any("必须带 expected_value_hint" in problem for problem in problems), problems


def test_deny_sample_policy_problems() -> None:
    base = mini_golden_set()
    deny_case = base.cases[2]
    with_basis = deny_case.model_copy(update={"expected_basis": ExpectedBasis.L1_SOURCE})
    problems = validate_golden_set(base.model_copy(update={"cases": (*base.cases[:2], with_basis)}))
    assert any("expected_basis 必须为 null" in problem for problem in problems), problems

    with_candidate = deny_case.model_copy(
        update={"expected_candidates": (GoldenExpectedCandidate(key="c1", title="无依据候选"),)}
    )
    problems = validate_golden_set(base.model_copy(update={"cases": (*base.cases[:2], with_candidate)}))
    assert any("不得声明预期候选" in problem for problem in problems), problems


def test_coverage_problems_for_single_module_and_no_deny() -> None:
    base = mini_golden_set()
    single_module = base.model_copy(update={"cases": (base.cases[0],)})
    problems = validate_golden_set(single_module)
    assert any("业务模块数" in problem for problem in problems), problems

    base_without_deny = base.model_copy(update={"cases": base.cases[:2]})
    problems = validate_golden_set(base_without_deny)
    assert any("至少要有 1 条无依据样本" in problem for problem in problems), problems


def test_load_golden_set_rejects_bad_count_file(tmp_path: Path) -> None:
    golden = bulk_golden_set(9)
    path = tmp_path / "bad_count.json"
    path.write_text(json.dumps(golden.model_dump(mode="json"), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(GoldenEvalInputError, match="case_count"):
        load_golden_set(path)
    loaded = load_golden_set(path, validate=False)
    assert len(loaded.cases) == 9


def test_load_golden_set_rejects_schema_violation(tmp_path: Path) -> None:
    golden = bulk_golden_set(10)
    raw = json.loads(json.dumps(golden.model_dump(mode="json"), ensure_ascii=False))
    raw["cases"][0]["ac_id"] = "NOT-AN-AC"
    path = tmp_path / "bad_schema.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(GoldenEvalInputError, match="ac_id"):
        load_golden_set(path)


def test_load_golden_set_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_golden_set(tmp_path / "missing.json")
