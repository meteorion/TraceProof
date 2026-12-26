"""PRD-142 原文锚点与契约样例引用的一致性测试（G0-5）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
PRD_PATH = REPO_ROOT / "examples" / "prd" / "settlement.md"
SAMPLE_PATH = REPO_ROOT / "examples" / "contracts" / "case-spec.json"


def _citations(node: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if {"source_id", "line_start", "line_end", "quote"} <= node.keys():
            found.append(node)
        for value in node.values():
            found.extend(_citations(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_citations(value))
    return found


def test_prd_has_expected_id_and_acceptance_criteria() -> None:
    text = PRD_PATH.read_text(encoding="utf-8")
    assert "PRD-142" in text
    for marker in ("**AC-1", "**AC-2", "**AC-3", "**AC-4"):
        assert marker in text, f"示例 PRD 缺少 {marker}"
    assert "### 3.3 展示与文案" in text
    assert "### 3.4 幂等与防重" in text


def test_case_spec_citations_match_prd_lines() -> None:
    prd_lines = PRD_PATH.read_text(encoding="utf-8").splitlines()
    sample = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    citations = _citations(sample)
    assert citations, "case-spec.json 里没有可校验的 Citation"

    for citation in citations:
        assert citation["source_id"] == "PRD-142"
        start = int(citation["line_start"])
        end = int(citation["line_end"])
        assert 1 <= start <= end <= len(prd_lines)
        window = "\n".join(prd_lines[start - 1 : end])
        assert citation["quote"] in window, f"第 {start}–{end} 行找不到引用原文: {citation['quote']!r}"


def test_ac3_anchor_lines_are_exactly_the_quoted_lines() -> None:
    lines = PRD_PATH.read_text(encoding="utf-8").splitlines()
    sample = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    origin_quote = sample["origin"]["citation"]["quote"]
    a1_quote = sample["assertions"][0]["citation"]["quote"]
    a3_quote = sample["assertions"][2]["citation"]["quote"]

    assert lines[41] == origin_quote
    assert lines[42] == a1_quote
    assert lines[43] == a3_quote
    assert "¥169.20" in a1_quote
    assert lines[40] == "**AC-3 优惠叠加计算（J1 结算主路径）**"
