"""集成测试（make test-int）：应用可装配、健康检查可用、OpenAPI 可导出。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from traceproof import __version__
from traceproof.api.app import create_app

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def test_health(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "service": "traceproof", "version": __version__}


def test_openapi_lists_health(client: TestClient) -> None:
    resp = client.get("/api/openapi.json")
    assert resp.status_code == 200
    assert "/api/health" in resp.json()["paths"]


def test_root_responds(client: TestClient) -> None:
    """有 web/dist 时返回 SPA index；没有时返回 JSON 提示——两者都是 200。"""
    resp = client.get("/")
    assert resp.status_code == 200
    content_type = resp.headers["content-type"]
    assert "text/html" in content_type or "application/json" in content_type
