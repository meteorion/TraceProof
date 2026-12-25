"""`EvidencePack` 契约（I5）：内容寻址、不可变；缺证 / 截断必须 completeness < 1。

- 每项证据以 sha256 内容寻址（`data/evidence/<sha256>`）；
- `missing_required` 记录缺失的必需证据标签，`truncated=True` 表示响应体被 256KB 上限截断；
- 只要存在缺项或截断，`completeness` 必须严格小于 1，Verdict 据此禁止判 pass。
"""

from __future__ import annotations

from pydantic import Field, model_validator

from traceproof.core.contracts.base import (
    CaseId,
    CaseVersion,
    ContractModel,
    EvidencePackId,
    RunId,
    Sha256,
    UtcDatetime,
)
from traceproof.core.contracts.enums import EvidenceKind

EVIDENCE_KEY_PATTERN = r"^e\d+$"
STEP_KEY_PATTERN = r"^s\d+$"


class EvidenceItem(ContractModel):
    """单条证据（文件内容寻址，重命名 / 脱敏后重新计算 sha256）。"""

    key: str = Field(pattern=EVIDENCE_KEY_PATTERN, description="证据键，如 e1")
    kind: EvidenceKind
    sha256: Sha256
    size_bytes: int = Field(ge=0)
    content_type: str = Field(min_length=1, max_length=120, description="如 image/png / application/json")
    required: bool = True
    truncated: bool = Field(default=False, description="响应体是否因上限被截断（截断即标缺项）")
    redacted: bool = Field(default=False, description="是否经过脱敏")
    step_key: str | None = Field(default=None, pattern=STEP_KEY_PATTERN)
    label: str | None = Field(
        default=None, max_length=200, description="如 结算页截图 / POST /api/orders 响应"
    )


class EvidencePack(ContractModel):
    """一次 attempt 的证据包清单。"""

    id: EvidencePackId
    run_id: RunId | None = None
    case_id: CaseId
    case_version: CaseVersion
    attempt: int = Field(ge=1, le=20)
    items: tuple[EvidenceItem, ...] = ()
    missing_required: tuple[str, ...] = Field(
        default=(), description="缺失的必需证据标签（如 支付回调响应体）"
    )
    completeness: float = Field(ge=0.0, le=1.0, description="必需证据完整度；<1 时 Verdict 不得 pass")
    captured_at: UtcDatetime

    @model_validator(mode="after")
    def _completeness(self) -> EvidencePack:
        keys = [item.key for item in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("证据项 key 不得重复")
        if len(set(self.missing_required)) != len(self.missing_required):
            raise ValueError("missing_required 不得重复")
        truncated = [item.key for item in self.items if item.truncated]
        complete = self.completeness >= 1.0
        if complete:
            if not self.items:
                raise ValueError("completeness=1 时至少要有 1 项证据")
            if self.missing_required:
                raise ValueError("存在缺失证据时 completeness 必须 < 1（I5）")
            if truncated:
                raise ValueError(f"存在截断证据（{', '.join(truncated)}）时 completeness 必须 < 1（I5）")
        elif not self.missing_required and not truncated:
            raise ValueError(
                "completeness < 1 时必须说明缺项：填写 missing_required 或标记 truncated 证据（I5）"
            )
        return self
