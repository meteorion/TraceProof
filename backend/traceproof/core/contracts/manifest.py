"""`RunManifest` 与 `Baseline` 契约（I3 / I4）。

- 运行清单在运行启动时生成，钉住 `case_id + case_version`，并以 canonical sha256 固化；
- 基线只指向某份运行清单（`manifest_id`），不保存用例快照、不冻结集合。
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from pydantic import Field, model_validator

from traceproof.core.contracts.base import (
    BaselineId,
    CaseId,
    CasePriority,
    CaseVersion,
    ContractModel,
    ManifestId,
    ProjectId,
    SetId,
    Sha256,
    UtcDatetime,
    canonical_json,
    sha256_hex,
)
from traceproof.core.contracts.enums import ManifestMode


class ManifestEntry(ContractModel):
    """清单中的一行：钉住用例 ID 与版本（显示为 `TC-xxxx@vN`）。"""

    case_id: CaseId
    case_version: CaseVersion
    priority: CasePriority = "P1"

    @property
    def ref(self) -> str:
        return f"{self.case_id}@v{self.case_version}"


def manifest_digest(set_id: SetId | None, env: str, entries: Iterable[ManifestEntry]) -> str:
    """清单哈希的唯一定义：sha256(canonical_json({set_id, env, entries[{case_id, case_version}]}))。"""
    body = {
        "set_id": set_id,
        "env": env,
        "entries": [{"case_id": entry.case_id, "case_version": entry.case_version} for entry in entries],
    }
    return sha256_hex(canonical_json(body))


class RunManifest(ContractModel):
    """运行清单：报告 / 判定 / 成本 / 统计只引用清单 ID + hash（I3）。"""

    id: ManifestId
    mode: ManifestMode = ManifestMode.SET
    set_id: SetId | None = Field(default=None, description="mode=set 时必填：集合 ID（不是集合快照）")
    env: str = Field(min_length=1, max_length=80)
    commit: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{7,40}$", description="用例仓库 commit（可选）"
    )
    entries: tuple[ManifestEntry, ...] = Field(min_length=1)
    hash: Sha256
    created_at: UtcDatetime
    created_by: str = Field(default="system", min_length=1, max_length=80)

    @model_validator(mode="after")
    def _pinned(self) -> RunManifest:
        if self.mode is ManifestMode.SET and self.set_id is None:
            raise ValueError("mode=set 时必须带 set_id")
        ids = [entry.case_id for entry in self.entries]
        if len(set(ids)) != len(ids):
            raise ValueError("清单条目不得重复用例")
        if ids != sorted(ids):
            raise ValueError("清单条目必须按 case_id 升序排列（保证 hash 确定性）")
        expected = manifest_digest(self.set_id, self.env, self.entries)
        if self.hash != expected:
            raise ValueError(f"清单 hash 与内容不符：期望 {expected}（I3：清单不可被篡改）")
        return self

    @classmethod
    def seal(
        cls,
        *,
        id: str,
        env: str,
        entries: Iterable[ManifestEntry],
        created_at: datetime,
        mode: ManifestMode = ManifestMode.SET,
        set_id: str | None = None,
        commit: str | None = None,
        created_by: str = "system",
    ) -> RunManifest:
        """按规范顺序（case_id 升序）排序条目并计算 hash 后生成清单。"""
        ordered = tuple(sorted(entries, key=lambda entry: entry.case_id))
        digest = manifest_digest(set_id, env, ordered)
        return cls(
            id=id,
            mode=mode,
            set_id=set_id,
            env=env,
            commit=commit,
            entries=ordered,
            hash=digest,
            created_at=created_at,
            created_by=created_by,
        )


class Baseline(ContractModel):
    """基线 = 被显式标记的某次运行清单（I4）；禁止内嵌用例 / 集合快照（extra=forbid）。"""

    id: BaselineId
    project_id: ProjectId
    name: str = Field(min_length=1, max_length=120)
    manifest_id: ManifestId
    note: str | None = Field(default=None, max_length=1000)
    created_at: UtcDatetime
    created_by: str = Field(default="local", min_length=1, max_length=80)
