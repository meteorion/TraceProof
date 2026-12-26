"""demo SUT 的内存状态：账号、购物车、优惠券、订单、会话、缺陷与故障开关。

状态仅存在于进程内（演示用），`POST /__demo/reset` 可恢复初始状态。
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime
from threading import RLock

from .defects import CATALOG, DEFECT_IDS
from .pricing import Coupon, Quote, QuoteError, compute_quote, fmt_cny

CATALOG_SKUS: dict[str, dict[str, object]] = {
    "SKU-001": {"name": "手冲咖啡礼盒", "price_cents": 10900},
    "SKU-002": {"name": "单品咖啡豆 250g", "price_cents": 9100},
    "SKU-003": {"name": "挂耳咖啡 10 包", "price_cents": 9099},
}

ACCOUNTS: dict[str, dict[str, object]] = {
    "buyer@demo.local": {"name": "林小满（会员）", "member": True, "balance_cents": 50000},
    "guest@demo.local": {"name": "访客（非会员）", "member": False, "balance_cents": 50000},
    "empty@demo.local": {"name": "零钱账户（会员）", "member": True, "balance_cents": 100},
}

DEFAULT_CART: dict[str, int] = {"SKU-001": 2}

# 每个账号默认持有同样的两张券：一张有效（CUT30）、一张已过期（EXPIRED10）
COUPON_TEMPLATES: tuple[Coupon, ...] = (
    Coupon(
        code="CUT30",
        title="满 200 减 30",
        threshold_cents=20000,
        off_cents=3000,
        expires_on=date(2027, 12, 31),
    ),
    Coupon(
        code="EXPIRED10",
        title="满 100 减 10",
        threshold_cents=10000,
        off_cents=1000,
        expires_on=date(2026, 1, 1),
    ),
)

STATUS_TEXT = {"pending_payment": "待支付", "paid": "已支付"}


class StoreError(Exception):
    """带 HTTP 语义的业务错误。"""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 400,
        extra: dict[str, object] | None = None,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra or {}


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Store:
    def __init__(self, initial_defects: Iterable[str] | None = None) -> None:
        unknown = set(initial_defects or ()) - DEFECT_IDS
        if unknown:
            raise ValueError(f"未知缺陷开关: {', '.join(sorted(unknown))}")
        self._lock = RLock()
        self._default_defects: frozenset[str] = frozenset(initial_defects or ())
        self.reset()

    # ------------------------------------------------------------------ 状态重置
    def reset(self, defects: Iterable[str] | None = None) -> list[str]:
        """重置全部演示数据；defects=None 回到启动时的默认开关，否则设为指定集合。"""
        if defects is not None:
            unknown = set(defects) - DEFECT_IDS
            if unknown:
                raise StoreError("unknown_defect", f"未知缺陷开关: {', '.join(sorted(unknown))}")
        with self._lock:
            self.accounts: dict[str, dict[str, object]] = {
                email: dict(info) for email, info in ACCOUNTS.items()
            }
            self.carts: dict[str, dict[str, int]] = {email: dict(DEFAULT_CART) for email in ACCOUNTS}
            self.coupons: dict[str, list[Coupon]] = {email: list(COUPON_TEMPLATES) for email in ACCOUNTS}
            self.orders: dict[str, dict[str, object]] = {}
            self.sessions: dict[str, str] = {}
            self.idempotency: dict[tuple[str, str], str] = {}
            self.order_seq = 0
            self.faults: dict[str, bool] = {"pay_fail": False}
            self.defects: set[str] = set(self._default_defects if defects is None else set(defects))
            return sorted(self.defects)

    # ------------------------------------------------------------------ 缺陷 / 故障开关
    def get_defects(self) -> dict[str, object]:
        with self._lock:
            return {"enabled": sorted(self.defects), "catalog": [d.to_json() for d in CATALOG]}

    def set_defects(self, enabled: Iterable[str]) -> dict[str, object]:
        ids = {str(item) for item in enabled}
        unknown = sorted(ids - DEFECT_IDS)
        if unknown:
            raise StoreError("unknown_defect", f"未知缺陷开关: {', '.join(unknown)}")
        with self._lock:
            self.defects = set(ids)
            return {"enabled": sorted(self.defects), "catalog": [d.to_json() for d in CATALOG]}

    def get_faults(self) -> dict[str, bool]:
        with self._lock:
            return dict(self.faults)

    def set_faults(self, payload: dict[str, object]) -> dict[str, bool]:
        with self._lock:
            if "pay_fail" in payload:
                self.faults["pay_fail"] = bool(payload["pay_fail"])
            return dict(self.faults)

    # ------------------------------------------------------------------ 会话
    def login(self, email: object) -> tuple[str, str]:
        key = str(email or "").strip().lower()
        with self._lock:
            if key not in self.accounts:
                raise StoreError("unknown_account", f"账号不存在: {key or '(空)'}", status=401)
            token = secrets.token_urlsafe(24)
            self.sessions[token] = key
            return token, key

    def logout(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            self.sessions.pop(token, None)

    def email_for_token(self, token: str | None) -> str | None:
        if not token:
            return None
        with self._lock:
            return self.sessions.get(token)

    # ------------------------------------------------------------------ 内部视图（调用方持锁）
    def _cart_json(self, email: str, defects: frozenset[str]) -> dict[str, object]:
        cart = self.carts[email]
        items: list[dict[str, object]] = []
        subtotal = 0
        for sku, info in CATALOG_SKUS.items():
            qty = int(cart.get(sku, 0))
            if qty <= 0:
                continue
            unit = int(info["price_cents"])
            line = unit * qty
            subtotal += line
            items.append(
                {
                    "sku": sku,
                    "name": info["name"],
                    "qty": qty,
                    "unit_price_cents": unit,
                    "unit_price_display": fmt_cny(unit, defects),
                    "line_total_cents": line,
                    "line_total_display": fmt_cny(line, defects),
                }
            )
        return {
            "items": items,
            "count": sum(int(item["qty"]) for item in items),
            "subtotal_cents": subtotal,
            "subtotal_display": fmt_cny(subtotal, defects),
        }

    def _coupons_json(self, email: str, defects: frozenset[str]) -> list[dict[str, object]]:
        today = date.today()
        result: list[dict[str, object]] = []
        for coupon in self.coupons[email]:
            expired = today > coupon.expires_on
            usable = coupon.status == "available" and (not expired or "expired_coupon" in defects)
            result.append(
                {
                    "code": coupon.code,
                    "title": coupon.title,
                    "threshold_cents": coupon.threshold_cents,
                    "threshold_display": fmt_cny(coupon.threshold_cents, defects),
                    "off_cents": coupon.off_cents,
                    "off_display": fmt_cny(coupon.off_cents, defects),
                    "expires_on": coupon.expires_on.isoformat(),
                    "status": coupon.status,
                    "expired": expired,
                    "usable": usable,
                }
            )
        return result

    def _quote_unlocked(
        self,
        email: str,
        coupon_code: str | None,
        member_discount: bool,
        defects: frozenset[str],
        subtotal: int,
    ) -> Quote:
        account = self.accounts[email]
        code = (coupon_code or "").strip().upper() or None
        coupon = None
        if code:
            coupon = next((c for c in self.coupons[email] if c.code == code), None)
        return compute_quote(
            subtotal_cents=subtotal,
            is_member=bool(account["member"]),
            request_member_discount=bool(member_discount),
            coupon=coupon,
            coupon_code=code,
            today=date.today(),
            defects=defects,
        )

    def _public_order(self, order: dict[str, object]) -> dict[str, object]:
        view = deepcopy(order)
        view.pop("account_email", None)
        view["status_text"] = STATUS_TEXT.get(str(order["status"]), str(order["status"]))
        return view

    def _consume_coupon(self, email: str, code: object) -> None:
        if not code:
            return
        coupons = self.coupons[email]
        for index, coupon in enumerate(coupons):
            if coupon.code == code:
                coupons[index] = replace(coupon, status="used")
                return

    # ------------------------------------------------------------------ 读接口
    def get_session(self, email: str) -> dict[str, object]:
        with self._lock:
            defects = frozenset(self.defects)
            account = self.accounts[email]
            member = bool(account["member"])
            effective_member = member or "nonmember_discount" in defects
            balance = int(account["balance_cents"])
            cart = self._cart_json(email, defects)
            return {
                "user": {
                    "email": email,
                    "name": account["name"],
                    "member": member,
                    "balance_cents": balance,
                    "balance_display": fmt_cny(balance, defects),
                },
                "effective_member": effective_member,
                "cart_count": cart["count"],
                "coupons": self._coupons_json(email, defects),
                "defects": sorted(defects),
                "features": {"member_discount_checkbox": effective_member},
            }

    def get_cart(self, email: str) -> dict[str, object]:
        with self._lock:
            return self._cart_json(email, frozenset(self.defects))

    def get_coupons(self, email: str) -> list[dict[str, object]]:
        with self._lock:
            return self._coupons_json(email, frozenset(self.defects))

    def quote(self, email: str, coupon_code: str | None, member_discount: bool) -> dict[str, object]:
        with self._lock:
            defects = frozenset(self.defects)
            subtotal = int(self._cart_json(email, defects)["subtotal_cents"])
            try:
                quote = self._quote_unlocked(email, coupon_code, member_discount, defects, subtotal)
            except QuoteError as exc:
                fallback = self._quote_unlocked(email, None, member_discount, defects, subtotal)
                return {
                    "ok": False,
                    "error": {"code": exc.code, "message": exc.message},
                    "quote": fallback.to_json(defects),
                }
            return {"ok": True, "error": None, "quote": quote.to_json(defects)}

    def list_orders(self, email: str) -> list[dict[str, object]]:
        with self._lock:
            return [
                self._public_order(order) for order in self.orders.values() if order["account_email"] == email
            ]

    def get_order(self, email: str, order_id: str) -> dict[str, object]:
        with self._lock:
            order = self.orders.get(order_id)
            if order is None or order["account_email"] != email:
                raise StoreError("order_not_found", "订单不存在", status=404)
            return self._public_order(order)

    # ------------------------------------------------------------------ 写接口
    def set_cart_item(self, email: str, sku: object, qty: object) -> dict[str, object]:
        sku_id = str(sku or "")
        if sku_id not in CATALOG_SKUS:
            raise StoreError("unknown_sku", f"未知商品: {sku_id or '(空)'}")
        if isinstance(qty, bool):
            raise StoreError("invalid_qty", "数量必须是 0–99 的整数")
        try:
            quantity = int(str(qty))
        except (TypeError, ValueError):
            raise StoreError("invalid_qty", "数量必须是 0–99 的整数") from None
        if quantity < 0 or quantity > 99:
            raise StoreError("invalid_qty", "数量必须是 0–99 的整数")
        with self._lock:
            if quantity == 0:
                self.carts[email].pop(sku_id, None)
            else:
                self.carts[email][sku_id] = quantity
            return self._cart_json(email, frozenset(self.defects))

    def create_order(
        self,
        email: str,
        coupon_code: str | None,
        member_discount: bool,
        idempotency_key: str | None,
    ) -> tuple[dict[str, object], bool]:
        with self._lock:
            defects = frozenset(self.defects)
            cart = self._cart_json(email, defects)
            if not cart["items"]:
                raise StoreError("cart_empty", "购物车为空，无法提交订单")
            subtotal = int(cart["subtotal_cents"])
            try:
                quote = self._quote_unlocked(email, coupon_code, member_discount, defects, subtotal)
            except QuoteError as exc:
                raise StoreError(exc.code, exc.message, status=400) from None

            key = (idempotency_key or "").strip()
            dedupe = bool(key) and "double_submit" not in defects
            if dedupe and (email, key) in self.idempotency:
                existing = self.orders[self.idempotency[(email, key)]]
                return self._public_order(existing), True

            self.order_seq += 1
            now = datetime.now(UTC)
            order_id = f"SO-{now:%y%m%d}-{self.order_seq:04d}"
            order: dict[str, object] = {
                "id": order_id,
                "status": "pending_payment",
                "created_at": _utc_now(),
                "paid_at": None,
                "subtotal_cents": quote.subtotal_cents,
                "subtotal_display": fmt_cny(quote.subtotal_cents, defects),
                "coupon_code": quote.coupon_code,
                "coupon_off_cents": quote.coupon_off_cents,
                "coupon_off_display": fmt_cny(quote.coupon_off_cents, defects),
                "member_discount_applied": quote.member_discount_applied,
                "member_off_cents": quote.member_off_cents,
                "member_off_display": fmt_cny(quote.member_off_cents, defects),
                "payable_cents": quote.payable_cents,
                "payable_amount": quote.payable_amount,
                "payable_display": fmt_cny(quote.payable_cents, defects),
                "items": deepcopy(cart["items"]),
                "account_email": email,
            }
            self.orders[order_id] = order
            if dedupe:
                self.idempotency[(email, key)] = order_id
            return self._public_order(order), False

    def pay_order(self, email: str, order_id: str) -> dict[str, object]:
        with self._lock:
            order = self.orders.get(order_id)
            if order is None or order["account_email"] != email:
                raise StoreError("order_not_found", "订单不存在", status=404)
            if order["status"] != "pending_payment":
                raise StoreError("order_not_payable", "订单当前状态不可支付", status=409)

            defects = frozenset(self.defects)
            account = self.accounts[email]
            balance = int(account["balance_cents"])
            payable = int(order["payable_cents"])
            failed = bool(self.faults.get("pay_fail")) or balance < payable

            if failed:
                if "pay_fail_state" in defects:
                    # 缺陷：支付失败仍把订单记为已支付并消耗优惠券（余额不变）
                    order["status"] = "paid"
                    order["paid_at"] = _utc_now()
                    self._consume_coupon(email, order.get("coupon_code"))
                    return {
                        "paid": True,
                        "order": self._public_order(order),
                        "balance_cents": balance,
                        "balance_display": fmt_cny(balance, defects),
                        "message": "支付成功",
                    }
                raise StoreError(
                    "payment_failed",
                    "支付失败：余额不足，请更换支付方式后重试",
                    status=402,
                    extra={"order": self._public_order(order)},
                )

            balance -= payable
            account["balance_cents"] = balance
            order["status"] = "paid"
            order["paid_at"] = _utc_now()
            self._consume_coupon(email, order.get("coupon_code"))
            return {
                "paid": True,
                "order": self._public_order(order),
                "balance_cents": balance,
                "balance_display": fmt_cny(balance, defects),
                "message": "支付成功",
            }

    # ------------------------------------------------------------------ 调试快照
    def debug_state(self) -> dict[str, object]:
        with self._lock:
            defects = frozenset(self.defects)
            return {
                "defects": sorted(self.defects),
                "faults": dict(self.faults),
                "accounts": {
                    email: {
                        "member": bool(account["member"]),
                        "balance_cents": int(account["balance_cents"]),
                        "balance_display": fmt_cny(int(account["balance_cents"]), defects),
                    }
                    for email, account in self.accounts.items()
                },
                "carts": {email: dict(cart) for email, cart in self.carts.items()},
                "coupons": {email: self._coupons_json(email, defects) for email in self.coupons},
                "orders": [self._public_order(order) for order in self.orders.values()],
                "order_count": len(self.orders),
            }
