"""`CompiledArtifact` 契约：编译产物（写入用例仓库 Git 的 spec + Playwright Python 测试）。"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from traceproof.core.contracts.base import (
    ArtifactId,
    CaseId,
    CaseVersion,
    ContractModel,
    Sha256,
    UtcDatetime,
)
from traceproof.core.contracts.enums import ArtifactStatus

SPEC_PATH_PATTERN = r"^cases/TC-[A-Za-z0-9-]+/v\d+/spec\.json$"
TEST_PATH_PATTERN = r"^cases/TC-[A-Za-z0-9-]+/v\d+/test_[a-z0-9_]+\.py$"


class CompiledArtifact(ContractModel):
    """一次编译的结果（I7：只由编译服务写入 Git；用例编辑后旧产物标 stale）。"""

    id: ArtifactId
    case_id: CaseId
    case_version: CaseVersion
    spec_hash: Sha256 = Field(description="编译时 CaseSpec 的 canonical sha256")
    spec_path: str = Field(pattern=SPEC_PATH_PATTERN, description="如 cases/TC-0142/v2/spec.json")
    test_path: str = Field(
        pattern=TEST_PATH_PATTERN, description="如 cases/TC-0142/v2/test_settlement_coupon.py"
    )
    test_sha256: Sha256 = Field(description="生成的 Python 测试文件 sha256")
    runner_contract: str = Field(default="traceproof_runner.v0", min_length=1, max_length=80)
    compiler_version: str = Field(default="compiler.v0", min_length=1, max_length=80)
    language: Literal["python"] = "python"
    status: ArtifactStatus = ArtifactStatus.GENERATED
    git_commit: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{7,40}$", description="用例仓库提交 SHA（committed 时必填）"
    )
    compiled_at: UtcDatetime

    @model_validator(mode="after")
    def _commit_matches_status(self) -> CompiledArtifact:
        if self.status is ArtifactStatus.COMMITTED and self.git_commit is None:
            raise ValueError("status=committed 时必须带 git_commit（用例仓库提交 SHA）")
        if self.status is ArtifactStatus.GENERATED and self.git_commit is not None:
            raise ValueError("status=generated 时不得带 git_commit；提交成功后再置 committed")
        return self
