"""来源正文 → 锚点解析（T3-2 / G3-2，纯函数，无 IO）。

契约依据 `docs/contracts/ms3-api-contract.md` §1.2 与 `docs/plan/multi-agent-execution-plan.md` T3-2：

- 行号 1 起、闭区间；`quote` 是原文可回点片段（不改写、不合并不同块）；
- 章节标题（ATX：`#`…`######` 开头）：
  - `quote` = 整行原文（含 `#`），`line_start == line_end`；
  - `anchor_key` 取标题去掉 `#` 后的「短码」（首个空白分隔 token，如 `R2`；无短码时用整段标题），
    同来源内重复时追加 `-2` / `-3` 保证唯一；
  - `section` 取短码本身（对齐契约 §2 锚点示例 `{"anchor_key":"R2","section":"R2",...}`）。
- 列表项（`-` / `*` / `+` / `1.` 起首）：
  - `section` 取所在章节的**完整标题**（如 `R2 会员折扣结算`，对齐
    `backend/tests/fixtures/sample_candidates.json` 中 R1/R2/R3 的 citation）；
  - `anchor_key` 形如 `R2-1`（章节短码 + 该章节内的列表项序号）；无标题前缀时用 `DOC`；
  - `quote` 去掉列表标记，缩进续行并入同一锚点；行号覆盖首行到最后一个续行。
- 段落：连续非空、既非标题也非列表项的行合并为一个锚点，`anchor_key` 形如 `P-1`（全文序号）。
- `anchor_key` 列上限 80：超长标题截断后仍保持唯一。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from traceproof.core.contracts.base import sha256_hex

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
BULLET_RE = re.compile(r"^([-*+]|\d+[.)])\s+(.*)$")
_TRAILING_HASHES_RE = re.compile(r"\s+#+\s*$")
_INDENT_RE = re.compile(r"^[ \t]")

MAX_ANCHOR_KEY_LENGTH = 80
DOC_SECTION_CODE = "DOC"


@dataclass(frozen=True)
class ParsedAnchor:
    """与 `SourceAnchorOut` 兼容的锚点数据（行号 1 起闭区间）。"""

    anchor_key: str
    section: str | None
    line_start: int
    line_end: int
    quote: str


def parse_anchors(content: str) -> tuple[ParsedAnchor, ...]:
    """把来源正文切成锚点；空 / 纯空白正文返回空元组。"""
    if content is None or not content.strip():
        return ()

    lines = content.splitlines()
    anchors: list[ParsedAnchor] = []
    seen_keys: dict[str, int] = {}

    current_section: str | None = None  # 最近标题的完整文本（列表项 section 用它）
    current_code = DOC_SECTION_CODE  # 最近标题的短码
    item_index = 0
    paragraph_index = 0
    index = 0

    while index < len(lines):
        raw = lines[index]
        if not raw.strip():
            index += 1
            continue

        if _heading_text(raw) is not None:
            text = _heading_text(raw) or ""
            current_section = text
            current_code = _short_code(text) or DOC_SECTION_CODE
            item_index = 0
            anchors.append(
                ParsedAnchor(
                    anchor_key=_unique_key(_clip_key(current_code), seen_keys),
                    section=current_code,
                    line_start=index + 1,
                    line_end=index + 1,
                    quote=raw.strip(),
                )
            )
            index += 1
            continue

        bullet = BULLET_RE.match(raw)
        if bullet is not None:
            item_index += 1
            block_start = index
            quote_lines = [bullet.group(2).strip()]
            index += 1
            while index < len(lines) and lines[index].strip() and _INDENT_RE.match(lines[index]):
                quote_lines.append(lines[index].strip())
                index += 1
            if current_section is None:
                current_section = DOC_SECTION_CODE
            base = f"{current_code}-{item_index}"
            anchors.append(
                ParsedAnchor(
                    anchor_key=_unique_key(_clip_key(base), seen_keys),
                    section=current_section,
                    line_start=block_start + 1,
                    line_end=index,
                    quote="\n".join(quote_lines),
                )
            )
            continue

        paragraph_index += 1
        block_start = index
        quote_lines = []
        while index < len(lines):
            candidate_line = lines[index]
            if not candidate_line.strip():
                break
            if _heading_text(candidate_line) is not None or BULLET_RE.match(candidate_line) is not None:
                break
            quote_lines.append(candidate_line.strip())
            index += 1
        anchors.append(
            ParsedAnchor(
                anchor_key=_unique_key(_clip_key(f"P-{paragraph_index}"), seen_keys),
                section=current_section,
                line_start=block_start + 1,
                line_end=index,
                quote="\n".join(quote_lines),
            )
        )

    return tuple(anchors)


def source_content_hash(content: str) -> str:
    """来源正文哈希：sha256(UTF-8)。"""
    return sha256_hex(content)


def _heading_text(line: str) -> str | None:
    """返回 ATX 标题去掉 `#` 与结尾 `#` 后的文本；非标题返回 `None`。"""
    match = HEADING_RE.match(line.lstrip())
    if match is None:
        return None
    return _TRAILING_HASHES_RE.sub("", match.group(2)).strip()


def _short_code(text: str) -> str:
    """标题短码：首个空白分隔 token（`R1 登录` → `R1`；`R1` → `R1`）。"""
    parts = text.split()
    return parts[0] if parts else ""


def _clip_key(key: str) -> str:
    if len(key) <= MAX_ANCHOR_KEY_LENGTH:
        return key
    return key[:MAX_ANCHOR_KEY_LENGTH].rstrip()


def _unique_key(base: str, seen: dict[str, int]) -> str:
    candidate = base or DOC_SECTION_CODE
    count = seen.get(candidate, 0)
    if count == 0:
        seen[candidate] = 1
        return candidate
    while True:
        count += 1
        suffixed = _clip_key(f"{base}-{count}")
        if seen.get(suffixed, 0) == 0:
            seen[candidate] = count
            seen[suffixed] = 1
            return suffixed


__all__ = ["MAX_ANCHOR_KEY_LENGTH", "ParsedAnchor", "parse_anchors", "source_content_hash"]
