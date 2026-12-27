"""按任务类型生成阶段模板与确认去向（MS1，对齐 `docs/design/architecture.md` 附录 E §4）。

Phase 0 只启用 `generate` / `regression` / `eval`；其它任务类型创建时直接拒绝。
阶段的人工节点用 `human_kind` 标记：worker 遇到这类阶段会创建 `HumanTask` 并让任务停在
`waiting_human`，人工 resolve 后继续后续阶段。
"""

from __future__ import annotations

from dataclasses import dataclass

from traceproof.core.contracts.enums import (
    PHASE0_TASK_TYPES,
    HumanTaskKind,
    StageKind,
    TaskStatus,
    TaskType,
)


@dataclass(frozen=True)
class StageTemplate:
    key: str
    name: str
    kind: StageKind
    executor: str
    human_kind: HumanTaskKind | None = None
    human_options: tuple[str, ...] = ()

    @property
    def is_human(self) -> bool:
        return self.human_kind is not None


_GENERATE_STAGES: tuple[StageTemplate, ...] = (
    StageTemplate("intake", "输入解析 / AI 拆解 / 确认点", StageKind.AI, "ai"),
    StageTemplate("explore", "探索取证", StageKind.RUN, "explore"),
    StageTemplate("pre_review", "AI 预审", StageKind.AI, "ai"),
    StageTemplate(
        "review",
        "评审修订",
        StageKind.HUMAN,
        "human",
        human_kind=HumanTaskKind.REVIEW_SPEC,
        human_options=("approve", "reject"),
    ),
    StageTemplate("compile", "编译为 Playwright", StageKind.COMPILE, "compile"),
    StageTemplate("dry_run", "dry-run 校准", StageKind.RUN, "dry_run"),
    StageTemplate("commit", "入库", StageKind.CONTROL, "control"),
)

_REGRESSION_STAGES: tuple[StageTemplate, ...] = (
    StageTemplate("intake", "解析集合 + 生成运行清单", StageKind.CONTROL, "control"),
    StageTemplate("queue_run", "排队 / 调度", StageKind.CONTROL, "control"),
    StageTemplate("execute", "Playwright 执行", StageKind.RUN, "run"),
    StageTemplate("verify", "独立判定", StageKind.VERIFY, "verify"),
    StageTemplate("report", "报告与证据", StageKind.CONTROL, "report"),
    StageTemplate(
        "human_confirm",
        "人工确认",
        StageKind.HUMAN,
        "human",
        human_kind=HumanTaskKind.CONFIRM_VERDICT,
        human_options=("confirm", "reject"),
    ),
    StageTemplate("baseline", "基线（可选）", StageKind.CONTROL, "baseline"),
)

_EVAL_STAGES: tuple[StageTemplate, ...] = (
    StageTemplate("intake", "选择基准集 / 回放集", StageKind.CONTROL, "control"),
    StageTemplate("eval_run", "评测执行", StageKind.RUN, "eval"),
    StageTemplate("metrics", "指标对比", StageKind.CONTROL, "metrics"),
    StageTemplate(
        "review",
        "人工 review",
        StageKind.HUMAN,
        "human",
        human_kind=HumanTaskKind.EVAL_REVIEW,
        human_options=("accept", "reject"),
    ),
)

STAGE_TEMPLATES: dict[TaskType, tuple[StageTemplate, ...]] = {
    TaskType.GENERATE: _GENERATE_STAGES,
    TaskType.REGRESSION: _REGRESSION_STAGES,
    TaskType.EVAL: _EVAL_STAGES,
}

# 确认后按类型去向（编排 §3.3 规则 2）：生成 → waiting_human；回归 / 评测 → pending_execution
_CONFIRM_TARGET: dict[TaskType, TaskStatus] = {
    TaskType.GENERATE: TaskStatus.WAITING_HUMAN,
    TaskType.REGRESSION: TaskStatus.PENDING_EXECUTION,
    TaskType.EVAL: TaskStatus.PENDING_EXECUTION,
}


def ensure_supported(task_type: TaskType) -> None:
    if task_type not in PHASE0_TASK_TYPES:
        supported = ", ".join(sorted(item.value for item in PHASE0_TASK_TYPES))
        raise ValueError(f"Phase 0 仅支持任务类型：{supported}（收到 {task_type.value}）")


def stage_templates_for(task_type: TaskType) -> tuple[StageTemplate, ...]:
    ensure_supported(task_type)
    return STAGE_TEMPLATES[task_type]


def template_for(task_type: TaskType, stage_key: str) -> StageTemplate:
    for template in stage_templates_for(task_type):
        if template.key == stage_key:
            return template
    raise KeyError(f"任务类型 {task_type.value} 没有阶段 {stage_key}")


def confirmation_target(task_type: TaskType) -> TaskStatus:
    """创建确认后（draft 之后）的去向状态。"""
    ensure_supported(task_type)
    return _CONFIRM_TARGET[task_type]


def stage_human_kind(task: str, stage_key: str) -> HumanTaskKind | None:
    """按任务类型 + 阶段 key 取人工节点种类（阶段行里也存 executor='human' 可判断）。"""
    try:
        return template_for(TaskType(task), stage_key).human_kind
    except (KeyError, ValueError):
        return None


__all__ = [
    "STAGE_TEMPLATES",
    "StageTemplate",
    "confirmation_target",
    "ensure_supported",
    "stage_human_kind",
    "stage_templates_for",
    "template_for",
]
