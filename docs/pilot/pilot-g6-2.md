# G6-2 试点运行与缺陷修复记录（T6-3）

> 日期：2026-12-27；范围：MS6 / T6-3 / G6-2；驱动脚本：`examples/pilot/pilot_journeys.py`。
> 控制进程：`http://127.0.0.1:8765`；demo SUT：`http://127.0.0.1:8790`。
> 试点项目/应用/环境/PRD 源见 `docs/pilot/pilot-g6-1.md`（项目 `traceproof`，应用 `demo-sut`，环境 `demo`，源 `SRC-WE4EXZ9Y`）。

## 1. 生成阶段（PRD 锚点 → 草稿 → 评审 → 编译 → dry-run → 入库）

两条旅程均从 PRD 锚点生成 L1 引用断言，经公开 API 完成评审、编译、dry-run（`attempts=2`）、入库：

- J1 结算主路径：`TC-PILOT-J1-01` active **v3**，cases-repo commit `6c94cc5fbf54ef93b4cad201ed1e3fbc8c45a0fd`；3 条断言引用 `SRC-WE4EXZ9Y` 的 AC-3/AC-4 原文锚点。
- J2 支付失败重试：`TC-PILOT-J2-01` active **v1**，cases-repo commit `6698fc729c58bbc39d63478d1cbfc4402ee43e76`；3 条断言引用 AC-4 原文锚点。

真实模型拆解（`POST /api/generate/decompose`）补充验证：使用当前配置的 `tokens.store/v1` + `deepseek-v4.1-flash-1214` 调用 `DECOMPOSE_SYSTEM_PROMPT`，2026-12-27T05:35:30Z 返回 **HTTP 200**（26.09s，task `TASK-261227-001`），生成 3 个 `proposed` 候选 `CND-000001` ~ `CND-000003`。候选标题为长段落摘要、`steps=[]`、`suggested_expected=null`、无有效引用锚点（`authority_level=L3`），质量不足以直接采用；因此 J1/J2 的入库规格由脚本按同一 PRD 锚点构造并走完整评审/编译/dry-run/入库公开链路。模型候选质量问题作为 **P1 遗留** 归档（owner：Backend/生成质量，Phase 1 改进后再切换为候选采纳路径）。

## 2. 连续 3 次回归一致性（同用例版本 + 同环境 + 同 commit）

每轮先重置 demo SUT（`POST /__demo/reset`），再分别对 `pilot-j1` / `pilot-j2` 集合发起回归（`POST /api/runs` → `start` → worker 执行）。三轮结果全部一致：

| 轮次 | 旅程 | Run | Task | 用例版本 | Verdict | 证据包 | 断言 | 证据完整度 | 耗时 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | J1 | `RUN-261227-002` | `TASK-261227-004` | J1 v3 | `pass` | `EP-261227-002` | 3/3 matched | 1.0 | 2220 ms |
| 1 | J2 | `RUN-261227-003` | `TASK-261227-005` | J2 v1 | `pass` | `EP-261227-003` | 3/3 matched | 1.0 | 2189 ms |
| 2 | J1 | `RUN-261227-004` | `TASK-261227-006` | J1 v3 | `pass` | `EP-261227-004` | 3/3 matched | 1.0 | 2112 ms |
| 2 | J2 | `RUN-261227-005` | `TASK-261227-007` | J2 v1 | `pass` | `EP-261227-005` | 3/3 matched | 1.0 | 2228 ms |
| 3 | J1 | `RUN-261227-006` | `TASK-261227-008` | J1 v3 | `pass` | `EP-261227-006` | 3/3 matched | 1.0 | 2212 ms |
| 3 | J2 | `RUN-261227-007` | `TASK-261227-009` | J2 v1 | `pass` | `EP-261227-007` | 3/3 matched | 1.0 | 2178 ms |

- 证据包均含 5 项（截图、DOM 快照、Network、Console、Playwright trace），`missing_required=[]`；6 份 verdict 的 `evidence_hash` 均已写入并随确认/人工待办解析审计。
- 6 条 verdict 已由本地试点确认人 `pilot-integrator` 确认，对应人工待办 `HT-261227-002` ~ `HT-261227-007` 已解析，`/api/runs/{id}/report` 返回 `confirmations.verdict.confirm>=1`、`human_tasks_pending=0`；6 个回归任务均已完成（`succeeded`，含 `human_confirm`、`baseline` 阶段）。
- 审计链：`uv run --directory backend traceproof audit verify` 通过，输出 `事件链：213 条 OK head=27f9a075...`、`审计链：96 条 OK head=77a9b27c...`，exit 0。

## 3. 缺陷修复与归档

### P0（已清零）

1. **dry-run 第二次尝试被首次尝试状态污染**：J1 的第一次尝试消耗优惠券并下单后，第二次尝试未重置 demo SUT，结算页停留旧状态导致 `wait_text` `¥169.20` 超时 120s。修复：`examples/demo-sut/demo_sut/server.py` 新增幂等 `GET /__demo/reset`；`examples/pilot/pilot_journeys.py` 两条旅程首步增加 `goto /__demo/reset`，保证每次尝试从干净状态开始。
2. **集合回归任务创建后未自动启动**：`POST /api/runs` 返回 `pending_execution` 任务，脚本此前未调用 `start`，run 长期不到终态。修复：脚本在 enqueue 后调用 `POST /api/tasks/{task_id}/start`。
3. **J2 `scenario_type` 非法值**：`failure` 不在契约枚举内（应为 `exception`/`normal`），修复为 `exception`。
4. **J2/J1 spec 重跑无法再次入库**：`prepare_specs` 对已 active 用例直接跳过、对 draft 更新时保留旧状态；修复为 active 跳过、其余先保存新 draft 再评审/编译/dry-run/commit。
5. **`POST /api/runs` 写入禁止字段 `actor`** 返回 422；修复请求体为 `{"set_id","env"}`。

### P1 / P2 遗留（归档）

| 级别 | 项 | owner | 下一阶段建议 |
|---|---|---|---|
| P1 | 真实模型 decompose 候选质量不足（无 steps/expected/锚点），本次试点未采用候选采纳路径 | Backend/生成质量 | Phase 1 优化拆解 prompt/ schema/引用提取，并新增「候选→采纳→草稿→评审」试点门禁用例 |
| P1 | Docker 镜像构建/容器运行未验证（当前环境无法访问 Docker Hub 拉取基础镜像）；G6-3 仅完成静态/compose config 与本地脚本演练 | Infra | Phase 1 在有外网/镜像缓存的机器补 `docker build` 与 compose 冒烟 |
| P2 | `GET /api/runs/{id}` 的 `summary` 未包含 run 级 `verdict` / `verdicts`（脚本日志显示为空）；报告页/verdict API 数据完整 | Backend | 统一 run summary 字段或在脚本/前端按 `case_executions[].verdict_id` 聚合 |
| P2 | G6-2 两条旅程为正路径验收（期望 pass），检出率/误报率不直接来自试点本身 | Quality | 沿用 V9 种子基准（见下），并在 Phase 1 增加试点缺陷注入专项 |

## 4. 指标记账

| 指标 | 数值 | 来源/说明 |
|---|---|---|
| 检出率 | 1.0（16/16，阈值 ≥0.70） | `EVAL-261227-004`（`seed-demo`，模型 `deepseek-v4.1-flash-1214`） |
| 误报率 | 0.0（0/26，阈值 ≤0.10） | 同上 |
| 证据完整率 | 1.0（42/42 基准；试点 6/6 run 断言证据完整、5/5 证据项齐全） | `EVAL-261227-004` + 本表 §2 |
| 成本 | 0.0 USD（回归 # 模型调用；`cost_usd=0.0`） | 6 个试点 run + V9 基准 |
| 人工耗时 | 回归人工确认 6 次（脚本/Integrator 复核并确认约 3 分钟）；整体 T6-3 会话窗口约 21 分钟（含失败 dry-run 排查与修复） | 2026-12-27 13:12–13:37 +08:00 操作记录；非真人用户工时统计 |
| 重复一致性 | 1.0（6/6 一致；3 轮均为 `pass`） | §2；V9 基准 `repeat_consistency=1.0` |

## 5. 复现命令

```powershell
# 前提：控制进程 8765、demo SUT 8790、项目/环境已由 setup_pilot.py 接入
backend\.venv\Scripts\python.exe examples\pilot\pilot_journeys.py decompose
backend\.venv\Scripts\python.exe examples\pilot\pilot_journeys.py prepare
backend\.venv\Scripts\python.exe examples\pilot\pilot_journeys.py regress --rounds 3
uv run --no-sync --directory backend traceproof audit verify
```

## 6. 结论

J1/J2 两条旅程均完成 PRD 锚点→草稿→评审→编译→dry-run→入库→集合回归→证据/判定→人工确认→报告，连续 3 轮判定一致（全部 `pass`），P0 清零；证据/报告/审计可复核。G6-2 核心门禁通过；P1 遗留（模型候选质量、Docker 构建、真实缺陷注入）已归档，不阻断 Phase 0 发布，但需在 Phase 1 处理。
