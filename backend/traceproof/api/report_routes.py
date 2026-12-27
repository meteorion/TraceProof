"""报告 / 证据查看 / 人工确认与改判 API（MS2 / G2-4）。

端点：
- `GET  /api/tasks/{task_id}/report?run_id=`（任务或单 Run 报告聚合）；
- `GET  /api/tasks/{task_id}/report/junit?run_id=`（JUnit XML 导出）；
- `GET  /api/runs/{run_id}/report`；
- `GET  /api/runs/{run_id}/report/junit`；
- `GET  /api/manifests/{manifest_id}`；
- `GET  /api/evidence-packs/{pack_id}`（证据包 manifest + raw_result + 校验结果）；
- `GET  /api/evidence/{sha256}`（按内容寻址返回证据 blob，带 content-type）；
- `GET  /api/verdicts/{verdict_id}`；
- `POST /api/verdicts/{verdict_id}/confirm`、`/reject`（只追加审计，不改 Verdict）；
- `POST /api/verdicts/{verdict_id}/override`（追加新 Verdict + 写审计；原判定保持不变）。

所有错误走统一错误信封（`api/errors.py`）。
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from traceproof.evidence import EvidenceStore
from traceproof.orchestrator.errors import InvalidInputError, InvalidStateError, NotFoundError
from traceproof.orchestrator.store import OrchestrationStore
from traceproof.reporting import build_junit_xml

router = APIRouter(prefix="/api", tags=["report"])

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class VerdictDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str | None = Field(default=None, max_length=2000)
    actor: str = Field(default="local", min_length=1, max_length=80)


class VerdictOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: str = Field(min_length=1, max_length=40)
    comment: str = Field(min_length=1, max_length=2000)
    actor: str = Field(default="local", min_length=1, max_length=80)


def _store(request: Request) -> OrchestrationStore:
    store = getattr(request.app.state, "store", None)
    if not isinstance(store, OrchestrationStore):
        raise InvalidStateError(
            "编排存储未初始化（服务未完成启动）", code="store_unavailable", status_code=503
        )
    return store


def _evidence_store(request: Request) -> EvidenceStore:
    store = getattr(request.app.state, "evidence_store", None)
    if not isinstance(store, EvidenceStore):
        raise InvalidStateError(
            "证据存储未初始化（服务未完成启动）", code="evidence_unavailable", status_code=503
        )
    return store


def _junit_response(xml: str, identifier: str) -> Response:
    safe_identifier = re.sub(r"[^A-Za-z0-9._-]", "_", identifier) or "report"
    return Response(
        content=xml,
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="traceproof-{safe_identifier}.xml"'},
    )


# ---------------------------------------------------------------- 报告


@router.get("/tasks/{task_id}/report")
def get_task_report(
    task_id: str,
    request: Request,
    run_id: str | None = Query(default=None, description="只看某个 Run"),
) -> dict[str, Any]:
    return _store(request).build_report(task_id, run_id=run_id)


@router.get("/tasks/{task_id}/report/junit")
def get_task_report_junit(
    task_id: str,
    request: Request,
    run_id: str | None = Query(default=None, description="只导出某个 Run"),
) -> Response:
    report = _store(request).build_report(task_id, run_id=run_id)
    return _junit_response(build_junit_xml(report), task_id)


@router.get("/runs/{run_id}/report")
def get_run_report(run_id: str, request: Request) -> dict[str, Any]:
    store = _store(request)
    task_id = store.get_run_task_id(run_id)
    return store.build_report(task_id, run_id=run_id)


@router.get("/runs/{run_id}/report/junit")
def get_run_report_junit(run_id: str, request: Request) -> Response:
    store = _store(request)
    task_id = store.get_run_task_id(run_id)
    report = store.build_report(task_id, run_id=run_id)
    return _junit_response(build_junit_xml(report, run_id=run_id), run_id)


@router.get("/manifests/{manifest_id}")
def get_manifest(manifest_id: str, request: Request) -> dict[str, Any]:
    manifest = _store(request).get_manifest(manifest_id)
    return manifest.model_dump(mode="json")


@router.get("/evidence-packs/{pack_id}")
def get_evidence_pack(pack_id: str, request: Request) -> dict[str, Any]:
    store = _store(request)
    detail = store.get_evidence_pack(pack_id)
    pack = detail["pack"]
    verification = _evidence_store(request).verify_pack(pack)
    return {
        "pack": pack.model_dump(mode="json"),
        "manifest_hash": detail["manifest_hash"],
        "raw_result": detail["raw_result"],
        "raw_result_hash": detail["raw_result_hash"],
        "task_id": detail["task_id"],
        "run_id": detail["run_id"],
        "verification": verification,
    }


@router.get("/evidence/{sha256}")
def get_evidence_blob(sha256: str, request: Request) -> Response:
    if not _SHA256_RE.match(sha256):
        raise InvalidInputError(f"sha256 必须是 64 位十六进制（收到 {sha256!r}）")
    evidence = _evidence_store(request)
    data = evidence.get_bytes(sha256.lower())
    if data is None:
        raise NotFoundError("evidence", sha256)
    return Response(
        content=data,
        media_type=evidence.content_type_for(sha256.lower()),
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


# ---------------------------------------------------------------- Verdict 人工操作


@router.get("/verdicts/{verdict_id}")
def get_verdict(verdict_id: str, request: Request) -> dict[str, Any]:
    return _store(request).get_verdict(verdict_id)


@router.post("/verdicts/{verdict_id}/confirm")
def confirm_verdict(verdict_id: str, payload: VerdictDecisionRequest, request: Request) -> dict[str, Any]:
    return _store(request).confirm_verdict(
        verdict_id, decision="confirm", comment=payload.comment, actor=payload.actor
    )


@router.post("/verdicts/{verdict_id}/reject")
def reject_verdict(verdict_id: str, payload: VerdictDecisionRequest, request: Request) -> dict[str, Any]:
    return _store(request).confirm_verdict(
        verdict_id, decision="reject", comment=payload.comment, actor=payload.actor
    )


@router.post("/verdicts/{verdict_id}/override")
def override_verdict(verdict_id: str, payload: VerdictOverrideRequest, request: Request) -> dict[str, Any]:
    return _store(request).override_verdict(
        verdict_id, outcome=payload.outcome, comment=payload.comment, actor=payload.actor
    )
