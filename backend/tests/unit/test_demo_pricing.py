"""demo SUT 计价与 8 个缺陷开关的纯函数测试（G0-5）。"""

from __future__ import annotations

from datetime import date

import pytest
from demo_sut.defects import CATALOG, DEFECT_IDS, catalog_json
from demo_sut.pricing import Coupon, QuoteError, compute_quote, fmt_cny

TODAY = date(2026, 12, 26)
CUT30 = Coupon(
    code="CUT30",
    title="满 200 减 30",
    threshold_cents=20000,
    off_cents=3000,
    expires_on=date(2027, 12, 31),
)
EXPIRED10 = Coupon(
    code="EXPIRED10",
    title="满 100 减 10",
    threshold_cents=10000,
    off_cents=1000,
    expires_on=date(2026, 1, 1),
)


def test_defect_catalog_has_eight_unique_switches() -> None:
    ids = [item.id for item in CATALOG]
    assert len(ids) == 8
    assert len(set(ids)) == 8
    assert DEFECT_IDS == frozenset(ids)
    assert len(catalog_json()) == 8
    assert {"coupon_stack", "threshold_gt", "expired_coupon", "nonmember_discount"} <= DEFECT_IDS
    assert {"pay_fail_state", "double_submit", "amount_format", "invalid_hint"} <= DEFECT_IDS


def test_ac3_normal_coupon_and_member_stack() -> None:
    quote = compute_quote(
        subtotal_cents=21800,
        is_member=True,
        request_member_discount=True,
        coupon=CUT30,
        coupon_code="CUT30",
        today=TODAY,
    )
    assert quote.payable_cents == 16920
    assert quote.coupon_off_cents == 3000
    assert quote.member_off_cents == 1880
    assert quote.coupon_applied is True
    assert quote.member_discount_applied is True
    data = quote.to_json()
    assert data["payable_display"] == "¥169.20"
    assert data["payable_amount"] == 169.2
    assert data["coupon_off_display"] == "¥30.00"
    assert data["member_off_display"] == "¥18.80"


def test_ac3_defect_coupon_stack_ignores_coupon() -> None:
    quote = compute_quote(
        subtotal_cents=21800,
        is_member=True,
        request_member_discount=True,
        coupon=CUT30,
        coupon_code="CUT30",
        today=TODAY,
        defects={"coupon_stack"},
    )
    assert quote.payable_cents == 19620
    assert quote.coupon_off_cents == 0
    assert quote.member_off_cents == 2180
    assert quote.to_json({"coupon_stack"})["payable_display"] == "¥196.20"


def test_coupon_only_and_member_only() -> None:
    coupon_only = compute_quote(
        subtotal_cents=21800,
        is_member=True,
        request_member_discount=False,
        coupon=CUT30,
        coupon_code="cut30",
        today=TODAY,
    )
    assert coupon_only.payable_cents == 18800
    assert coupon_only.member_off_cents == 0

    member_only = compute_quote(
        subtotal_cents=21800,
        is_member=True,
        request_member_discount=True,
        coupon=None,
        coupon_code=None,
        today=TODAY,
    )
    assert member_only.payable_cents == 19620
    assert member_only.member_off_cents == 2180
    assert member_only.coupon_applied is False


def test_non_member_discount_ignored_unless_defect_enabled() -> None:
    normal = compute_quote(
        subtotal_cents=21800,
        is_member=False,
        request_member_discount=True,
        coupon=None,
        coupon_code=None,
        today=TODAY,
    )
    assert normal.payable_cents == 21800
    assert normal.member_discount_applied is False

    defective = compute_quote(
        subtotal_cents=21800,
        is_member=False,
        request_member_discount=True,
        coupon=CUT30,
        coupon_code="CUT30",
        today=TODAY,
        defects={"nonmember_discount"},
    )
    assert defective.payable_cents == 16920
    assert defective.member_discount_applied is True


def test_threshold_boundary_and_defect() -> None:
    at_boundary = compute_quote(
        subtotal_cents=20000,
        is_member=False,
        request_member_discount=False,
        coupon=CUT30,
        coupon_code="CUT30",
        today=TODAY,
    )
    assert at_boundary.payable_cents == 17000

    with pytest.raises(QuoteError) as excinfo:
        compute_quote(
            subtotal_cents=19999,
            is_member=False,
            request_member_discount=False,
            coupon=CUT30,
            coupon_code="CUT30",
            today=TODAY,
        )
    assert excinfo.value.code == "threshold_not_met"
    assert excinfo.value.message == "未达到使用门槛"

    with pytest.raises(QuoteError) as excinfo:
        compute_quote(
            subtotal_cents=20000,
            is_member=False,
            request_member_discount=False,
            coupon=CUT30,
            coupon_code="CUT30",
            today=TODAY,
            defects={"threshold_gt"},
        )
    assert excinfo.value.code == "threshold_not_met"


def test_expired_coupon_and_defect() -> None:
    with pytest.raises(QuoteError) as excinfo:
        compute_quote(
            subtotal_cents=21800,
            is_member=False,
            request_member_discount=False,
            coupon=EXPIRED10,
            coupon_code="EXPIRED10",
            today=TODAY,
        )
    assert excinfo.value.code == "coupon_expired"
    assert excinfo.value.message == "优惠券已过期"

    defective = compute_quote(
        subtotal_cents=21800,
        is_member=True,
        request_member_discount=True,
        coupon=EXPIRED10,
        coupon_code="EXPIRED10",
        today=TODAY,
        defects={"expired_coupon"},
    )
    assert defective.payable_cents == 18720
    assert defective.coupon_off_cents == 1000
    assert defective.member_off_cents == 2080


def test_used_coupon_and_unknown_coupon_errors() -> None:
    used = Coupon(
        code="CUT30",
        title="满 200 减 30",
        threshold_cents=20000,
        off_cents=3000,
        expires_on=date(2027, 12, 31),
        status="used",
    )
    with pytest.raises(QuoteError) as excinfo:
        compute_quote(
            subtotal_cents=21800,
            is_member=False,
            request_member_discount=False,
            coupon=used,
            coupon_code="CUT30",
            today=TODAY,
        )
    assert excinfo.value.code == "coupon_used"

    with pytest.raises(QuoteError) as excinfo:
        compute_quote(
            subtotal_cents=21800,
            is_member=False,
            request_member_discount=False,
            coupon=None,
            coupon_code="NOPE",
            today=TODAY,
        )
    assert excinfo.value.code == "invalid_coupon"
    assert excinfo.value.message == "优惠码无效"

    with pytest.raises(QuoteError) as excinfo:
        compute_quote(
            subtotal_cents=21800,
            is_member=False,
            request_member_discount=False,
            coupon=None,
            coupon_code="NOPE",
            today=TODAY,
            defects={"invalid_hint"},
        )
    assert excinfo.value.code == "invalid_coupon"
    assert excinfo.value.message == ""


def test_member_round_half_up_to_cent() -> None:
    quote = compute_quote(
        subtotal_cents=19995,  # 199.95 × 0.9 = 179.955 → 四舍五入 179.96
        is_member=True,
        request_member_discount=True,
        coupon=None,
        coupon_code=None,
        today=TODAY,
    )
    assert quote.payable_cents == 17996
    assert quote.member_off_cents == 1999


def test_fmt_cny_normal_and_amount_format_defect() -> None:
    assert fmt_cny(16920) == "¥169.20"
    assert fmt_cny(21800) == "¥218.00"
    assert fmt_cny(1234550) == "¥12,345.50"
    assert fmt_cny(0) == "¥0.00"
    assert fmt_cny(16920, {"amount_format"}) == "¥169.2"
    assert fmt_cny(21800, {"amount_format"}) == "¥218"
    assert fmt_cny(0, {"amount_format"}) == "¥0"
    assert fmt_cny(1234550, {"amount_format"}) == "¥12,345.5"
