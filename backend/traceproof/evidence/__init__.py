"""network.capture 解析、Evidence Pack、断言、Verdict、报告（MS2 / G2-2 ~ G2-4）。"""

from traceproof.evidence.assertions import (
    COMPARATORS,
    compare_values,
    evaluate_assertion_record,
    evaluate_assertions,
)
from traceproof.evidence.capture import (
    KIND_LABELS,
    REQUIRED_KINDS,
    sanitize_console_entries,
    sanitize_network_entries,
)
from traceproof.evidence.store import (
    BuiltEvidence,
    EvidenceBuildError,
    EvidenceStore,
)
from traceproof.evidence.verdict import (
    VERIFIER_ENGINE_VERSION,
    VerdictDecision,
    compute_verdict,
    decide_verdict,
    evaluate_and_judge,
)

__all__ = [
    "COMPARATORS",
    "KIND_LABELS",
    "REQUIRED_KINDS",
    "VERIFIER_ENGINE_VERSION",
    "BuiltEvidence",
    "EvidenceBuildError",
    "EvidenceStore",
    "VerdictDecision",
    "compare_values",
    "compute_verdict",
    "decide_verdict",
    "evaluate_and_judge",
    "evaluate_assertion_record",
    "evaluate_assertions",
    "sanitize_console_entries",
    "sanitize_network_entries",
]
