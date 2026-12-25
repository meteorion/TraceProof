"""契约 v0 Schema 导出与 `traceproof contracts` CLI 测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

import traceproof.cli as cli
from traceproof.core.contracts.schema_export import (
    JSON_SCHEMA_DIALECT,
    SCHEMA_MODELS,
    check_schemas,
    default_samples_dir,
    default_schema_dir,
    export_schemas,
    render_schema,
    schema_object,
)

runner = CliRunner()


def _empty_config(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    return path


def _combined(result: object) -> str:
    return (getattr(result, "stdout", "") or "") + (getattr(result, "stderr", "") or "")


def test_export_and_check_schemas(tmp_path: Path) -> None:
    out = tmp_path / "schemas"
    assert check_schemas(out) and "目录不存在" in check_schemas(out)[0]

    written = export_schemas(out)
    assert [path.name for path in written] == [f"{name}.schema.json" for name in SCHEMA_MODELS]
    assert check_schemas(out) == []
    assert len(render_schema("verdict")) > 100
    assert render_schema("verdict") == render_schema("verdict")

    (out / "verdict.schema.json").write_text("{}\n", encoding="utf-8")
    assert any("verdict.schema.json 已过期" in item for item in check_schemas(out))

    export_schemas(out)
    (out / "extra.schema.json").write_text("{}\n", encoding="utf-8")
    problems = check_schemas(out)
    assert problems == ["多余文件 extra.schema.json（不在契约模型清单中）"]

    (out / "extra.schema.json").unlink()
    (out / "task.schema.json").unlink()
    assert check_schemas(out) == ["缺少 task.schema.json（运行 traceproof contracts export）"]


def test_schema_object_header() -> None:
    schema = schema_object("test-set")
    assert schema["$schema"] == JSON_SCHEMA_DIALECT
    assert schema["$id"] == "https://traceproof.local/schemas/v0/test-set.schema.json"
    with pytest.raises(KeyError):
        schema_object("not-a-contract")


def test_contracts_cli_list_and_export(tmp_path: Path) -> None:
    listed = runner.invoke(cli.app, ["contracts", "list"], env={"COLUMNS": "200", "NO_COLOR": "1"})
    assert listed.exit_code == 0
    for name in SCHEMA_MODELS:
        assert name in listed.stdout

    out = tmp_path / "exported"
    result = runner.invoke(
        cli.app, ["contracts", "export", "--out", str(out)], env={"COLUMNS": "200", "NO_COLOR": "1"}
    )
    assert result.exit_code == 0, _combined(result)
    assert f"已导出 {len(SCHEMA_MODELS)} 个契约 Schema" in result.stdout
    assert len(list(out.glob("*.schema.json"))) == len(SCHEMA_MODELS)

    fresh = runner.invoke(cli.app, ["contracts", "export", "--out", str(out), "--check"])
    assert fresh.exit_code == 0
    assert "契约 Schema 最新" in fresh.stdout

    (out / "verdict.schema.json").write_text("{}\n", encoding="utf-8")
    stale = runner.invoke(cli.app, ["contracts", "export", "--out", str(out), "--check"])
    assert stale.exit_code == 1
    assert "verdict.schema.json 已过期" in _combined(stale)
    assert "traceproof contracts export" in _combined(stale)


def test_repo_schemas_are_checked_in_and_fresh() -> None:
    assert default_schema_dir().is_dir()
    assert check_schemas(default_schema_dir()) == []


def test_contracts_cli_validate_valid_sample() -> None:
    sample = default_samples_dir() / "case-spec.json"
    result = runner.invoke(
        cli.app, ["contracts", "validate", str(sample), "--type", "case-spec"], env={"NO_COLOR": "1"}
    )
    assert result.exit_code == 0, _combined(result)
    assert f"OK case-spec {sample}" in result.stdout

    as_json = runner.invoke(
        cli.app,
        ["contracts", "validate", str(sample), "--type", "case-spec", "--json"],
    )
    assert as_json.exit_code == 0
    payload = json.loads(as_json.stdout)
    assert payload == {"ok": True, "type": "case-spec", "file": str(sample)}


def test_contracts_cli_validate_rejects_invalid_sample(tmp_path: Path) -> None:
    data = json.loads((default_samples_dir() / "verdict.json").read_text(encoding="utf-8"))
    data["outcome"] = "flaky"
    bad = tmp_path / "bad-verdict.json"
    bad.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    result = runner.invoke(
        cli.app, ["contracts", "validate", str(bad), "--type", "verdict"], env={"NO_COLOR": "1"}
    )
    assert result.exit_code == 1
    assert "校验失败" in _combined(result)
    assert "Input should be" in _combined(result)

    as_json = runner.invoke(cli.app, ["contracts", "validate", str(bad), "--type", "verdict", "--json"])
    assert as_json.exit_code == 1
    payload = json.loads(as_json.stdout)
    assert payload["ok"] is False
    assert payload["type"] == "verdict"
    assert any("outcome" in line for line in payload["errors"])


def test_contracts_cli_validate_input_errors(tmp_path: Path) -> None:
    bad_json = tmp_path / "broken.json"
    bad_json.write_text("{not json", encoding="utf-8")
    result = runner.invoke(cli.app, ["contracts", "validate", str(bad_json), "--type", "verdict"])
    assert result.exit_code == 2
    assert "无法读取 JSON" in _combined(result)

    sample = default_samples_dir() / "verdict.json"
    unknown = runner.invoke(cli.app, ["contracts", "validate", str(sample), "--type", "nope"])
    assert unknown.exit_code == 2
    assert "未知契约类型" in _combined(unknown)

    missing = runner.invoke(
        cli.app, ["contracts", "validate", str(tmp_path / "missing.json"), "--type", "verdict"]
    )
    assert missing.exit_code == 2
