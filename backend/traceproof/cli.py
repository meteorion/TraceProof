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
from traceproof.config import AppConfig, ConfigError, load_config, resolve_config_path, resolve_db_path
from traceproof.core.contracts.base import validation_error_lines
from traceproof.core.contracts.orchestration import TaskBudget
from traceproof.core.contracts.schema_export import (
    SCHEMA_MODELS,
    check_schemas,
    default_schema_dir,
    export_schemas,
)
from traceproof.db.migrate import current_revision, upgrade_db
from traceproof.doctor import DoctorReport, run_doctor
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
app.add_typer(contracts_app, name="contracts")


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


@app.command("run")
def run_cmd(
    ctx: typer.Context,
    set_id: str = typer.Option(..., "--set", help="测试集名称或 ID"),
    env: str = typer.Option(..., "--env", help="运行环境"),
    start: bool = typer.Option(False, "--start", help="求值集合 → 生成运行清单 → 立即执行"),
) -> None:
    """[骨架] 按测试集求值生成运行清单并执行回归。"""
    _not_implemented("run", "MS4 / G4-5 接入集合求值、清单与 Runner 后可用")


@app.command("eval")
def eval_cmd(
    ctx: typer.Context,
    benchmark: str = typer.Option(..., "--benchmark", help="基准名称，如 seed-demo"),
    start: bool = typer.Option(False, "--start", help="立即执行评测"),
) -> None:
    """[骨架] 运行种子缺陷基准评测。"""
    _not_implemented("eval", "MS5 / G5-3 接入种子缺陷基准后可用")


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
