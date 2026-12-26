"""项目 / 应用 / 环境 / 健康检查 / 密钥引用 的 HTTP 契约测试（T3-2）。

全部走 `api_client`（临时 DB，自动迁移）+ `temp_storage`；健康探测与 keychain 全程 mock，
不联网、不碰真实 keychain、不写共享 `data/`。
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import keyring
import pytest

from traceproof.core.projects import (
    HEALTH_CHECK_TIMEOUT_S,
    ProbeResult,
    probe_environment,
)
from traceproof.logging import set_trace_id

PROJECT_ID = "demo"
APPLICATION_ID = "demo-web"
ENVIRONMENT_ID = "demo-web-prod"
EMPTY_ENVIRONMENT_ID = "demo-web-empty"
SECRET_VALUE = "sk-live-DO-NOT-LEAK-0002"
ALLOWED_HEALTH_DETAIL_KEYS = {"reason", "timeout_s", "error", "http_status"}


class RecordingKeyring:
    """内存 keyring 后端；删除缺失条目按真实 keyring 语义抛 PasswordDeleteError。"""

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], str] = {}
        self.set_calls: list[tuple[str, str]] = []
        self.deleted: list[tuple[str, str]] = []

    def set_password(self, service: str, key: str, secret: str) -> None:
        self.entries[(service, key)] = secret
        self.set_calls.append((service, key))

    def get_password(self, service: str, key: str) -> str | None:
        return self.entries.get((service, key))

    def delete_password(self, service: str, key: str) -> None:
        self.deleted.append((service, key))
        if self.entries.pop((service, key), None) is None:
            raise keyring.errors.PasswordDeleteError(key)


class FailingKeyring:
    def _boom(self, *args: object) -> None:
        raise RuntimeError("keyring backend unavailable")

    set_password = _boom
    get_password = _boom
    delete_password = _boom


class RecordingHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(f"{record.name}: {record.getMessage()}")


@pytest.fixture
def app_logs():
    handler = RecordingHandler()
    loggers = [
        logging.getLogger("traceproof.secrets"),
        logging.getLogger("traceproof.projects"),
    ]
    previous = {id(logger): logger.level for logger in loggers}
    for logger in loggers:
        # 测试进程未调用 configure_logging，子 logger 继承 root 的 WARNING 会吞掉 info 记录。
        logger.setLevel(logging.DEBUG)
        logger.addHandler(handler)
    try:
        yield handler
    finally:
        for logger in loggers:
            logger.removeHandler(handler)
            logger.setLevel(previous[id(logger)])


@pytest.fixture(autouse=True)
def isolated_trace_id() -> None:
    """隔离其他 lane 泄漏的 trace_id。

    `ErrorEnvelope.trace_id` 只接受 `^tr_[0-9a-f]{6,32}$`；全量跑时其他测试留下的
    `tr_stream` 之类取值会让统一错误信封构造失败，把 404/409/422 退化成 500。
    """
    set_trace_id("-")


@pytest.fixture
def recording_keyring(monkeypatch: pytest.MonkeyPatch):
    fake = RecordingKeyring()
    monkeypatch.setattr("traceproof.core.secrets.keyring", fake)
    return fake


@pytest.fixture
def project(api_client) -> dict[str, Any]:
    response = api_client.post(
        "/api/projects",
        json={"id": PROJECT_ID, "name": "示例项目", "description": "MS3 Wave 3.1"},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def application(api_client, project) -> dict[str, Any]:
    response = api_client.post(
        f"/api/projects/{PROJECT_ID}/applications",
        json={"id": APPLICATION_ID, "name": "示例 Web 应用", "description": "demo 应用"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.utcoffset() == UTC.utcoffset(None)
    return parsed


def _assert_no_plaintext(temp_storage, needle: str) -> None:
    base = Path(temp_storage.db_path)
    for path in (base, Path(f"{base}-wal"), Path(f"{base}-shm")):
        if path.exists():
            assert needle.encode("utf-8") not in path.read_bytes(), f"{needle} 泄漏进 {path.name}"


# ------------------------------------------------------------------ 项目
def test_project_crud_conflict_and_not_found(api_client, project) -> None:
    assert project["id"] == PROJECT_ID
    assert project["name"] == "示例项目"
    assert project["description"] == "MS3 Wave 3.1"
    assert _parse_utc(project["created_at"]) == _parse_utc(project["updated_at"])

    listed = api_client.get("/api/projects")
    assert listed.status_code == 200
    listed_ids = {item["id"] for item in listed.json()["items"]}
    assert PROJECT_ID in listed_ids

    patched = api_client.patch(f"/api/projects/{PROJECT_ID}", json={"name": "改名后的项目"})
    assert patched.status_code == 200
    assert patched.json()["name"] == "改名后的项目"
    assert patched.json()["description"] == "MS3 Wave 3.1"

    assert api_client.patch(f"/api/projects/{PROJECT_ID}", json={}).status_code == 200

    duplicate = api_client.post("/api/projects", json={"id": PROJECT_ID, "name": "重复项目"})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"
    assert duplicate.json()["error"]["details"]["resource"] == "project"

    missing = api_client.get("/api/projects/not-there")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    assert missing.json()["error"]["details"] == {"resource": "项目", "key": "not-there"}

    invalid = api_client.post("/api/projects", json={"id": "Bad-ID", "name": "非法 ID"})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"

    assert api_client.delete(f"/api/projects/{PROJECT_ID}").status_code == 204
    assert api_client.get(f"/api/projects/{PROJECT_ID}").status_code == 404
    remaining = {item["id"] for item in api_client.get("/api/projects").json()["items"]}
    assert PROJECT_ID not in remaining


# ------------------------------------------------------------------ 应用
def test_application_crud_and_duplicate_name_conflict(api_client, project, application) -> None:
    assert application["project_id"] == PROJECT_ID
    assert application["name"] == "示例 Web 应用"

    listed = api_client.get(f"/api/projects/{PROJECT_ID}/applications").json()["items"]
    assert [item["id"] for item in listed] == [APPLICATION_ID]

    duplicate_id = api_client.post(
        f"/api/projects/{PROJECT_ID}/applications",
        json={"id": APPLICATION_ID, "name": "另一个名字"},
    )
    assert duplicate_id.status_code == 409
    assert duplicate_id.json()["error"]["details"]["resource"] == "application"

    duplicate_name = api_client.post(
        f"/api/projects/{PROJECT_ID}/applications",
        json={"id": "demo-web-2", "name": "示例 Web 应用"},
    )
    assert duplicate_name.status_code == 409

    patched = api_client.patch(f"/api/applications/{APPLICATION_ID}", json={"name": "示例 Web 应用 v2"})
    assert patched.status_code == 200
    assert patched.json()["name"] == "示例 Web 应用 v2"

    assert api_client.get("/api/applications/not-there").status_code == 404
    assert api_client.get("/api/projects/not-there/applications").status_code == 404


def test_application_delete_cascades_environments(api_client, application) -> None:
    response = api_client.post(
        f"/api/applications/{APPLICATION_ID}/environments",
        json={"id": ENVIRONMENT_ID, "name": "生产环境", "base_url": "https://demo.example.test"},
    )
    assert response.status_code == 201, response.text
    assert api_client.delete(f"/api/applications/{APPLICATION_ID}").status_code == 204
    assert api_client.get(f"/api/applications/{APPLICATION_ID}").status_code == 404
    assert api_client.get(f"/api/environments/{ENVIRONMENT_ID}").status_code == 404


def test_project_delete_cascades_applications_and_environments(api_client, project, application):
    response = api_client.post(
        f"/api/applications/{APPLICATION_ID}/environments",
        json={"id": ENVIRONMENT_ID, "name": "生产环境"},
    )
    assert response.status_code == 201
    assert api_client.delete(f"/api/projects/{PROJECT_ID}").status_code == 204
    assert api_client.get(f"/api/projects/{PROJECT_ID}").status_code == 404
    assert api_client.get(f"/api/applications/{APPLICATION_ID}").status_code == 404
    assert api_client.get(f"/api/environments/{ENVIRONMENT_ID}").status_code == 404


# ------------------------------------------------------------------ 环境
def test_environment_crud_and_update(api_client, application) -> None:
    created = api_client.post(
        f"/api/applications/{APPLICATION_ID}/environments",
        json={
            "id": ENVIRONMENT_ID,
            "name": "demo 环境",
            "base_url": "https://demo.example.test",
            "kind": "demo",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["application_id"] == APPLICATION_ID
    assert body["health_status"] == "unknown"
    assert body["health_detail"] == {}
    assert body["health_checked_at"] is None
    assert body["kind"] == "demo"

    listed = api_client.get(f"/api/applications/{APPLICATION_ID}/environments").json()["items"]
    assert [item["id"] for item in listed] == [ENVIRONMENT_ID]

    duplicate_name = api_client.post(
        f"/api/applications/{APPLICATION_ID}/environments",
        json={"id": "demo-web-prod-2", "name": "demo 环境"},
    )
    assert duplicate_name.status_code == 409

    patched = api_client.patch(
        f"/api/environments/{ENVIRONMENT_ID}",
        json={"name": "demo 环境 v2", "base_url": "https://demo.example.test/v2", "kind": "test"},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "demo 环境 v2"
    assert patched.json()["base_url"] == "https://demo.example.test/v2"
    assert patched.json()["kind"] == "test"

    assert api_client.get("/api/environments/not-there").status_code == 404
    assert api_client.delete(f"/api/environments/{ENVIRONMENT_ID}").status_code == 204
    assert api_client.get(f"/api/environments/{ENVIRONMENT_ID}").status_code == 404


# ------------------------------------------------------------------ 健康检查
class _FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


def _fake_client(outcome: Any):
    class _Client:
        recorded: dict[str, Any] = {}

        def __init__(self, *, timeout: float, follow_redirects: bool) -> None:
            _Client.recorded = {"timeout": timeout, "follow_redirects": follow_redirects}

        def __enter__(self) -> _Client:
            return self

        def __exit__(self, *exc: object) -> bool:
            return False

        def get(self, url: str) -> _FakeResponse:
            if isinstance(outcome, Exception):
                raise outcome
            return _FakeResponse(int(outcome))

    return _Client


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [(200, "ok"), (302, "ok"), (404, "degraded"), (503, "unreachable")],
)
def test_probe_environment_maps_http_status(
    monkeypatch: pytest.MonkeyPatch, status_code: int, expected: str
) -> None:
    client = _fake_client(status_code)
    monkeypatch.setattr("traceproof.core.projects.httpx.Client", client)
    result = probe_environment("https://user:top-secret-token@demo.test/path")
    assert result.status == expected
    assert result.detail["http_status"] == status_code
    assert client.recorded["timeout"] == HEALTH_CHECK_TIMEOUT_S == 5.0
    assert set(result.detail) <= ALLOWED_HEALTH_DETAIL_KEYS
    assert "top-secret-token" not in json.dumps(result.detail, ensure_ascii=False)


def test_probe_environment_maps_timeout_and_transport_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("traceproof.core.projects.httpx.Client", _fake_client(httpx.TimeoutException("slow")))
    timed_out = probe_environment("https://demo.test")
    assert timed_out.status == "unreachable"
    assert timed_out.detail == {"reason": "timeout", "timeout_s": 5.0}

    monkeypatch.setattr("traceproof.core.projects.httpx.Client", _fake_client(RuntimeError("dns")))
    broken = probe_environment("https://demo.test")
    assert broken.status == "unreachable"
    assert broken.detail == {"reason": "probe_error", "error": "RuntimeError"}
    assert "demo.test" not in json.dumps(broken.detail)


def test_probe_environment_empty_url_is_unknown_without_request(monkeypatch: pytest.MonkeyPatch) -> None:
    def _explode(*args: object, **kwargs: object) -> None:
        raise AssertionError("空 base_url 不应发起探测请求")

    monkeypatch.setattr("traceproof.core.projects.httpx.Client", _explode)
    result = probe_environment("")
    assert result.status == "unknown"
    assert result.latency_ms is None
    assert result.detail == {"reason": "empty_base_url"}


def test_health_check_ok_persists_without_leaking_url(
    api_client, application, monkeypatch: pytest.MonkeyPatch
) -> None:
    base_url = "https://user:top-secret-token@demo.example.test/app"
    created = api_client.post(
        f"/api/applications/{APPLICATION_ID}/environments",
        json={"id": ENVIRONMENT_ID, "name": "生产环境", "base_url": base_url},
    )
    assert created.status_code == 201, created.text

    calls: list[str] = []

    def fake_probe(url: str) -> ProbeResult:
        calls.append(url)
        return ProbeResult(status="ok", latency_ms=12, detail={"http_status": 200})

    monkeypatch.setattr("traceproof.core.projects.probe_environment", fake_probe)
    response = api_client.post(f"/api/environments/{ENVIRONMENT_ID}/health-check")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["environment_id"] == ENVIRONMENT_ID
    assert body["status"] == "ok"
    assert body["latency_ms"] == 12
    assert body["detail"] == {"http_status": 200}
    assert _parse_utc(body["checked_at"])
    assert calls == [base_url]
    assert "top-secret-token" not in response.text

    refreshed = api_client.get(f"/api/environments/{ENVIRONMENT_ID}").json()
    assert refreshed["health_status"] == "ok"
    assert refreshed["health_detail"] == {"http_status": 200}
    assert refreshed["health_checked_at"] is not None
    assert "top-secret-token" not in json.dumps(refreshed["health_detail"], ensure_ascii=False)


def test_health_check_empty_base_url_is_unknown(api_client, application) -> None:
    created = api_client.post(
        f"/api/applications/{APPLICATION_ID}/environments",
        json={"id": EMPTY_ENVIRONMENT_ID, "name": "空地址环境"},
    )
    assert created.status_code == 201
    response = api_client.post(f"/api/environments/{EMPTY_ENVIRONMENT_ID}/health-check")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "unknown"
    assert body["latency_ms"] is None
    assert body["detail"] == {"reason": "empty_base_url"}


def test_health_check_missing_environment_is_404(api_client, application) -> None:
    response = api_client.post("/api/environments/not-there/health-check")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


# ------------------------------------------------------------------ 密钥引用
def test_credential_create_returns_ref_only_and_keyring_only(
    api_client, project, recording_keyring: RecordingKeyring, temp_storage, app_logs: RecordingHandler
) -> None:
    response = api_client.post(
        f"/api/projects/{PROJECT_ID}/credentials",
        json={"name": "model key", "secret": SECRET_VALUE},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {
        "id",
        "project_id",
        "name",
        "kind",
        "provider",
        "secret_ref",
        "created_at",
        "updated_at",
    }
    assert "secret" not in body
    assert body["provider"] == "keyring"
    assert body["secret_ref"] == "keyring:traceproof:demo/crd-000001"
    assert SECRET_VALUE not in response.text
    assert recording_keyring.entries[("traceproof", "demo/crd-000001")] == SECRET_VALUE
    _assert_no_plaintext(temp_storage, SECRET_VALUE)
    assert app_logs.messages
    assert all(SECRET_VALUE not in message for message in app_logs.messages)

    listed = api_client.get(f"/api/projects/{PROJECT_ID}/credentials")
    assert listed.status_code == 200
    assert listed.json()["items"] == [body]
    assert SECRET_VALUE not in listed.text


def test_credential_ids_are_sequential_and_delete_cleans_keyring(
    api_client, project, recording_keyring: RecordingKeyring
) -> None:
    first = api_client.post(
        f"/api/projects/{PROJECT_ID}/credentials",
        json={"name": "key one", "secret": SECRET_VALUE},
    )
    second = api_client.post(
        f"/api/projects/{PROJECT_ID}/credentials",
        json={"name": "key two", "secret": "other-value"},
    )
    assert [first.status_code, second.status_code] == [201, 201]
    assert first.json()["id"] == "CRD-000001"
    assert second.json()["id"] == "CRD-000002"
    assert set(recording_keyring.entries) == {
        ("traceproof", "demo/crd-000001"),
        ("traceproof", "demo/crd-000002"),
    }

    assert api_client.delete(f"/api/projects/{PROJECT_ID}/credentials/CRD-000001").status_code == 204
    assert ("traceproof", "demo/crd-000001") in recording_keyring.deleted
    assert api_client.get(f"/api/projects/{PROJECT_ID}/credentials").json()["items"] == [second.json()]
    assert api_client.delete(f"/api/projects/{PROJECT_ID}/credentials/CRD-000001").status_code == 404


def test_credential_duplicate_name_and_missing_project(
    api_client, project, recording_keyring: RecordingKeyring
) -> None:
    created = api_client.post(
        f"/api/projects/{PROJECT_ID}/credentials",
        json={"name": "model key", "secret": SECRET_VALUE},
    )
    assert created.status_code == 201
    duplicate = api_client.post(
        f"/api/projects/{PROJECT_ID}/credentials",
        json={"name": "model key", "secret": "another"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"

    assert api_client.get("/api/projects/not-there/credentials").status_code == 404
    assert (
        api_client.post("/api/projects/not-there/credentials", json={"name": "x", "secret": "y"}).status_code
        == 404
    )
    assert api_client.get("/api/projects/not-there/credentials").status_code == 404
    assert api_client.delete(f"/api/projects/not-there/credentials/{created.json()['id']}").status_code == 404


def test_credential_keyring_failure_is_500_and_leaves_no_row(
    api_client, project, monkeypatch: pytest.MonkeyPatch, temp_storage
) -> None:
    monkeypatch.setattr("traceproof.core.secrets.keyring", FailingKeyring())
    response = api_client.post(
        f"/api/projects/{PROJECT_ID}/credentials",
        json={"name": "bad backend", "secret": SECRET_VALUE},
    )
    assert response.status_code == 500, response.text
    assert response.json()["error"]["code"] == "secret_store_failed"
    assert SECRET_VALUE not in response.text
    assert api_client.get(f"/api/projects/{PROJECT_ID}/credentials").json()["items"] == []
    _assert_no_plaintext(temp_storage, SECRET_VALUE)
