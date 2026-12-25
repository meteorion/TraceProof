"""契约 v0 样例文件验收（G0-4）。

- `examples/contracts/*.json` 全部通过 Pydantic 模型与导出的 JSON Schema 双重校验；
- `schemas/*.schema.json` 必须为最新导出结果（Draft 2020-12）；
- Verdict 枚举恰 5 态，`flaky` 仅作为独立标签（I5）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from traceproof.core.contracts.enums import VerdictLabel, VerdictOutcome
from traceproof.core.contracts.schema_export import (
    JSON_SCHEMA_DIALECT,
    SCHEMA_MODELS,
    check_schemas,
    default_samples_dir,
    default_schema_dir,
    render_schema,
    schema_object,
)

SAMPLE_FILES: list[Path] = sorted(default_samples_dir().glob("*.json"))

# 文件名 → 契约类型（按最长前缀优先匹配；`-static` / `-incomplete` / `-chained` 等变体共用同一模型）
SAMPLE_TYPES: list[tuple[str, str]] = [
    ("case-spec-empty-assertion-draft", "case-spec"),
    ("case-spec", "case-spec"),
    ("compiled-artifact", "compiled-artifact"),
    ("evidence-pack-incomplete", "evidence-pack"),
    ("evidence-pack", "evidence-pack"),
    ("verdict-cannot-verify", "verdict"),
    ("verdict", "verdict"),
    ("run-manifest", "run-manifest"),
    ("baseline", "baseline"),
    ("test-set-static", "test-set"),
    ("test-set", "test-set"),
    ("task", "task"),
    ("stage", "stage"),
    ("human-task", "human-task"),
    ("event-chained", "event"),
    ("event", "event"),
    ("audit-record", "audit-record"),
    ("error-envelope", "error-envelope"),
]


def infer_contract_type(path: Path) -> str:
    stem = path.stem
    for prefix, contract_type in sorted(SAMPLE_TYPES, key=lambda item: -len(item[0])):
        if stem == prefix or stem.startswith(f"{prefix}-"):
            return contract_type
    raise AssertionError(f"样例文件 {path.name} 未登记契约类型")


def load_sample(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_samples_exist_and_cover_every_contract() -> None:
    assert len(SAMPLE_FILES) >= len(SCHEMA_MODELS)
    covered = {infer_contract_type(path) for path in SAMPLE_FILES}
    assert covered == set(SCHEMA_MODELS), f"缺少样例的契约：{sorted(set(SCHEMA_MODELS) - covered)}"


@pytest.mark.contract
@pytest.mark.parametrize("sample", SAMPLE_FILES, ids=lambda path: path.name)
def test_sample_validates_with_model_and_json_schema(sample: Path) -> None:
    contract_type = infer_contract_type(sample)
    data = load_sample(sample)
    model = SCHEMA_MODELS[contract_type]

    parsed = model.model_validate(data)
    assert parsed.model_dump(mode="json") == data

    schema = json.loads((default_schema_dir() / f"{contract_type}.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(data)


def test_schemas_are_fresh_and_well_formed() -> None:
    assert check_schemas(default_schema_dir()) == []
    for name in SCHEMA_MODELS:
        path = default_schema_dir() / f"{name}.schema.json"
        text = path.read_text(encoding="utf-8")
        assert text == render_schema(name)
        schema = json.loads(text)
        assert schema["$schema"] == JSON_SCHEMA_DIALECT
        assert schema["$id"].endswith(f"/v0/{name}.schema.json")
        assert schema == schema_object(name)


def test_verdict_outcome_is_exactly_five_states_without_flaky() -> None:
    values = [item.value for item in VerdictOutcome]
    assert values == ["pass", "fail", "blocked", "cannot_verify", "error"]
    assert len(values) == 5
    assert "flaky" not in values
    assert [item.value for item in VerdictLabel] == ["flaky"]

    schema = schema_object("verdict")
    verdict_enum = schema["$defs"]["VerdictOutcome"]["enum"]
    assert verdict_enum == values
    label_enum = schema["$defs"]["VerdictLabel"]["enum"]
    assert label_enum == ["flaky"]
    assert '"flaky"' not in json.dumps(verdict_enum)


def test_verdict_schema_forbids_flaky_as_outcome() -> None:
    sample = load_sample(default_samples_dir() / "verdict.json")
    assert sample["outcome"] == "fail"
    assert sample["labels"] == ["flaky"]
    broken = {**sample, "outcome": "flaky"}
    schema = schema_object("verdict")
    errors = list(Draft202012Validator(schema).iter_errors(broken))
    assert errors, "flaky 不得作为 Verdict.outcome 通过 JSON Schema 校验"
