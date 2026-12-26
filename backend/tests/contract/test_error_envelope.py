"""统一错误信封对 trace_id 的健壮性（非法 trace_id 不得让信封自身 500）。"""

from __future__ import annotations

import json

from traceproof.api.errors import envelope_response
from traceproof.logging import set_trace_id


def test_envelope_omits_non_contract_trace_id() -> None:
    set_trace_id("tr_stream")
    try:
        response = envelope_response(404, code="not_found", message="不存在")
    finally:
        set_trace_id("-")
    body = json.loads(response.body)
    assert response.status_code == 404
    assert body["error"]["code"] == "not_found"
    assert "trace_id" not in body


def test_envelope_keeps_contract_trace_id() -> None:
    set_trace_id("tr_abcdef01")
    try:
        response = envelope_response(409, code="conflict", message="冲突")
    finally:
        set_trace_id("-")
    assert json.loads(response.body)["trace_id"] == "tr_abcdef01"
