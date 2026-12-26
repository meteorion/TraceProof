"""G0-6 S2 集成测试：3 条用例由 2 个进程分片执行，结果与证据完整。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from traceproof.spikes.browser_env import probe_browser_launch
from traceproof.spikes.s2_thin_runner import merge_shard_results

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
MANIFEST = REPO_ROOT / "examples" / "spikes" / "s2_manifest.json"
RUN_ID = "RUN-261226-901"


def test_two_process_shards_produce_complete_results_and_evidence(demo_sut_url: str, tmp_path: Path) -> None:
    available, error = probe_browser_launch()
    if available is None:
        pytest.skip(
            f"Chromium 不可用（先执行 `uv run --directory backend playwright install chromium`）：{error}"
        )

    base_cmd = [
        sys.executable,
        "-m",
        "traceproof.spikes.s2_thin_runner",
        "--manifest",
        str(MANIFEST),
        "--out",
        str(tmp_path),
        "--base-url",
        demo_sut_url,
    ]
    procs = [
        subprocess.Popen(
            [*base_cmd, "--shard", "0/2"],
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        ),
        subprocess.Popen(
            [*base_cmd, "--shard", "1/2"],
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        ),
    ]
    outputs: list[tuple[str, str]] = []
    for proc in procs:
        out, err = proc.communicate(timeout=150)
        outputs.append((out, err))

    (out0, err0), (out1, err1) = outputs
    assert procs[0].returncode == 1, (out0, err0)
    assert procs[1].returncode == 0, (out1, err1)
    assert "Traceback" not in (err0 + err1)
    assert "Future exception was never retrieved" not in (err0 + err1)

    summary0 = json.loads(out0.strip().splitlines()[-1])
    summary1 = json.loads(out1.strip().splitlines()[-1])
    assert summary0["run_id"] == RUN_ID and summary0["shard"] == "0/2"
    assert summary0["cases"] == 2
    assert summary0["counts"] == {"pass": 1, "fail": 0, "timeout": 1, "error": 0}
    assert summary1["shard"] == "1/2" and summary1["cases"] == 1
    assert summary1["counts"] == {"pass": 1, "fail": 0, "timeout": 0, "error": 0}

    merged = merge_shard_results(tmp_path, RUN_ID)
    assert merged["totals"] == {"total": 3, "pass": 2, "fail": 0, "timeout": 1, "error": 0}
    by_id = {case["case_id"]: case for case in merged["cases"]}
    assert set(by_id) == {"TC-SPIKE-001", "TC-SPIKE-002", "TC-SPIKE-003"}

    for case_id in ("TC-SPIKE-001", "TC-SPIKE-002"):
        case = by_id[case_id]
        assert case["status"] == "pass", case
        evidence_names = {Path(item["path"]).name: item["bytes"] for item in case["evidence"]}
        for name in ("trace.zip", "final.png", "dom.html", "network.json", "console.json"):
            assert evidence_names.get(name, 0) > 0, f"{case_id} 缺少证据 {name}: {evidence_names}"
        evidence_dir = Path(case["evidence_dir"])
        assert (evidence_dir / "result.json").is_file()
        network = json.loads((evidence_dir / "network.json").read_text(encoding="utf-8"))
        assert any(item["url"].endswith("/api/quote") for item in network), case_id
        assert any(item["url"].endswith("/api/login") for item in network), case_id

    timeout_case = by_id["TC-SPIKE-003"]
    assert timeout_case["status"] == "timeout"
    assert "超时" in (timeout_case["error"] or "")
    assert timeout_case["assertions"] == []
    assert Path(timeout_case["evidence_dir"], "trace.zip").stat().st_size > 0
