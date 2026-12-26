"""`traceproof_runner`：薄 Runner 库（G2-1）。

独立于控制面（不依赖 FastAPI / SQLAlchemy / 契约模型），可被编译产物（pytest）或
控制面回归执行器调用，也提供 `python -m traceproof_runner` CLI。
"""

from traceproof_runner.case import (
    CaptureOptions,
    CaseAssertion,
    CaseDefinition,
    CaseLoadError,
    CaseStep,
    iter_case_files,
    load_case_data,
    load_case_file,
    parse_shard,
    shard_items,
)
from traceproof_runner.runner import (
    EVIDENCE_FILES,
    RUNNER_CONTRACT,
    RunnerOptions,
    StepFailure,
    resolve_capture,
    run_case,
    run_cases,
)

__all__ = [
    "EVIDENCE_FILES",
    "RUNNER_CONTRACT",
    "CaptureOptions",
    "CaseAssertion",
    "CaseDefinition",
    "CaseLoadError",
    "CaseStep",
    "RunnerOptions",
    "StepFailure",
    "iter_case_files",
    "load_case_data",
    "load_case_file",
    "parse_shard",
    "resolve_capture",
    "run_case",
    "run_cases",
    "shard_items",
]
