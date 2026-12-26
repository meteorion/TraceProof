(() => {
  'use strict';

  const page = document.body.dataset.page || '';
  const qs = (sel, root = document) => root.querySelector(sel);
  const qsa = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  async function api(method, path, body, headers = {}) {
    const init = { method, credentials: 'same-origin', headers: Object.assign({}, headers) };
    if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    const resp = await fetch(path, init);
    let data = {};
    try {
      data = await resp.json();
    } catch (err) {
      data = {};
    }
    return { ok: resp.ok, status: resp.status, data };
  }

  function setText(selector, text) {
    const el = qs(selector);
    if (el) el.textContent = text;
  }

  function fmtOff(display) {
    if (!display || display === '¥0.00' || display === '¥0') return display || '';
    return '-' + display;
  }

  // 全局：退出按钮
  qsa('[data-logout]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      await api('POST', '/api/logout', {});
      window.location.href = '/login';
    });
  });

  // ---------- 登录 ----------
  if (page === 'login') {
    const form = qs('#login-form');
    const input = qs('[data-testid="login-email"]');
    const errorEl = qs('[data-testid="login-error"]');
    const nextPath = (window.__LOGIN__ && window.__LOGIN__.next) || '/cart';

    async function submit(email) {
      const res = await api('POST', '/api/login', { email: email, next: nextPath });
      if (res.ok) {
        window.location.href = res.data.next || '/cart';
        return;
      }
      errorEl.textContent = (res.data.error && res.data.error.message) || '登录失败';
      errorEl.hidden = false;
    }

    form.addEventListener('submit', (event) => {
      event.preventDefault();
      submit(input.value.trim());
    });
    qsa('[data-quick-login]').forEach((btn) => {
      btn.addEventListener('click', () => {
        input.value = btn.dataset.email || '';
        submit(input.value);
      });
    });
  }

  // ---------- 购物车 ----------
  if (page === 'cart') {
    qsa('[data-cart-action]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const qty = Number(btn.dataset.qty || '0');
        const nextQty = btn.dataset.cartAction === 'inc' ? qty + 1 : Math.max(0, qty - 1);
        const res = await api('POST', '/api/cart/items', { sku: btn.dataset.sku, qty: nextQty });
        if (res.ok) window.location.reload();
      });
    });
  }

  // ---------- 结算 ----------
  if (page === 'checkout') {
    const boot = window.__CHECKOUT__ || { defects: [] };
    const defects = boot.defects || [];
    const input = qs('[data-testid="coupon-code"]');
    const hint = qs('[data-testid="coupon-hint"]');
    const orderError = qs('[data-testid="order-error"]');
    const memberBox = qs('[data-testid="member-discount"]');
    const submitBtn = qs('[data-testid="submit-order"]');
    const state = {
      coupon: '',
      quoteOk: true,
      memberDiscount: memberBox ? memberBox.checked : false,
      submitting: false,
    };
    const idemKey =
      window.crypto && crypto.randomUUID
        ? crypto.randomUUID()
        : 'k-' + Date.now() + '-' + Math.random().toString(16).slice(2);

    function renderQuote(quote) {
      setText('[data-testid="subtotal-amount"]', quote.subtotal_display);
      setText('[data-testid="coupon-off"]', fmtOff(quote.coupon_off_display));
      setText('[data-testid="member-off"]', fmtOff(quote.member_off_display));
      setText('[data-testid="payable-amount"]', quote.payable_display);
    }

    async function refreshQuote() {
      const res = await api('POST', '/api/quote', {
        coupon: state.coupon || null,
        member_discount: state.memberDiscount,
      });
      const data = res.data;
      if (!res.ok || !data.quote) return;
      state.quoteOk = Boolean(data.ok);
      renderQuote(data.quote);
      const message = data.ok ? '' : (data.error && data.error.message) || '';
      hint.textContent = message;
      hint.hidden = message === '';
    }

    function applyCode(code) {
      state.coupon = String(code || '').trim().toUpperCase();
      input.value = state.coupon;
      refreshQuote();
    }

    qs('[data-testid="apply-coupon"]').addEventListener('click', () => applyCode(input.value));
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        applyCode(input.value);
      }
    });
    qsa('[data-coupon-chip]').forEach((chip) => {
      chip.addEventListener('click', () => applyCode(chip.dataset.code || ''));
    });
    if (memberBox) {
      memberBox.addEventListener('change', () => {
        state.memberDiscount = memberBox.checked;
        refreshQuote();
      });
    }

    submitBtn.addEventListener('click', async () => {
      const allowRepeat = defects.includes('double_submit');
      if (state.submitting && !allowRepeat) return;
      state.submitting = true;
      if (!allowRepeat) submitBtn.disabled = true;
      orderError.hidden = true;
      const coupon = state.coupon && state.quoteOk ? state.coupon : null;
      const res = await api(
        'POST',
        '/api/orders',
        { coupon: coupon, member_discount: state.memberDiscount },
        { 'Idempotency-Key': idemKey },
      );
      if (res.ok) {
        window.location.href = '/orders/' + res.data.order.id;
        return;
      }
      state.submitting = false;
      if (!allowRepeat) submitBtn.disabled = false;
      const message = (res.data.error && res.data.error.message) || '提交失败';
      orderError.textContent = message;
      orderError.hidden = message === '';
    });

    refreshQuote();
  }

  // ---------- 订单 / 支付 ----------
  if (page === 'order') {
    const payBtn = qs('[data-testid="pay-button"]');
    if (payBtn) {
      payBtn.addEventListener('click', async () => {
        if (payBtn.disabled) return;
        payBtn.disabled = true;
        const errorEl = qs('[data-testid="pay-error"]');
        errorEl.hidden = true;
        const orderId = encodeURIComponent(payBtn.dataset.orderId || '');
        const res = await api('POST', '/api/orders/' + orderId + '/pay', { method: 'balance' });
        if (res.ok && res.data.paid) {
          window.location.reload();
          return;
        }
        payBtn.disabled = false;
        errorEl.textContent = (res.data.error && res.data.error.message) || '支付失败';
        errorEl.hidden = false;
      });
    }
  }
})();
