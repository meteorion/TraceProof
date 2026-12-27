"""T5-5 集成：seed-demo 种子缺陷基准（V9 阈值）经真实 API / CLI 跑通。

真实启动 demo SUT（随机端口）+ TestClient lifespan + 临时 SQLite / 证据目录；
校验六指标达到 G5-3 阈值（检出率≥0.70、误报率≤0.10、证据完整率=1.0、重复一致）、
证据 blob 可校验、模型/镜像只读信息不泄露密钥。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from traceproof import cli
from traceproof.api.app import create_app

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
EVAL_METRIC_NAMES = [
    "detection_rate",
    "false_positive_rate",
    "evidence_completeness",
    "cost_usd",
    "human_duration_s",
    "repeat_consistency",
]


@contextmanager
def _client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    base_url: str,
) -> Iterator[TestClient]:
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(tmp_path / "eval.db"))
    monkeypatch.setenv("TRACEPROOF_EVIDENCE__ROOT", str(tmp_path / "evidence"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__DEMO_BASE_URL", base_url)
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASE_TIMEOUT_S", "30")
    with TestClient(create_app()) as client:
        yield client


def _assert_error(response: Any, status_code: int, code: str) -> dict[str, Any]:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert body["error"]["code"] == code
    return body["error"]


def _evidence_blobs(evidence_dir: Path) -> list[Path]:
    return [
        path
        for path in evidence_dir.iterdir()
        if path.is_file() and len(path.name) == 64 and all(ch in "0123456789abcdef" for ch in path.name)
    ]


def test_eval_benchmark_api_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    with _client(tmp_path, monkeypatch, demo_sut_url) as client:
        info = client.get("/api/evals/model-info")
        assert info.status_code == 200, info.text
        info_body = info.json()
        assert info_body["provider"] == "openai_compatible"
        assert info_body["model"]
        assert info_body["image"]
        assert info_body["image_digest"].startswith("sha256:")
        assert info_body["runner_version"].startswith("traceproof ")
        assert info_body["allow_real_env"] is False
        assert "demo-sut" in info_body["egress_allowlist"]
        assert "api_key" not in info.text.lower() and "sk-" not in info.text

        empty = client.get("/api/evals")
        assert empty.status_code == 200
        assert empty.json() == {"items": []}

        created = client.post("/api/evals", json={"benchmark": "seed-demo", "repeat": 2})
        assert created.status_code == 202, created.text
        run = created.json()
        assert run["id"].startswith("EVAL-")
        assert run["benchmark"] == "seed-demo"
        assert run["status"] == "completed", run
        assert run["error"] is None
        assert run["started_at"] is not None and run["ended_at"] is not None
        assert run["model_provider"] == "openai_compatible"
        assert run["image_digest"].startswith("sha256:")

        metrics = run["metrics"]
        assert list(metrics) == EVAL_METRIC_NAMES
        assert metrics["detection_rate"] >= 0.70
        assert metrics["false_positive_rate"] <= 0.10
        assert metrics["evidence_completeness"] == 1.0
        assert metrics["repeat_consistency"] == 1.0
        assert metrics["cost_usd"] == 0.0
        assert metrics["human_duration_s"] == 0.0

        assert [item["name"] for item in run["metric_items"]] == EVAL_METRIC_NAMES
        items = {item["name"]: item for item in run["metric_items"]}
        assert items["detection_rate"]["details"]["detected"] == items["detection_rate"]["details"]["total"]
        assert len(items["detection_rate"]["details"]["per_defect"]) == 8
        assert items["false_positive_rate"]["details"]["false_positives"] == 0
        assert items["repeat_consistency"]["details"]["repeat"] == 2
        assert len(set(items["repeat_consistency"]["details"]["signatures"])) == 1
        assert run["config"]["repeat"] == 2
        assert run["config"]["allow_real_env"] is False
        assert "started_at" in run["config"] and "ended_at" in run["config"]

        # 证据包真实落盘且内容寻址一致（每个 blob 校验 sha256；含脱敏 transcript）
        blobs = _evidence_blobs(tmp_path / "evidence")
        assert len(blobs) >= 21
        evidence_docs: list[dict[str, Any]] = []
        for path in blobs:
            raw = path.read_bytes()
            assert hashlib.sha256(raw).hexdigest() == path.name
            evidence_docs.append(json.loads(raw.decode("utf-8")))
        assert {"benchmark", "case_id", "checks", "transcript"} <= set(evidence_docs[0])
        transcript_text = json.dumps([doc["transcript"] for doc in evidence_docs], ensure_ascii=False)
        assert "tp_demo_session" not in transcript_text
        assert "Cookie" not in transcript_text
        assert any(doc["case_id"] == "coupon_stack" for doc in evidence_docs)

        detail = client.get(f"/api/evals/{run['id']}")
        assert detail.status_code == 200
        assert detail.json() == run

        second = client.post("/api/evals", json={"benchmark": "seed-demo", "repeat": 1})
        assert second.status_code == 202
        second_body = second.json()
        assert second_body["status"] == "completed"
        assert second_body["id"] != run["id"]
        assert second_body["metrics"]["repeat_consistency"] == 1.0

        listed = client.get("/api/evals", params={"limit": 1})
        assert listed.status_code == 200
        listed_items = listed.json()["items"]
        assert [item["id"] for item in listed_items] == [second_body["id"]]
        assert listed_items[0]["metrics"] == second_body["metrics"]

        missing = client.get("/api/evals/EVAL-261227-999")
        _assert_error(missing, 404, "not_found")

        bad_benchmark = client.post("/api/evals", json={"benchmark": "not-a-benchmark"})
        _assert_error(bad_benchmark, 422, "validation_error")

        bad_repeat = client.post("/api/evals", json={"benchmark": "seed-demo", "repeat": 9})
        _assert_error(bad_repeat, 422, "validation_error")


def test_eval_cli_benchmark_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str) -> None:
    db_path = tmp_path / "cli-eval.db"
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(db_path))
    monkeypatch.setenv("TRACEPROOF_EVIDENCE__ROOT", str(tmp_path / "evidence"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__DEMO_BASE_URL", demo_sut_url)
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASE_TIMEOUT_S", "30")
    runner = CliRunner()
    env = {"COLUMNS": "200", "NO_COLOR": "1"}

    pending = runner.invoke(cli.app, ["eval", "--benchmark", "seed-demo"], env=env)
    assert pending.exit_code == 0, pending.output
    assert "status=pending" in pending.output

    started = runner.invoke(
        cli.app,
        ["eval", "--benchmark", "seed-demo", "--repeat", "2", "--start", "--json"],
        env=env,
    )
    assert started.exit_code == 0, started.output
    payload = json.loads(started.stdout)
    assert payload["id"].startswith("EVAL-")
    assert payload["status"] == "completed"
    assert payload["metrics"]["detection_rate"] >= 0.70
    assert payload["metrics"]["false_positive_rate"] <= 0.10
    assert payload["metrics"]["evidence_completeness"] == 1.0
    assert payload["metrics"]["repeat_consistency"] == 1.0

    invalid = runner.invoke(cli.app, ["eval", "--benchmark", "nope", "--start"], env=env)
    assert invalid.exit_code == 2
    assert "评测参数不符合契约" in invalid.output
