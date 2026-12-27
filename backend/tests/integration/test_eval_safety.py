"""T5-5 安全/健壮性集成：不允许的评测目标由 API 明确拒绝且不发请求。"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from traceproof.api.app import create_app

pytestmark = pytest.mark.integration


def test_api_rejects_real_env_target_outside_allowlist(
    temp_storage: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TRACEPROOF_RUNNER__DEMO_BASE_URL", "http://example.com")
    monkeypatch.setenv("TRACEPROOF_RUNNER__ALLOW_REAL_ENV", "true")
    monkeypatch.setenv("TRACEPROOF_SANDBOX__EGRESS_ALLOWLIST", "demo-sut")
    called: list[str] = []

    def spy(self: Any, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        called.append(f"{method} {path}")
        raise AssertionError("不允许的目标不应发起 HTTP 请求")

    monkeypatch.setattr("traceproof.evaluation.benchmark.SutHttpClient.request", spy)
    with TestClient(create_app()) as client:
        response = client.post("/api/evals", json={"benchmark": "seed-demo"})

    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "benchmark_target_not_allowed"
    assert "allow_real_env" in error.get("details", {})
    assert called == []
