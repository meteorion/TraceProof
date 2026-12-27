"""探索发现的模型辅助候选草稿（G3-5 薄版，T3-3 独占新文件）。

只做三件事，不碰 `gateway/contracts.py` 及其他 T3-1 文件：

1. `ExploreCandidateDraft` / `ExploreCandidateOutput`：结构化输出 schema
   —— **没有** `suggested_expected` / `citation` 字段，结构上杜绝“编造 expected”；
2. `build_explore_messages()`：把探索证据压成一次 `ModelGateway.complete` 的消息；
3. `generate_drafts()`：一次网关调用并返回已校验草稿；预算触顶 / 结构化失败原样抛给编排层
   （`BudgetExceeded` 不重试、不吞，见 `docs/contracts/ms3-api-contract.md` §6.2）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import Field

from traceproof.config import BudgetConfig
from traceproof.core.contracts.base import ContractModel
from traceproof.core.contracts.ms3 import CandidateStep, ModelMessage
from traceproof.gateway.contracts import ModelGateway

PROMPT_CHAR_BUDGET = 8000

SYSTEM_PROMPT = (
    "你是 TraceProof 的测试分析师。仅依据给出的浏览器探索证据，产出一组可复核的 L3 候选用例。"
    "硬性规则："
    "1) 只输出 schema 要求的字段，不要编造 expected / 断言值（schema 里没有该字段）；"
    "2) scenario_type 固定为 normal，不得宣称覆盖边界 / 异常场景；"
    "3) 步骤必须来自证据里出现过的动作与 URL，无法对应就不要输出该候选；"
    "4) 候选只是建议，等待人工确认，不得声称已采用。"
)


class ExploreCandidateDraft(ContractModel):
    """一条模型辅助草稿：标题 / 前置 / 步骤 / 数据 / 备注（无 expected、无 citation）。"""

    title: str = Field(min_length=1, max_length=200)
    preconditions: tuple[str, ...] = ()
    steps: tuple[CandidateStep, ...] = Field(min_length=1)
    data: dict[str, Any] = Field(default_factory=dict)
    notes: str = Field(default="", max_length=500)


class ExploreCandidateOutput(ContractModel):
    """`ModelGateway.complete` 的结构化输出：候选草稿列表（可为空）。"""

    candidates: tuple[ExploreCandidateDraft, ...] = ()


def _clip(value: str, limit: int) -> str:
    text = value or ""
    return text if len(text) <= limit else text[:limit]


def build_explore_messages(
    *,
    goal: str,
    target_url: str,
    status: str = "ok",
    reason: str | None = None,
    steps: Sequence[Mapping[str, Any]] = (),
    visited_urls: Sequence[str] = (),
    final_result: str | None = None,
    console_errors: Sequence[str] = (),
) -> tuple[ModelMessage, ...]:
    """构建 system + user 两条消息；正文按 `PROMPT_CHAR_BUDGET` 截断，控制 token 规模。"""

    lines = [
        f"探索任务：{_clip(goal, 500)}",
        f"入口 URL：{_clip(target_url, 500)}",
        f"探索状态：{status}" + (f"（{_clip(reason, 300)}）" if reason else ""),
        "步骤证据：",
    ]
    if steps:
        for item in steps:
            lines.append(
                "  - #{index} [{step_status}] {action} -> {url}".format(
                    index=item.get("index", "?"),
                    step_status=item.get("status", "?"),
                    action=_clip(str(item.get("action", "")), 200),
                    url=_clip(str(item.get("url") or "(无 URL)"), 300),
                )
            )
    else:
        lines.append("  （无步骤证据）")
    if visited_urls:
        lines.append("访问过的 URL：")
        lines.extend(f"  - {_clip(url, 300)}" for url in list(visited_urls)[:30])
    if console_errors:
        lines.append("控制台错误（截断）：")
        lines.extend(f"  - {_clip(text, 300)}" for text in list(console_errors)[:20])
    if final_result:
        lines.append(f"探索结论：{_clip(final_result, 800)}")
    lines.append("请按 schema 输出候选草稿；没有可靠证据时输出空列表。")
    body = _clip("\n".join(lines), PROMPT_CHAR_BUDGET)

    return (
        ModelMessage(role="system", content=SYSTEM_PROMPT),
        ModelMessage(role="user", content=body),
    )


async def generate_drafts(
    gateway: ModelGateway,
    *,
    task_id: str,
    messages: Sequence[ModelMessage],
    budget: BudgetConfig | None = None,
) -> tuple[ExploreCandidateDraft, ...]:
    """一次 `ModelGateway.complete`（重试 / 预算 / 记账由网关实现负责）；异常原样上抛。"""
    output = await gateway.complete(task_id, ExploreCandidateOutput, tuple(messages), budget)
    return output.candidates


__all__ = [
    "ExploreCandidateDraft",
    "ExploreCandidateOutput",
    "PROMPT_CHAR_BUDGET",
    "SYSTEM_PROMPT",
    "build_explore_messages",
    "generate_drafts",
]
