# G6-1 试点接入记录（TraceProof 自身目标 + demo SUT）

> 日期：2026-12-27；范围：MS6 / G6-1；脚本：`examples/pilot/setup_pilot.py`。
> 控制进程：`http://127.0.0.1:8765`；demo SUT：`http://127.0.0.1:8790`。

## 1. 试点选择

用户确认试点项目以当前开发项目 **TraceProof** 的目标为项目目标：

- 项目：`traceproof` / **TraceProof**
- 目标/描述：自用、本地优先的 UI 测试用例生成与管控工具（PRD → AI 拆解 → 人工确认 → 草稿/评审 → 编译 → dry-run → 入库 → 集合回归 → 证据/判定 → 人工确认 → 报告/基线）
- 被测应用：`demo-sut` / **Demo 结算应用（TraceProof 试点被测应用）**，对应仓库内置 `examples/demo-sut/`
- 环境：`demo` / **本地 demo SUT**，`base_url=http://127.0.0.1:8790`，`kind=demo`
- 真实外部应用、真实账号与外部测试域名未提供；按执行计划 §6 风险应对，**以仓库自带 demo SUT 降级试点并记录顺延**（真实应用接入顺延至 Phase 1）。

## 2. 两条核心旅程

| 旅程 | PRD 验收 | demo SUT 入口 | 生成/回归入口 |
|---|---|---|---|
| J1 结算主路径（优惠券 + 会员折扣叠加） | PRD-142 AC-1 ~ AC-3 | `http://127.0.0.1:8790/login` → `/cart` → `/checkout` → `/orders/{id}` | 项目 `traceproof` + 环境 `demo` + `examples/prd/settlement.md`，`generate` 任务按 PRD 入口 |
| J2 支付失败重试 / 回滚 | PRD-142 AC-4 | 同上，待支付订单页「余额支付」失败提示与重试；`POST /__demo/faults` / `empty@demo.local` | 同一 PRD 源文件；回归经测试集 + 环境 `demo` 运行清单 |

PRD 源已作为项目源入库：`prd` / `PRD-142 结算与支付（J1/J2 试点需求）`，锚点解析 **36** 个，包含 AC-1 ~ AC-4 原文引用。

## 3. 接入结果（2026-12-27）

运行：

```powershell
uv run --directory backend python ../examples/pilot/setup_pilot.py
```

结果：

| 资源 | ID | 状态 |
|---|---|---|
| 项目 | `traceproof` | 已创建 |
| 应用 | `demo-sut`（属 `traceproof`） | 已创建 |
| 环境 | `demo`（属 `demo-sut`） | 已创建 |
| 健康检查 | `POST /api/environments/demo/health-check` | `status=ok`，`http_status=200`，`latency_ms=60`（2026-12-27T04:58:37Z） |
| 账号凭据引用 | `CRD-000001` / `demo-buyer-account`（`kind=account`） | 已创建；secret 存 keyring，仅返回引用，不回显、不入库/日志 |
| PRD 源 | `SRC-WE4EXZ9Y` | 已创建，锚点 36 个 |

## 4. 白名单与开关

- `config.toml` 中 `[sandbox].egress_allowlist = "demo-sut"` 覆盖试点测试域名；`[runner].demo_base_url = "http://127.0.0.1:8790"`。
- `[runner].allow_real_env = false`（V8 已通过，但真实环境执行仍需显式开启，默认保持关闭）。
- 账号说明：demo SUT 为**无密码演示登录**（`buyer@demo.local` / `guest@demo.local` / `empty@demo.local`）。脚本默认以 `TRACEPROOF_PILOT_ACCOUNT_SECRET`（未设置时存放 `buyer@demo.local` 账号引用）写入 keyring；真实 pilot 账号应通过环境变量提供真实口令，且不回显、不写入仓库。
- 幂等性：重复执行脚本复用已存在的项目/应用/环境/凭据/源，只刷新健康检查；可用于恢复同一开发库。

## 5. 顺延与遗留

1. 真实外部试点应用/账号/域名未提供，当前以 demo SUT 作为试点并记录顺延（Phase 1 接入真实应用）。
2. 真实 pilot 账号口令尚未提供，当前为 demo 无密码账号引用。
3. 两条旅程的完整 `生成 → 回归 → 报告` 与连续 3 次一致证据已在 G6-2 试点运行阶段执行（T6-3），详见 `docs/pilot/pilot-g6-2.md`。
