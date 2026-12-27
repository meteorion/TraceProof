"""MS5 API 契约（G5-3 / G5-4）：基准评测 DTO 与评测运行 / 指标 / 模型版本只读信息。

这些模型是 `docs/contracts/ms5-api-contract.md` 的可执行对应物，供 T5-4（评测页）、
T5-5（基准与指标）和契约测试直接复用；不进入 `schema_export.SCHEMA_MODELS`
（v0 公共编排契约保持 13 项）。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from traceproof.core.contracts.base import ContractModel, UtcDatetime

EvalRunStatus = Literal["pending", "running", "completed", "failed", "blocked"]
EvalBenchmark = Literal["seed-demo"]
MetricUnit = Literal["ratio", "usd", "seconds", "count", "bool"]


class EvalMetric(ContractModel):
    """单次评测运行的一项指标；`ratio` 指标取值 0–1。"""

    name: str = Field(min_length=1, max_length=80)
    value: float
    unit: MetricUnit = "ratio"
    details: dict[str, Any] = Field(default_factory=dict)


class EvalModelInfo(ContractModel):
    """评测页展示的模型 / 版本 / 镜像 / 环境开关只读信息（不含任何密钥）。"""

    provider: str = Field(min_length=1, max_length=40)
    model: str = Field(min_length=1, max_length=120)
    model_version: str | None = Field(default=None, max_length=120)
    image: str = Field(min_length=1, max_length=200)
    image_digest: str | None = Field(default=None, max_length=128)
    runner_version: str | None = Field(default=None, max_length=80)
    allow_real_env: bool = False
    egress_allowlist: tuple[str, ...] = Field(default_factory=tuple)


class EvalRunSummary(ContractModel):
    """评测运行摘要（列表 / 详情共用字段）。"""

    id: str = Field(pattern=r"^EVAL-\d{6}-\d{3}$", description="如 EVAL-261227-001")
    benchmark: EvalBenchmark = "seed-demo"
    status: EvalRunStatus
    created_at: UtcDatetime
    started_at: UtcDatetime | None = None
    ended_at: UtcDatetime | None = None
    model_provider: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=120)
    model_version: str | None = Field(default=None, max_length=120)
    image_digest: str | None = Field(default=None, max_length=128)
    runner_version: str | None = Field(default=None, max_length=80)
    metrics: dict[str, float] = Field(default_factory=dict)
    error: dict[str, Any] | None = None


class EvalRunDetail(EvalRunSummary):
    """评测运行详情：列表指标 + 明细 metrics / 配置快照。"""

    metric_items: tuple[EvalMetric, ...] = Field(default_factory=tuple)
    config: dict[str, Any] = Field(default_factory=dict)


class EvalRunCreate(ContractModel):
    """`POST /api/evals` 请求体：启动一次种子缺陷基准评测。"""

    benchmark: EvalBenchmark = "seed-demo"
    repeat: int = Field(default=1, ge=1, le=5, description="同条件重复次数（V9 重复一致性）")


class EvalRunList(ContractModel):
    items: tuple[EvalRunSummary, ...] = Field(default_factory=tuple)
