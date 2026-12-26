"""G0-6 S3 spike 路由：内嵌 worker 的任务创建 / 查询。

仅在 `TRACEPROOF_SPIKE_WORKER=1` 时由 `create_app()` 挂载；MS1（G1-4）会用正式
`/api/tasks` 取代，本文件与 `traceproof/spikes/` 一起退场。
"""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from traceproof.spikes.s4_lease import LeaseStore

router = APIRouter(prefix="/api/spike", tags=["spike"])

_STAGE_RE = re.compile(r"^[a-z0-9_]{1,24}$")


class SpikeTaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stages: list[str] = Field(default_factory=lambda: ["s1", "s2"], min_length=1, max_length=8)

    @field_validator("stages")
    @classmethod
    def _check_stages(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("stages 不能重复")
        for stage in value:
            if not _STAGE_RE.fullmatch(stage):
                raise ValueError(f"stage 只能是小写字母 / 数字 / 下划线（1–24 字符）：{stage!r}")
        return value


def _store(request: Request) -> LeaseStore:
    store = getattr(request.app.state, "spike_store", None)
    if not isinstance(store, LeaseStore):
        raise HTTPException(status_code=503, detail="spike worker 未启动（缺少 TRACEPROOF_SPIKE_WORKER=1）")
    return store


@router.post("/tasks", status_code=201)
def create_spike_task(payload: SpikeTaskCreate, request: Request) -> dict[str, object]:
    store = _store(request)
    task_id = f"ST-{uuid.uuid4().hex[:8]}"
    task = store.create_task(task_id, payload.stages)
    return {"task_id": task_id, "status": task["status"], "stages": task["stages"]}


@router.get("/tasks/{task_id}")
def get_spike_task(task_id: str, request: Request) -> dict[str, object]:
    task = _store(request).get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务不存在：{task_id}")
    return task
