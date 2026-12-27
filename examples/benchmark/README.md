# Seed-Defect Benchmark（MS5 / G5-3）

本目录是基准评测的只读基准定义与样例数据，供 T5-5 实现与 T5-4 评测页联调：

- `catalog.json`：8 个种子缺陷，与 `examples/demo-sut/demo_sut/defects.py` 的
  8 个缺陷开关一一对应。每个条目含 `switch`（与 `--defects` / `PUT /__demo/defects`
  相同）、对应需求条目、预期错误与应命中的断言。
- `sample-result.json`：一次基准评测运行的样例结果（`EvalRunDetail`，见
  `docs/contracts/ms5-api-contract.md` 与 `backend/traceproof/core/contracts/eval.py`），
  契约测试直接校验。

## 种子缺陷 ↔ demo SUT 缺陷开关

| 开关 | 需求 | 预期错误 | 应命中断言 |
| --- | --- | --- | --- |
| `coupon_stack` | AC-3 | 实付 ¥196.20（应为 ¥169.20） | 订单金额等于 ¥169.20 |
| `threshold_gt` | AC-1 | 小计 ¥200.00 用 CUT30 提示未达门槛 | 券可用、折扣 ¥30.00 |
| `expired_coupon` | AC-2 | 过期券 EXPIRED10 仍可抵扣 | 过期券不可用 |
| `nonmember_discount` | AC-2 | 非会员按 9 折计价 | 非会员无会员折扣 |
| `pay_fail_state` | AC-4 | 支付失败后订单已支付、券已用 | 支付失败保留待支付、券可用 |
| `double_submit` | §3.4 | 同幂等键建两笔订单 | 同键只建一单 |
| `amount_format` | §3.3 | ¥169.20 显示为 ¥169.2 | 金额固定两位小数 |
| `invalid_hint` | §3.3 | 无效券提示为空 | 显示「优惠码无效」 |

## 基准指标（G5-3 V9）

`EvalMetric` 统一记录以下指标（`repeat` 见 `EvalRunCreate`）：

- 检出率 `detection_rate`（ratio）：被检出的种子缺陷数 / 8；目标 ≥ 0.70。
- 误报率 `false_positive_rate`（ratio）：无缺陷场景被报出的失败数 / 正常用例数；目标 ≤ 0.10。
- 证据完整率 `evidence_completeness`（ratio）：结论引用可复现证据的比例；目标 = 1.0。
- 成本 `cost_usd`（usd）：评测期间模型调用花费。
- 人工耗时 `human_duration_s`（seconds）：人工确认 / 复核耗时。
- 重复一致性 `repeat_consistency`（ratio）：同条件 `repeat` 次运行结论完全一致的比例。
