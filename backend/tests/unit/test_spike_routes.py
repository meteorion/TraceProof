"""G0-6 S3 spike 路由的单元测试：默认不挂载、请求模型校验。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from traceproof.api.app import create_app
from traceproof.api.spike_routes import SpikeTaskCreate


def test_spike_routes_not_mounted_by_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("TRACEPROOF_SPIKE_WORKER", raising=False)
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(tmp_path / "state.db"))
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/spike/tasks/ST-any").status_code == 404
        # web/dist 存在时根路径挂载 StaticFiles，POST 可能是 405；关键是没有落入 spike 路由
        assert client.post("/api/spike/tasks", json={"stages": ["s1"]}).status_code in (404, 405)


def test_spike_task_create_defaults_and_validation() -> None:
    assert SpikeTaskCreate().stages == ["s1", "s2"]
    with pytest.raises(ValidationError):
        SpikeTaskCreate(stages=[])
    with pytest.raises(ValidationError):
        SpikeTaskCreate(stages=["s1", "s1"])
    with pytest.raises(ValidationError):
        SpikeTaskCreate(stages=["Bad Stage"])
    with pytest.raises(ValidationError):
        SpikeTaskCreate(stages=["s1"] * 9)  # 超过 8 个阶段


def test_spike_routes_mounted_when_enabled(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TRACEPROOF_SPIKE_WORKER", "1")
    monkeypatch.setenv("TRACEPROOF_SPIKE_DB", str(tmp_path / "spike.db"))
    monkeypatch.setenv("TRACEPROOF_SPIKE_STAGE_DELAY_MS", "1")
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(tmp_path / "state.db"))
    app = create_app()
    with TestClient(app) as client:
        served = client.post("/api/spike/tasks", json={"stages": ["s1", "s2"]})
        assert served.status_code == 201, served.text
        task_id = served.json()["task_id"]
        snapshot: dict[str, object] = {}
        for _ in range(200):
            response = client.get(f"/api/spike/tasks/{task_id}")
            assert response.status_code == 200
            snapshot = response.json()
            if snapshot["status"] == "done":
                break
            import time

            time.sleep(0.01)
        assert snapshot["status"] == "done", snapshot
        assert [c["stage_key"] for c in snapshot["committed"]] == ["s1", "s2"]
        assert client.get("/api/spike/tasks/ST-missing").status_code == 404
