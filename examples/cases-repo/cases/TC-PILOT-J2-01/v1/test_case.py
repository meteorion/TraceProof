"""traceproof 编译产物：TC-PILOT-J2-01 v1（test_case.py，自动生成，请勿手改）。

来源：cases/TC-PILOT-J2-01/v1/spec.json（spec_hash=a3223f3599fdd51caddd7051dbfe164f9f5396fa76701edf7bc74179e34047d4）
编译：compiler.v0 / runner_contract=traceproof_runner.v0

执行：
    TRACEPROOF_DEMO_BASE_URL=http://127.0.0.1:8790 pytest cases/TC-PILOT-J2-01/v1/test_case.py

环境变量：
    TRACEPROOF_DEMO_BASE_URL  demo SUT 基地址（默认 http://127.0.0.1:8790）
    TRACEPROOF_CASE_TIMEOUT_S 单用例超时秒数（默认 120.0）
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path

CASE_ID = 'TC-PILOT-J2-01'
CASE_VERSION = 1
SPEC_HASH = 'a3223f3599fdd51caddd7051dbfe164f9f5396fa76701edf7bc74179e34047d4'
COMPILER_VERSION = 'compiler.v0'
RUNNER_CONTRACT = 'traceproof_runner.v0'
RUNNER_CASE_SOURCE = "cases/TC-PILOT-J2-01/v1/spec.json"
_RUNNER_CASE_JSON = "{\n  \"assertions\": [\n    {\n      \"comparator\": \"contains\",\n      \"expected\": \"支付失败\",\n      \"key\": \"a1\",\n      \"kind\": \"ui_text\",\n      \"step_key\": \"s12\",\n      \"target\": \"[data-testid='pay-error']\"\n    },\n    {\n      \"comparator\": \"eq\",\n      \"expected\": \"待支付\",\n      \"key\": \"a2\",\n      \"kind\": \"ui_text\",\n      \"step_key\": \"s14\",\n      \"target\": \"[data-testid='order-status']\"\n    },\n    {\n      \"comparator\": \"contains\",\n      \"expected\": \"余额支付\",\n      \"key\": \"a3\",\n      \"kind\": \"ui_text\",\n      \"step_key\": \"s14\",\n      \"target\": \"[data-testid='pay-button']\"\n    }\n  ],\n  \"case_id\": \"TC-PILOT-J2-01\",\n  \"case_version\": 1,\n  \"data\": {\n    \"account\": \"empty@demo.local\",\n    \"coupon\": \"CUT30\",\n    \"member_discount\": true\n  },\n  \"env\": \"demo\",\n  \"steps\": [\n    {\n      \"action\": \"goto\",\n      \"key\": \"s0\",\n      \"target\": \"/__demo/reset\"\n    },\n    {\n      \"action\": \"goto\",\n      \"key\": \"s1\",\n      \"target\": \"/login\"\n    },\n    {\n      \"action\": \"click\",\n      \"key\": \"s2\",\n      \"target\": \"[data-testid='quick-empty']\"\n    },\n    {\n      \"action\": \"wait_selector\",\n      \"key\": \"s3\",\n      \"target\": \"[data-testid='cart-subtotal']\"\n    },\n    {\n      \"action\": \"click\",\n      \"key\": \"s4\",\n      \"target\": \"[data-testid='go-checkout']\"\n    },\n    {\n      \"action\": \"wait_selector\",\n      \"key\": \"s5\",\n      \"target\": \"[data-testid='payable-amount']\"\n    },\n    {\n      \"action\": \"click\",\n      \"key\": \"s6\",\n      \"target\": \"[data-testid='coupon-chip-CUT30']\"\n    },\n    {\n      \"action\": \"check\",\n      \"key\": \"s7\",\n      \"target\": \"[data-testid='member-discount']\"\n    },\n    {\n      \"action\": \"wait_text\",\n      \"contains\": \"-¥\",\n      \"key\": \"s8\",\n      \"target\": \"[data-testid='member-off']\"\n    },\n    {\n      \"action\": \"click\",\n      \"key\": \"s9\",\n      \"target\": \"[data-testid='submit-order']\"\n    },\n    {\n      \"action\": \"wait_selector\",\n      \"key\": \"s10\",\n      \"target\": \"[data-testid='order-id']\"\n    },\n    {\n      \"action\": \"click\",\n      \"key\": \"s11\",\n      \"target\": \"[data-testid='pay-button']\"\n    },\n    {\n      \"action\": \"wait_text\",\n      \"contains\": \"支付失败\",\n      \"key\": \"s12\",\n      \"target\": \"[data-testid='pay-error']\"\n    },\n    {\n      \"action\": \"click\",\n      \"key\": \"s13\",\n      \"target\": \"[data-testid='pay-button']\"\n    },\n    {\n      \"action\": \"wait_text\",\n      \"contains\": \"支付失败\",\n      \"key\": \"s14\",\n      \"target\": \"[data-testid='pay-error']\"\n    }\n  ],\n  \"title\": \"J2 余额不足支付失败保持待支付并可在原订单重试\"\n}\n"


def runner_case_dict() -> dict:
    """编译产物内嵌的 Runner 用例 JSON（dry-run 直接执行这份定义）。"""
    return json.loads(_RUNNER_CASE_JSON)


def build_case():
    """构建 Runner 用例定义（经 traceproof_runner 校验）。"""
    from traceproof_runner.case import load_case_data

    return load_case_data(runner_case_dict(), source=f"{CASE_ID}@v{CASE_VERSION}/test_case.py")


def base_url() -> str:
    """demo SUT 基地址（`TRACEPROOF_DEMO_BASE_URL` 优先）。"""
    return os.environ.get("TRACEPROOF_DEMO_BASE_URL", 'http://127.0.0.1:8790').rstrip("/")


def run_once(url: str | None = None, attempt: int = 1) -> dict:
    """在 demo SUT 上执行一次 Runner，返回 raw_result。"""
    from traceproof_runner.runner import RunnerOptions, run_cases

    timeout_s = float(os.environ.get("TRACEPROOF_CASE_TIMEOUT_S", 120.0))
    case = build_case()
    with tempfile.TemporaryDirectory(prefix="traceproof-compiled-") as out_dir:
        results = asyncio.run(
            run_cases(
                [case],
                base_url=(url or base_url()),
                out_dir=out_dir,
                env='demo',
                options=RunnerOptions(default_timeout_s=timeout_s),
                attempt=attempt,
            )
        )
    return results[0]


def test_spec_snapshot_present() -> None:
    """同目录 spec.json 必须存在且与内嵌定义同一用例版本。"""
    spec_file = Path(__file__).with_name("spec.json")
    assert spec_file.is_file(), f"缺少 spec.json：{spec_file}"
    spec = json.loads(spec_file.read_text(encoding="utf-8"))
    assert spec["case_id"] == CASE_ID
    assert spec["version"] == CASE_VERSION


def test_case_passes_on_demo_sut() -> None:
    """在 demo SUT 上执行编译产物：Runner 完成且全部断言 matched 才算通过。"""
    from traceproof.evidence.assertions import evaluate_assertions

    raw = run_once()
    evaluations = evaluate_assertions(raw)
    unmet = [item for item in evaluations if item.get("status") != "matched"]
    assert raw.get("status") == "completed", raw.get("error")
    assert evaluations, "编译产物没有可求值断言（I1）"
    assert not unmet, unmet
