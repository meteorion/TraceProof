"""demo SUT 计价：优惠券门槛、会员折扣、优惠叠加与缺陷注入（纯函数、无 IO）。

金额一律用整数「分」计算，避免浮点误差；仅 `payable_amount` 对外以元输出。
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

MEMBER_FACTOR = Decimal("0.9")
MESSAGE_INVALID_COUPON = "优惠码无效"
MESSAGE_EXPIRED_COUPON = "优惠券已过期"
MESSAGE_USED_COUPON = "优惠券已使用"
MESSAGE_THRESHOLD = "未达到使用门槛"


class QuoteError(Exception):
    """计价 / 优惠校验失败（接口层转成 400 或 `ok=false`）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Coupon:
    code: str
    title: str
    threshold_cents: int
    off_cents: int
    expires_on: date
    status: str = "available"  # available | used


@dataclass(frozen=True)
class Quote:
    subtotal_cents: int
    coupon_code: str | None
    coupon_off_cents: int
    member_off_cents: int
    payable_cents: int
    member_discount_applied: bool
    coupon_applied: bool

    @property
    def payable_amount(self) -> float:
        return round(self.payable_cents / 100, 2)

    def to_json(self, defects: Collection[str] = ()) -> dict[str, object]:
        return {
            "subtotal_cents": self.subtotal_cents,
            "subtotal_display": fmt_cny(self.subtotal_cents, defects),
            "coupon_code": self.coupon_code,
            "coupon_off_cents": self.coupon_off_cents,
            "coupon_off_display": fmt_cny(self.coupon_off_cents, defects),
            "member_off_cents": self.member_off_cents,
            "member_off_display": fmt_cny(self.member_off_cents, defects),
            "payable_cents": self.payable_cents,
            "payable_amount": self.payable_amount,
            "payable_display": fmt_cny(self.payable_cents, defects),
            "member_discount_applied": self.member_discount_applied,
            "coupon_applied": self.coupon_applied,
        }


def fmt_cny(cents: int, defects: Collection[str] = ()) -> str:
    """格式化金额；`amount_format` 缺陷会去掉末尾的 0（¥169.20 → ¥169.2）。"""
    sign = "-" if cents < 0 else ""
    value = abs(cents)
    text = f"{value // 100:,}.{value % 100:02d}"
    if "amount_format" in defects:
        text = text.rstrip("0").rstrip(".")
    return f"{sign}¥{text}"


def _apply_member(cents: int) -> int:
    return int((Decimal(cents) * MEMBER_FACTOR).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _invalid_message(defects: Collection[str]) -> str:
    return "" if "invalid_hint" in defects else MESSAGE_INVALID_COUPON


def compute_quote(
    *,
    subtotal_cents: int,
    is_member: bool,
    request_member_discount: bool,
    coupon: Coupon | None,
    coupon_code: str | None,
    today: date,
    defects: Collection[str] = (),
) -> Quote:
    """按 PRD-142 计价；缺陷开关通过 `defects` 注入。"""
    if subtotal_cents < 0:
        raise ValueError("subtotal_cents 不得为负")

    code = (coupon_code or "").strip().upper() or None
    if code is not None and coupon is not None and coupon.code != code:
        coupon = None

    # 会员折扣：仅会员可享；nonmember_discount 缺陷让非会员也按会员计价
    member_active = bool(request_member_discount) and (bool(is_member) or "nonmember_discount" in defects)

    coupon_applied = False
    coupon_off = 0
    if code is not None:
        if coupon is None:
            raise QuoteError("invalid_coupon", _invalid_message(defects))
        if coupon.status == "used":
            raise QuoteError("coupon_used", MESSAGE_USED_COUPON)
        if today > coupon.expires_on and "expired_coupon" not in defects:
            raise QuoteError("coupon_expired", MESSAGE_EXPIRED_COUPON)
        threshold_failed = subtotal_cents < coupon.threshold_cents
        if "threshold_gt" in defects:
            threshold_failed = subtotal_cents <= coupon.threshold_cents
        if threshold_failed:
            raise QuoteError("threshold_not_met", MESSAGE_THRESHOLD)
        coupon_applied = True
        coupon_off = coupon.off_cents

    # coupon_stack 缺陷：两折扣同时生效时只打会员折扣，忽略优惠券
    if coupon_applied and member_active and "coupon_stack" in defects:
        payable = _apply_member(subtotal_cents)
        member_off = subtotal_cents - payable
        coupon_off = 0
        member_discount_applied = True
    else:
        after_coupon = subtotal_cents - coupon_off
        if member_active:
            payable = _apply_member(after_coupon)
            member_off = after_coupon - payable
            member_discount_applied = True
        else:
            payable = after_coupon
            member_off = 0
            member_discount_applied = False

    return Quote(
        subtotal_cents=subtotal_cents,
        coupon_code=code if coupon_applied else None,
        coupon_off_cents=coupon_off,
        member_off_cents=member_off,
        payable_cents=payable,
        member_discount_applied=member_discount_applied,
        coupon_applied=coupon_applied,
    )
