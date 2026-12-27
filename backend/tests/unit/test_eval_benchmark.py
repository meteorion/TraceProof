"""T5-5 基准评测的失败分类、证据完整性、目标策略、并发与门禁回归。"""

from __future__ import annotations

import json
import socket
import struct
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import traceproof.cli as cli
import traceproof.evaluation as evaluation
from traceproof.config import AppConfig, load_config
from traceproof.core.contracts.eval import EvalRunCreate, EvalRunDetail
from traceproof.evaluation import benchmark
from traceproof.evaluation import service as eval_service
from traceproof.evidence import EvidenceStore
from traceproof.orchestrator.errors import InvalidInputError
from traceproof.orchestrator.store import OrchestrationStore
from traceproof.runners.sandbox import SandboxPolicyError


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        return


@contextmanager
def _sut(responder: Callable[[str, str, dict[str, str], bytes], Any]) -> Iterator[str]:
    """本地 HTTP 替身：responder 返回 (status, json) 或 "sleep" / "drop"。"""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            action = responder(self.command, self.path, dict(self.headers), raw)
            if action == "sleep":
                time.sleep(2.0)
                self.close_connection = True
                return
            if action == "drop":
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                self.close_connection = True
                self.connection.close()
                return
            status, payload = action
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

        do_GET = _handle
        do_POST = _handle

        def log_message(self, format: str, *args: Any) -> None:
            return

        def finish(self) -> None:
            try:
                super().finish()
            except OSError:
                pass

    server = _QuietServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _reset_enabled(raw: bytes) -> list[str]:
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    defects = payload.get("defects", []) if isinstance(payload, dict) else []
    return sorted(str(item) for item in defects) if isinstance(defects, list) else []


def _config_for_demo(url: str | None = None, **env: str) -> AppConfig:
    values = dict(env)
    if url is not None:
        values["TRACEPROOF_RUNNER__DEMO_BASE_URL"] = url
    return load_config(discover=False, env=values)


def _closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_transport_and_service_errors_are_not_detected(tmp_path: Path) -> None:
    evidence = EvidenceStore(tmp_path / "evidence")

    closed_url = f"http://127.0.0.1:{_closed_port()}"
    with pytest.raises(benchmark.BenchmarkInfrastructureError) as unreachable:
        benchmark.run_benchmark(
            _config_for_demo(closed_url),
            evidence_store=evidence,
            base_url=closed_url,
            timeout_s=1.0,
        )
    # Windows 上本机未监听端口可能表现为 connect timeout，而不是立即 refused。
    assert unreachable.value.kind in {
        "connection_refused",
        "connection_error",
        "timeout",
    }

    with _sut(lambda method, path, headers, raw: "sleep") as url:
        with pytest.raises(benchmark.BenchmarkInfrastructureError) as timed_out:
            benchmark.run_benchmark(
                _config_for_demo(url), evidence_store=evidence, base_url=url, timeout_s=0.2
            )
    assert timed_out.value.kind == "timeout"

    with _sut(lambda method, path, headers, raw: "drop") as url:
        with pytest.raises(benchmark.BenchmarkInfrastructureError) as reset:
            benchmark.run_benchmark(
                _config_for_demo(url), evidence_store=evidence, base_url=url, timeout_s=1.0
            )
    assert reset.value.kind in {"connection_reset", "connection_error"}

    with _sut(lambda method, path, headers, raw: (404, {"error": "not found"})) as url:
        with pytest.raises(benchmark.BenchmarkInfrastructureError) as reset_failed:
            benchmark.run_benchmark(
                _config_for_demo(url), evidence_store=evidence, base_url=url, timeout_s=1.0
            )
    assert reset_failed.value.kind == "reset_failed"


def test_assertion_mismatch_is_counted_as_detection(tmp_path: Path) -> None:
    def responder(method: str, path: str, headers: dict[str, str], raw: bytes) -> Any:
        if path == "/__demo/reset":
            return 200, {"enabled": _reset_enabled(raw)}
        return 200, {"ok": True}

    with _sut(responder) as url:
        result = benchmark.run_benchmark(
            _config_for_demo(url),
            evidence_store=EvidenceStore(tmp_path / "evidence"),
            base_url=url,
            timeout_s=2.0,
        )
    assert result["metrics"]["detection_rate"] == 1.0
    assert result["metrics"]["false_positive_rate"] == 1.0


def test_evidence_completeness_requires_transcript_checks_and_sha() -> None:
    valid_checks = [benchmark.Check(name="ok", passed=True, actual=1, expected=1)]
    transcript = [
        {
            "request": {"method": "GET", "path": "/x", "body": None, "headers": {}},
            "response": {"status": 200, "body": {}},
        }
    ]
    assert benchmark._evidence_complete(valid_checks, transcript, sha_verified=True, size_bytes=10)
    assert not benchmark._evidence_complete([], transcript, sha_verified=True, size_bytes=10)
    assert not benchmark._evidence_complete(valid_checks, [], sha_verified=True, size_bytes=10)
    assert not benchmark._evidence_complete(valid_checks, transcript, sha_verified=False, size_bytes=10)
    assert not benchmark._evidence_complete(valid_checks, transcript, sha_verified=True, size_bytes=0)


def test_incomplete_verdicts_lower_completeness_and_fail_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run_case(case: Any, **kwargs: Any) -> dict[str, Any]:
        passed = case.defect is None
        return {
            "case_id": case.id,
            "kind": case.kind,
            "defect": case.defect,
            "passed": passed,
            "checks": [{"name": "fake", "passed": passed, "actual": None, "expected": None}],
            "evidence_sha256": "0" * 64,
            "evidence_size_bytes": 1,
            "evidence_verified": False,
            "evidence_complete": False,
        }

    monkeypatch.setattr(benchmark, "_run_case", fake_run_case)
    result = benchmark.run_benchmark(
        _config_for_demo("http://127.0.0.1:8790"),
        evidence_store=EvidenceStore(tmp_path / "evidence"),
        timeout_s=1.0,
    )
    assert result["metrics"]["evidence_completeness"] == 0.0
    assert result["gate_passed"] is False
    assert result["config"]["gate"]["passed"] is False
    assert "evidence_completeness" in result["config"]["gate"]["failed_metrics"]


def test_5xx_is_infrastructure_error_and_transcript_is_redacted(tmp_path: Path) -> None:
    def responder(method: str, path: str, headers: dict[str, str], raw: bytes) -> Any:
        if path == "/__demo/reset":
            return 200, {"enabled": _reset_enabled(raw)}
        return 500, {"password": "resp-password", "token": "resp-token", "message": "boom"}

    with _sut(responder) as url:
        client = benchmark.SutHttpClient(url, timeout=2.0)
        with pytest.raises(benchmark.BenchmarkInfrastructureError) as server_error:
            client.post(
                "/api/echo?token=query-secret&keep=1",
                {"password": "body-password", "nested": {"api_key": "body-key"}, "keep": "ok"},
                headers={"Authorization": "Bearer header-secret", "X-Keep": "visible"},
            )
        transcript = json.dumps(client.transcript, ensure_ascii=False)

    assert server_error.value.kind == "server_error"
    for secret in (
        "query-secret",
        "body-password",
        "body-key",
        "header-secret",
        "resp-password",
        "resp-token",
    ):
        assert secret not in transcript
    assert "keep=1" in transcript
    assert "X-Keep" in transcript

    store = OrchestrationStore(tmp_path / "eval.db")
    try:
        with _sut(responder) as service_url:
            detail = eval_service.create_eval_run(
                store,
                _config_for_demo(service_url, TRACEPROOF_RUNNER__CASE_TIMEOUT_S="2"),
                EvidenceStore(tmp_path / "evidence"),
                EvalRunCreate(benchmark="seed-demo"),
            )
    finally:
        store.close()
    assert detail.status == "failed"
    assert detail.error is not None
    assert detail.error["code"] == benchmark.BENCHMARK_INFRASTRUCTURE_ERROR_CODE
    assert detail.error["kind"] == "server_error"
    assert "resp-password" not in json.dumps(detail.error, ensure_ascii=False)


def test_disallowed_target_is_rejected_before_http(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []

    def spy(self: Any, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        called.append(f"{method} {path}")
        raise AssertionError("不允许的目标不应发起 HTTP 请求")

    monkeypatch.setattr(benchmark.SutHttpClient, "request", spy)
    config = _config_for_demo("http://127.0.0.1:8790")
    with pytest.raises(SandboxPolicyError):
        benchmark.run_benchmark(
            config,
            evidence_store=EvidenceStore(tmp_path / "evidence"),
            base_url="http://example.com",
            timeout_s=1.0,
        )
    assert called == []

    store = OrchestrationStore(tmp_path / "eval.db")
    try:
        blocked = load_config(
            discover=False,
            env={
                "TRACEPROOF_RUNNER__DEMO_BASE_URL": "http://example.com",
                "TRACEPROOF_RUNNER__ALLOW_REAL_ENV": "true",
                "TRACEPROOF_SANDBOX__EGRESS_ALLOWLIST": "demo-sut",
            },
        )
        with pytest.raises(InvalidInputError) as rejected:
            eval_service.create_eval_run(
                store,
                blocked,
                EvidenceStore(tmp_path / "evidence"),
                EvalRunCreate(benchmark="seed-demo"),
            )
    finally:
        store.close()
    assert rejected.value.code == benchmark.BENCHMARK_TARGET_NOT_ALLOWED_CODE
    assert rejected.value.status_code == 400
    assert called == []


def test_concurrent_eval_ids_are_unique_and_interrupted_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = OrchestrationStore(tmp_path / "eval.db")
    config = _config_for_demo("http://127.0.0.1:8790")
    evidence = EvidenceStore(tmp_path / "evidence")
    ids: list[str] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def create() -> None:
        try:
            detail = eval_service.create_eval_run(
                store,
                config,
                evidence,
                {"benchmark": "seed-demo"},
                execute=False,
            )
            with lock:
                ids.append(detail.id)
        except BaseException as exc:  # pragma: no cover - 失败时保留异常信息
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=create) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)

    try:
        assert errors == []
        assert len(ids) == 6
        assert len(set(ids)) == 6

        def interrupt(*args: Any, **kwargs: Any) -> Any:
            raise KeyboardInterrupt("模拟进程中断")

        monkeypatch.setattr(eval_service, "run_benchmark", interrupt)
        with pytest.raises(KeyboardInterrupt):
            eval_service.create_eval_run(
                store,
                config,
                evidence,
                EvalRunCreate(benchmark="seed-demo"),
            )
        listed = eval_service.list_eval_runs(store, limit=20)
        interrupted = next(item for item in listed.items if item.status == "failed")
        assert interrupted.error is not None
        assert interrupted.error["code"] == "benchmark_failed"
    finally:
        store.close()


def test_cli_exits_nonzero_when_completed_run_fails_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    detail = EvalRunDetail(
        id="EVAL-261227-001",
        benchmark="seed-demo",
        status="completed",
        created_at=datetime(2026, 12, 27, tzinfo=UTC),
        metrics={"detection_rate": 0.5, "false_positive_rate": 0.0},
        config={
            "gate": {
                "passed": False,
                "failed_metrics": ["detection_rate"],
                "thresholds": {"detection_rate": 0.7},
            }
        },
    )

    def fake_create_eval_run(*args: Any, **kwargs: Any) -> EvalRunDetail:
        return detail

    monkeypatch.setattr(evaluation, "create_eval_run", fake_create_eval_run)
    result = CliRunner().invoke(
        cli.app,
        [
            "eval",
            "--benchmark",
            "seed-demo",
            "--start",
            "--json",
            "--db",
            str(tmp_path / "cli.db"),
        ],
        env={
            "COLUMNS": "200",
            "NO_COLOR": "1",
            "TRACEPROOF_STORAGE__DB_PATH": str(tmp_path / "cli.db"),
            "TRACEPROOF_EVIDENCE__ROOT": str(tmp_path / "evidence"),
        },
    )
    output = (result.stdout or "") + (result.stderr or "") + result.output
    assert result.exit_code == 1
    assert "EVAL-261227-001" in output
    assert "benchmark_gate_failed" in output
    assert "detection_rate" in output
