"""T5-5 评测运行服务：评估运行读写、模型/镜像信息与基准执行编排。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from traceproof import __version__
from traceproof.config import AppConfig, load_config
from traceproof.core.contracts.eval import (
    EvalMetric,
    EvalModelInfo,
    EvalRunCreate,
    EvalRunDetail,
    EvalRunList,
    EvalRunSummary,
)
from traceproof.db.models import EvalMetricRow, EvalRunRow
from traceproof.evaluation.benchmark import (
    BENCHMARK_INFRASTRUCTURE_ERROR_CODE,
    BENCHMARK_NAME,
    BENCHMARK_TARGET_NOT_ALLOWED_CODE,
    METRIC_NAMES,
    BenchmarkInfrastructureError,
    authorize_benchmark_target,
    run_benchmark,
)
from traceproof.evidence.store import EvidenceStore
from traceproof.orchestrator.errors import InvalidInputError, NotFoundError
from traceproof.orchestrator.store import OrchestrationStore
from traceproof.runners.sandbox import SandboxPolicyError

DIGEST_RELATIVE_PATH = Path("docker") / "runner.digest"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _read_runner_digest() -> tuple[str | None, str | None]:
    """读取 docker/runner.digest（JSON）；缺失或格式不合法时返回 (None, None)。"""
    digest_path = _repo_root() / DIGEST_RELATIVE_PATH
    try:
        raw = digest_path.read_text(encoding="utf-8")
    except OSError:
        return None, None
    fields: dict[str, Any]
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        fields = {}
        for line in raw.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            fields[key.strip()] = value.strip().strip('"')
    else:
        fields = parsed if isinstance(parsed, dict) else {}
    image = fields.get("image")
    tag = fields.get("tag")
    image_ref = f"{image}:{tag}" if image and tag else (str(image) if image else None)
    image_id = fields.get("image_id") or None
    if fields.get("status") != "recorded":
        return image_ref, None
    if not isinstance(image_id, str) or not image_id.startswith("sha256:") or len(image_id) <= len("sha256:"):
        return image_ref, None
    return image_ref, image_id


def _parse_allowlist(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        items = [part.strip() for part in value.split(",")]
    elif isinstance(value, (list, tuple, set)):
        items = [str(part).strip() for part in value]
    else:
        items = []
    return tuple(item for item in items if item)


def eval_model_info(config: AppConfig | None = None) -> EvalModelInfo:
    """评测页模型 / 镜像 / 环境只读信息：不读取或返回任何密钥值。"""
    cfg = config or load_config()
    _image_ref, image_id = _read_runner_digest()
    return EvalModelInfo(
        provider=cfg.model.provider,
        model=cfg.model.model.strip() or "unconfigured",
        model_version=None,
        image=cfg.sandbox.image,
        image_digest=image_id,
        runner_version=f"traceproof {__version__}",
        allow_real_env=bool(cfg.runner.allow_real_env),
        egress_allowlist=_parse_allowlist(cfg.sandbox.egress_allowlist),
    )


def _next_eval_id(session: Session, now: datetime) -> str:
    prefix = f"EVAL-{now.strftime('%y%m%d')}-"
    rows = session.scalars(select(EvalRunRow.id).where(EvalRunRow.id.like(f"{prefix}%")))
    max_seq = 0
    for eval_id in rows:
        suffix = eval_id[len(prefix) :]
        if suffix.isdigit():
            max_seq = max(max_seq, int(suffix))
    return f"{prefix}{max_seq + 1:03d}"


def _row_to_summary(row: EvalRunRow) -> EvalRunSummary:
    metrics_raw = _json_loads(row.metrics_json, {})
    raw_metrics = {
        str(key): float(value)
        for key, value in (metrics_raw.items() if isinstance(metrics_raw, dict) else [])
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }
    metrics: dict[str, float] = {}
    for name in METRIC_NAMES:
        if name in raw_metrics:
            metrics[name] = raw_metrics.pop(name)
    metrics.update(raw_metrics)
    error_raw = _json_loads(row.error_json, None)
    error = error_raw if isinstance(error_raw, dict) else None
    return EvalRunSummary(
        id=row.id,
        benchmark=row.benchmark,  # type: ignore[arg-type]
        status=row.status,  # type: ignore[arg-type]
        created_at=row.created_at,
        started_at=row.started_at,
        ended_at=row.ended_at,
        model_provider=row.model_provider,
        model=row.model,
        model_version=row.model_version,
        image_digest=row.image_digest,
        runner_version=row.runner_version,
        metrics=metrics,
        error=error,
    )


def _metric_items(session: Session, eval_run_id: str) -> list[EvalMetric]:
    rows = session.scalars(select(EvalMetricRow).where(EvalMetricRow.eval_run_id == eval_run_id))
    by_name = {row.name: row for row in rows}
    ordered: list[EvalMetric] = []
    for name in METRIC_NAMES:
        row = by_name.pop(name, None)
        if row is None:
            continue
        ordered.append(_row_to_metric(row))
    for row in by_name.values():
        ordered.append(_row_to_metric(row))
    return ordered


def _row_to_metric(row: EvalMetricRow) -> EvalMetric:
    details = _json_loads(row.details_json, {})
    return EvalMetric(
        name=row.name,
        value=float(row.value),
        unit=row.unit or "ratio",  # type: ignore[arg-type]
        details=details if isinstance(details, dict) else {},
    )


def _row_to_detail(session: Session, row: EvalRunRow) -> EvalRunDetail:
    summary = _row_to_summary(row)
    config_raw = _json_loads(row.config_json, {})
    return EvalRunDetail(
        **summary.model_dump(),
        metric_items=tuple(_metric_items(session, row.id)),
        config=config_raw if isinstance(config_raw, dict) else {},
    )


def _load_digest_fields(config: AppConfig) -> dict[str, Any]:
    info = eval_model_info(config)
    return {
        "model_provider": info.provider,
        "model": info.model,
        "model_version": info.model_version,
        "image_digest": info.image_digest,
        "runner_version": info.runner_version,
    }


def _mark_eval_failed_best_effort(store: OrchestrationStore, eval_id: str, *, exc: BaseException) -> None:
    """内层落盘失败/中断时兜底将运行置为 failed，避免残留 running。"""
    error = {
        "code": "benchmark_failed",
        "message": "评测执行中断，运行已标记为失败",
        "exception": type(exc).__name__,
    }
    try:
        now = _utcnow()
        with Session(store.engine) as session:
            row = session.get(EvalRunRow, eval_id)
            if row is None or row.status not in {"pending", "running"}:
                return
            row.status = "failed"
            row.metrics_json = "{}"
            row.error_json = _json_dumps(error)
            row.ended_at = now
            row.updated_at = now
            session.commit()
    except Exception:  # noqa: BLE001 - 兜底清理不能覆盖原始异常
        pass


def create_eval_run(
    store: OrchestrationStore,
    config: AppConfig,
    evidence_store: EvidenceStore,
    payload: EvalRunCreate | dict[str, Any],
    *,
    execute: bool = True,
) -> EvalRunDetail:
    """创建评测运行；`execute=True` 时同步执行基准并落指标/错误。"""
    data = payload if isinstance(payload, EvalRunCreate) else None
    if data is None:
        try:
            data = EvalRunCreate.model_validate(payload)
        except ValidationError as exc:
            raise InvalidInputError(
                "评测运行请求无效",
                details={"errors": exc.errors(include_url=False, include_context=False)},
            ) from exc
    if data.benchmark != BENCHMARK_NAME:
        raise InvalidInputError(
            f"未知基准：{data.benchmark}",
            details={"benchmark": data.benchmark, "supported": [BENCHMARK_NAME]},
        )
    try:
        authorize_benchmark_target(config)
    except SandboxPolicyError as exc:
        raise InvalidInputError(
            str(exc),
            code=BENCHMARK_TARGET_NOT_ALLOWED_CODE,
            status_code=400,
            details={"allow_real_env": bool(config.runner.allow_real_env)},
        ) from exc

    now = _utcnow()
    digest_fields = _load_digest_fields(config)
    base_config: dict[str, Any] = {
        "benchmark": data.benchmark,
        "repeat": data.repeat,
        "allow_real_env": bool(config.runner.allow_real_env),
        "egress_allowlist": _parse_allowlist(config.sandbox.egress_allowlist),
        **digest_fields,
    }
    eval_id = ""
    for attempt in range(5):
        try:
            with Session(store.engine) as session:
                with session.begin():
                    eval_id = _next_eval_id(session, now)
                    row = EvalRunRow(
                        id=eval_id,
                        benchmark=data.benchmark,
                        status="pending" if not execute else "running",
                        created_at=now,
                        updated_at=now,
                        metrics_json="{}",
                        config_json=_json_dumps(base_config),
                        **digest_fields,
                    )
                    session.add(row)
                    if execute:
                        row.started_at = now
            break
        except IntegrityError:
            if attempt == 4:
                raise

    if not execute:
        with Session(store.engine) as session:
            created = session.get(EvalRunRow, eval_id)
            assert created is not None
            return _row_to_detail(session, created)

    metrics: dict[str, float] = {}
    metric_items: list[EvalMetric] = []
    error: dict[str, Any] | None = None
    config_snapshot = dict(base_config)
    try:
        try:
            result = run_benchmark(
                config,
                benchmark=data.benchmark,
                repeat=data.repeat,
                evidence_store=evidence_store,
            )
            metrics = result["metrics"]
            metric_items = [EvalMetric.model_validate(item) for item in result["metric_items"]]
            config_snapshot = {**base_config, **result["config"], **digest_fields}
        except BenchmarkInfrastructureError as exc:
            error = {
                "code": BENCHMARK_INFRASTRUCTURE_ERROR_CODE,
                "message": str(exc),
                "kind": exc.kind,
                "exception": exc.exception_type,
            }
        except SandboxPolicyError as exc:
            error = {
                "code": BENCHMARK_TARGET_NOT_ALLOWED_CODE,
                "message": str(exc),
                "exception": type(exc).__name__,
            }
        except Exception as exc:  # noqa: BLE001 - 失败必须落盘为 failed 运行
            error = {
                "code": "benchmark_failed",
                "message": str(exc),
                "exception": type(exc).__name__,
            }

        ended_at = _utcnow()
        with Session(store.engine) as session:
            row = session.get(EvalRunRow, eval_id)
            if row is None:
                raise NotFoundError("评测运行", eval_id)
            if error is None:
                row.status = "completed"
                row.metrics_json = _json_dumps(metrics)
                row.error_json = None
                row.config_json = _json_dumps(config_snapshot)
            else:
                row.status = "failed"
                row.metrics_json = "{}"
                row.error_json = _json_dumps(error)
                row.config_json = _json_dumps(config_snapshot)
            row.ended_at = ended_at
            row.updated_at = ended_at
            if error is None:
                for index, item in enumerate(metric_items):
                    session.add(
                        EvalMetricRow(
                            id=f"{eval_id}:{index}",
                            eval_run_id=eval_id,
                            name=item.name,
                            value=item.value,
                            unit=item.unit,
                            details_json=_json_dumps(item.details),
                            created_at=ended_at,
                        )
                    )
            session.commit()

        with Session(store.engine) as session:
            final = session.get(EvalRunRow, eval_id)
            if final is None:
                raise NotFoundError("评测运行", eval_id)
            return _row_to_detail(session, final)
    except BaseException as exc:
        _mark_eval_failed_best_effort(store, eval_id, exc=exc)
        raise


def get_eval_run(store: OrchestrationStore, eval_id: str) -> EvalRunDetail:
    with Session(store.engine) as session:
        row = session.get(EvalRunRow, eval_id)
        if row is None:
            raise NotFoundError("评测运行", eval_id)
        return _row_to_detail(session, row)


def list_eval_runs(store: OrchestrationStore, *, limit: int = 50) -> EvalRunList:
    with Session(store.engine) as session:
        rows = list(
            session.scalars(
                select(EvalRunRow).order_by(EvalRunRow.created_at.desc(), EvalRunRow.id.desc()).limit(limit)
            )
        )
        return EvalRunList(items=tuple(_row_to_summary(row) for row in rows))


__all__ = [
    "create_eval_run",
    "eval_model_info",
    "get_eval_run",
    "list_eval_runs",
]
