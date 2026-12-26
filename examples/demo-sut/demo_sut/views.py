"""demo SUT 页面渲染（服务端 HTML + 少量 JSON 引导数据）。"""

from __future__ import annotations

import html
import json
from collections.abc import Collection

from .pricing import fmt_cny
from .store import CATALOG_SKUS


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def fmt_off(display: str) -> str:
    """抵扣项展示：0 显示 ¥0.00，非 0 显示 -¥30.00。"""
    if display in ("¥0.00", "¥0"):
        return display
    return "-" + display


def layout(
    *,
    title: str,
    body: str,
    page: str,
    user_name: str | None = None,
    cart_count: int = 0,
    boot_script: str = "",
) -> str:
    header_user = ""
    if user_name:
        header_user = (
            '<div class="user">'
            f'<span class="who">{esc(user_name)}</span>'
            f'<a class="link" href="/cart" data-testid="header-cart">购物车（{cart_count}）</a>'
            '<button type="button" class="btn ghost small" data-logout>退出</button>'
            "</div>"
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} · Demo 结算</title>
<link rel="stylesheet" href="/static/demo.css">
</head>
<body data-page="{esc(page)}">
<header class="topbar">
  <a class="brand" href="/cart"><span class="logo">TP</span>Demo 结算 <span class="pill">ACME 咖啡</span></a>
  {header_user}
</header>
<main class="wrap">{body}</main>
{boot_script}
<script src="/static/demo.js"></script>
</body>
</html>
"""


def login_page(next_path: str = "/cart") -> str:
    body = """
<section class="card narrow">
  <h1>登录 Demo 结算</h1>
  <p class="muted">选择演示账号登录（无需密码；仅用于本地 demo SUT）。</p>
  <form id="login-form" autocomplete="off">
    <label class="field" for="login-email">账号邮箱</label>
    <input id="login-email" data-testid="login-email" name="email"
      value="buyer@demo.local" placeholder="buyer@demo.local">
    <p class="hint error" data-testid="login-error" hidden></p>
    <button type="submit" class="btn primary" data-testid="login-submit">登录</button>
  </form>
  <div class="quick">
    <button type="button" class="btn ghost" data-quick-login
      data-email="buyer@demo.local" data-testid="quick-buyer">会员 buyer</button>
    <button type="button" class="btn ghost" data-quick-login
      data-email="guest@demo.local" data-testid="quick-guest">非会员 guest</button>
    <button type="button" class="btn ghost" data-quick-login
      data-email="empty@demo.local" data-testid="quick-empty">余额 ¥1.00 的会员</button>
  </div>
</section>
"""
    boot = json.dumps({"next": next_path}, ensure_ascii=False).replace("</", "<\\/")
    return layout(
        title="登录",
        body=body,
        page="login",
        boot_script=f"<script>window.__LOGIN__ = {boot};</script>",
    )


def cart_page(*, cart: dict[str, object], user_name: str, defects: Collection[str]) -> str:
    items_by_sku = {str(item["sku"]): item for item in cart["items"]}  # type: ignore[union-attr]
    rows: list[str] = []
    for sku, info in CATALOG_SKUS.items():
        item = items_by_sku.get(sku)
        qty = int(item["qty"]) if item else 0
        unit = int(info["price_cents"])
        line = unit * qty
        disabled = " disabled" if qty <= 0 else ""
        rows.append(
            f'<tr data-sku="{sku}">'
            f'<td><div class="name">{esc(info["name"])}</div><div class="muted">{sku}</div></td>'
            f"<td>{fmt_cny(unit, defects)}</td>"
            '<td class="stepper">'
            f'<button type="button" class="btn ghost small" data-cart-action="dec" data-sku="{sku}" '
            f'data-qty="{qty}" data-testid="qty-minus-{sku}"{disabled}>−</button>'
            f'<span class="qty" data-testid="qty-{sku}">{qty}</span>'
            f'<button type="button" class="btn ghost small" data-cart-action="inc" data-sku="{sku}" '
            f'data-qty="{qty}" data-testid="qty-plus-{sku}">＋</button>'
            "</td>"
            f'<td data-testid="line-total-{sku}">{fmt_cny(line, defects)}</td>'
            "</tr>"
        )
    body = f"""
<section class="card">
  <h1>购物车</h1>
  <p class="muted">演示商品目录（SKU-001 默认 2 件，小计 ¥218.00）；用 ＋ / − 调整数量后去结算。</p>
  <table class="table">
    <thead><tr><th>商品</th><th>单价</th><th>数量</th><th>小计</th></tr></thead>
    <tbody>
      {"".join(rows)}
    </tbody>
  </table>
  <div class="cart-foot">
    <div class="sub">商品小计
      <strong data-testid="cart-subtotal">{esc(cart["subtotal_display"])}</strong></div>
    <a class="btn primary" href="/checkout" data-testid="go-checkout">去结算</a>
  </div>
</section>
"""
    return layout(
        title="购物车",
        body=body,
        page="cart",
        user_name=user_name,
        cart_count=int(cart["count"]),
    )


def checkout_page(
    *,
    session: dict[str, object],
    cart: dict[str, object],
    initial_quote: dict[str, object],
    defects: Collection[str],
) -> str:
    user = session["user"]
    assert isinstance(user, dict)
    quote = initial_quote["quote"]
    assert isinstance(quote, dict)
    effective_member = bool(session["effective_member"])

    items_html = "".join(
        f"<li><span>{esc(item['name'])} × {esc(item['qty'])}</span>"
        f"<span>{esc(item['line_total_display'])}</span></li>"
        for item in cart["items"]  # type: ignore[union-attr]
    )
    chips = "".join(
        f'<button type="button" class="chip" data-coupon-chip data-code="{esc(coupon["code"])}" '
        f'data-testid="coupon-chip-{esc(coupon["code"])}">'
        f"{esc(coupon['title'])} · {esc(coupon['code'])}</button>"
        for coupon in session["coupons"]  # type: ignore[union-attr]
    )
    if effective_member:
        member_html = (
            '<label class="check"><input type="checkbox" id="member-discount" data-testid="member-discount">'
            " <span>9 折会员折扣（会员专享）</span></label>"
        )
    else:
        member_html = '<p class="note" data-testid="nonmember-note">非会员不享会员折扣（9 折仅限会员）</p>'

    body = f"""
<section class="card">
  <h1>结算</h1>
  <div class="grid">
    <div>
      <h2>商品清单</h2>
      <ul class="items" data-testid="checkout-items">{items_html}</ul>
      <p class="muted">商品小计
        <strong data-testid="checkout-subtotal">{esc(cart["subtotal_display"])}</strong></p>
    </div>
    <div>
      <h2>优惠与折扣</h2>
      <label class="field" for="coupon-code">优惠码</label>
      <div class="row">
        <input id="coupon-code" data-testid="coupon-code" autocomplete="off"
          placeholder="输入优惠码，如 CUT30">
        <button type="button" class="btn ghost" data-testid="apply-coupon">使用</button>
      </div>
      <div class="chips">{chips}</div>
      <p class="hint error" data-testid="coupon-hint" hidden></p>
      {member_html}
      <dl class="amounts">
        <div><dt>商品小计</dt><dd data-testid="subtotal-amount">{esc(quote["subtotal_display"])}</dd></div>
        <div><dt>优惠券抵扣</dt>
          <dd data-testid="coupon-off">{fmt_off(str(quote["coupon_off_display"]))}</dd></div>
        <div><dt>会员折扣</dt>
          <dd data-testid="member-off">{fmt_off(str(quote["member_off_display"]))}</dd></div>
        <div class="total"><dt>实付金额</dt>
          <dd data-testid="payable-amount">{esc(quote["payable_display"])}</dd></div>
      </dl>
      <p class="hint error" data-testid="order-error" hidden></p>
      <button type="button" class="btn primary block" data-testid="submit-order">提交订单</button>
    </div>
  </div>
</section>
"""
    boot = {
        "defects": sorted(defects),
        "effective_member": effective_member,
    }
    boot_json = json.dumps(boot, ensure_ascii=False).replace("</", "<\\/")
    return layout(
        title="结算",
        body=body,
        page="checkout",
        user_name=str(user["name"]),
        cart_count=int(session["cart_count"]),
        boot_script=f"<script>window.__CHECKOUT__ = {boot_json};</script>",
    )


def order_page(order: dict[str, object], *, user_name: str, cart_count: int) -> str:
    paid = order["status"] == "paid"
    items_html = "".join(
        f"<li><span>{esc(item['name'])} × {esc(item['qty'])}</span>"
        f"<span>{esc(item['line_total_display'])}</span></li>"
        for item in order["items"]  # type: ignore[union-attr]
    )
    if paid:
        action = (
            f'<div class="success" data-testid="pay-success">支付成功 · {esc(order["paid_at"] or "")}</div>'
            '<a class="btn ghost" href="/cart">继续购物</a>'
        )
    else:
        action = (
            '<p class="hint error" data-testid="pay-error" hidden></p>'
            f'<button type="button" class="btn primary" data-testid="pay-button" '
            f'data-order-id="{esc(order["id"])}">余额支付 {esc(order["payable_display"])}</button>'
        )
    coupon_note = (
        f'<span class="muted">（{esc(order["coupon_code"])}）</span>' if order["coupon_code"] else ""
    )
    body = f"""
<section class="card">
  <h1>订单 <span class="mono" data-testid="order-id">{esc(order["id"])}</span></h1>
  <p><span class="pill status-{esc(order["status"])}" data-testid="order-status">
    {esc(order["status_text"])}</span></p>
  <ul class="items">{items_html}</ul>
  <dl class="amounts">
    <div><dt>商品小计</dt><dd>{esc(order["subtotal_display"])}</dd></div>
    <div><dt>优惠券抵扣</dt><dd>{fmt_off(str(order["coupon_off_display"]))} {coupon_note}</dd></div>
    <div><dt>会员折扣</dt><dd>{fmt_off(str(order["member_off_display"]))}</dd></div>
    <div class="total"><dt>应付金额</dt>
      <dd data-testid="order-payable">{esc(order["payable_display"])}</dd></div>
  </dl>
  <div class="actions">{action}</div>
  <p class="muted">下单时间 {esc(order["created_at"])}</p>
</section>
"""
    return layout(
        title=f"订单 {order['id']}",
        body=body,
        page="order",
        user_name=user_name,
        cart_count=cart_count,
    )


def not_found_page(message: str = "页面不存在") -> str:
    body = f"""
<section class="card narrow">
  <h1>404</h1>
  <p>{esc(message)}</p>
  <a class="btn primary" href="/cart">返回购物车</a>
</section>
"""
    return layout(title="404", body=body, page="not-found")
