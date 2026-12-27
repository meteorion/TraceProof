"""Typer CLI。

已实现：`start`（启动单控制进程 + 内嵌 worker）、`doctor`（环境自检）、`task create/get/start/cancel`
（MS1 / G1-4，直接操作 SQLite 状态库，外部 CI 无需常驻 HTTP 服务）、`audit verify`（事件 / 审计哈希链）、
`db upgrade`（Alembic 迁移）、`contracts ...`（契约 v0）。
骨架：`run`、`eval` —— 参数契约按执行计划 §6.3 先固定，真正接入在 MS4（G4-5）/ MS5（G5-3）。

约定：业务结果输出到 stdout；结构化 JSON 日志输出到 stderr（每条带 `trace_id`）。
"""

from __future__ import annotations

import json
import socket
import uuid
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, NoReturn

import typer
import uvicorn
from pydantic import ValidationError

from traceproof import __version__
from traceproof.config import (
    AppConfig,
    ConfigError,
    load_config,
    resolve_config_path,
    resolve_db_path,
    resolve_evidence_root,
)
from traceproof.core.contracts.base import content_hash, validation_error_lines
from traceproof.core.contracts.eval import EvalRunCreate
from traceproof.core.contracts.orchestration import TaskBudget
from traceproof.core.contracts.schema_export import (
    SCHEMA_MODELS,
    check_schemas,
    default_schema_dir,
    export_schemas,
)
from traceproof.db.migrate import current_revision, upgrade_db
from traceproof.doctor import DoctorReport, run_doctor
from traceproof.evidence import EvidenceStore
from traceproof.logging import configure_logging, get_logger, set_trace_id
from traceproof.orchestrator.errors import OrchestrationError
from traceproof.orchestrator.store import CreateTaskResult, OrchestrationStore

logger = get_logger("cli")

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="TraceProof — 自用 UI 测试用例生成与管控工具（Phase 0 CLI）",
)
task_app = typer.Typer(no_args_is_help=True, help="任务创建 / 查询 / 启动 / 取消（MS1 / G1-4）")
audit_app = typer.Typer(no_args_is_help=True, help="审计哈希链校验（MS1 / G1-2）")
db_app = typer.Typer(no_args_is_help=True, help="SQLite 状态库迁移（MS1 / G1-1）")
contracts_app = typer.Typer(no_args_is_help=True, help="契约 v0：导出 JSON Schema、校验样例（G0-4）")
app.add_typer(task_app, name="task")
app.add_typer(audit_app, name="audit")
app.add_typer(db_app, name="db")
evidence_app = typer.Typer(no_args_is_help=True, help="证据包校验与分层保留清理（MS2 / G2-2）")
report_app = typer.Typer(no_args_is_help=True, help="报告聚合查看（MS2 / G2-4）")
verdict_app = typer.Typer(no_args_is_help=True, help="人工确认 / 否决 / 改判判定（MS2 / G2-4）")
app.add_typer(contracts_app, name="contracts")
app.add_typer(evidence_app, name="evidence")
app.add_typer(report_app, name="report")
app.add_typer(verdict_app, name="verdict")


class TaskType(StrEnum):
    generate = "generate"
    regression = "regression"
    eval = "eval"


@dataclass(frozen=True)
class CliContext:
    config: AppConfig
    source: Path | None
    trace_id: str


def _cli_ctx(ctx: typer.Context) -> CliContext:
    if not isinstance(ctx.obj, CliContext):
        # 直接调用子命令（测试等）时兜底：以默认配置构造
        return CliContext(config=AppConfig(), source=None, trace_id=uuid.uuid4().hex[:12])
    return ctx.obj


@app.callback()
def root_callback(
    ctx: typer.Context,
    config: Path | None = typer.Option(
        None,
        "--config",
        envvar="TRACEPROOF_CONFIG",
        help="config.toml 路径（默认依次查找 ./config.toml、仓库根 config.toml，再退回代码默认值）",
    ),
    trace_id: str | None = typer.Option(
        None,
        "--trace-id",
        envvar="TRACEPROOF_TRACE_ID",
        help="本次调用的 trace_id（默认自动生成 tr_xxxxxxxxxxxx）",
    ),
    log_level: str = typer.Option("INFO", "--log-level", help="日志级别：DEBUG / INFO / WARNING / ERROR"),
) -> None:
    chosen_trace = trace_id or f"tr_{uuid.uuid4().hex[:12]}"
    set_trace_id(chosen_trace)
    try:
        configure_logging(log_level)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from None
    try:
        source = resolve_config_path(config)
        cfg = load_config(source)
    except ConfigError as exc:
        logger.error("config.invalid error=%s", str(exc).replace("\n", " | "))
        typer.echo(f"配置错误：{exc}", err=True)
        raise typer.Exit(code=2) from None
    ctx.obj = CliContext(config=cfg, source=source, trace_id=chosen_trace)


def _is_port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


@app.command("start")
def start_cmd(
    ctx: typer.Context,
    port: int | None = typer.Option(
        None, "--port", min=1, max=65535, help="监听端口（默认取配置 server.port，默认 8765）"
    ),
) -> None:
    """启动单控制进程（FastAPI + 托管 web/dist；后续并入内嵌 worker）。"""
    cfg = _cli_ctx(ctx).config
    host = cfg.server.host
    bind_port = port if port is not None else cfg.server.port
    if not _is_port_free(host, bind_port):
        logger.error("server.bind_failed host=%s port=%s", host, bind_port)
        typer.echo(
            f"端口 {host}:{bind_port} 已被占用；换端口重试 `traceproof start --port {bind_port + 1}`，"
            "或关闭占用该端口的进程。",
            err=True,
        )
        raise typer.Exit(code=1)
    logger.info("server.starting host=%s port=%s version=%s", host, bind_port, __version__)
    typer.echo(f"TraceProof v{__version__} 控制进程启动：http://{host}:{bind_port}（Ctrl+C 停止）")
    uvicorn.run("traceproof.api.app:app", host=host, port=bind_port, log_level="info")


def render_doctor(report: DoctorReport, source: Path | None) -> None:
    labels = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}
    where = str(source) if source is not None else "默认值（未发现 config.toml）"
    typer.echo(f"TraceProof doctor {report.version} — 配置：{where}")
    for check in report.checks:
        typer.echo(f"[{labels[check.status]}] {check.name:<12} {check.summary}")
        if check.fix:
            typer.echo(f"       修复：{check.fix}")
    counts = report.counts()
    typer.echo(f"结果：{counts['pass']} 通过 / {counts['warn']} 警告 / {counts['fail']} 失败")


@app.command("doctor")
def doctor_cmd(
    ctx: typer.Context,
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出报告（stdout）"),
    timeout: float = typer.Option(5.0, "--timeout", min=0.5, max=30.0, help="单项网络/子进程检查超时（秒）"),
) -> None:
    """环境自检：Python / uv / SQLite / 构建链 / Playwright 浏览器 / Docker / 模型连通。"""
    cli_ctx = _cli_ctx(ctx)
    report = run_doctor(cli_ctx.config, timeout=timeout)
    if as_json:
        typer.echo(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        render_doctor(report, cli_ctx.source)
    counts = report.counts()
    logger.info(
        "doctor.completed pass=%s warn=%s fail=%s",
        counts["pass"],
        counts["warn"],
        counts["fail"],
    )
    if not report.ok:
        raise typer.Exit(code=1)


def _not_implemented(command: str, planned: str) -> NoReturn:
    logger.warning("cli.not_implemented command=%s", command)
    typer.echo(f"traceproof {command}：尚未实现（{planned}）。", err=True)
    raise typer.Exit(code=2)


def _open_store(ctx: typer.Context, db: Path | None) -> OrchestrationStore:
    cfg = _cli_ctx(ctx).config
    return OrchestrationStore(resolve_db_path(cfg, db))


def _abort(message: str, code: int) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(code=code)


def _print_json(data: Any) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _create_payload(result: CreateTaskResult) -> dict[str, Any]:
    task = result.task
    return {
        "task_id": task.id,
        "status": task.status.value,
        "type": task.type.value,
        "entry": task.entry.value if task.entry else None,
        "env": task.env,
        "project_id": task.project_id,
        "priority": task.priority,
        "created": result.created,
        "idempotency_key": task.idempotency_key,
        "stages": [stage.model_dump(mode="json") for stage in result.stages],
    }


def render_task_detail(detail: dict[str, Any]) -> None:
    task = detail["task"]
    typer.echo(
        f"{task['id']}  {task['status']}  {task['type']}  env={task['env']}  "
        f"priority={task['priority']}  current={task.get('current_stage')}"
    )
    typer.echo("阶段：")
    for stage in detail["stages"]:
        typer.echo(f"  [{stage['status']:<14}] {stage['key']:<14} attempt={stage['attempt']} {stage['name']}")
    human_tasks = detail.get("human_tasks") or []
    if human_tasks:
        typer.echo("人工待办：")
        for item in human_tasks:
            tail = f" decision={item['decision']}" if item.get("decision") else ""
            typer.echo(f"  {item['id']} [{item['status']}] {item['kind']}{tail}")
    summary = detail.get("run_summary") or {}
    if summary.get("total_runs"):
        typer.echo(
            f"运行：{summary['total_runs']} 条  by_status={summary.get('by_status')}  "
            f"verdicts={summary.get('verdicts')}  cost=${summary.get('cost_usd')}"
        )
    artifacts = detail.get("artifacts") or []
    typer.echo(f"产物：{len(artifacts)} 条；事件：{len(detail.get('events') or [])} 条")


@task_app.command("create")
def task_create(
    ctx: typer.Context,
    task_type: TaskType = typer.Option(..., "--type", help="任务类型：generate / regression / eval"),
    env: str = typer.Option(..., "--env", help="运行环境，如 demo"),
    project: str = typer.Option("demo", "--project", help="项目（默认 demo）"),
    entry: str | None = typer.Option(
        None, "--entry", help="入口：prd / dictation / test_set / eval（默认按类型）"
    ),
    file: Path | None = typer.Option(
        None, "--file", exists=True, dir_okay=False, readable=True, help="输入文件（如示例 PRD）"
    ),
    goal: str | None = typer.Option(None, "--goal", help="任务目标（默认按类型 / 文件生成）"),
    priority: str = typer.Option("P1", "--priority", help="P0 / P1 / P2 / P3"),
    source: str | None = typer.Option(None, "--source", help="来源描述（PR / CI / 文件路径）"),
    auto_start: bool = typer.Option(
        False,
        "--start",
        help="创建后立即开始执行（仅 regression / eval 生效；需要控制进程在跑内嵌 worker）",
    ),
    budget_usd: float | None = typer.Option(None, "--budget-usd", help="任务模型费用硬上限（美元）"),
    idempotency_key: str | None = typer.Option(
        None, "--idempotency-key", help="幂等键：相同键重复创建只生成一个任务"
    ),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出"),
) -> None:
    """创建任务：默认不自动执行（generate 停在 waiting_human；regression / eval 为 pending_execution）。"""
    goal_value = goal
    source_value = source
    if task_type is TaskType.generate:
        if entry is not None and entry not in ("prd", "dictation"):
            _abort("generate 任务仅支持 --entry prd / dictation", 2)
        if file is not None:
            try:
                text = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                _abort(f"读取 --file 失败：{exc}", 2)
            if not text.strip():
                _abort("--file 输入文件为空，无法作为 generate 来源", 2)
        elif not goal and not source:
            _abort("generate 任务需要 --file、--source 或 --goal 之一作为输入", 2)
    if file is not None:
        source_value = source_value or f"file:{file.as_posix()}"
        goal_value = goal_value or f"{task_type.value}：{file.name}"
    store = _open_store(ctx, db)
    try:
        result = store.create_task(
            task_type=task_type.value,
            entry=entry,
            goal=goal_value,
            project_id=project,
            env=env,
            priority=priority,
            source=source_value,
            auto_start=auto_start,
            budget=TaskBudget(limit_usd=budget_usd) if budget_usd is not None else None,
            idempotency_key=idempotency_key,
            actor="cli",
        )
    except ValidationError as exc:
        _abort("任务参数不符合契约：\n  " + "\n  ".join(validation_error_lines(exc)), 2)
    except ValueError as exc:
        _abort(f"任务参数不合法：{exc}", 2)
    finally:
        store.close()
    payload = _create_payload(result)
    logger.info(
        "cli.task_created task_id=%s status=%s created=%s",
        payload["task_id"],
        payload["status"],
        result.created,
    )
    if as_json:
        _print_json(payload)
    else:
        replay = "" if result.created else "（幂等重放，未新建）"
        typer.echo(
            f"{payload['task_id']} {payload['status']} {payload['type']} "
            f"env={payload['env']} stages={len(payload['stages'])}{replay}"
        )


@task_app.command("get")
def task_get(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., metavar="TASK_ID", help="任务 ID，如 TASK-261226-001"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出完整详情"),
) -> None:
    """查看任务状态、阶段、运行、人工待办、产物与事件。"""
    store = _open_store(ctx, db)
    try:
        detail = store.get_task_detail(task_id)
    except OrchestrationError as exc:
        _abort(str(exc), 1)
    finally:
        store.close()
    if as_json:
        _print_json(detail)
    else:
        render_task_detail(detail)


@task_app.command("start")
def task_start(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., metavar="TASK_ID", help="仅 pending_execution 任务可启动"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出"),
) -> None:
    """启动已创建的任务（pending_execution → queued）。"""
    store = _open_store(ctx, db)
    try:
        task = store.start_task(task_id, actor="cli", trigger="cli")
    except OrchestrationError as exc:
        _abort(str(exc), 1)
    finally:
        store.close()
    payload = {"task_id": task.id, "status": task.status.value}
    logger.info("cli.task_started task_id=%s", task.id)
    if as_json:
        _print_json(payload)
    else:
        typer.echo(f"{task.id} {task.status.value}")


@task_app.command("cancel")
def task_cancel(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., metavar="TASK_ID", help="任务 ID"),
    reason: str | None = typer.Option(None, "--reason", help="取消原因（写入事件与审计）"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出"),
) -> None:
    """取消任务并保留已有产物、事件与审计。"""
    store = _open_store(ctx, db)
    try:
        task = store.cancel_task(task_id, actor="cli", reason=reason or "cli cancel")
    except OrchestrationError as exc:
        _abort(str(exc), 1)
    finally:
        store.close()
    payload = {"task_id": task.id, "status": task.status.value}
    logger.info("cli.task_cancelled task_id=%s", task.id)
    if as_json:
        _print_json(payload)
    else:
        typer.echo(f"{task.id} {task.status.value}")


# ---------------------------------------------------------------- MS2：证据 / 报告 / 判定


def _evidence_store(ctx: typer.Context, root: Path | None = None) -> EvidenceStore:
    cfg = _cli_ctx(ctx).config
    return EvidenceStore(
        resolve_evidence_root(cfg, root),
        body_max_bytes=cfg.evidence.body_max_kb * 1024,
        full_retention_days=cfg.evidence.full_retention_days,
        summary_retention_days=cfg.evidence.summary_retention_days,
        hash_retention_days=cfg.evidence.hash_retention_days,
    )


@evidence_app.command("verify")
def evidence_verify(
    ctx: typer.Context,
    root: Path | None = typer.Option(None, "--root", help="证据库根目录（默认取配置 evidence.root）"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出校验结果"),
) -> None:
    """重算全部证据包 manifest 哈希与每项 blob 的 sha256 / size（不可篡改校验）。"""
    store = _open_store(ctx, db)
    try:
        evidence = _evidence_store(ctx, root)
        records = store.list_evidence_pack_records()
        checks: list[dict[str, Any]] = []
        ok = True
        for record in records:
            pack = store.get_evidence_pack(record["id"])["pack"]
            result = evidence.verify_pack(pack)
            if content_hash(pack) != record["manifest_hash"]:
                result["ok"] = False
                result["problems"] = [
                    *result["problems"],
                    f"落库 manifest_hash 与重算哈希不一致：{record['manifest_hash']}",
                ]
            result["task_id"] = record["task_id"]
            result["run_id"] = record["run_id"]
            result["case_id"] = record["case_id"]
            checks.append(result)
            ok = ok and bool(result["ok"])
    finally:
        store.close()
    payload = {
        "ok": ok,
        "root": str(evidence.root),
        "packs": len(checks),
        "items": sum(int(item["items"]) for item in checks),
        "results": checks,
    }
    logger.info("cli.evidence_verified ok=%s packs=%s", ok, len(checks))
    if as_json:
        _print_json(payload)
    else:
        typer.echo(f"证据包：{payload['packs']} 个 / {payload['items']} 项证据  {'OK' if ok else 'FAIL'}")
        for item in checks:
            typer.echo(
                f"  [{'OK' if item['ok'] else 'FAIL'}] {item['pack_id']} {item['case_id']} "
                f"completeness={item['completeness']} sha={item['manifest_hash'][:12]}…"
            )
            for problem in item["problems"]:
                typer.echo(f"      - {problem}", err=True)
    if not ok:
        raise typer.Exit(code=1)


def _run_evidence_cleanup(
    ctx: typer.Context,
    *,
    dry_run: bool,
    root: Path | None,
    db: Path | None,
    as_json: bool,
) -> None:
    store = _open_store(ctx, db)
    try:
        packs = store.list_evidence_packs()
        result = _evidence_store(ctx, root).apply_retention(packs, dry_run=dry_run)
    finally:
        store.close()
    logger.info(
        "cli.evidence_gc dry_run=%s expired=%s deleted=%s freed=%s full_retention_days=%s "
        "summary_retention_days=%s hash_retention_days=%s",
        dry_run,
        result["expired_blobs"],
        result["deleted_blobs"],
        result["freed_bytes"],
        result["full_retention_days"],
        result["summary_retention_days"],
        result["hash_retention_days"],
    )
    if as_json:
        _print_json(result)
    else:
        mode = "演练（未删除）" if dry_run else "已清理"
        typer.echo(
            f"证据清理（{mode}）：扫描 {result['packs_scanned']} 个证据包，"
            f"过期 blob {result['expired_blobs']} 个 / {result['expired_bytes']} 字节，"
            f"删除 {result['deleted_blobs']} 个 / 释放 {result['freed_bytes']} 字节"
        )
        hash_note = (
            "长期保留（hash_retention_days=0，不清理）"
            if result["hash_retention_days"] == 0
            else f"长期保留（hash_retention_days={result['hash_retention_days']} 不执行删除）"
        )
        typer.echo(
            f"保留策略：full={result['full_retention_days']} 天，"
            f"summary={result['summary_retention_days']} 天，hash={hash_note}"
        )
        tiers = result["tiers"]
        full_tier = tiers["full"]
        summary_tier = tiers["summary"]
        hash_tier = tiers["hash"]
        typer.echo(
            f"分层：full 删除 {full_tier['deleted_blobs']} / 过期 {full_tier['expired_blobs']}；"
            f"summary 删除 {summary_tier['deleted_blobs']} / 过期 {summary_tier['expired_blobs']}；"
            f"hash/manifest 保留 {hash_tier['kept_manifests']} 个（永不删除）"
        )
        for warning in result["warnings"]:
            typer.echo(f"  ! {warning}", err=True)
        for item in result["candidates"]:
            typer.echo(f"  - [{item['tier']}] {item['sha256'][:16]}… ({item['size_bytes']} 字节)")


@evidence_app.command("gc")
def evidence_gc(
    ctx: typer.Context,
    dry_run: bool = typer.Option(False, "--dry-run", help="只列出将清理的 blob，不删除"),
    root: Path | None = typer.Option(None, "--root", help="证据库根目录（默认取配置 evidence.root）"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出清理结果"),
) -> None:
    """按分层保留策略清理过期证据 blob（manifest 与被引用的 blob 永不删除）。"""
    _run_evidence_cleanup(ctx, dry_run=dry_run, root=root, db=db, as_json=as_json)


@evidence_app.command("cleanup")
def evidence_cleanup(
    ctx: typer.Context,
    dry_run: bool = typer.Option(False, "--dry-run", help="只列出将清理的 blob，不删除"),
    root: Path | None = typer.Option(None, "--root", help="证据库根目录（默认取配置 evidence.root）"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出清理结果"),
) -> None:
    """证据分层清理命令（G5-0 / T5-3 接线入口；与 `evidence gc` 等价）。"""
    _run_evidence_cleanup(ctx, dry_run=dry_run, root=root, db=db, as_json=as_json)


def render_report(report: dict[str, Any]) -> None:
    task = report.get("task") or {}
    summary = report.get("summary") or {}
    typer.echo(
        f"任务 {task.get('id')} [{task.get('status')}] {task.get('type')} env={task.get('env')} "
        f"goal={task.get('goal')}"
    )
    outcomes = " ".join(f"{key}={value}" for key, value in (summary.get("by_outcome") or {}).items())
    typer.echo(
        f"运行 {summary.get('total_runs', 0)} 条；判定：{outcomes}；问题 {summary.get('issues', 0)} 条；"
        f"人工确认 {summary.get('confirmations')}；待确认 {summary.get('human_tasks_pending', 0)} 条"
    )
    for run in report.get("runs") or []:
        verdict = run.get("verdict") or {}
        pack = run.get("evidence_pack") or {}
        typer.echo(
            f"- {run.get('run_id')} case={verdict.get('case_id')} outcome={verdict.get('outcome')} "
            f"completeness={pack.get('completeness')} verdict={verdict.get('id')} "
            f"reasons={','.join(verdict.get('reason_codes') or []) or '-'}"
        )
        if verdict.get("summary"):
            typer.echo(f"    摘要：{verdict['summary']}")
        for assertion in run.get("evaluations") or []:
            if assertion.get("status") != "matched":
                typer.echo(
                    f"    断言 {assertion.get('key')} {assertion.get('kind')}: "
                    f"expected={assertion.get('expected')!r} actual={assertion.get('actual')!r} "
                    f"[{assertion.get('status')}] {assertion.get('reason_code') or ''}"
                )
        for confirmation in run.get("confirmations") or []:
            typer.echo(
                f"    审计 {confirmation.get('action')} actor={confirmation.get('actor')} "
                f"at={confirmation.get('timestamp')} "
                f"evidence={str(confirmation.get('evidence_hash') or '')[:12]}…"
            )


@report_app.command("get")
def report_get(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., metavar="TASK_ID", help="任务 ID"),
    run_id: str | None = typer.Option(None, "--run", help="只看某个 Run"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出完整报告"),
) -> None:
    """查看任务 / 单 Run 的报告聚合（判定、断言 expected/actual、证据包与确认审计）。"""
    store = _open_store(ctx, db)
    try:
        report = store.build_report(task_id, run_id=run_id)
    except OrchestrationError as exc:
        _abort(str(exc), 1)
    finally:
        store.close()
    if as_json:
        _print_json(report)
    else:
        render_report(report)


@verdict_app.command("confirm")
def verdict_confirm(
    ctx: typer.Context,
    verdict_id: str = typer.Argument(..., metavar="VERDICT_ID", help="判定 ID，如 VRD-261226-001"),
    comment: str | None = typer.Option(None, "--comment", help="确认备注"),
    actor: str = typer.Option("cli", "--actor", help="确认人（写入审计）"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出"),
) -> None:
    """人工确认当前判定：只追加 verdict.confirm 审计（含确认人、证据 hash、时间）。"""
    _verdict_decision(
        ctx, verdict_id, decision="confirm", comment=comment, actor=actor, db=db, as_json=as_json
    )


@verdict_app.command("reject")
def verdict_reject(
    ctx: typer.Context,
    verdict_id: str = typer.Argument(..., metavar="VERDICT_ID", help="判定 ID"),
    comment: str | None = typer.Option(None, "--comment", help="否决原因"),
    actor: str = typer.Option("cli", "--actor", help="否决人（写入审计）"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出"),
) -> None:
    """人工否决当前判定：只追加 verdict.reject 审计（含否决人、证据 hash、时间）。"""
    _verdict_decision(
        ctx, verdict_id, decision="reject", comment=comment, actor=actor, db=db, as_json=as_json
    )


def _verdict_decision(
    ctx: typer.Context,
    verdict_id: str,
    *,
    decision: str,
    comment: str | None,
    actor: str,
    db: Path | None,
    as_json: bool,
) -> None:
    store = _open_store(ctx, db)
    try:
        payload = store.confirm_verdict(verdict_id, decision=decision, comment=comment, actor=actor)
    except OrchestrationError as exc:
        _abort(str(exc), 1)
    finally:
        store.close()
    logger.info(
        "cli.verdict_%s verdict_id=%s actor=%s audit=%s",
        decision,
        verdict_id,
        actor,
        payload["audit_id"],
    )
    if as_json:
        _print_json(payload)
    else:
        typer.echo(
            f"{payload['action']} {payload['verdict_id']} outcome={payload['outcome']} "
            f"actor={payload['actor']} evidence={payload['evidence_hash'][:12]}… audit={payload['audit_id']}"
        )


@verdict_app.command("override")
def verdict_override(
    ctx: typer.Context,
    verdict_id: str = typer.Argument(..., metavar="VERDICT_ID", help="被改判的判定 ID"),
    outcome: str = typer.Option(
        ..., "--outcome", help="改判后的结果：pass / fail / cannot_verify / blocked / error"
    ),
    comment: str = typer.Option(..., "--comment", help="改判原因（必填）"),
    actor: str = typer.Option("cli", "--actor", help="改判人（写入审计）"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出"),
) -> None:
    """改判：追加新 Verdict（supersedes 旧判定）并写 verdict.override 审计；原判定不可改。"""
    store = _open_store(ctx, db)
    try:
        row = store.override_verdict(verdict_id, outcome=outcome, comment=comment, actor=actor)
    except OrchestrationError as exc:
        _abort(str(exc), 1)
    finally:
        store.close()
    logger.info(
        "cli.verdict_override verdict_id=%s new_verdict_id=%s outcome=%s actor=%s",
        verdict_id,
        row["verdict_id"],
        row["outcome"],
        actor,
    )
    if as_json:
        _print_json(row)
    else:
        typer.echo(
            f"改判 {verdict_id} → {row['verdict_id']} outcome={row['outcome']} actor={actor} "
            f"evidence={row['evidence_hash'][:12]}…"
        )


@app.command("run")
def run_cmd(
    ctx: typer.Context,
    set_id: str = typer.Option(..., "--set", help="测试集名称或 ID"),
    env: str = typer.Option(..., "--env", help="运行环境（Phase 0 仅 demo）"),
    start: bool = typer.Option(False, "--start", help="求值集合 → 生成运行清单 → 入队并启动任务"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出"),
) -> None:
    """按测试集求值生成运行清单并创建回归 Run；`--start` 启动该任务下全部待执行 Run。"""
    from traceproof.api.run_routes import enqueue_run

    cfg = _cli_ctx(ctx).config
    store = _open_store(ctx, db)
    try:
        payload = enqueue_run(store, config=cfg, env=env, set_id=set_id, actor="cli")
        if start:
            store.start_task(payload["task_id"], actor="cli", trigger="cli")
    except OrchestrationError as exc:
        _abort(str(exc), 1)
    except ValidationError as exc:
        _abort("运行参数不符合契约：\n  " + "\n  ".join(validation_error_lines(exc)), 2)
    except ValueError as exc:
        _abort(f"运行参数不合法：{exc}", 2)
    finally:
        store.close()
    logger.info(
        "cli.run_created run_id=%s task_id=%s start=%s",
        payload["run_id"],
        payload["task_id"],
        start,
    )
    if as_json:
        _print_json(payload)
    else:
        typer.echo(
            f"运行 {payload['run_id']} 已入队（status=queued，task={payload['task_id']}，"
            f"manifest={payload['manifest_id']}）"
        )


@app.command("eval")
def eval_cmd(
    ctx: typer.Context,
    benchmark: str = typer.Option(..., "--benchmark", help="基准名称，如 seed-demo"),
    start: bool = typer.Option(False, "--start", help="立即执行评测"),
    repeat: int = typer.Option(1, "--repeat", min=1, max=5, help="同条件重复次数（1..5）"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出评测详情"),
) -> None:
    """创建 / 启动种子缺陷基准评测（T5-5）。"""
    from traceproof.evaluation import create_eval_run
    from traceproof.orchestrator.regression import build_evidence_store

    cfg = _cli_ctx(ctx).config
    try:
        payload = EvalRunCreate(benchmark=benchmark, repeat=repeat)
    except ValidationError as exc:
        _abort("评测参数不符合契约：\n  " + "\n  ".join(validation_error_lines(exc)), 2)
    store = _open_store(ctx, db)
    try:
        evidence = build_evidence_store(cfg)
        detail = create_eval_run(store, cfg, evidence, payload, execute=start)
    except OrchestrationError as exc:
        _abort(str(exc), 1)
    finally:
        store.close()

    logger.info(
        "cli.eval_run eval_id=%s benchmark=%s start=%s status=%s",
        detail.id,
        detail.benchmark,
        start,
        detail.status,
    )
    if as_json:
        _print_json(detail.model_dump(mode="json"))
    elif not start:
        typer.echo(f"评测 {detail.id} 已创建（status={detail.status}，benchmark={detail.benchmark}）")
    else:
        typer.echo(
            f"评测 {detail.id}  status={detail.status}  benchmark={detail.benchmark}  "
            f"repeat={detail.config.get('repeat', 1)}"
        )
        for name, value in detail.metrics.items():
            typer.echo(f"  {name}: {value}")
        if detail.error:
            typer.echo(f"  错误：{detail.error.get('message')}", err=True)
    if start and detail.status != "completed":
        _abort(f"评测 {detail.id} 未完成：status={detail.status}", 1)
    gate = detail.config.get("gate")
    if start and isinstance(gate, dict) and gate.get("passed") is False:
        failed_metrics = gate.get("failed_metrics")
        names = ", ".join(str(item) for item in failed_metrics) if isinstance(failed_metrics, list) else ""
        _abort(
            f"评测 {detail.id} 未通过门禁（benchmark_gate_failed）：{names or '见指标'}",
            1,
        )


@audit_app.command("verify")
def audit_verify(
    ctx: typer.Context,
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出校验结果"),
) -> None:
    """校验事件链与审计链的 prev_hash 连续性与内容 hash（I8）。"""
    cfg = _cli_ctx(ctx).config
    path = resolve_db_path(cfg, db)
    store = OrchestrationStore(path)
    try:
        report = store.verify_chains()
    finally:
        store.close()
    report["db"] = str(path)
    if as_json:
        _print_json(report)
    else:
        event = report["event"]
        audit = report["audit"]
        typer.echo(
            f"事件链：{event['count']} 条  {'OK' if event['ok'] else 'FAIL'}  head={event['head_hash']}"
        )
        typer.echo(
            f"审计链：{audit['count']} 条  {'OK' if audit['ok'] else 'FAIL'}  head={audit['head_hash']}"
        )
        for kind in ("event", "audit"):
            for problem in report[kind]["problems"]:
                typer.echo(f"  - [{kind}] {problem}", err=True)
    logger.info(
        "cli.audit_verified ok=%s events=%s audits=%s",
        report["ok"],
        report["event"]["count"],
        report["audit"]["count"],
    )
    if not report["ok"]:
        raise typer.Exit(code=1)


@db_app.command("upgrade")
def db_upgrade(
    ctx: typer.Context,
    db: Path | None = typer.Option(None, "--db", help="SQLite 状态库路径（默认取配置 storage.db_path）"),
) -> None:
    """把 SQLite 状态库迁移到最新 schema（Alembic head）。"""
    cfg = _cli_ctx(ctx).config
    path = resolve_db_path(cfg, db)
    upgrade_db(path)
    revision = current_revision(path)
    logger.info("cli.db_upgraded db=%s revision=%s", str(path), revision)
    typer.echo(f"已迁移 {path} → {revision}")


@contracts_app.command("list")
def contracts_list() -> None:
    """列出契约 v0 的模型（类型名 → 模型类）。"""
    for name, model in SCHEMA_MODELS.items():
        typer.echo(f"{name:<18} {model.__name__}")


@contracts_app.command("export")
def contracts_export(
    out: Path | None = typer.Option(None, "--out", help="输出目录（默认仓库根 schemas/）"),
    check: bool = typer.Option(False, "--check", help="只校验现有文件是否最新，不写入"),
) -> None:
    """导出（或校验）契约 v0 的 JSON Schema 到 `schemas/*.schema.json`。"""
    target = (out or default_schema_dir()).resolve()
    if check:
        problems = check_schemas(target)
        if problems:
            for problem in problems:
                typer.echo(f"- {problem}", err=True)
            typer.echo("契约 Schema 需重新生成：traceproof contracts export", err=True)
            logger.error("contracts.schemas_stale count=%s dir=%s", len(problems), target)
            raise typer.Exit(code=1)
        typer.echo(f"契约 Schema 最新：{len(SCHEMA_MODELS)} 个（{target}）")
        return
    written = export_schemas(target)
    logger.info("contracts.schemas_exported count=%s dir=%s", len(written), target)
    typer.echo(f"已导出 {len(written)} 个契约 Schema → {target}")


@contracts_app.command("validate")
def contracts_validate(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="待校验 JSON 文件"),
    schema_type: str = typer.Option(..., "--type", help=f"契约类型：{', '.join(SCHEMA_MODELS)}"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 输出校验结果"),
) -> None:
    """按契约 v0 模型校验一个 JSON 文件（退出码 0 通过 / 1 失败 / 2 输入错误）。"""
    if schema_type not in SCHEMA_MODELS:
        allowed = ", ".join(SCHEMA_MODELS)
        typer.echo(f"未知契约类型 {schema_type}；可选：{allowed}", err=True)
        raise typer.Exit(code=2)
    try:
        raw = file.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.error("contracts.invalid_json file=%s error=%s", file, exc)
        typer.echo(f"无法读取 JSON：{exc}", err=True)
        raise typer.Exit(code=2) from None
    model = SCHEMA_MODELS[schema_type]
    try:
        model.model_validate(data)
    except ValidationError as exc:
        lines = validation_error_lines(exc)
        if as_json:
            typer.echo(
                json.dumps(
                    {"ok": False, "type": schema_type, "file": str(file), "errors": lines},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            typer.echo(f"校验失败：{file} 不符合 {schema_type}（{len(lines)} 处）", err=True)
            for line in lines[:20]:
                typer.echo(f"  - {line}", err=True)
            if len(lines) > 20:
                typer.echo(f"  … 另有 {len(lines) - 20} 处", err=True)
        logger.warning("contracts.invalid file=%s type=%s errors=%s", file, schema_type, len(lines))
        raise typer.Exit(code=1) from None
    if as_json:
        typer.echo(
            json.dumps(
                {"ok": True, "type": schema_type, "file": str(file)},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        typer.echo(f"OK {schema_type} {file}")
    logger.info("contracts.valid file=%s type=%s", file, schema_type)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
