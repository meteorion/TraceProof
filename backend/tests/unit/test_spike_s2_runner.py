"""S2 spike 单元测试：分片解析、清单校验、结果合并。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from traceproof.spikes.s2_thin_runner import (
    ManifestError,
    load_manifest,
    merge_shard_results,
    parse_shard,
    shard_cases,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
MANIFEST = REPO_ROOT / "examples" / "spikes" / "s2_manifest.json"


def test_parse_shard_accepts_valid_specs() -> None:
    assert parse_shard("0/2") == (0, 2)
    assert parse_shard(" 1 / 3 ") == (1, 3)


@pytest.mark.parametrize("spec", ["", "1", "0/0", "2/2", "-1/2", "a/b"])
def test_parse_shard_rejects_invalid_specs(spec: str) -> None:
    with pytest.raises(ManifestError):
        parse_shard(spec)


def test_shard_cases_round_robin_is_stable() -> None:
    cases = [{"case_id": f"C{i}"} for i in range(5)]
    shard0 = shard_cases(cases, 0, 2)
    shard1 = shard_cases(cases, 1, 2)
    assert [c["case_id"] for c in shard0] == ["C0", "C2", "C4"]
    assert [c["case_id"] for c in shard1] == ["C1", "C3"]
    assert sorted(shard0 + shard1, key=lambda c: c["case_id"]) == sorted(cases, key=lambda c: c["case_id"])
    # 3 条用例分 2 片 → 0 号 2 条、1 号 1 条
    three = [{"case_id": f"C{i}"} for i in range(3)]
    assert len(shard_cases(three, 0, 2)) == 2
    assert len(shard_cases(three, 1, 2)) == 1


def test_shard_cases_when_total_exceeds_cases() -> None:
    cases = [{"case_id": "A"}, {"case_id": "B"}]
    assert shard_cases(cases, 0, 4) == [{"case_id": "A"}]
    assert shard_cases(cases, 1, 4) == [{"case_id": "B"}]
    assert shard_cases(cases, 2, 4) == []
    assert shard_cases(cases, 3, 4) == []


@pytest.mark.parametrize(("index", "total"), [(0, 0), (2, 2), (-1, 2)])
def test_shard_cases_rejects_invalid_index(index: int, total: int) -> None:
    with pytest.raises(ManifestError):
        shard_cases([], index, total)


def test_load_example_manifest() -> None:
    manifest = load_manifest(MANIFEST)
    assert manifest["run_id"] == "RUN-261226-901"
    assert [case["case_id"] for case in manifest["cases"]] == [
        "TC-SPIKE-001",
        "TC-SPIKE-002",
        "TC-SPIKE-003",
    ]
    assert manifest["defaults"] == {"timeout_s": 60.0, "step_timeout_ms": 10000}
    slow = manifest["cases"][2]
    assert slow["timeout_s"] == 1.5


def _write_manifest(tmp_path: Path, payload: object) -> Path:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _minimal_manifest(cases: list[dict[str, object]], **extra: object) -> dict[str, object]:
    return {"run_id": "RUN-261226-999", "cases": cases, **extra}


def test_load_manifest_rejects_duplicate_case_ids(tmp_path: Path) -> None:
    case = {"case_id": "C1", "steps": [{"goto": "/login"}]}
    path = _write_manifest(tmp_path, _minimal_manifest([case, dict(case)]))
    with pytest.raises(ManifestError, match="重复"):
        load_manifest(path)


def test_load_manifest_rejects_unknown_step_field(tmp_path: Path) -> None:
    case = {"case_id": "C1", "steps": [{"goto": "/login", "bogus": 1}]}
    path = _write_manifest(tmp_path, _minimal_manifest([case]))
    with pytest.raises(ManifestError, match="未知字段"):
        load_manifest(path)


def test_load_manifest_rejects_two_actions_in_one_step(tmp_path: Path) -> None:
    case = {"case_id": "C1", "steps": [{"goto": "/login", "click": "#x"}]}
    path = _write_manifest(tmp_path, _minimal_manifest([case]))
    with pytest.raises(ManifestError, match="只能包含一个动作键"):
        load_manifest(path)


def test_load_manifest_rejects_dict_action_missing_fields(tmp_path: Path) -> None:
    case = {"case_id": "C1", "steps": [{"fill": {"selector": "#email"}}]}
    path = _write_manifest(tmp_path, _minimal_manifest([case]))
    with pytest.raises(ManifestError, match="缺少字段"):
        load_manifest(path)


def test_load_manifest_rejects_path_traversal_run_id(tmp_path: Path) -> None:
    case = {"case_id": "C1", "steps": [{"goto": "/login"}]}
    path = _write_manifest(tmp_path, _minimal_manifest([case], run_id="../escape"))
    with pytest.raises(ManifestError, match="run_id"):
        load_manifest(path)


def test_load_manifest_rejects_bad_wait_ms(tmp_path: Path) -> None:
    case = {"case_id": "C1", "steps": [{"wait_ms": -5}]}
    path = _write_manifest(tmp_path, _minimal_manifest([case]))
    with pytest.raises(ManifestError, match="wait_ms"):
        load_manifest(path)


def _shard_file(out_dir: Path, run_id: str, index: int, total: int, cases: list[dict[str, object]]) -> None:
    payload = {
        "run_id": run_id,
        "shard": {"index": index, "total": total, "name": f"shard-{index}-of-{total}"},
        "counts": {},
        "cases": cases,
    }
    target = out_dir / run_id / f"shard-{index}-of-{total}" / "raw_result.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_merge_shard_results_combines_and_counts(tmp_path: Path) -> None:
    run_id = "RUN-261226-900"
    _shard_file(
        tmp_path, run_id, 0, 2, [{"case_id": "A", "status": "pass"}, {"case_id": "C", "status": "timeout"}]
    )
    _shard_file(tmp_path, run_id, 1, 2, [{"case_id": "B", "status": "pass"}])
    merged = merge_shard_results(tmp_path, run_id)
    assert merged["totals"] == {"total": 3, "pass": 2, "fail": 0, "timeout": 1, "error": 0}
    assert len(merged["shards"]) == 2
    assert {case["case_id"] for case in merged["cases"]} == {"A", "B", "C"}


def test_merge_shard_results_rejects_duplicate_case_across_shards(tmp_path: Path) -> None:
    run_id = "RUN-261226-900"
    _shard_file(tmp_path, run_id, 0, 2, [{"case_id": "A", "status": "pass"}])
    _shard_file(tmp_path, run_id, 1, 2, [{"case_id": "A", "status": "pass"}])
    with pytest.raises(ManifestError, match="重复出现"):
        merge_shard_results(tmp_path, run_id)


def test_merge_shard_results_requires_results(tmp_path: Path) -> None:
    with pytest.raises(ManifestError, match="未找到"):
        merge_shard_results(tmp_path, "RUN-261226-900")
