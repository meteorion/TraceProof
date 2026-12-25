"""契约 v0 的 JSON Schema 导出与样例校验工具。

- `SCHEMA_MODELS`：契约类型名 → Pydantic 模型（顺序即导出顺序）；
- `render_schema()` 生成确定性 JSON Schema（Draft 2020-12）；
- `export_schemas()` 写入 `schemas/<type>.schema.json`；`check_schemas()` 校验是否最新。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from traceproof.core.contracts.artifact import CompiledArtifact
from traceproof.core.contracts.base import CONTRACT_VERSION, ContractModel, ErrorEnvelope
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.evidence import EvidencePack
from traceproof.core.contracts.manifest import Baseline, RunManifest
from traceproof.core.contracts.orchestration import (
    AuditRecord,
    Event,
    HumanTask,
    Stage,
    Task,
)
from traceproof.core.contracts.test_set import TestSet
from traceproof.core.contracts.verdict import Verdict

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
SCHEMA_SUFFIX = ".schema.json"

SCHEMA_MODELS: dict[str, type[ContractModel]] = {
    "case-spec": CaseSpec,
    "compiled-artifact": CompiledArtifact,
    "evidence-pack": EvidencePack,
    "verdict": Verdict,
    "run-manifest": RunManifest,
    "baseline": Baseline,
    "test-set": TestSet,
    "task": Task,
    "stage": Stage,
    "human-task": HumanTask,
    "event": Event,
    "audit-record": AuditRecord,
    "error-envelope": ErrorEnvelope,
}


def repo_root() -> Path:
    """仓库根目录（backend/traceproof/core/contracts/schema_export.py → 上 4 级）。"""
    return Path(__file__).resolve().parents[4]


def default_schema_dir() -> Path:
    return repo_root() / "schemas"


def default_samples_dir() -> Path:
    return repo_root() / "examples" / "contracts"


def schema_object(name: str) -> dict[str, Any]:
    """返回某契约类型的完整 JSON Schema 文档（含 `$schema` / `$id`）。"""
    if name not in SCHEMA_MODELS:
        raise KeyError(f"未知契约类型：{name}")
    model = SCHEMA_MODELS[name]
    body = model.model_json_schema(mode="validation")
    body.pop("$schema", None)
    return {
        "$schema": JSON_SCHEMA_DIALECT,
        "$id": f"https://traceproof.local/schemas/{CONTRACT_VERSION}/{name}{SCHEMA_SUFFIX}",
        **body,
    }


def render_schema(name: str) -> str:
    return json.dumps(schema_object(name), ensure_ascii=False, indent=2) + "\n"


def export_schemas(out_dir: Path) -> list[Path]:
    """把全部契约 Schema 写入 `out_dir`，返回写入的文件路径列表。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in SCHEMA_MODELS:
        path = out_dir / f"{name}{SCHEMA_SUFFIX}"
        path.write_text(render_schema(name), encoding="utf-8")
        written.append(path)
    return written


def check_schemas(out_dir: Path) -> list[str]:
    """校验目录中的 Schema 是否与当前模型一致；返回问题列表（空 = 最新）。"""
    problems: list[str] = []
    if not out_dir.is_dir():
        return [f"目录不存在：{out_dir}（运行 traceproof contracts export）"]
    present = {path.name for path in out_dir.glob(f"*{SCHEMA_SUFFIX}")}
    expected = {f"{name}{SCHEMA_SUFFIX}" for name in SCHEMA_MODELS}
    for name in SCHEMA_MODELS:
        filename = f"{name}{SCHEMA_SUFFIX}"
        path = out_dir / filename
        if not path.is_file():
            problems.append(f"缺少 {filename}（运行 traceproof contracts export）")
        elif path.read_text(encoding="utf-8") != render_schema(name):
            problems.append(f"{filename} 已过期（运行 traceproof contracts export 重新生成）")
    for extra in sorted(present - expected):
        problems.append(f"多余文件 {extra}（不在契约模型清单中）")
    return problems


def validate_contract(name: str, data: Any) -> BaseModel:
    """按契约类型名校验 JSON 数据；失败抛 Pydantic ValidationError。"""
    if name not in SCHEMA_MODELS:
        raise KeyError(f"未知契约类型：{name}")
    return SCHEMA_MODELS[name].model_validate(data)


def load_contract_file(name: str, path: Path) -> BaseModel:
    """读取 JSON 文件并按契约类型校验（JSON 解析失败抛 json.JSONDecodeError）。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    return validate_contract(name, data)


__all__ = [
    "JSON_SCHEMA_DIALECT",
    "SCHEMA_MODELS",
    "SCHEMA_SUFFIX",
    "ValidationError",
    "check_schemas",
    "default_samples_dir",
    "default_schema_dir",
    "export_schemas",
    "load_contract_file",
    "render_schema",
    "repo_root",
    "schema_object",
    "validate_contract",
]
