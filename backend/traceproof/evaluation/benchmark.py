"""T5-5: seed-demo 种子缺陷基准（V9）。

确定性 HTTP 流程直接驱动 `examples/demo-sut`：
- 8 个缺陷开关各对应 1 条可检出断言（检测率）；
- 无缺陷场景运行 8 条检测回归用例 + 5 条正常回归用例（误报率）；
- 每条用例结论与请求/响应脱敏 transcript 写入 EvidenceStore（证据完整率）；
- `repeat` 次同条件运行比较结论签名（重复一致性）。

基准不调用模型（cost_usd=0，无人工介入 human_duration_s=0）；目标地址在执行前按沙箱
白名单/demo 策略校验，基础设施/传输/服务端错误会中止运行而不是计为缺陷检出。
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from http.cookiejar import CookieJar
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from traceproof.config import AppConfig
from traceproof.evidence import EvidenceStore
from traceproof.runners.sandbox import SandboxSpec

BENCHMARK_NAME = "seed-demo"
BENCHMARK_INFRASTRUCTURE_ERROR_CODE = "benchmark_infrastructure_error"
BENCHMARK_TARGET_NOT_ALLOWED_CODE = "benchmark_target_not_allowed"

METRIC_NAMES = (
    "detection_rate",
    "false_positive_rate",
    "evidence_completeness",
    "cost_usd",
    "human_duration_s",
    "repeat_consistency",
)

GATE_THRESHOLDS: dict[str, float] = {
    "detection_rate": 0.70,
    "false_positive_rate": 0.10,
    "evidence_completeness": 1.0,
    "repeat_consistency": 1.0,
}

SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "token",
    "secret",
    "authorization",
    "cookie",
    "apikey",
    "credential",
    "session",
)
REDACTED = "[REDACTED]"


class BenchmarkInfrastructureError(RuntimeError):
    """基准执行期间的基础设施/传输/服务端错误，不能计为缺陷检出。"""

    def __init__(self, message: str, *, kind: str, exception_type: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.exception_type = exception_type


def authorize_benchmark_target(config: AppConfig, base_url: str | None = None) -> str:
    """按沙箱策略校验基准目标；返回未改写的目标地址。"""
    target = (base_url or config.runner.demo_base_url).rstrip("/")
    SandboxSpec.from_config(config).authorize_target(target)
    return target


def _is_sensitive_key(key: str) -> bool:
    normalized = str(key).lower().replace("_", "").replace("-", "")
    return any(part in normalized for part in SENSITIVE_KEY_PARTS)


def _redact_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: REDACTED if _is_sensitive_key(key) else _redact_value(item) for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    return value


def _redact_path(path: str) -> str:
    parsed = urlsplit(path)
    if not parsed.query:
        return path
    query = urlencode(
        [
            (key, REDACTED if _is_sensitive_key(key) else value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        ]
    )
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, parsed.fragment))


def _transport_error(exc: BaseException) -> tuple[str, str]:
    reason = exc.reason if isinstance(exc, URLError) else exc
    name = type(reason).__name__ if isinstance(reason, BaseException) else type(exc).__name__
    lowered = name.lower()
    if "timeout" in lowered:
        kind = "timeout"
    elif "reset" in lowered or "disconnect" in lowered:
        kind = "connection_reset"
    elif "refused" in lowered:
        kind = "connection_refused"
    else:
        kind = "connection_error"
    return kind, name


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    actual: Any
    expected: Any

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "actual": self.actual,
            "expected": self.expected,
        }


def _eq(name: str, actual: Any, expected: Any) -> Check:
    return Check(name=name, passed=actual == expected, actual=actual, expected=expected)


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: dict[str, Any]


def _decode_json(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"raw": raw[:2000].decode("utf-8", "replace")}
    if isinstance(data, dict):
        return data
    return {"value": data}


class SutHttpClient:
    """demo SUT 的 HTTP 客户端：cookie 会话 + 脱敏请求/响应 transcript。"""

    def __init__(self, base_url: str, timeout: float = 10.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)
        self.transcript: list[dict[str, Any]] = []
        self._opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request_headers = {"Accept": "application/json"}
        if data is not None:
            request_headers["Content-Type"] = "application/json; charset=utf-8"
        safe_headers: dict[str, str] = {}
        for key, value in (headers or {}).items():
            request_headers[key] = value
            safe_headers[key] = REDACTED if _is_sensitive_key(key) else value
        redacted_path = _redact_path(path)
        safe_request = {
            "method": method,
            "path": redacted_path,
            "body": _redact_value(body),
            "headers": safe_headers,
        }
        request = Request(self.base_url + path, data=data, method=method, headers=request_headers)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                status = int(response.status)
                raw = response.read()
        except HTTPError as exc:
            status = int(exc.code)
            raw = exc.read()
        except (URLError, OSError) as exc:
            kind, exception_type = _transport_error(exc)
            self.transcript.append(
                {
                    "request": safe_request,
                    "response": {
                        "status": None,
                        "body": {"error": {"kind": kind, "exception": exception_type}},
                    },
                }
            )
            raise BenchmarkInfrastructureError(
                f"SUT 请求失败：{method} {redacted_path}（{exception_type}）",
                kind=kind,
                exception_type=exception_type,
            ) from exc
        response_body = _decode_json(raw)
        self.transcript.append(
            {
                "request": safe_request,
                "response": {"status": status, "body": _redact_value(response_body)},
            }
        )
        if status >= 500:
            raise BenchmarkInfrastructureError(
                f"SUT 服务端错误：{method} {redacted_path}（HTTP {status}）",
                kind="server_error",
                exception_type="HTTPError",
            )
        return HttpResponse(status=status, body=response_body)

    def get(self, path: str) -> HttpResponse:
        return self.request("GET", path)

    def post(
        self,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        return self.request("POST", path, body=body, headers=headers)


CaseFn = Callable[[SutHttpClient], list[Check]]


@dataclass(frozen=True)
class BenchmarkCase:
    id: str
    kind: str  # detection | clean
    defect: str | None
    description: str
    fn: CaseFn


def _error_code(body: dict[str, Any]) -> str | None:
    error = body.get("error")
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    return code if isinstance(code, str) else None


def _error_message(body: dict[str, Any]) -> str | None:
    error = body.get("error")
    if not isinstance(error, dict):
        return None
    message = error.get("message")
    return message if isinstance(message, str) else None


def _quote(body: dict[str, Any]) -> dict[str, Any]:
    quote = body.get("quote")
    return quote if isinstance(quote, dict) else {}


def _order(body: dict[str, Any]) -> dict[str, Any]:
    order = body.get("order")
    return order if isinstance(order, dict) else {}


def _coupon_status(body: dict[str, Any], code: str) -> str | None:
    coupons = body.get("coupons")
    if not isinstance(coupons, list):
        return None
    for item in coupons:
        if isinstance(item, dict) and item.get("code") == code:
            status = item.get("status")
            return status if isinstance(status, str) else None
    return None


def _coupon_codes(body: dict[str, Any]) -> list[str]:
    coupons = body.get("coupons")
    if not isinstance(coupons, list):
        return []
    return [str(item["code"]) for item in coupons if isinstance(item, dict) and "code" in item]


def _login(client: SutHttpClient, email: str) -> HttpResponse:
    return client.post("/api/login", {"email": email})


def _set_cart(client: SutHttpClient, sku: str, qty: int) -> HttpResponse:
    return client.post("/api/cart/items", {"sku": sku, "qty": qty})


def _quote_call(
    client: SutHttpClient, coupon: str | None = None, *, member_discount: bool = False
) -> HttpResponse:
    return client.post("/api/quote", {"coupon": coupon, "member_discount": member_discount})


def _create_order(
    client: SutHttpClient,
    *,
    coupon: str | None = None,
    member_discount: bool = False,
    key: str | None = None,
) -> HttpResponse:
    headers = {"Idempotency-Key": key} if key else None
    return client.post(
        "/api/orders",
        {"coupon": coupon, "member_discount": member_discount},
        headers=headers,
    )


def _pay_order(client: SutHttpClient, order_id: str) -> HttpResponse:
    return client.post(f"/api/orders/{order_id}/pay", {})


# --------------------------------------------------------------------------- 检测用例（8 个种子缺陷）
def case_coupon_stack(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    _set_cart(client, "SKU-001", 2)
    response = _quote_call(client, "CUT30", member_discount=True)
    quote = _quote(response.body)
    return [
        _eq("http_status", response.status, 200),
        _eq("ok", response.body.get("ok"), True),
        _eq("subtotal_cents", quote.get("subtotal_cents"), 21800),
        _eq("coupon_off_cents", quote.get("coupon_off_cents"), 3000),
        _eq("payable_cents", quote.get("payable_cents"), 16920),
        _eq("coupon_applied", quote.get("coupon_applied"), True),
        _eq("member_discount_applied", quote.get("member_discount_applied"), True),
    ]


def case_threshold_gt(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    _set_cart(client, "SKU-001", 1)
    _set_cart(client, "SKU-002", 1)
    response = _quote_call(client, "CUT30")
    quote = _quote(response.body)
    return [
        _eq("http_status", response.status, 200),
        _eq("ok", response.body.get("ok"), True),
        _eq("subtotal_cents", quote.get("subtotal_cents"), 20000),
        _eq("coupon_off_cents", quote.get("coupon_off_cents"), 3000),
        _eq("payable_cents", quote.get("payable_cents"), 17000),
    ]


def case_expired_coupon(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    response = _quote_call(client, "EXPIRED10")
    return [
        _eq("http_status", response.status, 200),
        _eq("ok", response.body.get("ok"), False),
        _eq("error_code", _error_code(response.body), "coupon_expired"),
    ]


def case_nonmember_discount(client: SutHttpClient) -> list[Check]:
    _login(client, "guest@demo.local")
    response = _quote_call(client, member_discount=True)
    quote = _quote(response.body)
    return [
        _eq("http_status", response.status, 200),
        _eq("ok", response.body.get("ok"), True),
        _eq("payable_cents", quote.get("payable_cents"), 21800),
        _eq("member_discount_applied", quote.get("member_discount_applied"), False),
    ]


def case_pay_fail_state(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    fault = client.post("/__demo/faults", {"pay_fail": True})
    created = _create_order(client, coupon="CUT30", key="bench-pay-fail")
    order = _order(created.body)
    order_id = order.get("id")
    assert isinstance(order_id, str)
    pay = _pay_order(client, order_id)
    after = client.get(f"/api/orders/{order_id}")
    coupons = client.get("/api/coupons")
    return [
        _eq("fault_enabled", fault.body.get("pay_fail"), True),
        _eq("create_status", created.status, 201),
        _eq("payable_cents", order.get("payable_cents"), 18800),
        _eq("pay_status", pay.status, 402),
        _eq("pay_error_code", _error_code(pay.body), "payment_failed"),
        _eq("order_status", _order(after.body).get("status"), "pending_payment"),
        _eq("coupon_status", _coupon_status(coupons.body, "CUT30"), "available"),
    ]


def case_double_submit(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    key = "bench-dedupe-key"
    first = _create_order(client, key=key)
    second = _create_order(client, key=key)
    first_id = _order(first.body).get("id")
    second_id = _order(second.body).get("id")
    orders = client.get("/api/orders")
    listed = orders.body.get("orders")
    return [
        _eq("first_status", first.status, 201),
        _eq("first_replayed", first.body.get("replayed"), False),
        _eq("second_status", second.status, 200),
        _eq("second_replayed", second.body.get("replayed"), True),
        _eq("same_order_id", first_id, second_id),
        _eq("order_count", len(listed) if isinstance(listed, list) else None, 1),
    ]


def case_amount_format(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    response = _quote_call(client)
    quote = _quote(response.body)
    return [
        _eq("http_status", response.status, 200),
        _eq("ok", response.body.get("ok"), True),
        _eq("subtotal_display", quote.get("subtotal_display"), "¥218.00"),
        _eq("payable_display", quote.get("payable_display"), "¥218.00"),
    ]


def case_invalid_hint(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    response = _quote_call(client, "NOPE")
    return [
        _eq("http_status", response.status, 200),
        _eq("ok", response.body.get("ok"), False),
        _eq("error_code", _error_code(response.body), "invalid_coupon"),
        _eq("error_message", _error_message(response.body), "优惠码无效"),
    ]


# --------------------------------------------------------------------------- 正常回归用例（无误报基线）
def case_normal_login(client: SutHttpClient) -> list[Check]:
    login = _login(client, "buyer@demo.local")
    session = client.get("/api/session")
    user = session.body.get("user")
    assert isinstance(user, dict)
    return [
        _eq("login_status", login.status, 200),
        _eq("login_ok", login.body.get("ok"), True),
        _eq("login_member", login.body.get("member"), True),
        _eq("session_status", session.status, 200),
        _eq("session_email", user.get("email"), "buyer@demo.local"),
        _eq("session_member", user.get("member"), True),
        _eq("effective_member", session.body.get("effective_member"), True),
    ]


def case_normal_quote_member(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    response = _quote_call(client, member_discount=True)
    quote = _quote(response.body)
    return [
        _eq("http_status", response.status, 200),
        _eq("ok", response.body.get("ok"), True),
        _eq("payable_cents", quote.get("payable_cents"), 19620),
        _eq("payable_display", quote.get("payable_display"), "¥196.20"),
        _eq("member_discount_applied", quote.get("member_discount_applied"), True),
        _eq("coupon_applied", quote.get("coupon_applied"), False),
    ]


def case_normal_quote_coupon(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    response = _quote_call(client, "CUT30")
    quote = _quote(response.body)
    return [
        _eq("http_status", response.status, 200),
        _eq("ok", response.body.get("ok"), True),
        _eq("coupon_off_cents", quote.get("coupon_off_cents"), 3000),
        _eq("payable_cents", quote.get("payable_cents"), 18800),
        _eq("payable_display", quote.get("payable_display"), "¥188.00"),
        _eq("coupon_applied", quote.get("coupon_applied"), True),
        _eq("member_discount_applied", quote.get("member_discount_applied"), False),
    ]


def case_normal_order_pay(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    created = _create_order(client, coupon="CUT30", key="bench-normal-pay")
    order = _order(created.body)
    order_id = order.get("id")
    assert isinstance(order_id, str)
    pay = _pay_order(client, order_id)
    paid_order = _order(pay.body)
    coupons = client.get("/api/coupons")
    return [
        _eq("create_status", created.status, 201),
        _eq("order_status_before_pay", order.get("status"), "pending_payment"),
        _eq("payable_cents", order.get("payable_cents"), 18800),
        _eq("pay_status", pay.status, 200),
        _eq("paid", pay.body.get("paid"), True),
        _eq("order_status_after_pay", paid_order.get("status"), "paid"),
        _eq("balance_cents", pay.body.get("balance_cents"), 31200),
        _eq("coupon_consumed", _coupon_status(coupons.body, "CUT30"), "used"),
        _eq("coupon_codes_unchanged", sorted(_coupon_codes(coupons.body)), ["CUT30", "EXPIRED10"]),
    ]


def case_normal_idempotent_order(client: SutHttpClient) -> list[Check]:
    _login(client, "buyer@demo.local")
    key = "bench-normal-idem"
    first = _create_order(client, key=key)
    second = _create_order(client, key=key)
    first_id = _order(first.body).get("id")
    second_id = _order(second.body).get("id")
    orders = client.get("/api/orders")
    listed = orders.body.get("orders")
    return [
        _eq("first_status", first.status, 201),
        _eq("first_replayed", first.body.get("replayed"), False),
        _eq("second_status", second.status, 200),
        _eq("second_replayed", second.body.get("replayed"), True),
        _eq("same_order_id", first_id, second_id),
        _eq("order_count", len(listed) if isinstance(listed, list) else None, 1),
    ]


DETECTION_CASES: tuple[BenchmarkCase, ...] = (
    BenchmarkCase(
        id="coupon_stack",
        kind="detection",
        defect="coupon_stack",
        description="会员折扣与优惠券叠加应付 169.20 元",
        fn=case_coupon_stack,
    ),
    BenchmarkCase(
        id="threshold_gt",
        kind="detection",
        defect="threshold_gt",
        description="小计恰好 200 元时满 200 减 30 可用",
        fn=case_threshold_gt,
    ),
    BenchmarkCase(
        id="expired_coupon",
        kind="detection",
        defect="expired_coupon",
        description="过期优惠券被拒绝",
        fn=case_expired_coupon,
    ),
    BenchmarkCase(
        id="nonmember_discount",
        kind="detection",
        defect="nonmember_discount",
        description="非会员不得享受会员折扣",
        fn=case_nonmember_discount,
    ),
    BenchmarkCase(
        id="pay_fail_state",
        kind="detection",
        defect="pay_fail_state",
        description="支付失败时订单保持待支付且优惠券不被消耗",
        fn=case_pay_fail_state,
    ),
    BenchmarkCase(
        id="double_submit",
        kind="detection",
        defect="double_submit",
        description="相同 Idempotency-Key 重复提交只产生一个订单",
        fn=case_double_submit,
    ),
    BenchmarkCase(
        id="amount_format",
        kind="detection",
        defect="amount_format",
        description="金额显示保留两位小数",
        fn=case_amount_format,
    ),
    BenchmarkCase(
        id="invalid_hint",
        kind="detection",
        defect="invalid_hint",
        description="无效优惠码给出中文提示",
        fn=case_invalid_hint,
    ),
)

CLEAN_CASES: tuple[BenchmarkCase, ...] = (
    BenchmarkCase(
        id="normal_login",
        kind="clean",
        defect=None,
        description="会员登录并读取会话",
        fn=case_normal_login,
    ),
    BenchmarkCase(
        id="normal_quote_member",
        kind="clean",
        defect=None,
        description="会员折扣报价 196.20 元",
        fn=case_normal_quote_member,
    ),
    BenchmarkCase(
        id="normal_quote_coupon",
        kind="clean",
        defect=None,
        description="CUT30 报价 188.00 元",
        fn=case_normal_quote_coupon,
    ),
    BenchmarkCase(
        id="normal_order_pay",
        kind="clean",
        defect=None,
        description="下单并支付成功，余额与优惠券状态更新",
        fn=case_normal_order_pay,
    ),
    BenchmarkCase(
        id="normal_idempotent_order",
        kind="clean",
        defect=None,
        description="幂等键重复下单返回同一订单",
        fn=case_normal_idempotent_order,
    ),
)

BASELINE_CASES: tuple[BenchmarkCase, ...] = DETECTION_CASES + CLEAN_CASES


def _run_case(
    case: BenchmarkCase,
    *,
    base_url: str,
    enabled_defects: tuple[str, ...],
    evidence_store: EvidenceStore,
    timeout_s: float,
) -> dict[str, Any]:
    client = SutHttpClient(base_url, timeout=timeout_s)
    try:
        reset = client.post("/__demo/reset", {"defects": list(enabled_defects)})
        if reset.status != 200 or reset.body.get("enabled") != sorted(enabled_defects):
            raise BenchmarkInfrastructureError(
                f"基准重置失败：POST /__demo/reset（HTTP {reset.status}）",
                kind="reset_failed",
                exception_type="ResetError",
            )
        checks = case.fn(client)
    except BenchmarkInfrastructureError:
        raise
    except Exception as exc:  # noqa: BLE001 - 用例异常必须记入证据并判失败
        checks = [
            Check(
                name="case_exception", passed=False, actual=f"{type(exc).__name__}: {exc}", expected="无异常"
            )
        ]
    passed = bool(checks) and all(check.passed for check in checks)
    evidence = {
        "benchmark": BENCHMARK_NAME,
        "case_id": case.id,
        "kind": case.kind,
        "defect": case.defect,
        "enabled_defects": list(enabled_defects),
        "passed": passed,
        "checks": [check.to_dict() for check in checks],
        "transcript": client.transcript,
    }
    sha, size_bytes = evidence_store.put_canonical_json(evidence)
    verified = evidence_store.verify_blob(sha)
    evidence_complete = _evidence_complete(
        checks, client.transcript, sha_verified=verified, size_bytes=size_bytes
    )
    return {
        "case_id": case.id,
        "kind": case.kind,
        "defect": case.defect,
        "passed": passed,
        "checks": [check.to_dict() for check in checks],
        "evidence_sha256": sha,
        "evidence_size_bytes": size_bytes,
        "evidence_verified": verified,
        "evidence_complete": evidence_complete,
    }


def _checks_valid(checks: list[Check]) -> bool:
    return bool(checks) and all(
        isinstance(check, Check)
        and isinstance(check.name, str)
        and bool(check.name.strip())
        and isinstance(check.passed, bool)
        for check in checks
    )


def _transcript_valid(transcript: list[dict[str, Any]]) -> bool:
    if not transcript:
        return False
    for entry in transcript:
        if not isinstance(entry, dict):
            return False
        request = entry.get("request")
        response = entry.get("response")
        if not isinstance(request, dict) or not isinstance(response, dict):
            return False
        if not isinstance(request.get("method"), str) or not isinstance(request.get("path"), str):
            return False
        status = response.get("status")
        if status is not None and not isinstance(status, int):
            return False
    return True


def _evidence_complete(
    checks: list[Check],
    transcript: list[dict[str, Any]],
    *,
    sha_verified: bool,
    size_bytes: int,
) -> bool:
    return sha_verified and size_bytes > 0 and _checks_valid(checks) and _transcript_valid(transcript)


def _signature(outcomes: dict[str, Any]) -> str:
    encoded = json.dumps(outcomes, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def run_benchmark(
    config: AppConfig,
    *,
    benchmark: str = BENCHMARK_NAME,
    repeat: int = 1,
    evidence_store: EvidenceStore,
    base_url: str | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """执行 seed-demo 基准并返回指标、指标明细、配置快照与门禁结论。"""
    if benchmark != BENCHMARK_NAME:
        raise ValueError(f"未知基准：{benchmark}（仅支持 {BENCHMARK_NAME}）")
    if not 1 <= int(repeat) <= 5:
        raise ValueError("repeat 必须在 1..5 之间")

    base = authorize_benchmark_target(config, base_url)
    if timeout_s is None:
        timeout = max(0.1, min(float(config.runner.case_timeout_s), float(config.sandbox.timeout_s), 30.0))
    else:
        timeout = float(timeout_s)

    started_at = datetime.now(UTC)
    baseline_total = 0
    baseline_failed = 0
    failed_baseline_cases: list[dict[str, Any]] = []
    defect_total = 0
    defect_passed = 0
    defect_history: dict[str, list[bool]] = {case.defect or "": [] for case in DETECTION_CASES}
    verdicts_total = 0
    verdicts_verified = 0
    signatures: list[str] = []

    for repeat_index in range(int(repeat)):
        baseline_outcomes: dict[str, bool] = {}
        for case in BASELINE_CASES:
            verdict = _run_case(
                case,
                base_url=base,
                enabled_defects=(),
                evidence_store=evidence_store,
                timeout_s=timeout,
            )
            baseline_outcomes[case.id] = bool(verdict["passed"])
            baseline_total += 1
            verdicts_total += 1
            if verdict["evidence_complete"]:
                verdicts_verified += 1
            if not verdict["passed"]:
                baseline_failed += 1
                failed_baseline_cases.append(
                    {
                        "repeat": repeat_index + 1,
                        "case_id": case.id,
                        "failed_checks": [c["name"] for c in verdict["checks"] if not c["passed"]],
                    }
                )
        defect_outcomes: dict[str, bool] = {}
        for case in DETECTION_CASES:
            switch = case.defect or ""
            verdict = _run_case(
                case,
                base_url=base,
                enabled_defects=(switch,),
                evidence_store=evidence_store,
                timeout_s=timeout,
            )
            detected = not verdict["passed"]
            defect_outcomes[switch] = detected
            defect_history[switch].append(detected)
            defect_total += 1
            verdicts_total += 1
            if verdict["evidence_complete"]:
                verdicts_verified += 1
            if detected:
                defect_passed += 1
        signatures.append(_signature({"baseline": baseline_outcomes, "defects": defect_outcomes}))

    detection_rate = defect_passed / defect_total if defect_total else 0.0
    false_positive_rate = baseline_failed / baseline_total if baseline_total else 1.0
    evidence_completeness = verdicts_verified / verdicts_total if verdicts_total else 0.0
    counts = Counter(signatures)
    consistent_runs = max(counts.values()) if counts else 0
    repeat_consistency = consistent_runs / int(repeat) if repeat else 0.0

    metrics: dict[str, float] = {
        "detection_rate": detection_rate,
        "false_positive_rate": false_positive_rate,
        "evidence_completeness": evidence_completeness,
        "cost_usd": 0.0,
        "human_duration_s": 0.0,
        "repeat_consistency": repeat_consistency,
    }
    metric_items = [
        {
            "name": "detection_rate",
            "value": detection_rate,
            "unit": "ratio",
            "details": {
                "detected": defect_passed,
                "total": defect_total,
                "threshold": GATE_THRESHOLDS["detection_rate"],
                "per_defect": {
                    switch: {"detected": sum(history), "total": len(history)}
                    for switch, history in defect_history.items()
                },
            },
        },
        {
            "name": "false_positive_rate",
            "value": false_positive_rate,
            "unit": "ratio",
            "details": {
                "false_positives": baseline_failed,
                "total": baseline_total,
                "threshold": GATE_THRESHOLDS["false_positive_rate"],
                "failed_cases": failed_baseline_cases,
            },
        },
        {
            "name": "evidence_completeness",
            "value": evidence_completeness,
            "unit": "ratio",
            "details": {
                "verified": verdicts_verified,
                "total": verdicts_total,
                "criteria": "transcript 非空且结构有效、checks 非空且有效、证据 sha256 校验通过",
            },
        },
        {
            "name": "cost_usd",
            "value": 0.0,
            "unit": "usd",
            "details": {"model_calls": 0, "note": "确定性 HTTP 缺陷注入基准，未调用模型"},
        },
        {
            "name": "human_duration_s",
            "value": 0.0,
            "unit": "seconds",
            "details": {"humans": 0, "note": "全自动执行，无人工确认步骤"},
        },
        {
            "name": "repeat_consistency",
            "value": repeat_consistency,
            "unit": "ratio",
            "details": {
                "repeat": int(repeat),
                "consistent_runs": consistent_runs,
                "distinct_signatures": len(counts),
                "signatures": signatures,
            },
        },
    ]

    ended_at = datetime.now(UTC)
    gate_failures: list[str] = []
    if detection_rate < GATE_THRESHOLDS["detection_rate"]:
        gate_failures.append("detection_rate")
    if false_positive_rate > GATE_THRESHOLDS["false_positive_rate"]:
        gate_failures.append("false_positive_rate")
    if evidence_completeness < GATE_THRESHOLDS["evidence_completeness"]:
        gate_failures.append("evidence_completeness")
    if repeat_consistency < GATE_THRESHOLDS["repeat_consistency"]:
        gate_failures.append("repeat_consistency")
    gate_passed = not gate_failures
    config_snapshot = {
        "benchmark": benchmark,
        "repeat": int(repeat),
        "base_url": base,
        "timeout_s": timeout,
        "allow_real_env": bool(config.runner.allow_real_env),
        "egress_allowlist": config.sandbox.egress_allowlist,
        "image": config.sandbox.image,
        "gate_thresholds": dict(GATE_THRESHOLDS),
        "started_at": started_at.isoformat().replace("+00:00", "Z"),
        "ended_at": ended_at.isoformat().replace("+00:00", "Z"),
        "duration_s": round((ended_at - started_at).total_seconds(), 3),
        "gate": {
            "passed": gate_passed,
            "failed_metrics": gate_failures,
            "thresholds": dict(GATE_THRESHOLDS),
        },
    }
    return {
        "metrics": metrics,
        "metric_items": metric_items,
        "config": config_snapshot,
        "gate_passed": gate_passed,
    }
