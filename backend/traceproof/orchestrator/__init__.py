"""阶段编排、内嵌 worker、租约恢复（MS1）。

- `planner`：按任务类型生成阶段模板与确认去向；
- `store`：SQLite 编排存储（任务 / 阶段 / 人工待办 / 事件 / 审计 / 租约 / 提交）；
- `worker`：内嵌 asyncio worker；
- `executor`：阶段执行器协议 + MS1 假执行器；
- `errors`：编排层异常（API 层映射为统一错误信封）。
"""

from __future__ import annotations

from traceproof.orchestrator.errors import (
    InvalidInputError,
    InvalidStateError,
    LeaseLostError,
    NotFoundError,
    OrchestrationError,
)
from traceproof.orchestrator.store import (
    ClaimedStage,
    CommitOutcome,
    CreateTaskResult,
    OrchestrationStore,
    open_store,
    summarize_runs,
)

__all__ = [
    "ClaimedStage",
    "CommitOutcome",
    "CreateTaskResult",
    "InvalidInputError",
    "InvalidStateError",
    "LeaseLostError",
    "NotFoundError",
    "OrchestrationError",
    "OrchestrationStore",
    "open_store",
    "summarize_runs",
]
