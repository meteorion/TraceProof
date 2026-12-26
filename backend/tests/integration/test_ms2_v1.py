"""MS2 V1 标定（G2-5）：手写用例 TC-SETTLE-01 的三场景 + 缺 expected 场景，全程真实 Runner。

- 正常：pass（证据完整、断言全匹配、人工确认写审计）；
- 注入缺陷（coupon_stack）：fail 且定位到断言 / 证据，改判追加新 Verdict 不改旧记录；
- 去掉抓包：cannot_verify（缺必需证据，绝不得 pass）；
- 缺 expected：cannot_verify（即使证据完整也不得 pass）。
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from traceproof.api.app import create_app
from traceproof.core.contracts.base import content_hash
from traceproof.core.contracts.evidence import EvidencePack
from traceproof.orchestrator.store import OrchestrationStore

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_CASE_DIR = REPO_ROOT / "examples" / "cases" / "TC-SETTLE-01"


def _set_defects(base_url: str, enabled: list[str]) -> None:
    request = urllib.request.Request(
        f"{base_url}/__demo/defects",
        data=json.dumps({"enabled": enabled}).encode("utf-8"),
        method="PUT",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200


@contextmanager
def _client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    base_url: str,
    *,
    cases_dir: Path | None = None,
) -> Iterator[tuple[TestClient, Path]]:
    db_path = tmp_path / "api.db"
    monkeypatch.setenv("TRACEPROOF_STORAGE__DB_PATH", str(db_path))
    monkeypatch.setenv("TRACEPROOF_EVIDENCE__ROOT", str(tmp_path / "evidence"))
    monkeypatch.setenv("TRACEPROOF_RUNNER__DEMO_BASE_URL", base_url)
    monkeypatch.setenv("TRACEPROOF_RUNNER__CASES_DIR", str(cases_dir or REPO_ROOT / "examples" / "cases"))
    monkeypatch.setenv("TRACEPROOF_EXECUTOR", "auto")
    monkeypatch.setenv("TRACEPROOF_WORKER_LEASE_TTL_S", "10")
    with TestClient(create_app()) as client:
        yield client, db_path


def _wait_status(client: TestClient, task_id: str, statuses: set[str], timeout: float = 90.0) -> dict:
    deadline = time.monotonic() + timeout
    detail: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/tasks/{task_id}")
        assert response.status_code == 200, response.text
        detail = response.json()
        if detail["task"]["status"] in statuses:
            return detail
        time.sleep(0.1)
    pytest.fail(
        f"任务 {task_id} 未在 {timeout}s 内进入 {sorted(statuses)}；"
        f"当前 {detail.get('task', {}).get('status')} / "
        f"{detail.get('task', {}).get('current_stage')}，"
        f"stages={[(s['key'], s['status']) for s in detail.get('stages', [])]}"
    )


def _start_regression(client: TestClient) -> str:
    created = client.post(
        "/api/tasks",
        json={"type": "regression", "project_id": "demo", "env": "demo", "auto_start": True},
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "queued"
    return created.json()["task_id"]


def _copy_case(tmp_path: Path, mutate) -> Path:
    raw = json.loads((SAMPLE_CASE_DIR / "case.json").read_text(encoding="utf-8"))
    mutate(raw)
    target = tmp_path / "cases" / "TC-SETTLE-01"
    target.mkdir(parents=True, exist_ok=True)
    (target / "case.json").write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return tmp_path / "cases"


def _verify_report_evidence(client: TestClient, report: dict) -> list[dict]:
    run = report["runs"][0]
    pack = run["evidence_pack"]
    assert pack["items"], "证据包至少要有 1 项证据"
    items: list[dict] = []
    for item in pack["items"]:
        response = client.get(item["url"])
        assert response.status_code == 200, response.text
        content = response.content
        assert hashlib.sha256(content).hexdigest() == item["sha256"]
        assert len(content) == item["size_bytes"]
        assert response.headers["content-type"].split(";")[0] == item["content_type"].split(";")[0]
        items.append(item)
    detail = client.get(f"/api/evidence-packs/{pack['id']}")
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["verification"]["ok"] is True, payload["verification"]["problems"]
    assert payload["manifest_hash"] == content_hash(EvidencePack.model_validate(payload["pack"]))
    assert payload["manifest_hash"] == run["verdict"]["evidence_hash"]
    return items


def _audit_ok(db_path: Path) -> dict:
    store = OrchestrationStore(db_path)
    try:
        chains = store.verify_chains()
    finally:
        store.close()
    assert chains["ok"] is True, chains
    return chains


# ---------------------------------------------------------------- 场景 1：正常 pass


def test_v1_normal_path_pass_and_human_confirm_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    with _client(tmp_path, monkeypatch, demo_sut_url) as (client, db_path):
        task_id = _start_regression(client)
        waiting = _wait_status(client, task_id, {"waiting_human", "failed"})
        assert waiting["task"]["status"] == "waiting_human", waiting["task"]
        stages = {stage["key"]: stage for stage in waiting["stages"]}
        for key in ("intake", "queue_run", "execute", "verify", "report"):
            assert stages[key]["status"] == "done", (key, stages[key])
        assert stages["human_confirm"]["status"] == "waiting_human"

        report = waiting["report"]
        summary = report["summary"]
        assert summary["total_runs"] == 1
        assert summary["total_verdicts"] == 1
        assert summary["by_outcome"] == {
            "pass": 1,
            "fail": 0,
            "blocked": 0,
            "cannot_verify": 0,
            "error": 0,
        }
        assert summary["issues"] == 0
        assert summary["min_evidence_completeness"] == 1.0
        assert summary["human_tasks_pending"] == 1

        run = report["runs"][0]
        verdict = run["verdict"]
        assert verdict["outcome"] == "pass"
        assert verdict["reason_codes"] == []
        assert verdict["case_id"] == "TC-SETTLE-01"
        assert verdict["evidence_completeness"] == 1.0
        assert run["manifest"]["id"] == run["manifest_id"]
        assert report["runs"][0]["evaluations"]
        for evaluation in run["evaluations"]:
            assert evaluation["status"] == "matched", evaluation
        by_key = {item["key"]: item for item in run["evaluations"]}
        assert by_key["a1"]["expected"] == "¥169.20" and by_key["a1"]["actual"] == "¥169.20"
        assert by_key["a4"]["expected"] == 169.2 and by_key["a4"]["actual"] == 169.2
        assert run["evidence_pack"]["completeness"] == 1.0
        assert run["evidence_pack"]["missing_required"] == []
        assert len(run["evidence_pack"]["items"]) == 5

        items = _verify_report_evidence(client, report)
        network_item = next(item for item in items if item["kind"] == "network")
        network_text = client.get(network_item["url"]).content.decode("utf-8").lower()
        assert "authorization" not in network_text
        assert "cookie" not in network_text
        assert "set-cookie" not in network_text

        # 单 Run 报告与 manifest 端点
        run_report = client.get(f"/api/runs/{run['run_id']}/report")
        assert run_report.status_code == 200, run_report.text
        assert run_report.json()["focus_run_id"] == run["run_id"]
        assert run_report.json()["runs"][0]["verdict"]["id"] == verdict["id"]
        manifest = client.get(f"/api/manifests/{run['manifest_id']}")
        assert manifest.status_code == 200, manifest.text
        manifest_body = manifest.json()
        assert manifest_body["hash"] == run["manifest"]["hash"]
        assert manifest_body["entries"] == [{"case_id": "TC-SETTLE-01", "case_version": 1, "priority": "P1"}]

        human = waiting["human_tasks"][0]
        assert human["kind"] == "confirm_verdict"
        assert human["payload"]["evidence_hash"] == verdict["evidence_hash"]
        assert human["payload"]["verdict_id"] == verdict["id"]
        resolved = client.post(
            f"/api/human-tasks/{human['id']}/resolve",
            json={"decision": "confirm", "comment": "V1 正常路径确认"},
        )
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["task_status"] == "queued"

        final = _wait_status(client, task_id, {"succeeded"})
        final_summary = final["report"]["summary"]
        assert final_summary["confirmations"]["verdict.confirm"] == 1
        assert final_summary["confirmations"]["verdict.reject"] == 0
        assert final_summary["confirmations"]["verdict.override"] == 0
        assert final_summary["human_tasks_pending"] == 0
        confirmations = final["report"]["runs"][0]["confirmations"]
        assert [item["action"] for item in confirmations] == ["verdict.confirm"]
        record = confirmations[0]
        assert record["actor"] == "api"
        assert record["evidence_hash"] == verdict["evidence_hash"]
        assert record["timestamp"]
        assert record["after"]["comment"] == "V1 正常路径确认"

        assert (
            _audit_ok(db_path)["audit"]["count"] == 5
        )  # create/confirm/start + verdict.confirm + human.resolve


# ---------------------------------------------------------------- 场景 2：注入缺陷 fail + 改判


def test_v1_injected_defect_fails_with_evidence_and_override_appends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, ["coupon_stack"])
    try:
        with _client(tmp_path, monkeypatch, demo_sut_url) as (client, db_path):
            task_id = _start_regression(client)
            waiting = _wait_status(client, task_id, {"waiting_human", "failed"})
            assert waiting["task"]["status"] == "waiting_human", waiting["task"]

            report = waiting["report"]
            assert report["summary"]["issues"] == 1
            run = report["runs"][0]
            verdict = run["verdict"]
            assert verdict["outcome"] == "fail"
            assert verdict["reason_codes"] == ["assertion_mismatch"]
            assert run["evidence_pack"]["completeness"] == 1.0

            issue = report["issues"][0]
            assert issue["run_id"] == run["run_id"]
            assert issue["outcome"] == "fail"
            failing = {item["key"]: item for item in issue["assertions"]}
            assert failing["a1"]["status"] == "mismatched"
            assert failing["a1"]["expected"] == "¥169.20"
            assert failing["a1"]["actual"] == "¥196.20"
            assert failing["a4"]["expected"] == 169.2
            assert failing["a4"]["actual"] == 196.2
            assert "a2" in failing  # 订单页应付金额同样不匹配
            assert "a3" not in failing  # HTTP 201 仍匹配，仅金额断言失败

            items = _verify_report_evidence(client, report)
            assert {item["kind"] for item in items} >= {"screenshot", "dom_snapshot", "network", "console"}

            old_id = verdict["id"]
            overridden = client.post(
                f"/api/verdicts/{old_id}/override",
                json={"outcome": "cannot_verify", "comment": "人工复核：缺陷已复现，先转待查", "actor": "qa"},
            )
            assert overridden.status_code == 200, overridden.text
            new_row = overridden.json()
            new_id = new_row["verdict_id"]
            assert new_id != old_id
            assert new_row["outcome"] == "cannot_verify"
            assert new_row["supersedes_id"] == old_id
            assert new_row["is_override"] is True
            assert new_row["evidence_hash"] == verdict["evidence_hash"]

            # 原 Verdict 不可改：旧记录保持 fail 且字段不变
            old_after = client.get(f"/api/verdicts/{old_id}").json()
            assert old_after["outcome"] == "fail"
            assert old_after["verdict"]["reason_codes"] == ["assertion_mismatch"]
            assert old_after["supersedes_id"] is None

            # 已被取代的旧判定不能再确认 / 改判
            stale = client.post(f"/api/verdicts/{old_id}/confirm", json={"comment": "x"})
            assert stale.status_code == 409, stale.text
            assert stale.json()["error"]["code"] == "verdict_superseded"
            stale_override = client.post(
                f"/api/verdicts/{old_id}/override",
                json={"outcome": "pass", "comment": "x"},
            )
            assert stale_override.status_code == 409

            confirmed = client.post(
                f"/api/verdicts/{new_id}/confirm", json={"comment": "确认转待查", "actor": "qa"}
            )
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["action"] == "verdict.confirm"
            assert confirmed.json()["evidence_hash"] == verdict["evidence_hash"]
            rejected = client.post(
                f"/api/verdicts/{new_id}/reject", json={"comment": "先否决原结论", "actor": "qa"}
            )
            assert rejected.status_code == 200, rejected.text
            assert rejected.json()["action"] == "verdict.reject"

            human = waiting["human_tasks"][0]
            resolved = client.post(
                f"/api/human-tasks/{human['id']}/resolve",
                json={"decision": "confirm", "comment": "人工确认后继续"},
            )
            assert resolved.status_code == 200, resolved.text
            final = _wait_status(client, task_id, {"succeeded"})

            final_report = final["report"]
            history = final_report["runs"][0]["verdict_history"]
            assert len(history) == 2
            assert history[0]["verdict"]["id"] == old_id
            assert history[0]["is_current"] is False
            assert history[0]["is_override"] is False
            assert history[1]["verdict"]["id"] == new_id
            assert history[1]["is_current"] is True
            assert history[1]["is_override"] is True
            assert history[1]["supersedes_id"] == old_id
            assert history[1]["verdict"]["id"] == new_id
            assert history[1]["is_current"] is True
            assert history[1]["is_override"] is True
            assert history[1]["verdict"]["outcome"] == "cannot_verify"

            confirmations = final_report["summary"]["confirmations"]
            assert confirmations == {"verdict.confirm": 2, "verdict.reject": 1, "verdict.override": 1}
            current = final_report["runs"][0]["verdict"]
            assert current["id"] == new_id
            actions = [item["action"] for item in final_report["runs"][0]["confirmations"]]
            assert actions.count("verdict.override") == 1
            assert actions.count("verdict.confirm") == 2
            assert actions.count("verdict.reject") == 1

            _audit_ok(db_path)
    finally:
        _set_defects(demo_sut_url, [])


# ---------------------------------------------------------------- 场景 3：去掉抓包 cannot_verify


def test_v1_missing_network_capture_is_cannot_verify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])
    cases_dir = _copy_case(tmp_path, lambda raw: raw.update({"capture": {"network": False}}))
    with _client(tmp_path, monkeypatch, demo_sut_url, cases_dir=cases_dir) as (client, db_path):
        task_id = _start_regression(client)
        waiting = _wait_status(client, task_id, {"waiting_human", "failed"})
        assert waiting["task"]["status"] == "waiting_human", waiting["task"]

        report = waiting["report"]
        run = report["runs"][0]
        verdict = run["verdict"]
        assert verdict["outcome"] == "cannot_verify"
        assert verdict["outcome"] != "pass"
        assert "evidence_missing" in verdict["reason_codes"]
        assert verdict["evidence_completeness"] == 0.75

        pack = run["evidence_pack"]
        assert pack["completeness"] == 0.75
        assert "Network 抓包" in pack["missing_required"]
        kinds = {item["kind"] for item in pack["items"]}
        assert "network" not in kinds
        assert len(pack["items"]) == 4

        evaluations = {item["key"]: item for item in run["evaluations"]}
        assert evaluations["a1"]["status"] == "matched"
        assert evaluations["a2"]["status"] == "matched"
        assert evaluations["a3"]["status"] == "unresolved"
        assert evaluations["a3"]["reason_code"] == "evidence_missing"
        assert evaluations["a4"]["status"] == "unresolved"
        assert evaluations["a4"]["reason_code"] == "evidence_missing"
        assert report["summary"]["issues"] == 1
        assert report["issues"][0]["outcome"] == "cannot_verify"
        _verify_report_evidence(client, report)
        _audit_ok(db_path)


# ---------------------------------------------------------------- 场景 4：缺 expected cannot_verify


def test_v1_missing_expected_is_cannot_verify_even_with_complete_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str
) -> None:
    _set_defects(demo_sut_url, [])

    def drop_expected(raw: dict) -> None:
        for assertion in raw["assertions"]:
            if assertion["key"] == "a4":
                assertion.pop("expected")

    cases_dir = _copy_case(tmp_path, drop_expected)
    with _client(tmp_path, monkeypatch, demo_sut_url, cases_dir=cases_dir) as (client, db_path):
        task_id = _start_regression(client)
        waiting = _wait_status(client, task_id, {"waiting_human", "failed"})
        assert waiting["task"]["status"] == "waiting_human", waiting["task"]

        report = waiting["report"]
        run = report["runs"][0]
        verdict = run["verdict"]
        assert verdict["outcome"] == "cannot_verify"
        assert verdict["reason_codes"] == ["expected_missing"]
        assert verdict["evidence_completeness"] == 1.0
        assert run["evidence_pack"]["completeness"] == 1.0
        evaluations = {item["key"]: item for item in run["evaluations"]}
        assert evaluations["a4"]["status"] == "unresolved"
        assert evaluations["a4"]["reason_code"] == "expected_missing"
        assert evaluations["a4"]["expected"] is None
        assert "a1" in {key for key, item in evaluations.items() if item["status"] == "matched"}
        _verify_report_evidence(client, report)
        _audit_ok(db_path)


# ---------------------------------------------------------------- API 错误信封


def test_ms2_api_error_envelopes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, demo_sut_url: str) -> None:
    _set_defects(demo_sut_url, [])
    with _client(tmp_path, monkeypatch, demo_sut_url) as (client, _db):
        missing_report = client.get("/api/tasks/TASK-000000-999/report")
        assert missing_report.status_code == 404
        assert missing_report.json()["error"]["code"] == "not_found"

        bad_sha = client.get("/api/evidence/xyz")
        assert bad_sha.status_code == 422
        assert bad_sha.json()["error"]["code"] == "invalid_input"

        unknown_sha = client.get(f"/api/evidence/{'0' * 64}")
        assert unknown_sha.status_code == 404
        assert unknown_sha.json()["error"]["code"] == "not_found"

        missing_verdict = client.post("/api/verdicts/VRD-000000-999/confirm", json={"comment": "x"})
        assert missing_verdict.status_code == 404

        missing_run = client.get("/api/runs/RUN-000000-999/report")
        assert missing_run.status_code == 404

        missing_manifest = client.get("/api/manifests/MAN-000000-999")
        assert missing_manifest.status_code == 404

        bad_override = client.post(
            "/api/verdicts/VRD-000000-999/override", json={"outcome": "pass", "comment": ""}
        )
        assert bad_override.status_code == 422
