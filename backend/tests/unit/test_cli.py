"""G0-2 CLI 骨架：命令注册、骨架命令退出码、doctor 渲染/JSON、日志与 trace_id。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

import traceproof.cli as cli
from traceproof.doctor import CheckResult, DoctorReport

runner = CliRunner()


def _empty_config(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    return path


def _combined(result: object) -> str:
    return (getattr(result, "stdout", "") or "") + (getattr(result, "stderr", "") or "")


def _json_logs(text: str) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def test_root_help_lists_commands() -> None:
    result = runner.invoke(cli.app, ["--help"], env={"COLUMNS": "200", "NO_COLOR": "1"})
    assert result.exit_code == 0
    for name in ("start", "doctor", "task", "run", "eval", "audit", "db"):
        assert name in result.stdout


@pytest.mark.parametrize(
    ("args", "label"),
    [
        (["task", "--help"], ("create", "get", "start", "cancel")),
        (["run", "--help"], ("--set", "--env", "--start")),
        (["eval", "--help"], ("--benchmark", "--start")),
    ],
)
def test_subcommand_help_exposes_contract_options(args: list[str], label: tuple[str, ...]) -> None:
    result = runner.invoke(cli.app, args, env={"COLUMNS": "200", "NO_COLOR": "1"})
    assert result.exit_code == 0
    for needle in label:
        assert needle in result.stdout


def test_implemented_eval_command_creates_pending_run(tmp_path: Path) -> None:
    """`eval` 已由 MS5 T5-5 落地，不再是骨架命令：不带 `--start` 时创建 pending 运行。"""

    result = runner.invoke(
        cli.app,
        [
            "--config",
            str(_empty_config(tmp_path)),
            "eval",
            "--benchmark",
            "seed-demo",
            "--db",
            str(tmp_path / "eval.db"),
        ],
    )
    assert result.exit_code == 0, _combined(result)
    assert "status=pending" in _combined(result)


def test_implemented_run_command_reports_missing_set(tmp_path: Path) -> None:
    """`run` 已由 MS4 T4-8 落地，不再是骨架命令：空库时按业务错误退出 1。"""

    result = runner.invoke(
        cli.app,
        [
            "--config",
            str(_empty_config(tmp_path)),
            "run",
            "--set",
            "core",
            "--env",
            "demo",
            "--start",
        ],
    )
    assert result.exit_code == 1
    assert "不存在" in result.output


def test_config_error_exits_2_and_logs_json(tmp_path: Path) -> None:
    missing = tmp_path / "missing.toml"
    result = runner.invoke(cli.app, ["--config", str(missing), "doctor"])
    assert result.exit_code == 2
    combined = _combined(result)
    assert "配置错误" in combined
    logs = _json_logs(combined)
    assert any(str(entry.get("event", "")).startswith("config.invalid") for entry in logs)
    assert all(str(entry.get("trace_id", "")).startswith("tr_") for entry in logs)


def test_invalid_log_level_exits_2(tmp_path: Path) -> None:
    result = runner.invoke(
        cli.app, ["--config", str(_empty_config(tmp_path)), "--log-level", "LOUD", "doctor"]
    )
    assert result.exit_code == 2
    assert "未知日志级别" in _combined(result)


def test_doctor_json_output_and_trace_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = _empty_config(tmp_path)
    report = DoctorReport(
        checks=(
            CheckResult("python", "pass", "Python 3.12"),
            CheckResult("build_chain", "warn", "web/dist 未构建", fix="pnpm --dir web build"),
        )
    )
    monkeypatch.setattr(cli, "run_doctor", lambda cfg, timeout: report)

    result = runner.invoke(
        cli.app,
        ["--config", str(empty), "--trace-id", "tr_fixed_001", "doctor", "--json"],
    )
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["ok"] is True
    assert data["all_green"] is False
    assert data["summary"] == {"pass": 1, "warn": 1, "fail": 0}
    assert [c["name"] for c in data["checks"]] == ["python", "build_chain"]

    logs = _json_logs(result.stderr)
    assert logs and all(entry["trace_id"] == "tr_fixed_001" for entry in logs)
    assert any(str(entry["event"]).startswith("doctor.completed pass=1 warn=1 fail=0") for entry in logs)


def test_doctor_plain_render_and_fail_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = _empty_config(tmp_path)
    report = DoctorReport(
        checks=(
            CheckResult("python", "pass", "Python 3.12"),
            CheckResult("build_chain", "warn", "web/dist 未构建", fix="pnpm --dir web build"),
            CheckResult("model", "fail", "模型未配置", fix="配置 [model]"),
        )
    )
    monkeypatch.setattr(cli, "run_doctor", lambda cfg, timeout: report)

    result = runner.invoke(cli.app, ["--config", str(empty), "doctor"])
    assert result.exit_code == 1
    assert "[PASS] python" in result.stdout
    assert "[WARN] build_chain" in result.stdout
    assert "[FAIL] model" in result.stdout
    assert "修复：pnpm --dir web build" in result.stdout
    assert "修复：配置 [model]" in result.stdout
    assert "结果：1 通过 / 1 警告 / 1 失败" in result.stdout
    assert str(empty) in result.stdout


def test_doctor_passes_timeout_option(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, float] = {}

    def fake(cfg: object, timeout: float) -> DoctorReport:
        seen["timeout"] = timeout
        return DoctorReport(checks=(CheckResult("python", "pass", "ok"),))

    monkeypatch.setattr(cli, "run_doctor", fake)
    result = runner.invoke(cli.app, ["--config", str(_empty_config(tmp_path)), "doctor", "--timeout", "2.5"])
    assert result.exit_code == 0
    assert seen["timeout"] == 2.5


def test_env_config_path_is_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "custom.toml"
    path.write_text("[worker]\nconcurrency = 3\n", encoding="utf-8")

    captured: dict[str, object] = {}

    def fake(cfg: object, timeout: float) -> DoctorReport:
        captured["concurrency"] = cfg.worker.concurrency  # type: ignore[attr-defined]
        return DoctorReport(checks=(CheckResult("python", "pass", "ok"),))

    monkeypatch.setattr(cli, "run_doctor", fake)
    result = runner.invoke(
        cli.app,
        ["doctor", "--json"],
        env={"TRACEPROOF_CONFIG": str(path), "TRACEPROOF_WORKER__CONCURRENCY": "4"},
    )
    assert result.exit_code == 0
    assert captured["concurrency"] == 4
