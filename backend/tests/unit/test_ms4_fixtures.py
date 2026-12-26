"""T4-P0：MS4 冻结夹具与契约模型一致性。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from traceproof.core.contracts.base import CaseId, CasePriority
from traceproof.core.contracts.case_spec import CaseSpec
from traceproof.core.contracts.manifest import Baseline, RunManifest, manifest_digest
from traceproof.core.contracts.test_set import SetRule, TestSet, rule_depth

FIXTURES = Path(__file__).resolve().parents[3] / "examples" / "ms4" / "fixtures"


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_static_and_dynamic_set_fixtures_validate() -> None:
    static = TestSet.model_validate(_load("set-static.json"))
    dynamic = TestSet.model_validate(_load("set-dynamic-rule.json"))
    assert static.kind.value == "static" and static.rule is None and static.refs
    assert dynamic.kind.value == "dynamic" and not dynamic.refs
    assert isinstance(dynamic.rule, SetRule)
    assert rule_depth(dynamic.rule) >= 3
    assert dynamic.rule.op.value == "diff"


def test_case_version_fixture_validates_entity_and_spec() -> None:
    data = _load("case-version.json")
    entity = data["entity"]
    version = data["version"]
    assert CaseId(entity["id"]) == "TC-0142"
    assert CasePriority(entity["priority"]) == "P0"
    assert entity["tags"] and entity["owner"] and entity["journey"]
    assert version["case_id"] == entity["id"]
    assert version["version"] == entity["current_version"] == 2
    spec = CaseSpec.model_validate(version["spec"])
    assert spec.case_id == entity["id"] and spec.status.value == "active"


def test_manifest_baseline_fixture_hash_and_baseline_target() -> None:
    data = _load("manifest-baseline.json")
    manifest = RunManifest.model_validate(data["manifest"])
    baseline = Baseline.model_validate(data["baseline"])
    expected = manifest_digest(manifest.set_id, manifest.env, manifest.entries)
    assert expected == manifest.hash
    assert len(manifest.hash) == 64
    assert baseline.manifest_id == manifest.id
    assert baseline.id.startswith("BASE-")
