"""Typer CLI（G0-2 骨架）。

已实现：`start`（启动单控制进程）、`doctor`（环境自检）。
骨架：`task create/get/start/cancel`、`run`、`eval`、`audit verify` —— 参数契约按执行计划 §6.3
先固定，真正接入在 MS1（G1-4）/ MS4（G4-5）/ MS5（G5-3）。

约定：业务结果输出到 stdout；结构化 JSON 日志输出到 stderr（每条带 `trace_id`）。
"""

from __future__ import annotations

import json
import socket
import uuid
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import NoReturn

import typer
import uvicorn
from pydantic import ValidationError

from traceproof import __version__
from traceproof.config import AppConfig, ConfigError, load_config, resolve_config_path
from traceproof.core.contracts.base import validation_error_lines
from traceproof.core.contracts.schema_export import (
    SCHEMA_MODELS,
    check_schemas,
    default_schema_dir,
    export_schemas,
)
from traceproof.doctor import DoctorReport, run_doctor
from traceproof.logging import configure_logging, get_logger, set_trace_id

logger = get_logger("cli")

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="TraceProof — 自用 UI 测试用例生成与管控工具（Phase 0 CLI 骨架）",
)
task_app = typer.Typer(no_args_is_help=True, help="任务创建 / 查询 / 启动 / 取消（MS1 / G1-4 实现）")
audit_app = typer.Typer(no_args_is_help=True, help="审计哈希链校验（MS1 / G1-2 实现）")
contracts_app = typer.Typer(no_args_is_help=True, help="契约 v0：导出 JSON Schema、校验样例（G0-4）")
app.add_typer(task_app, name="task")
app.add_typer(audit_app, name="audit")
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


@task_app.command("create")
def task_create(
    ctx: typer.Context,
    task_type: TaskType = typer.Option(..., "--type", help="任务类型：generate / regression / eval"),
    project: str = typer.Option(..., "--project", help="项目"),
    env: str = typer.Option(..., "--env", help="环境"),
    entry: str = typer.Option("prd", "--entry", help="生成入口（Phase 0 为 prd）"),
    file: Path | None = typer.Option(None, "--file", help="输入文件（如示例 PRD）"),
) -> None:
    """[骨架] 创建任务；默认不自动执行，显式 start 才执行。"""
    _not_implemented("task create", "MS1 / G1-4 接入 POST /api/tasks 后可用")


@task_app.command("get")
def task_get(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., metavar="TASK_ID", help="任务 ID，如 TASK-261228-001"),
) -> None:
    """[骨架] 查看任务状态、阶段、人工待办与事件。"""
    _not_implemented("task get", "MS1 / G1-4 接入 GET /api/tasks/{id} 后可用")


@task_app.command("start")
def task_start(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., metavar="TASK_ID", help="仅 pending_execution 任务可启动"),
) -> None:
    """[骨架] 启动已创建的任务。"""
    _not_implemented("task start", "MS1 / G1-4 接入 POST /api/tasks/{id}/start 后可用")


@task_app.command("cancel")
def task_cancel(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., metavar="TASK_ID", help="任务 ID"),
) -> None:
    """[骨架] 取消任务并保留已有产物。"""
    _not_implemented("task cancel", "MS1 / G1-4 接入 POST /api/tasks/{id}/cancel 后可用")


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
def audit_verify(ctx: typer.Context) -> None:
    """[骨架] 校验事件与审计哈希链。"""
    _not_implemented("audit verify", "MS1 / G1-2 接入事件哈希链后可用")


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
