"""G0-2 doctor 引擎与各检查项的可操作修复信息。"""

from __future__ import annotations

import pytest

from traceproof.config import AppConfig
from traceproof.doctor import (
    CheckResult,
    DoctorReport,
    check_model,
    check_python,
    check_sqlite,
    run_doctor,
)


def _cfg_with_model(**model: str) -> AppConfig:
    return AppConfig.model_validate({"model": model})


def test_run_doctor_all_pass_reports_ok_and_green() -> None:
    checks = [
        lambda cfg, timeout: CheckResult("a", "pass", "ok"),
        lambda cfg, timeout: CheckResult("b", "pass", "ok"),
    ]
    report = run_doctor(AppConfig(), checks=checks)
    assert report.ok is True
    assert report.all_green is True
    assert report.counts() == {"pass": 2, "warn": 0, "fail": 0}
    assert report.to_dict()["summary"] == {"pass": 2, "warn": 0, "fail": 0}


def test_run_doctor_warn_is_ok_but_not_all_green() -> None:
    checks = [
        lambda cfg, timeout: CheckResult("a", "warn", "hmm", fix="do x"),
        lambda cfg, timeout: CheckResult("b", "pass", "ok"),
    ]
    report = run_doctor(AppConfig(), checks=checks)
    assert report.ok is True
    assert report.all_green is False
    data = report.to_dict()
    assert data["checks"][0] == {"name": "a", "status": "warn", "summary": "hmm", "fix": "do x"}
    assert "fix" not in data["checks"][1]


def test_run_doctor_fail_makes_report_not_ok() -> None:
    report = run_doctor(AppConfig(), checks=[lambda cfg, timeout: CheckResult("x", "fail", "bad", fix="f")])
    assert report.ok is False
    assert report.to_dict()["ok"] is False


def test_run_doctor_isolates_probe_exceptions() -> None:
    def boom(cfg: AppConfig, timeout: float) -> CheckResult:
        raise RuntimeError("kaboom")

    def ok(cfg: AppConfig, timeout: float) -> CheckResult:
        return CheckResult("second", "pass", "fine")

    report = run_doctor(AppConfig(), checks=[boom, ok])
    assert [c.status for c in report.checks] == ["fail", "pass"]
    assert report.checks[0].name == "boom"
    assert "kaboom" in report.checks[0].summary
    assert report.checks[0].fix is not None
    assert report.checks[1].summary == "fine"


def test_report_keeps_check_order() -> None:
    checks = [lambda cfg, timeout, n=n: CheckResult(n, "pass", "ok") for n in ("one", "two", "three")]
    report = run_doctor(AppConfig(), checks=checks)
    assert [c.name for c in report.checks] == ["one", "two", "three"]
    assert isinstance(report, DoctorReport)


def test_check_python_and_sqlite_pass_under_uv() -> None:
    cfg = AppConfig()
    py = check_python(cfg, 1.0)
    assert py.status == "pass"
    assert "3.12" in py.summary
    sq = check_sqlite(cfg, 1.0)
    assert sq.status == "pass"
    assert "WAL" in sq.summary


def test_check_model_unconfigured_has_fix() -> None:
    result = check_model(AppConfig(), 1.0)
    assert result.status == "fail"
    assert "未配置" in result.summary
    assert result.fix is not None
    assert "config.toml" in result.fix and "TRACEPROOF_MODEL_API_KEY" in result.fix


def test_check_model_rejects_bad_url() -> None:
    cfg = _cfg_with_model(base_url="not-a-url", model="m")
    result = check_model(cfg, 1.0)
    assert result.status == "fail"
    assert "不是合法" in result.summary
    assert result.fix is not None


def test_check_model_missing_api_key_for_remote(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRACEPROOF_MODEL_API_KEY", raising=False)
    cfg = _cfg_with_model(base_url="https://api.example.com/v1", model="m")
    result = check_model(cfg, 1.0)
    assert result.status == "fail"
    assert "TRACEPROOF_MODEL_API_KEY" in result.summary
    assert result.fix is not None and "TRACEPROOF_MODEL_API_KEY" in result.fix


def test_check_model_unreachable_local_and_key_not_leaked(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-unit-test-secret-value"
    monkeypatch.setenv("TRACEPROOF_MODEL_API_KEY", secret)
    cfg = _cfg_with_model(base_url="http://127.0.0.1:9/v1", model="m")
    result = check_model(cfg, 0.3)
    assert result.status == "fail"
    blob = f"{result.summary} {result.fix or ''}"
    assert secret not in blob
    assert "127.0.0.1:9" in result.summary
    assert result.fix is not None
