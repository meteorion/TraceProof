"""`Verdict` 契约（I5 / I6）：恰 5 态、不可变、缺失证据不得 pass、flaky 仅独立标签。"""

from __future__ import annotations

from pydantic import Field, model_validator

from traceproof.core.contracts.base import (
    CaseId,
    CaseVersion,
    ContractModel,
    EvidencePackId,
    ManifestId,
    RunId,
    Sha256,
    UtcDatetime,
    VerdictId,
)
from traceproof.core.contracts.enums import VerdictLabel, VerdictOutcome


class Verdict(ContractModel):
    """一次 attempt 的判定结果（不可变；改判 = 追加新 Verdict，确认 = 追加 human_confirmation）。"""

    id: VerdictId
    run_id: RunId
    manifest_id: ManifestId = Field(description="判定只引用运行清单（I3），不读当前最新版本")
    case_id: CaseId
    case_version: CaseVersion
    attempt: int = Field(ge=1, le=20)
    outcome: VerdictOutcome
    evidence_pack_id: EvidencePackId
    evidence_hash: Sha256 = Field(description="证据包清单 sha256，判定与证据绑定")
    evidence_completeness: float = Field(ge=0.0, le=1.0)
    labels: tuple[VerdictLabel, ...] = Field(default=(), description="独立标签（如 flaky），与 outcome 正交")
    reason_codes: tuple[str, ...] = Field(
        default=(), description="机器可读原因，如 assertion_mismatch / expected_missing / evidence_missing"
    )
    summary: str | None = Field(default=None, max_length=2000)
    engine_version: str = Field(default="verifier.v0", min_length=1, max_length=80)
    computed_at: UtcDatetime

    @model_validator(mode="after")
    def _invariants(self) -> Verdict:
        if len(set(self.labels)) != len(self.labels):
            raise ValueError("labels 不得重复")
        if len(set(self.reason_codes)) != len(self.reason_codes):
            raise ValueError("reason_codes 不得重复")
        if self.outcome is VerdictOutcome.PASS and self.evidence_completeness < 1.0:
            raise ValueError("证据不完整（completeness < 1）时不得判定 pass（I5），应判 cannot_verify")
        if self.outcome is VerdictOutcome.PASS and "evidence_missing" in self.reason_codes:
            raise ValueError("reason_codes 含 evidence_missing 时不得判定 pass（I5）")
        return self
