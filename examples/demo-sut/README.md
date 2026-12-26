# Demo SUT（演示被测应用）

随仓库携带的结算应用，作为 TraceProof Phase 0 的被测物：**零第三方依赖**（仅 Python 3.12 标准库），可在无网络环境运行。
需求依据见 [`../prd/settlement.md`](../prd/settlement.md)（PRD-142，AC-1 ~ AC-4）。

## 启动

```bash
# 仓库根目录
uv run --directory backend python ../examples/demo-sut/server.py --port 8790
# 或：make demo-sut（默认 8790，可用 DEMO_SUT_PORT 覆盖）
# 启动时打开缺陷：--defects coupon_stack,amount_format（或环境变量 DEMO_SUT_DEFECTS）
```

打开 <http://127.0.0.1:8790>，用演示账号登录（无密码）：

| 账号 | 身份 | 余额 | 说明 |
|---|---|---|---|
| `buyer@demo.local` | 会员 | ¥500.00 | 默认购物车 SKU-001 × 2 = ¥218.00 |
| `guest@demo.local` | 非会员 | ¥500.00 | 用于验证非会员折扣不生效 / 不可见 |
| `empty@demo.local` | 会员 | ¥1.00 | 余额不足，用于验证支付失败回滚 |

所有账号默认持有两张券：`CUT30`（满 200 减 30，有效至 2027-12-31）与 `EXPIRED10`（满 100 减 10，2026-01-01 已过期）。

商品目录：`SKU-001` 手冲咖啡礼盒 ¥109.00、`SKU-002` 单品咖啡豆 250g ¥91.00、`SKU-003` 挂耳咖啡 10 包 ¥90.99
（`109 + 91 = 200.00`、`109 + 90.99 = 199.99`，用于门槛边界）。

## 页面与数据属性

| 路径 | 页面 | 关键 `data-testid` |
|---|---|---|
| `/login` | 登录 | `login-email`、`login-submit`、`quick-buyer`、`quick-guest`、`quick-empty` |
| `/cart` | 购物车（数量 ＋/−，小计联动） | `cart-subtotal`、`qty-SKU-001`、`qty-plus-SKU-001`、`qty-minus-SKU-001`、`line-total-SKU-001`、`go-checkout` |
| `/checkout` | 结算（优惠码输入 / 快捷券、会员折扣、金额明细） | `coupon-code`、`apply-coupon`、`coupon-chip-CUT30`、`coupon-chip-EXPIRED10`、`coupon-hint`、`member-discount`（仅会员可见）、`nonmember-note`（仅非会员可见）、`subtotal-amount`、`coupon-off`、`member-off`、`payable-amount`、`order-error`、`submit-order` |
| `/orders/{id}` | 订单 / 支付结果 | `order-id`、`order-status`、`order-payable`、`pay-button`、`pay-error`、`pay-success` |

主路径：登录 → 购物车（默认 ¥218.00）→ 结算 → 输入 `CUT30` 并勾选会员折扣 → 实付 **¥169.20** → 提交订单（201，待支付）→ 余额支付 → 已支付。

## 8 个缺陷注入开关

默认全部关闭。`PUT /__demo/defects` 的 `{"enabled": [...]}` 整体替换当前集合；`POST /__demo/reset` 回到启动默认（`--defects` / `DEMO_SUT_DEFECTS`，未指定则为空）。

| id | 模拟缺陷 | 需求 | 正常 → 缺陷 |
|---|---|---|---|
| `coupon_stack` | 券 + 会员折扣同用时忽略优惠券 | AC-3 | ¥169.20 → **¥196.20** |
| `threshold_gt` | 券门槛误用严格大于（`<=` 才可用） | AC-1 | 小计 ¥200.00 可用 → 「未达到使用门槛」 |
| `expired_coupon` | 过期券仍可用 | AC-2 | EXPIRED10 提示已过期 → 可抵扣（会员实付 ¥187.20） |
| `nonmember_discount` | 非会员也享 9 折 | AC-2 | 非会员无折扣 → 按会员计价并显示折扣勾选 |
| `pay_fail_state` | 支付失败仍记订单已支付并消耗券 | AC-4 | 留待支付 / 券可用 → 已支付 / 券已用（余额未扣） |
| `double_submit` | 忽略 `Idempotency-Key`，提交按钮不禁用 | §3.4 | 同键只建 1 单 → 建 2 单 |
| `amount_format` | 金额不保留两位小数 | §3.3 | ¥169.20 → ¥169.2、¥218.00 → ¥218 |
| `invalid_hint` | 无效优惠码不显示提示文案 | §3.3 | 提示「优惠码无效」→ 提示为空 |

## HTTP 接口

| 方法与路径 | 说明 |
|---|---|
| `GET /api/health` | `{status, service:"demo-sut", version, defects}`（就绪探针） |
| `POST /api/login` / `POST /api/logout` | 登录 / 退出（Cookie `tp_demo_session`） |
| `GET /api/session` | 当前账号、会员 / 有效会员、余额、购物车数量、券列表、当前缺陷 |
| `GET /api/cart`、`POST /api/cart/items` | 购物车；`{sku, qty}`，`qty` 为 0 移除，范围 0–99 |
| `POST /api/quote` | `{coupon?, member_discount}` → `{ok, error?, quote}`；券无效时 `ok=false` 且 `quote` 为无券回退值（始终 200） |
| `POST /api/orders` | `{coupon?, member_discount}` + `Idempotency-Key` 头；新建 201、幂等重放 200；券无效 400 |
| `GET /api/orders`、`GET /api/orders/{id}` | 本账号订单列表 / 详情（他人订单 404） |
| `POST /api/orders/{id}/pay` | 余额支付；成功 200 `{paid:true,...}`；余额不足 / 故障 402 `payment_failed`；已支付 409 |

金额一律在服务端以「分」整数计算并四舍五入到分；错误响应为统一信封 `{"error":{"code","message"}}`。

## demo 控制面（仅本地演示；真实 Runner 不依赖）

| 方法与路径 | 说明 |
|---|---|
| `GET /__demo/defects` | `{enabled:[...], catalog:[{id,label,requirement,effect}]}` |
| `PUT /__demo/defects` | 请求 `{"enabled":["coupon_stack", ...]}`，未知 id → 400 `unknown_defect` |
| `GET/POST /__demo/faults` | `{"pay_fail": true}` 模拟支付渠道失败（独立于 8 个缺陷，用于 J2 重试） |
| `POST /__demo/reset` | 重置账号 / 购物车 / 券 / 订单 / 会话 / 故障；可带 `{"defects":[...]}` 指定重置后的开关 |
| `GET /__demo/state` | 调试快照：账号余额、购物车、券状态、订单、缺陷与故障 |

## 代码结构

```text
examples/demo-sut/
├─ server.py            启动入口（把本目录加入 sys.path 后调用 demo_sut.server.main）
└─ demo_sut/
   ├─ defects.py        8 个缺陷的定义与目录
   ├─ pricing.py        纯函数计价：门槛、有效期、叠加、四舍五入、金额格式化、缺陷注入
   ├─ store.py          进程内状态（线程锁）：账号 / 购物车 / 券 / 订单 / 会话 / 幂等 / 故障
   ├─ views.py          HTML 页面渲染
   ├─ server.py         ThreadingHTTPServer 路由、Cookie 会话、JSON / 静态资源
   └─ static/           demo.css / demo.js（无框架前端）
```

测试：`backend/tests/unit/test_demo_pricing.py` 与 `backend/tests/integration/test_demo_sut.py`（`make test-int` 会启动真实子进程跑全部流程）。
