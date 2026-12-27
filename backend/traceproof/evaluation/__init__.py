"""MS5 评测（G5-3 / G5-4）：种子缺陷基准、指标与评测运行读写。"""

from traceproof.evaluation.benchmark import (
    BENCHMARK_NAME,
    DETECTION_CASES,
    METRIC_NAMES,
    run_benchmark,
)
from traceproof.evaluation.service import (
    create_eval_run,
    eval_model_info,
    get_eval_run,
    list_eval_runs,
)

__all__ = [
    "BENCHMARK_NAME",
    "DETECTION_CASES",
    "METRIC_NAMES",
    "create_eval_run",
    "eval_model_info",
    "get_eval_run",
    "list_eval_runs",
    "run_benchmark",
]
