"""MS5 契约测试骨架：评测 DTO / fixture 校验 / 路由 501 桩与统一错误信封。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from traceproof.core.contracts.eval import (
    EvalMetric,
    EvalModelInfo,
    EvalRunCreate,
    EvalRunDetail,
    EvalRunList,
    EvalRunSummary,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
BENCHMARK_DIR = REPO_ROOT / "examples" / "benchmark"

METRIC_NAMES = {
    "detection_rate",
    "false_positive_rate",
    "evidence_completeness",
    "cost_usd",
    "human_duration_s",
    "repeat_consistency",
}


def test_sample_result_validates_as_eval_run_detail() -> None:
    payload = json.loads((BENCHMARK_DIR / "sample-result.json").read_text(encoding="utf-8"))
    detail = EvalRunDetail.model_validate(payload)
    assert detail.id == "EVAL-261227-001"
    assert detail.benchmark == "seed-demo"
    assert detail.status == "completed"
    assert detail.metrics["detection_rate"] >= 0.70
    assert detail.metrics["false_positive_rate"] <= 0.10
    assert detail.metrics["evidence_completeness"] == 1.0
    assert set(detail.metrics) == METRIC_NAMES
    assert {item.name for item in detail.metric_items} == METRIC_NAMES
    assert all(isinstance(item, EvalMetric) for item in detail.metric_items)
    # 样例必须能被 round-trip，字段不允许被悄悄丢弃
    assert detail.model_dump(mode="json") == payload


def test_benchmark_catalog_has_eight_seed_defects() -> None:
    payload = json.loads((BENCHMARK_DIR / "catalog.json").read_text(encoding="utf-8"))
    assert payload["benchmark"] == "seed-demo"
    items = payload["items"]
    assert len(items) == 8
    switches = [item["switch"] for item in items]
    assert len(set(switches)) == 8
    assert all(item["id"] and item["label"] and item["requirement"] for item in items)


def test_eval_request_and_summary_contract_models() -> None:
    assert EvalRunCreate().model_dump() == {"benchmark": "seed-demo", "repeat": 1}
    assert EvalRunCreate(benchmark="seed-demo", repeat=5).repeat == 5
    model_info = EvalModelInfo(
        provider="openai_compatible",
        model="deepseek-v4.1-flash",
        image="traceproof-runner:local",
    )
    assert model_info.allow_real_env is False  # 真实环境开关默认必须关
    assert model_info.egress_allowlist == ()
    summary = EvalRunSummary.model_validate(
        {
            "id": "EVAL-261227-001",
            "benchmark": "seed-demo",
            "status": "running",
            "created_at": "2026-12-27T00:00:00Z",
        }
    )
    assert summary.metrics == {}
    assert EvalRunList(items=(summary,)).items[0].id == summary.id


def test_eval_routes_registered_as_501_stubs(api_client: TestClient) -> None:
    cases: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", "/api/evals", {"json": {"benchmark": "seed-demo"}}),
        ("GET", "/api/evals", {}),
        ("GET", "/api/evals/model-info", {}),
        ("GET", "/api/evals/EVAL-261227-001", {}),
    ]
    for method, path, kwargs in cases:
        response = api_client.request(method, path, **kwargs)
        assert response.status_code == 501, (method, path, response.text)
        body = response.json()
        assert body["error"]["code"] == "ms5_not_implemented"
        assert body["error"]["details"] == {
            "work_package": "T5-5",
            "feature": body["error"]["details"]["feature"],
        }


def test_eval_create_rejects_unknown_benchmark(api_client: TestClient) -> None:
    response = api_client.post("/api/evals", json={"benchmark": "not-a-benchmark"})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert any("benchmark" in item["loc"] for item in body["error"]["details"]["errors"])


def test_ms5_contract_models_stay_out_of_v0_schema_export() -> None:
    from traceproof.core.contracts.schema_export import SCHEMA_MODELS

    assert len(SCHEMA_MODELS) == 13
    names = {name for name in SCHEMA_MODELS}
    assert "EvalRunDetail" not in names
    assert "EvalMetric" not in names
