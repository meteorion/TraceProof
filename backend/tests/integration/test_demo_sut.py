"""demo SUT 集成测试（G0-5）：真实子进程启动，覆盖 8 个缺陷开关与关键流程。"""

from __future__ import annotations

import http.cookiejar
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
ENTRY = REPO_ROOT / "examples" / "demo-sut" / "server.py"

BUYER = "buyer@demo.local"
GUEST = "guest@demo.local"
EMPTY = "empty@demo.local"
ORDER_ID_RE = re.compile(r"^SO-\d{6}-\d{4}$")


@dataclass
class Response:
    status: int
    payload: dict[str, Any]
    headers: dict[str, str]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


class Client:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            _NoRedirect(),
        )

    def request(
        self,
        method: str,
        path: str,
        body: object | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, method=method)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with self.opener.open(req, timeout=15) as resp:
                raw = resp.read()
                status = int(resp.status)
                hdrs = dict(resp.headers.items())
                ctype = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = int(exc.code)
            hdrs = dict(exc.headers.items())
            ctype = exc.headers.get("Content-Type", "")
        if "application/json" in ctype:
            payload = json.loads(raw.decode("utf-8"))
        else:
            payload = {"_text": raw.decode("utf-8", "replace")}
        return Response(status=status, payload=payload, headers=hdrs)

    def get(self, path: str, headers: dict[str, str] | None = None) -> Response:
        return self.request("GET", path, None, headers)

    def post(
        self,
        path: str,
        body: object | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        return self.request("POST", path, body, headers)

    def put(
        self,
        path: str,
        body: object | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        return self.request("PUT", path, body, headers)


@contextmanager
def _run_demo_sut(*extra_args: str) -> Iterator[str]:
    proc = subprocess.Popen(
        [sys.executable, str(ENTRY), "--port", "0", *extra_args],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.stdout is not None
    line = proc.stdout.readline()
    match = re.search(r"listening on (http://\S+)", line)
    if not match:
        proc.terminate()
        _, err = proc.communicate(timeout=10)
        pytest.fail(f"demo SUT 启动失败: stdout={line!r} stderr={err!r}")
    try:
        yield match.group(1)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    with _run_demo_sut() as url:
        yield url


@pytest.fixture
def api(base_url: str) -> Client:
    client = Client(base_url)
    reset = client.post("/__demo/reset", {})
    assert reset.status == 200, reset
    return client


def login(client: Client, email: str = BUYER) -> None:
    res = client.post("/api/login", {"email": email})
    assert res.status == 200, res
    assert res.payload["email"] == email


def set_defects(client: Client, *ids: str) -> None:
    res = client.put("/__demo/defects", {"enabled": list(ids)})
    assert res.status == 200, res


def set_qty(client: Client, sku: str, qty: int) -> None:
    res = client.post("/api/cart/items", {"sku": sku, "qty": qty})
    assert res.status == 200, res


def quote(client: Client, coupon: str | None = None, member: bool = False) -> Response:
    return client.post("/api/quote", {"coupon": coupon, "member_discount": member})


def create_order(
    client: Client,
    coupon: str | None = None,
    member: bool = False,
    key: str | None = None,
) -> Response:
    headers = {"Idempotency-Key": key} if key else None
    return client.post("/api/orders", {"coupon": coupon, "member_discount": member}, headers)


def debug_state(client: Client) -> dict[str, Any]:
    res = client.get("/__demo/state")
    assert res.status == 200, res
    return res.payload


def coupon_status(state: dict[str, Any], email: str, code: str) -> str:
    for coupon in state["coupons"][email]:
        if coupon["code"] == code:
            return str(coupon["status"])
    raise AssertionError(f"coupon {code} not found for {email}")


# --------------------------------------------------------------------------- 基础 / 鉴权 / 页面


def test_health_auth_guard_and_pages(api: Client) -> None:
    health = api.get("/api/health")
    assert health.status == 200
    assert health.payload["service"] == "demo-sut"
    assert health.payload["defects"] == []

    cart_page = api.get("/cart")
    assert cart_page.status == 302
    assert cart_page.headers["Location"] == "/login?next=/cart"
    session = api.get("/api/session")
    assert session.status == 401
    assert session.payload["error"]["code"] == "unauthorized"
    assert api.post("/api/login", {"email": "nobody@demo.local"}).status == 401

    login(api)
    cart = api.get("/cart")
    assert cart.status == 200
    cart_html = cart.payload["_text"]
    assert 'data-testid="cart-subtotal"' in cart_html
    assert "¥218.00" in cart_html
    assert 'data-testid="qty-SKU-001"' in cart_html

    checkout = api.get("/checkout")
    assert checkout.status == 200
    checkout_html = checkout.payload["_text"]
    assert 'data-testid="member-discount"' in checkout_html
    assert 'data-testid="payable-amount"' in checkout_html
    assert "¥218.00" in checkout_html
    assert 'data-testid="coupon-chip-CUT30"' in checkout_html

    static = api.get("/static/demo.css")
    assert static.status == 200
    assert ".topbar" in static.payload["_text"]
    assert api.get("/static/demo.js").status == 200
    assert api.get("/api/nope").status == 404
    assert api.post("/api/logout", {}).status == 200
    assert api.get("/api/session").status == 401


# --------------------------------------------------------------------------- AC-3 正常主路径


def test_ac3_normal_flow_quote_order_pay(api: Client) -> None:
    login(api)

    assert quote(api).payload["quote"]["payable_cents"] == 21800
    assert quote(api, "CUT30").payload["quote"]["payable_cents"] == 18800
    stacked = quote(api, "CUT30", True)
    assert stacked.payload["ok"] is True
    payload = stacked.payload["quote"]
    assert payload["payable_cents"] == 16920
    assert payload["payable_amount"] == 169.2
    assert payload["payable_display"] == "¥169.20"
    assert payload["coupon_off_cents"] == 3000
    assert payload["member_off_cents"] == 1880

    created = create_order(api, "CUT30", True)
    assert created.status == 201
    order = created.payload["order"]
    assert ORDER_ID_RE.match(order["id"])
    assert order["status"] == "pending_payment"
    assert order["status_text"] == "待支付"
    assert order["payable_amount"] == 169.2
    assert order["payable_cents"] == 16920
    assert order["payable_display"] == "¥169.20"
    assert order["items"][0]["sku"] == "SKU-001"
    assert order["items"][0]["qty"] == 2

    page = api.get(f"/orders/{order['id']}")
    assert page.status == 200
    html = page.payload["_text"]
    assert "待支付" in html
    assert 'data-testid="pay-button"' in html
    assert "¥169.20" in html

    paid = api.post(f"/api/orders/{order['id']}/pay", {"method": "balance"})
    assert paid.status == 200
    assert paid.payload["paid"] is True
    assert paid.payload["order"]["status"] == "paid"
    assert paid.payload["order"]["status_text"] == "已支付"
    assert paid.payload["balance_cents"] == 33080
    assert paid.payload["balance_display"] == "¥330.80"

    page_after = api.get(f"/orders/{order['id']}")
    html_after = page_after.payload["_text"]
    assert "已支付" in html_after
    assert 'data-testid="pay-success"' in html_after
    assert 'data-testid="pay-button"' not in html_after

    state = debug_state(api)
    assert coupon_status(state, BUYER, "CUT30") == "used"
    assert coupon_status(state, BUYER, "EXPIRED10") == "available"
    assert state["accounts"][BUYER]["balance_cents"] == 33080

    again = api.post(f"/api/orders/{order['id']}/pay", {"method": "balance"})
    assert again.status == 409
    assert again.payload["error"]["code"] == "order_not_payable"
    assert len(api.get("/api/orders").payload["orders"]) == 1


# ------------------------------------------------------- AC-1 门槛边界 / AC-2 会员与有效期


def test_threshold_boundary_and_defect(api: Client) -> None:
    login(api)
    set_qty(api, "SKU-001", 1)
    set_qty(api, "SKU-002", 1)  # 109.00 + 91.00 = 200.00

    at_boundary = quote(api, "CUT30")
    assert at_boundary.payload["ok"] is True
    assert at_boundary.payload["quote"]["payable_cents"] == 17000

    set_qty(api, "SKU-002", 0)
    set_qty(api, "SKU-003", 1)  # 109.00 + 90.99 = 199.99
    below = quote(api, "CUT30")
    assert below.payload["ok"] is False
    assert below.payload["error"] == {"code": "threshold_not_met", "message": "未达到使用门槛"}
    assert below.payload["quote"]["payable_cents"] == 19999

    set_qty(api, "SKU-002", 1)
    set_qty(api, "SKU-003", 0)  # 回到 200.00
    set_defects(api, "threshold_gt")
    defective = quote(api, "CUT30")
    assert defective.payload["ok"] is False
    assert defective.payload["error"]["code"] == "threshold_not_met"


def test_non_member_and_expired_coupon_defects(api: Client) -> None:
    login(api, GUEST)
    session = api.get("/api/session").payload
    assert session["user"]["member"] is False
    assert session["effective_member"] is False
    checkout_guest = api.get("/checkout").payload["_text"]
    assert 'data-testid="member-discount"' not in checkout_guest
    assert 'data-testid="nonmember-note"' in checkout_guest

    assert quote(api, "CUT30", True).payload["quote"]["payable_cents"] == 18800

    expired = quote(api, "EXPIRED10")
    assert expired.payload["ok"] is False
    assert expired.payload["error"] == {"code": "coupon_expired", "message": "优惠券已过期"}

    set_defects(api, "nonmember_discount", "expired_coupon")
    session = api.get("/api/session").payload
    assert session["effective_member"] is True
    assert 'data-testid="member-discount"' in api.get("/checkout").payload["_text"]
    assert quote(api, "CUT30", True).payload["quote"]["payable_cents"] == 16920

    reused = quote(api, "EXPIRED10", True)
    assert reused.payload["ok"] is True
    assert reused.payload["quote"]["payable_cents"] == 18720
    assert reused.payload["quote"]["member_off_cents"] == 2080


def test_invalid_coupon_and_hint_defect(api: Client) -> None:
    login(api)
    invalid = quote(api, "NOPE")
    assert invalid.payload["ok"] is False
    assert invalid.payload["error"] == {"code": "invalid_coupon", "message": "优惠码无效"}
    assert invalid.payload["quote"]["payable_cents"] == 21800

    rejected = create_order(api, "NOPE")
    assert rejected.status == 400
    assert rejected.payload["error"] == {"code": "invalid_coupon", "message": "优惠码无效"}

    set_defects(api, "invalid_hint")
    silent = quote(api, "NOPE")
    assert silent.payload["ok"] is False
    assert silent.payload["error"] == {"code": "invalid_coupon", "message": ""}
    assert create_order(api, "NOPE").payload["error"]["message"] == ""
    assert quote(api, "CUT30", True).payload["quote"]["payable_cents"] == 16920


# --------------------------------------------------------------------------- AC-3 缺陷：¥196.20


def test_defect_coupon_stack_reproduces_196_20(api: Client) -> None:
    login(api)
    assert quote(api, "CUT30", True).payload["quote"]["payable_display"] == "¥169.20"

    set_defects(api, "coupon_stack")
    defective = quote(api, "CUT30", True)
    assert defective.payload["ok"] is True
    payload = defective.payload["quote"]
    assert payload["payable_cents"] == 19620
    assert payload["payable_amount"] == 196.2
    assert payload["payable_display"] == "¥196.20"
    assert payload["coupon_off_cents"] == 0
    assert payload["member_off_cents"] == 2180

    created = create_order(api, "CUT30", True)
    assert created.status == 201
    assert created.payload["order"]["payable_amount"] == 196.2
    assert "¥196.20" in api.get(f"/orders/{created.payload['order']['id']}").payload["_text"]

    assert api.post("/__demo/reset", {}).status == 200
    login(api)
    assert quote(api, "CUT30", True).payload["quote"]["payable_cents"] == 16920


def test_defect_amount_format(api: Client) -> None:
    login(api)
    normal = quote(api, "CUT30", True).payload["quote"]
    assert normal["payable_display"] == "¥169.20"

    set_defects(api, "amount_format")
    defective = quote(api, "CUT30", True).payload["quote"]
    assert defective["payable_cents"] == 16920
    assert defective["payable_display"] == "¥169.2"
    assert defective["subtotal_display"] == "¥218"
    assert "¥218" in api.get("/cart").payload["_text"]

    created = create_order(api, "CUT30", True)
    assert created.payload["order"]["payable_cents"] == 16920
    assert created.payload["order"]["payable_display"] == "¥169.2"
    assert "¥169.2" in api.get(f"/orders/{created.payload['order']['id']}").payload["_text"]


# --------------------------------------------------------------------------- AC-4 支付失败 / 回滚 / 重试


def test_payment_failure_keeps_state_and_retry(api: Client) -> None:
    login(api)
    created = create_order(api, "CUT30", True)
    order_id = created.payload["order"]["id"]

    assert api.post("/__demo/faults", {"pay_fail": True}).payload["pay_fail"] is True
    failed = api.post(f"/api/orders/{order_id}/pay", {"method": "balance"})
    assert failed.status == 402
    assert failed.payload["error"]["code"] == "payment_failed"
    assert "支付失败" in failed.payload["error"]["message"]
    assert failed.payload["order"]["status"] == "pending_payment"

    state = debug_state(api)
    assert state["accounts"][BUYER]["balance_cents"] == 50000
    assert coupon_status(state, BUYER, "CUT30") == "available"
    assert state["orders"][0]["status"] == "pending_payment"

    assert "待支付" in api.get(f"/orders/{order_id}").payload["_text"]
    assert api.post("/__demo/faults", {"pay_fail": False}).payload["pay_fail"] is False

    paid = api.post(f"/api/orders/{order_id}/pay", {"method": "balance"})
    assert paid.status == 200
    assert paid.payload["paid"] is True
    assert paid.payload["balance_cents"] == 33080

    state = debug_state(api)
    assert state["order_count"] == 1
    assert state["accounts"][BUYER]["balance_cents"] == 33080
    assert coupon_status(state, BUYER, "CUT30") == "used"


def test_defect_pay_fail_state_marks_paid(api: Client) -> None:
    login(api, EMPTY)  # 余额 ¥1.00，不足以支付 ¥169.20
    created = create_order(api, "CUT30", True)
    order_id = created.payload["order"]["id"]
    assert created.payload["order"]["payable_cents"] == 16920

    failed = api.post(f"/api/orders/{order_id}/pay", {"method": "balance"})
    assert failed.status == 402
    assert failed.payload["error"]["code"] == "payment_failed"
    state = debug_state(api)
    assert state["orders"][0]["status"] == "pending_payment"
    assert coupon_status(state, EMPTY, "CUT30") == "available"
    assert state["accounts"][EMPTY]["balance_cents"] == 100

    set_defects(api, "pay_fail_state")
    broken = api.post(f"/api/orders/{order_id}/pay", {"method": "balance"})
    assert broken.status == 200
    assert broken.payload["paid"] is True
    assert broken.payload["order"]["status"] == "paid"
    assert broken.payload["balance_cents"] == 100  # 余额其实没扣

    state = debug_state(api)
    assert state["orders"][0]["status"] == "paid"
    assert coupon_status(state, EMPTY, "CUT30") == "used"
    assert state["accounts"][EMPTY]["balance_cents"] == 100
    page = api.get(f"/orders/{order_id}").payload["_text"]
    assert "已支付" in page
    assert 'data-testid="pay-success"' in page


# --------------------------------------------------------------------------- §3.4 幂等 / 重复提交缺陷


def test_idempotency_and_double_submit_defect(api: Client) -> None:
    login(api)
    first = create_order(api, "CUT30", True, key="k-1")
    assert first.status == 201
    order_id = first.payload["order"]["id"]
    assert first.payload["replayed"] is False

    replay = create_order(api, "CUT30", True, key="k-1")
    assert replay.status == 200
    assert replay.payload["replayed"] is True
    assert replay.payload["order"]["id"] == order_id
    assert debug_state(api)["order_count"] == 1

    set_defects(api, "double_submit")
    one = create_order(api, "CUT30", True, key="k-2")
    two = create_order(api, "CUT30", True, key="k-2")
    assert one.status == 201 and two.status == 201
    assert one.payload["order"]["id"] != two.payload["order"]["id"]
    assert debug_state(api)["order_count"] == 3


# ------------------------------------------------------- 缺陷控制面 / 启动参数 / 隔离 / 校验


def test_defect_admin_api_and_reset(api: Client) -> None:
    listing = api.get("/__demo/defects").payload
    assert listing["enabled"] == []
    assert len(listing["catalog"]) == 8
    assert {item["id"] for item in listing["catalog"]} == {
        "coupon_stack",
        "threshold_gt",
        "expired_coupon",
        "nonmember_discount",
        "pay_fail_state",
        "double_submit",
        "amount_format",
        "invalid_hint",
    }

    unknown = api.put("/__demo/defects", {"enabled": ["bogus"]})
    assert unknown.status == 400
    assert unknown.payload["error"]["code"] == "unknown_defect"

    updated = api.put("/__demo/defects", {"enabled": ["coupon_stack", "amount_format"]})
    assert updated.status == 200
    assert updated.payload["enabled"] == ["amount_format", "coupon_stack"]
    assert api.get("/api/health").payload["defects"] == ["amount_format", "coupon_stack"]

    login(api)
    cart_html = api.get("/cart").payload["_text"]
    assert 'data-testid="cart-subtotal">¥218</strong>' in cart_html

    reset = api.post("/__demo/reset", {})
    assert reset.payload["enabled"] == []
    login(api)
    assert 'data-testid="cart-subtotal">¥218.00</strong>' in api.get("/cart").payload["_text"]

    targeted = api.post("/__demo/reset", {"defects": ["threshold_gt"]})
    assert targeted.payload["enabled"] == ["threshold_gt"]
    assert api.post("/__demo/reset", {}).payload["enabled"] == []
    assert api.post("/__demo/reset", {"defects": "coupon_stack"}).status == 400
    assert api.put("/__demo/defects", {"enabled": "coupon_stack"}).status == 400


def test_startup_defects_flag_and_unknown_flag() -> None:
    with _run_demo_sut("--defects", "coupon_stack,amount_format") as url:
        client = Client(url)
        assert client.get("/api/health").payload["defects"] == ["amount_format", "coupon_stack"]
        assert client.post("/api/login", {"email": BUYER}).status == 200
        quote_res = quote(client, "CUT30", True)
        assert quote_res.payload["quote"]["payable_cents"] == 19620
        assert quote_res.payload["quote"]["payable_display"] == "¥196.2"
        # reset 不清掉启动默认开关
        assert client.post("/__demo/reset", {}).payload["enabled"] == ["amount_format", "coupon_stack"]

    bad = subprocess.run(
        [sys.executable, str(ENTRY), "--port", "0", "--defects", "bogus"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert bad.returncode == 2
    assert "未知缺陷开关" in bad.stderr


def test_cart_validation_empty_checkout_and_order_isolation(api: Client) -> None:
    login(api)
    assert api.post("/api/cart/items", {"sku": "SKU-404", "qty": 1}).payload["error"]["code"] == "unknown_sku"
    for bad_qty in (-1, 100, "abc", True):
        res = api.post("/api/cart/items", {"sku": "SKU-001", "qty": bad_qty})
        assert res.status == 400, (bad_qty, res)
        assert res.payload["error"]["code"] == "invalid_qty"

    set_qty(api, "SKU-001", 1)
    set_qty(api, "SKU-002", 1)
    set_qty(api, "SKU-003", 1)
    cart = api.get("/api/cart").payload
    assert cart["subtotal_cents"] == 10900 + 9100 + 9099
    assert cart["subtotal_display"] == "¥290.99"

    for sku in ("SKU-001", "SKU-002", "SKU-003"):
        set_qty(api, sku, 0)
    assert api.get("/api/cart").payload["items"] == []
    empty_checkout = api.get("/checkout")
    assert empty_checkout.status == 302
    assert empty_checkout.headers["Location"] == "/cart"

    api.post("/__demo/reset", {})
    login(api)
    created = create_order(api, "CUT30", True)
    order_id = created.payload["order"]["id"]

    other = Client(api.base_url)
    login(other, GUEST)
    assert other.get(f"/api/orders/{order_id}").status == 404
    assert other.get(f"/api/orders/{order_id}").payload["error"]["code"] == "order_not_found"
    assert other.get(f"/orders/{order_id}").status == 404
    assert "订单不存在" in other.get(f"/orders/{order_id}").payload["_text"]
    assert other.get("/api/orders").payload["orders"] == []
    assert other.post(f"/api/orders/{order_id}/pay", {"method": "balance"}).status == 404
