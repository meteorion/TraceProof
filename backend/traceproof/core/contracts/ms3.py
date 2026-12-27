"""MS3 API 契约（冻结面）：项目 / 来源 / 候选确认 / CaseSpec 草稿 / 编译 / 模型内部调用。

这些模型是 `docs/contracts/ms3-api-contract.md` 的可执行对应物；各后端 lane 直接复用，
不要各自复制或改名。它们不进入 `schema_export.SCHEMA_MODELS`（v0 公共契约保持 13 项）。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator

from traceproof.core.contracts.base import (
    CaseId,
    Citation,
    ContractModel,
    ProjectId,
    Sha256,
    TaskId,
    UtcDatetime,
)
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.enums import (
    AuthorityLevel,
    CaseStatus,
    ExpectedBasis,
    ScenarioType,
    SourceType,
)

# ---------------------------------------------------------------- 通用 ID / 状态

Slug = ProjectId
ResourceId = str
HealthStatus = Literal["unknown", "ok", "unreachable", "degraded"]
SourceKind = Literal["prd", "dictation", "upload", "manual", "url"]
CandidateStatus = Literal["proposed", "adopted", "merged", "ignored"]
ConfirmationAction = Literal["adopt", "merge", "ignore", "edit"]
ReviewAction = Literal["approve", "reject"]
ReviewStatus = Literal["pending", "approved", "rejected"]
RunOutcome = Literal["passed", "failed", "error"]


class _Items(ContractModel):
    """列表响应包装：`{items: [...]}`。"""


# ---------------------------------------------------------------- 项目 / 应用 / 环境


class ProjectCreate(ContractModel):
    id: Slug = Field(description="项目 slug，如 demo")
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class ProjectUpdate(ContractModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class ProjectOut(ContractModel):
    id: Slug
    name: str
    description: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ProjectList(ContractModel):
    items: tuple[ProjectOut, ...] = ()


class ApplicationCreate(ContractModel):
    id: Slug = Field(description="应用 slug，如 settlement-web")
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class ApplicationUpdate(ContractModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class ApplicationOut(ContractModel):
    id: Slug
    project_id: Slug
    name: str
    description: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ApplicationList(ContractModel):
    items: tuple[ApplicationOut, ...] = ()


class EnvironmentCreate(ContractModel):
    id: Slug = Field(description="环境 slug，如 demo / staging")
    name: str = Field(min_length=1, max_length=120)
    base_url: str = Field(default="", max_length=500)
    kind: Literal["demo", "test", "staging", "prod"] = "demo"


class EnvironmentUpdate(ContractModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    base_url: str | None = Field(default=None, max_length=500)
    kind: Literal["demo", "test", "staging", "prod"] | None = None


class EnvironmentOut(ContractModel):
    id: Slug
    application_id: Slug
    name: str
    base_url: str
    kind: str
    health_status: HealthStatus
    health_detail: dict[str, Any] = Field(default_factory=dict)
    health_checked_at: UtcDatetime | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class EnvironmentList(ContractModel):
    items: tuple[EnvironmentOut, ...] = ()


class HealthCheckOut(ContractModel):
    environment_id: Slug
    status: HealthStatus
    checked_at: UtcDatetime
    latency_ms: int | None = Field(default=None, ge=0)
    detail: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------- 密钥引用 / 来源


class CredentialCreate(ContractModel):
    name: str = Field(min_length=1, max_length=120)
    secret: str = Field(min_length=1, max_length=8192, repr=False)
    kind: str = Field(default="api_key", min_length=1, max_length=40)


class CredentialRefOut(ContractModel):
    """只返回引用元数据，永不返回 secret 明文。"""

    id: ResourceId
    project_id: Slug
    name: str
    kind: str
    provider: str
    secret_ref: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class CredentialList(ContractModel):
    items: tuple[CredentialRefOut, ...] = ()


class SourceCreate(ContractModel):
    kind: SourceKind = "prd"
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=2_000_000)
    meta: dict[str, Any] = Field(default_factory=dict)


class SourceAnchorOut(ContractModel):
    id: ResourceId
    anchor_key: str
    section: str | None = None
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    quote: str


class SourceOut(ContractModel):
    id: ResourceId
    project_id: Slug
    kind: SourceKind
    title: str
    content: str
    content_hash: Sha256
    meta: dict[str, Any] = Field(default_factory=dict)
    anchors: tuple[SourceAnchorOut, ...] = ()
    created_at: UtcDatetime
    updated_at: UtcDatetime


class SourceList(ContractModel):
    items: tuple[SourceOut, ...] = ()


class SourceSummary(ContractModel):
    id: ResourceId
    project_id: Slug
    kind: SourceKind
    title: str
    content_hash: Sha256
    anchor_count: int = 0
    created_at: UtcDatetime
    updated_at: UtcDatetime


class SourceSummaryList(ContractModel):
    items: tuple[SourceSummary, ...] = ()


# ---------------------------------------------------------------- 候选 / 确认点


class CandidateStep(ContractModel):
    action: str = Field(min_length=1, max_length=500)
    target: str | None = Field(default=None, max_length=500)
    input: dict[str, Any] = Field(default_factory=dict)


class CandidateOut(ContractModel):
    id: ResourceId
    project_id: Slug
    task_id: TaskId | None = None
    source_id: ResourceId | None = None
    origin_anchor_id: ResourceId | None = None
    title: str = Field(min_length=1, max_length=200)
    scenario_type: ScenarioType = ScenarioType.NORMAL
    authority_level: AuthorityLevel = AuthorityLevel.L3
    preconditions: tuple[str, ...] = ()
    steps: tuple[CandidateStep, ...] = ()
    data: dict[str, Any] = Field(default_factory=dict)
    suggested_expected: Any = None
    expected_basis: ExpectedBasis | None = None
    citation: Citation | None = None
    source_type: SourceType = SourceType.PRD
    status: CandidateStatus = "proposed"
    dedupe_key: str = ""
    merged_into_id: ResourceId | None = None
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: UtcDatetime
    updated_at: UtcDatetime


class CandidateList(ContractModel):
    items: tuple[CandidateOut, ...] = ()


class CandidatePoolOut(ContractModel):
    items: tuple[CandidateOut, ...] = ()


class ConfirmationPointOut(ContractModel):
    id: ResourceId
    task_id: TaskId | None = None
    project_id: Slug
    candidate_id: ResourceId
    kind: str = "candidate_review"
    prompt: str = ""
    options: tuple[ConfirmationAction, ...] = ("adopt", "merge", "ignore", "edit")
    status: Literal["open", "resolved"] = "open"
    action: ConfirmationAction | None = None
    actor: str | None = None
    comment: str | None = None
    merged_into_id: ResourceId | None = None
    resolved_at: UtcDatetime | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ConfirmationPointList(ContractModel):
    items: tuple[ConfirmationPointOut, ...] = ()


class CandidateEdit(ContractModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    scenario_type: ScenarioType | None = None
    preconditions: tuple[str, ...] | None = None
    steps: tuple[CandidateStep, ...] | None = None
    data: dict[str, Any] | None = None
    suggested_expected: Any = None


class ConfirmationResolveRequest(ContractModel):
    action: ConfirmationAction
    actor: str = Field(default="local", min_length=1, max_length=80)
    comment: str | None = Field(default=None, max_length=2000)
    merged_into_id: ResourceId | None = None
    edited: CandidateEdit | None = None

    @model_validator(mode="after")
    def _action_payload(self) -> ConfirmationResolveRequest:
        if self.action == "merge" and not self.merged_into_id:
            raise ValueError("action=merge 时必须提供 merged_into_id")
        if self.action == "edit" and self.edited is None:
            raise ValueError("action=edit 时必须提供 edited")
        return self


class CandidateDecisionOut(ContractModel):
    id: ResourceId
    candidate_id: ResourceId
    confirmation_point_id: ResourceId | None = None
    task_id: TaskId | None = None
    action: ConfirmationAction
    actor: str
    comment: str | None = None
    merge_target_id: ResourceId | None = None
    edited: dict[str, Any] | None = None
    created_at: UtcDatetime


class ConfirmationResolveResponse(ContractModel):
    candidate: CandidateOut
    decision: CandidateDecisionOut


class BatchAdoptRequest(ContractModel):
    candidate_ids: tuple[ResourceId, ...] = Field(min_length=1, max_length=200)
    actor: str = Field(default="local", min_length=1, max_length=80)


class BatchAdoptSkipped(ContractModel):
    candidate_id: ResourceId
    reason: str


class BatchAdoptResponse(ContractModel):
    adopted: tuple[ResourceId, ...] = ()
    skipped: tuple[BatchAdoptSkipped, ...] = ()


class DecomposeRequest(ContractModel):
    project_id: Slug
    source_id: ResourceId
    task_id: TaskId | None = None


class DecomposeResponse(ContractModel):
    task_id: TaskId | None = None
    project_id: Slug
    source_id: ResourceId
    candidates: tuple[CandidateOut, ...] = ()
    confirmation_points: tuple[ConfirmationPointOut, ...] = ()


# ---------------------------------------------------------------- CaseSpec 草稿 / 评审


class SpecDraftCreate(ContractModel):
    spec: CaseSpec
    actor: str = Field(default="local", min_length=1, max_length=80)
    task_id: TaskId | None = None


class SpecVersionOut(ContractModel):
    case_id: CaseId
    version: int = Field(ge=1, le=9999)
    status: CaseStatus
    review_status: ReviewStatus
    stale: bool = False
    stale_reason: str | None = None
    spec: CaseSpec
    spec_hash: Sha256
    created_by: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class SpecVersionSummary(ContractModel):
    case_id: CaseId
    version: int = Field(ge=1, le=9999)
    status: CaseStatus
    review_status: ReviewStatus
    stale: bool = False
    stale_reason: str | None = None
    spec_hash: Sha256
    created_by: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class SpecVersionList(ContractModel):
    items: tuple[SpecVersionSummary, ...] = ()


class SpecDraftUpdate(ContractModel):
    spec: CaseSpec
    actor: str = Field(default="local", min_length=1, max_length=80)


class SpecReviewRequest(ContractModel):
    action: ReviewAction
    version: int | None = Field(default=None, ge=1, le=9999)
    comment: str | None = Field(default=None, max_length=2000)
    actor: str = Field(default="local", min_length=1, max_length=80)

    @model_validator(mode="after")
    def _reject_needs_comment(self) -> SpecReviewRequest:
        if self.action == "reject" and not (self.comment or "").strip():
            raise ValueError("reject 必须填写 comment")
        return self


class SpecReviewOut(ContractModel):
    id: ResourceId
    case_id: CaseId
    version: int
    action: ReviewAction
    comment: str | None = None
    actor: str
    created_at: UtcDatetime


class DownstreamResetOut(ContractModel):
    reset_stages: tuple[str, ...] = ()
    artifacts_marked_stale: int = 0
    task_status: str | None = None


class SpecSaveResponse(ContractModel):
    spec_version: SpecVersionOut
    downstream: DownstreamResetOut


class SpecReviewResponse(ContractModel):
    spec_version: SpecVersionOut
    review: SpecReviewOut


class SpecChange(ContractModel):
    path: str
    change: Literal["added", "removed", "changed"]
    before: Any = None
    after: Any = None


class SpecDiffResponse(ContractModel):
    case_id: CaseId
    from_version: int
    to_version: int
    from_hash: Sha256
    to_hash: Sha256
    changes: tuple[SpecChange, ...] = ()


# ---------------------------------------------------------------- 编译 / dry-run / 入库


class CompileRequest(ContractModel):
    version: int | None = Field(default=None, ge=1, le=9999)
    actor: str = Field(default="local", min_length=1, max_length=80)


class CompileResponse(ContractModel):
    case_id: CaseId
    version: int
    status: Literal["compiled", "already_compiled"]
    commit_sha: str | None = None
    spec_path: str
    test_path: str


class DryRunRequest(ContractModel):
    version: int | None = Field(default=None, ge=1, le=9999)
    attempts: int | None = Field(default=None, ge=1, le=2)


class DryRunAttempt(ContractModel):
    attempt: int = Field(ge=1, le=2)
    status: RunOutcome
    duration_ms: int | None = Field(default=None, ge=0)
    summary: dict[str, Any] = Field(default_factory=dict)


class DryRunResponse(ContractModel):
    case_id: CaseId
    version: int
    status: RunOutcome
    attempts: tuple[DryRunAttempt, ...] = ()
    flaky: bool = False
    needs_revision: bool = False


class CommitRequest(ContractModel):
    version: int | None = Field(default=None, ge=1, le=9999)
    actor: str = Field(default="local", min_length=1, max_length=80)


class CommitResponse(ContractModel):
    case_id: CaseId
    version: int
    status: Literal["active"]
    commit_sha: str
    spec_path: str
    test_path: str
    commit_message: str | None = None


class RollbackRequest(ContractModel):
    commit_sha: str = Field(min_length=7, max_length=64)
    reason: str | None = Field(default=None, max_length=500)
    actor: str = Field(default="local", min_length=1, max_length=80)


class RollbackResponse(ContractModel):
    case_id: CaseId
    reverted_commit: str
    new_commit_sha: str
    status: Literal["rolled_back"]


# ---------------------------------------------------------------- ModelGateway / 内部模型调用


class ModelMessage(ContractModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=200_000)


class ModelUsageSummary(ContractModel):
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    model: str = ""
    model_version: str | None = None


class InternalModelRequest(ContractModel):
    task_id: TaskId
    schema_name: str = Field(min_length=1, max_length=120)
    messages: tuple[ModelMessage, ...] = Field(min_length=1)
    budget_usd: float | None = Field(default=None, gt=0, le=1000)


class InternalModelResponse(ContractModel):
    request_id: str
    model: str
    model_version: str | None = None
    data: dict[str, Any]
    usage: ModelUsageSummary


class GatewayHealthOut(ContractModel):
    provider: str
    configured: bool
    model: str
    base_url: str
    key_source: Literal["keyring", "env", "missing"]
