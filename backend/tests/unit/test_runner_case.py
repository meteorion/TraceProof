"""G2-1 薄 Runner 用例校验 / 分片 / 脱敏单元测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from traceproof_runner.case import (
    CaseLoadError,
    iter_case_files,
    load_case_data,
    load_case_file,
    parse_shard,
    shard_items,
)
from traceproof_runner.redact import (
    filter_headers,
    is_sensitive_header,
    normalize_url,
    redact_text,
    redact_value,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_CASE = REPO_ROOT / "examples" / "cases" / "TC-SETTLE-01" / "case.json"


def _base_case() -> dict:
    return {
        "case_id": "TC-DEMO-01",
        "title": "示例用例",
        "steps": [{"key": "s1", "action": "goto", "target": "/"}],
        "assertions": [
            {"key": "a1", "kind": "ui_text", "target": "#title", "expected": "首页"},
        ],
    }


# ---------------------------------------------------------------- 用例加载


def test_load_sample_case() -> None:
    case = load_case_file(SAMPLE_CASE)
    assert case.case_id == "TC-SETTLE-01"
    assert case.case_version == 1
    assert case.timeout_s == 45
    assert len(case.steps) == 12
    assert [item.key for item in case.assertions] == ["a1", "a2", "a3", "a4"]
    assert case.assertions[2].target == "POST /api/orders"
    assert case.assertions[2].extract == "status"
    assert case.assertions[3].extract == "body.order.payable_amount"
    assert case.capture.network is True


def test_iter_case_files_lists_sorted_case_json(tmp_path: Path) -> None:
    for name in ("TC-B", "TC-A"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "case.json").write_text(json.dumps({**_base_case(), "case_id": name}), encoding="utf-8")
    files = iter_case_files(tmp_path)
    assert [item.parent.name for item in files] == ["TC-A", "TC-B"]
    assert iter_case_files(tmp_path / "TC-A" / "case.json") == [tmp_path / "TC-A" / "case.json"]
    assert iter_case_files(tmp_path) == list(tmp_path.glob("*/case.json"))


def test_iter_case_files_missing_dir_raises(tmp_path: Path) -> None:
    with pytest.raises(CaseLoadError, match="不存在"):
        iter_case_files(tmp_path / "nope")


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda c: c.pop("steps"), "steps"),
        (lambda c: c.update(case_id="bad id"), "case_id"),
        (lambda c: c.update(title="  "), "title"),
        (lambda c: c.update(unknown=1), "未知字段"),
        (lambda c: c.update(steps=[{"key": "s1", "action": "jump"}]), "action"),
        (
            lambda c: c.update(
                steps=[
                    {"key": "s1", "action": "goto", "target": "/"},
                    {"key": "s1", "action": "goto", "target": "/x"},
                ]
            ),
            "不得重复",
        ),
        (
            lambda c: c.update(assertions=[{"key": "a1", "kind": "network", "target": "/api/orders"}]),
            "POST /api/orders",
        ),
        (
            lambda c: c.update(
                assertions=[{"key": "a1", "kind": "api_json", "target": "GET /api/x", "extract": "order.id"}]
            ),
            "body",
        ),
        (
            lambda c: c.update(
                assertions=[{"key": "a1", "kind": "ui_state", "target": "#x", "probe": "gone"}]
            ),
            "probe",
        ),
        (
            lambda c: c.update(
                assertions=[{"key": "a1", "kind": "ui_text", "target": "#x", "step_key": "s9"}]
            ),
            "不存在的步骤",
        ),
        (
            lambda c: c.update(capture={"network": "no"}),
            "布尔值",
        ),
    ],
)
def test_invalid_case_rejected(mutate, match: str) -> None:
    raw = _base_case()
    mutate(raw)
    with pytest.raises(CaseLoadError, match=match):
        load_case_data(raw)


def test_assertion_without_expected_is_allowed() -> None:
    raw = _base_case()
    raw["assertions"] = [{"key": "a1", "kind": "ui_text", "target": "#title"}]
    case = load_case_data(raw)
    assert case.assertions[0].expected is None
    assert case.assertions[0].has_expected is False


def test_capture_override_parsed() -> None:
    raw = _base_case()
    raw["capture"] = {"network": False, "trace": False}
    case = load_case_data(raw)
    assert case.capture.network is False
    assert case.capture.trace is False
    assert case.capture.screenshot is True


# ---------------------------------------------------------------- 分片


def test_parse_shard_and_shard_items() -> None:
    assert parse_shard("0/1") == (0, 1)
    assert parse_shard(" 1 / 3 ") == (1, 3)
    items = [1, 2, 3, 4, 5]
    assert shard_items(items, 0, 2) == [1, 3, 5]
    assert shard_items(items, 1, 2) == [2, 4]
    assert shard_items(items, 0, 1) == items


@pytest.mark.parametrize("spec", ["", "1", "1/0", "2/2", "a/b", "-1/2"])
def test_parse_shard_invalid(spec: str) -> None:
    with pytest.raises(CaseLoadError):
        parse_shard(spec)


def test_shard_items_invalid_args() -> None:
    with pytest.raises(CaseLoadError):
        shard_items([1], 0, 0)
    with pytest.raises(CaseLoadError):
        shard_items([1], 1, 1)


# ---------------------------------------------------------------- 脱敏


def test_sensitive_headers_dropped() -> None:
    for name in ("Authorization", "Cookie", "Set-Cookie", "X-Api-Key", "X-Auth-Token", "Proxy-Authorization"):
        assert is_sensitive_header(name), name
    assert not is_sensitive_header("Content-Type")
    assert not is_sensitive_header("X-Request-Id")

    headers, changed = filter_headers(
        {
            "Authorization": "Bearer secret-token",
            "Cookie": "sid=abc; theme=dark",
            "Set-Cookie": "sid=abc",
            "Content-Type": "application/json",
            "X-Request-Id": "req-1",
            "X-Contact": "buyer@demo.local",
        }
    )
    assert changed is True
    assert set(headers) == {"Content-Type", "X-Request-Id", "X-Contact"}
    assert headers["Content-Type"] == "application/json"
    assert headers["X-Request-Id"] == "req-1"
    assert headers["X-Contact"] == "<email>"
    assert "secret-token" not in json.dumps(headers)


def test_filter_headers_unchanged_flag() -> None:
    headers, changed = filter_headers({"Accept": "text/html"})
    assert headers == {"Accept": "text/html"}
    assert changed is False


def test_redact_text_masks_email_phone_bearer() -> None:
    masked, changed = redact_text("联系 buyer@demo.local 或 13800138000，令牌 Bearer abc.def-123")
    assert changed is True
    assert "buyer@demo.local" not in masked
    assert "13800138000" not in masked
    assert "abc.def-123" not in masked
    assert "<email>" in masked and "<phone>" in masked
    assert "Bearer <redacted>" in masked

    same, changed_again = redact_text("普通文本 12345")
    assert same == "普通文本 12345"
    assert changed_again is False
    assert redact_text(None) == (None, False)


def test_redact_value_recursive() -> None:
    value = {"email": "a@b.com", "list": ["13800138000", 3], "nested": {"token": "Bearer xyz"}}
    masked, changed = redact_value(value)
    assert changed is True
    assert masked["email"] == "<email>"
    assert masked["list"] == ["<phone>", 3]
    assert masked["nested"]["token"] == "Bearer <redacted>"


def test_normalize_url_sorts_and_masks_query() -> None:
    url = "https://demo.local/orders?z=1&token=abc&a=2&session=s#frag"
    normalized = normalize_url(url)
    assert normalized == "https://demo.local/orders?a=2&session=%2A%2A%2A&token=%2A%2A%2A&z=1"
    assert "frag" not in normalized
    assert "abc" not in normalized
