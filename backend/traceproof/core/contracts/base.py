"""契约 v0 公共基座：严格模型、ID / 哈希 / UTC 时间类型、引用锚点与统一错误信封。"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from traceproof.core.contracts.enums import SourceType

CONTRACT_VERSION = "v0"

SHA256_PATTERN = r"^[0-9a-f]{64}$"
Sha256 = Annotated[
    str,
    Field(pattern=SHA256_PATTERN, description="小写十六进制 sha256（64 位）"),
]

CaseVersion = Annotated[int, Field(ge=1, le=9999, description="用例版本（v1 起，只增不改）")]
CasePriority = Annotated[str, Field(pattern=r"^P[0-3]$", description="优先级 P0–P3")]


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("时间必须带时区（UTC，如 2026-12-26T00:00:00Z）")
    if value.utcoffset() != timedelta(0):
        raise ValueError("时间必须是 UTC（偏移 +00:00）")
    return value.astimezone(UTC)


UtcDatetime = Annotated[
    datetime,
    AfterValidator(_require_utc),
    Field(description="UTC 时间（ISO 8601，带 Z 或 +00:00）"),
]


# ---------------------------------------------------------------- ID 约定


TaskId = Annotated[str, Field(pattern=r"^TASK-\d{6}-\d{3}$", description="如 TASK-261226-001")]
RunId = Annotated[str, Field(pattern=r"^RUN-\d{6}-\d{3}$", description="如 RUN-261226-001")]
ManifestId = Annotated[str, Field(pattern=r"^MAN-\d{6}-\d{3}$", description="如 MAN-261226-001")]
BaselineId = Annotated[str, Field(pattern=r"^BASE-\d{6}-\d{3}$", description="如 BASE-261226-001")]
CaseId = Annotated[str, Field(pattern=r"^TC-[A-Z0-9][A-Z0-9-]{2,}$", description="如 TC-0142 / TC-SETTLE-01")]
SetId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{1,39}$", description="如 core / release-acceptance")]
VerdictId = Annotated[str, Field(pattern=r"^VRD-\d{6}-\d{3}$", description="如 VRD-261226-001")]
EvidencePackId = Annotated[str, Field(pattern=r"^EP-\d{6}-\d{3}$", description="如 EP-261226-001")]
HumanTaskId = Annotated[str, Field(pattern=r"^HT-\d{6}-\d{3}$", description="如 HT-261226-001")]
StageId = Annotated[str, Field(pattern=r"^STG-\d{6}-\d{3}$", description="如 STG-261226-001")]
EventId = Annotated[str, Field(pattern=r"^EVT-\d{6}-\d{3}$", description="如 EVT-261226-001")]
AuditId = Annotated[str, Field(pattern=r"^AUD-\d{6}-\d{3}$", description="如 AUD-261226-001")]
ArtifactId = Annotated[str, Field(pattern=r"^ART-\d{6}-\d{3}$", description="如 ART-261226-001")]
ProjectId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{1,39}$", description="如 demo")]
StageKey = Annotated[
    str, Field(pattern=r"^[a-z][a-z0-9_]{1,31}$", description="阶段 key，如 review / dry_run")
]


class ContractModel(BaseModel):
    """契约模型基类：禁止未知字段、模型不可变（frozen，修改用 `model_copy`）。

    说明：frozen 只冻结字段赋值；集合字段统一用 tuple，避免 list 被原地改动。
    """

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
        validate_default=True,
    )


# ---------------------------------------------------------------- 引用锚点


class Citation(ContractModel):
    """原文引用锚点（章节 / 行号 / 原句），expected 有据时必填。"""

    source_type: SourceType
    source_id: str = Field(min_length=1, max_length=120, description="如 PRD-142 / PR-88 / CI#1471")
    section: str | None = Field(default=None, max_length=200, description="章节标题或编号")
    line_start: int | None = Field(default=None, ge=1, description="起始行号（1 起）")
    line_end: int | None = Field(default=None, ge=1, description="结束行号（含）")
    quote: str = Field(min_length=1, max_length=2000, description="原句（可点回原文）")

    @model_validator(mode="after")
    def _line_range(self) -> Citation:
        if self.line_start is not None and self.line_end is not None and self.line_end < self.line_start:
            raise ValueError("line_end 不得小于 line_start")
        return self


# ---------------------------------------------------------------- 错误信息 / 信封


class ErrorInfo(ContractModel):
    """任务 / 阶段错误摘要。"""

    code: str = Field(min_length=1, max_length=80, description="如 budget_exceeded / env_unavailable")
    message: str = Field(min_length=1, max_length=2000)
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorBody(ContractModel):
    """统一错误体（`ErrorEnvelope.error`）。"""

    code: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1, max_length=2000)
    details: dict[str, Any] | None = None


class ErrorEnvelope(ContractModel):
    """API 统一错误信封：`{error: {code, message, details?}, trace_id?}`（前端 client 已按此解析）。"""

    error: ErrorBody
    trace_id: str | None = Field(default=None, pattern=r"^tr_[0-9a-f]{6,32}$")


# ---------------------------------------------------------------- 哈希工具


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, datetime):
        return obj.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    raise TypeError(f"无法序列化 {type(obj).__name__}")


def canonical_json(value: Any) -> str:
    """确定性 JSON：键排序、无多余空白、UTF-8 原文（ensure_ascii=False）。"""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_default,
    )


def sha256_hex(data: str | bytes) -> str:
    payload = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(payload).hexdigest()


def content_hash(model: BaseModel) -> str:
    """模型内容的 sha256（canonical JSON 编码）；用于 spec_hash / 证据哈希等。"""
    return sha256_hex(canonical_json(model.model_dump(mode="json")))


def validation_error_lines(exc: ValidationError) -> list[str]:
    """把 Pydantic ValidationError 压成可读的 `路径: 原因` 行。"""
    lines: list[str] = []
    for err in exc.errors(include_url=False):
        loc = ".".join(str(part) for part in err["loc"]) or "<root>"
        lines.append(f"{loc}: {err['msg']}")
    return lines


__all__ = [
    "CONTRACT_VERSION",
    "AuditId",
    "ArtifactId",
    "BaselineId",
    "CaseId",
    "CasePriority",
    "CaseVersion",
    "Citation",
    "ContractModel",
    "ErrorBody",
    "ErrorEnvelope",
    "ErrorInfo",
    "EventId",
    "EvidencePackId",
    "HumanTaskId",
    "ManifestId",
    "ProjectId",
    "RunId",
    "SHA256_PATTERN",
    "SetId",
    "Sha256",
    "StageId",
    "StageKey",
    "TaskId",
    "UtcDatetime",
    "VerdictId",
    "canonical_json",
    "content_hash",
    "sha256_hex",
    "validation_error_lines",
]
