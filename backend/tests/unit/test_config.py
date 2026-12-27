"""G0-2 配置加载：默认值、TOML、环境变量覆盖与错误信息。"""

from __future__ import annotations

from pathlib import Path

import pytest

from traceproof.config import (
    AppConfig,
    ConfigError,
    env_overrides,
    load_config,
    resolve_config_path,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_match_plan_table() -> None:
    cfg = AppConfig()
    assert (cfg.server.host, cfg.server.port) == ("127.0.0.1", 8765)
    assert cfg.worker.concurrency == 1
    assert (
        cfg.runner.parallel,
        cfg.runner.case_timeout_s,
        cfg.runner.max_retries,
        cfg.runner.allow_real_env,
    ) == (2, 120, 1, False)
    assert (cfg.budget.task_usd, cfg.budget.day_usd) == (1.0, 10.0)
    ev = cfg.evidence
    assert (
        ev.body_max_kb,
        ev.full_retention_days,
        ev.summary_retention_days,
        ev.hash_retention_days,
        ev.record_video,
    ) == (
        256,
        30,
        180,
        0,
        False,
    )
    sb = cfg.sandbox
    assert (
        sb.image,
        sb.read_only_root,
        sb.tmpfs,
        sb.cpus,
        sb.memory_mb,
        sb.timeout_s,
        sb.egress_allowlist,
    ) == (
        "traceproof-runner:local",
        True,
        "/tmp:rw,noexec,nosuid,size=64m",
        1.0,
        512,
        300,
        "demo-sut",
    )
    assert cfg.dry_run.attempts == 2
    assert (cfg.model.base_url, cfg.model.model, cfg.model.api_key_env) == (
        "",
        "",
        "TRACEPROOF_MODEL_API_KEY",
    )


def test_repo_config_matches_defaults() -> None:
    cfg = load_config(REPO_ROOT / "config.toml", env={})
    defaults = AppConfig()
    # [model] 允许仓库本地指定提供方（密钥本体仍只经环境变量）；
    # [runner].explore_allowed_domains 是本机探索白名单（默认留空，仓库配置可按需放开外域）。
    # 其余段必须与计划默认一致。
    assert cfg.model.base_url.startswith("https://")
    assert cfg.model.model
    assert cfg.model.api_key_env
    actual = cfg.model_dump(exclude={"model"})
    actual["runner"].pop("explore_allowed_domains", None)
    expected = defaults.model_dump(exclude={"model"})
    expected["runner"].pop("explore_allowed_domains", None)
    assert actual == expected


def test_file_override_keeps_other_defaults(tmp_path: Path) -> None:
    path = _write(tmp_path, "[server]\nport = 9001\n\n[budget]\ntask_usd = 2.5\nday_usd = 20.0\n")
    cfg = load_config(path, env={})
    assert cfg.server.port == 9001
    assert cfg.server.host == "127.0.0.1"
    assert cfg.worker.concurrency == 1
    assert cfg.budget.task_usd == 2.5
    assert cfg.evidence.record_video is False


def test_env_nested_override_and_type_coercion(tmp_path: Path) -> None:
    path = _write(tmp_path, "")
    env = {
        "TRACEPROOF_SERVER__PORT": "9002",
        "TRACEPROOF_WORKER__CONCURRENCY": "3",
        "TRACEPROOF_EVIDENCE__RECORD_VIDEO": "true",
        "TRACEPROOF_BUDGET__TASK_USD": "0.5",
        "TRACEPROOF_RUNNER__ALLOW_REAL_ENV": "1",
        "TRACEPROOF_DRY_RUN__ATTEMPTS": "3",
        "TRACEPROOF_SANDBOX__MEMORY_MB": "768",
        "TRACEPROOF_SANDBOX__EGRESS_ALLOWLIST": "demo-sut,api.example",
        "TRACEPROOF_EVIDENCE__HASH_RETENTION_DAYS": "30",
    }
    cfg = load_config(path, env=env)
    assert cfg.server.port == 9002 and isinstance(cfg.server.port, int)
    assert cfg.worker.concurrency == 3
    assert cfg.evidence.record_video is True
    assert cfg.budget.task_usd == 0.5
    assert cfg.runner.allow_real_env is True
    assert cfg.dry_run.attempts == 3
    assert cfg.sandbox.memory_mb == 768
    assert cfg.sandbox.egress_allowlist == "demo-sut,api.example"
    assert cfg.evidence.hash_retention_days == 30


def test_env_alias_port_host_wins_over_generic(tmp_path: Path) -> None:
    path = _write(tmp_path, "")
    env = {
        "TRACEPROOF_SERVER__PORT": "9002",
        "TRACEPROOF_PORT": "9003",
        "TRACEPROOF_HOST": "127.0.0.2",
    }
    cfg = load_config(path, env=env)
    assert cfg.server.port == 9003
    assert cfg.server.host == "127.0.0.2"


def test_env_overrides_ignores_unrelated_variables() -> None:
    env = {
        "TRACEPROOF_TRACE_ID": "tr_x",
        "TRACEPROOF_CONFIG": "x.toml",
        "TRACEPROOF_MODEL_API_KEY": "secret",
        "TRACEPROOF_LOG": "info",
        "PATH": "/usr/bin",
    }
    assert env_overrides(env) == {}


def test_unknown_toml_key_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, "[server]\nprot = 9000\n")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path, env={})
    message = str(excinfo.value)
    assert "server.prot" in message
    assert "Extra inputs are not permitted" in message or "extra" in message.lower()


def test_unknown_env_section_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, "")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path, env={"TRACEPROOF_SREVER__PORT": "9000"})
    assert "srever" in str(excinfo.value)
    assert "Extra inputs are not permitted" in str(excinfo.value)


def test_invalid_type_in_env_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, "")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path, env={"TRACEPROOF_SERVER__PORT": "abc"})
    assert "server.port" in str(excinfo.value)


def test_port_range_enforced(tmp_path: Path) -> None:
    path = _write(tmp_path, "")
    with pytest.raises(ConfigError):
        load_config(path, env={"TRACEPROOF_SERVER__PORT": "70000"})


def test_evidence_retention_rule(tmp_path: Path) -> None:
    path = _write(tmp_path, "[evidence]\nfull_retention_days = 200\nsummary_retention_days = 100\n")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path, env={})
    assert "不能小于" in str(excinfo.value)


def test_budget_day_not_below_task(tmp_path: Path) -> None:
    path = _write(tmp_path, "[budget]\ntask_usd = 5.0\nday_usd = 1.0\n")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path, env={})
    assert "budget.day_usd" in str(excinfo.value)


def test_invalid_toml_syntax_reports_path(tmp_path: Path) -> None:
    path = _write(tmp_path, "[server\nport = 1\n")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path, env={})
    message = str(excinfo.value)
    assert "TOML 语法错误" in message
    assert "config.toml" in message


def test_explicit_missing_path_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="配置文件不存在"):
        resolve_config_path(tmp_path / "nope.toml", env={})


def test_env_config_path_used_and_must_exist(tmp_path: Path) -> None:
    path = _write(tmp_path, "[worker]\nconcurrency = 4\n")
    assert resolve_config_path(None, env={"TRACEPROOF_CONFIG": str(path)}) == path
    cfg = load_config(env={"TRACEPROOF_CONFIG": str(path)})
    assert cfg.worker.concurrency == 4
    with pytest.raises(ConfigError, match="TRACEPROOF_CONFIG"):
        resolve_config_path(None, env={"TRACEPROOF_CONFIG": str(tmp_path / "missing.toml")})


def test_cwd_config_preferred_over_repo_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    local = _write(tmp_path, "[server]\nport = 8123\n")
    monkeypatch.chdir(tmp_path)
    assert resolve_config_path(None, env={}) == local
    assert load_config(env={}).server.port == 8123


def test_discover_false_uses_defaults(tmp_path: Path) -> None:
    cfg = load_config(env={}, discover=False)
    assert cfg == AppConfig()
