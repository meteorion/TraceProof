# TraceProof 任务编排方案

> 版本：v0.1 · 2026-12-25  
> 对齐：功能基线 v0.6（`docs/ui-test-platform-feature-map.md`）、五入口流程 v3（`docs/generation-flows-by-source.md`）、系统架构 v0.2（`docs/traceproof-system-architecture-2026.html`）、原型 v0.5.1（`docs/prototype/index.html`）  
> 目标：回答“任务是什么、怎么创建、何时执行、谁来执行、产物去哪、人何时介入”，解决“创建任务后直接执行”和“生成工作台定位不清”两类问题。

---

## 0. 结论先行

1. **任务 ≠ 运行。** `Task` 是业务意图与编排单元；`Stage` 是任务内的阶段；`Run` 是某个阶段的一次执行尝试；`HumanTask` 是人工待办；`Artifact` 是产物。
2. **创建 ≠ 执行。** 新建任务只创建 `Task` 和初始阶段/产物/待确认项；任何 Runner 执行都必须显式触发（UI「开始执行」/ CLI / 本地定时 / 外部 CI 调 CLI），默认不自动跑。
3. **生成工作台是生成类任务的 workspace**：默认先显示生成任务记录（含正在生成的记录），点击某条记录进入该任务的 Case Spec 工作区；把 AI 草稿加工成可评审、可编译、可 dry-run、可入库的 Case Spec；它不是执行页，也不自动发起回归。
4. **执行中心是执行类任务的队列与运行视图**：显示待执行 / 排队 / 运行中 / 完成；诊断、回归、探索、评测任务在这里启动和观察。
5. **统一主链**：`Intake（AI 拆解 + 确认点）→ Route（按来源去向）→ Stage Pipeline（按任务类型）→ Human Gate（人工确认）→ Artifact / Asset → Audit`。
6. **编排原则**：产物准出、证据不可变、人工确认留痕、任务可恢复、预算硬约束、禁止自动弱化断言 / 删除用例。

---

## 1. 任务模型

### 1.1 核心对象

| 对象 | 定义 | 关键字段 |
|---|---|---|
| **Task** | 一次业务意图，例如“为 PRD-142 生成用例”“复测 CI #1471”“按 core 集合跑回归” | `id`、`type`、`entry`、`goal`、`project_id`、`app_id`、`env`、`journey`、`priority`、`tags`、`source`、`status`、`current_stage`、`auto_start`、`budget`、`created_by`、`created_at`、`ended_at` |
| **TaskStage** | 任务内的一个阶段实例 | `id`、`task_id`、`key`、`seq`、`name`、`kind`（ai / run / verify / compile / human / control）、`executor`、`status`、`attempt`、`input`、`output`、`error`、`started_at`、`ended_at` |
| **TaskRun** | 某个阶段的一次执行尝试（Agent / Playwright） | `id`、`task_id`、`stage_id`、`engine`、`trigger`、`status`、`attempt`、`manifest_id`、`cost`、`duration_ms`、`evidence_pack_id`、`verdict_id` |
| **RunManifest** | 执行任务启动时钉住的用例清单（用例 ID + 版本） | `id`、`task_id`、`set_id`、`mode`、`commit`、`env`、`entries[]`（`case_id`、`version`、`priority`）、`hash`、`created_at` |
| **HumanTask** | 需要人处理的显式待办 | `id`、`task_id`、`stage_id`、`kind`、`status`、`assignee`、`payload`、`decision`、`comment`、`evidence_hash`、`created_at`、`resolved_at` |
| **Artifact** | 任务产物，版本化、可追溯 | `id`、`task_id`、`kind`、`version`、`uri` / `git_commit`、`hash`、`status`、`created_at` |
| **TaskEvent** | 任务事件与审计记录 | `id`、`task_id`、`type`、`payload`、`actor`、`created_at`、`prev_hash`、`hash` |

`Artifact.kind` 至少包括：

- `scenario_candidates`（拆解卡 / 场景候选）
- `case_spec`（Case Spec 草稿 / 版本）
- `compiled_asset`（Playwright 编译产物，写入用例仓库 Git）
- `run_manifest`（运行清单）
- `evidence_pack`（证据包）
- `verdict`（判定结果）
- `report`（报告）
- `defect_record`（本地缺陷记录）
- `reconcile_report`（对账报告）
- `eval_report`（评测报告）

### 1.2 关系

```text
Task 1 ─── N TaskStage 1 ─── N TaskRun
  │              │
  │              ├── N HumanTask
  │              └── N Artifact
  ├── N Artifact（任务级产物）
  ├── 1 RunManifest（执行类任务）
  └── N TaskEvent（审计 / 事件）
```

### 1.3 Task / Run / Manifest 的边界

- **Task**：用户视角的一件事。可以有多个阶段、多个人工节点、多个产物。
- **Stage**：编排器视角的一步。AI、Compiler、Verifier、Human、Runner 都可以是阶段执行者。
- **Run**：某个阶段真正交给 Runner 的一次尝试。重试产生新的 `attempt`，不新建 Task。
- **RunManifest**：执行类任务在启动时解析“集合当前成员 + 当前版本”的结果；报告、判定、成本都绑定这份清单。**基线 = 被显式标记的某次运行清单**，不冻结集合，也不冻结用例。
- **HumanTask**：不是“提示一下”，而是工作流中的显式等待任务；没有 `resolved` 就不能进入下一阶段。

---

## 2. 任务类型与去向

首批以 PRD v0.6 的五入口为准：**所有入口先 AI 拆解 + 确认点，再按去向分岔**；差别在拆完之后去哪儿，不在要不要 AI。

| 任务类型 | 入口 / 触发 | 创建后初始状态 | 主要去向 | 是否执行 Runner | 产物 |
|---|---|---|---|---|---|
| `generate` 生成任务 | PRD / 验收标准、口述 / 贴文字 | `waiting_human`（草稿已生成，待评审） | 生成工作台：编辑 → 评审 → 编译 → dry-run → 入库 | 仅 dry-run 阶段由用户显式发起 | Case Spec、编译产物、dry-run 证据 |
| `diagnose` 诊断任务 | PR 问题 / 评审意见、CI 流水线失败 | `pending_execution`（有待执行复测）或无待执行项时直接 `succeeded` | 执行中心：待执行 → 手动开始 → 复现/复测 → 报告 → 归因确认 → 缺陷/修用例/入池 | 是，必须显式开始 | 运行清单、证据包、Verdict、归因、缺陷记录 |
| `reconcile` 对账任务 | 用例文档 | `waiting_human`（对账清单待确认） | 映射确认 → 批量去向（已覆盖 / 转空断言草稿 / 入池 / 丢弃） | 否 | 对账报告、场景候选 / 草稿 |
| `explore` 探索任务 | 探索模板 / 冒烟入口 | `pending_execution` | 执行中心：开始 → browser-use 探索 → 独立判定 → 探索报告 → 转回归草稿 | 是，必须显式开始 | 探索轨迹、证据包、Verdict、探索报告 |
| `regression` 回归任务 | 测试集（集合）/ 全量 / 选例 / CLI / 本地定时 | 手动创建为 `pending_execution`；定时/`--start` 可直接 `queued` | 解析集合 → 生成运行清单 → Playwright 执行 → Verifier → 报告 → 人工确认 | 是，按触发方式决定是否自动开始 | 运行清单、证据包、Verdict、报告、成本 |
| `eval` 评测任务 | 种子缺陷基准 / 回放集 | `pending_execution` | 评测执行 → 指标对比 → 人工 review | 是，必须显式开始 | 评测报告、指标对比 |

### 2.1 五入口与任务类型的映射

| 入口 | 任务类型 | 默认新建草稿 | 关键规则 |
|---|---|---|---|
| PRD / 验收标准 | `generate` | 1–3 条 / AC | expected 必须带原文引用；推断组默认入池或空断言 |
| 口述 / 贴文字 | `generate` | 按拆出条数 | 一件事一条；没说出的预期不猜；可生成空断言草稿 |
| PR 问题 / 评审意见 | `diagnose` | 0（默认） | 命中已有用例 → 复测；新点 → 入池；忽略留痕 |
| 用例文档 | `reconcile` | 0（默认） | 旧预期不采纳；勾选「转空断言草稿」才建草稿 |
| CI 流水线失败 | `diagnose` | 0 | 匹配已有用例 → 复现 → 归因；断言过期只出提案，需人工批准 |

> PR / CI 的「复测 / 复现」在创建任务时**只生成待执行项**，不自动执行；用户到执行中心确认后点击「开始执行」。  
> PRD / 口述创建后进入生成工作台，状态是 `waiting_human`，等待编辑与评审，不是执行。

---

## 3. 任务状态机

### 3.1 状态定义

| 状态 | 含义 | 可进入的下一状态 |
|---|---|---|
| `draft` | 任务已创建，正在入口输入 / AI 拆解 / 确认点阶段（可恢复） | `waiting_human`、`pending_execution`、`succeeded`、`cancelled` |
| `pending_execution` | 已确认，等待人工触发执行（诊断 / 回归 / 探索 / 评测） | `queued`、`cancelled` |
| `waiting_human` | 等待人工处理：拆解确认 / 评审 Spec / 对账确认 / 判定确认 / 归因确认 | `running`、`queued`、`succeeded`、`cancelled` |
| `queued` | 已进入调度队列，等待 Runner 资源 | `running`、`cancelled` |
| `running` | 某阶段正在执行（AI / 编译 / Playwright / Verifier） | `waiting_human`、`queued`（重试）、`succeeded`、`failed`、`cancelled` |
| `succeeded` | 任务完成，产物已落库 / 报告已生成 | `archived` |
| `failed` | 不可恢复失败（非重试可解） | 手动重试 / 新 Task |
| `cancelled` | 用户或系统取消 | `archived` |
| `archived` | 归档，只读保留 | — |

`TaskStage.status`：`pending`、`running`、`waiting_human`、`done`、`skipped`、`failed`、`cancelled`。  
`HumanTask.status`：`pending`、`resolved`、`cancelled`、`expired`。

### 3.2 状态迁移

```text
                    ┌──────────────┐
  新建任务 ────────▶│    draft     │  （入口输入 / AI 拆解 / 确认点）
                    └──────┬───────┘
           确认后按类型分岔  │
       ┌───────────────────┼────────────────────┐
       ▼                   ▼                    ▼
 waiting_human      pending_execution        succeeded
（生成/对账）        （诊断/回归/探索/评测）    （无待执行项）
       │                   │
       │ 用户操作 / 确认    │ 显式「开始执行」/ 定时 / CLI --start
       ▼                   ▼
    queued ◀───────────────┘
       │
       ▼
    running ──阶段完成──▶ waiting_human（如有人工节点）──▶ running
       │                         │
       ├──全部阶段完成───────────┴──────────────▶ succeeded
       ├──可重试失败──▶ queued（attempt + 1）
       ├──不可恢复失败──────────────────────────▶ failed
       └──用户取消──────────────────────────────▶ cancelled
```

### 3.3 迁移规则

1. **创建**：进入入口时创建 `Task`，状态 `draft`，记录 `type`、`entry`、`env`、`journey`、`priority`、`source`；关闭弹窗后草稿可恢复。
2. **确认**：完成 AI 拆解与确认点后，按入口去向迁移：
   - `generate` → `waiting_human`，产物为 `case_spec` 草稿，进入生成工作台。
   - `diagnose` 且有复测/复现项 → `pending_execution`，同时创建待执行 `TaskRun` 占位；无待执行项 → `succeeded`。
   - `reconcile` → `waiting_human`，产物为 `reconcile_report`，等待确认去向。
   - `explore` / `eval` → `pending_execution`。
   - `regression` → 手动创建为 `pending_execution`；定时或 CLI `--start` 直接 `queued`。
3. **开始执行**：只有显式动作才能把 `pending_execution` 迁到 `queued`：
   - UI 点击「开始执行」；
   - CLI `traceproof task start <id>`；
   - 本地定时（`auto_start=true`）；
   - 外部 CI 调 CLI 并传 `--start`。
   记录 `started_by`、`trigger`、`started_at` 到事件与审计。
4. **调度**：Scheduler 从 `queued` 取任务，按优先级 / 项目配额 / Runner 容量迁到 `running`。
5. **阶段完成**：编排器推进到下一阶段；若下一阶段是人工节点 → `waiting_human` 并创建 `HumanTask`；全部完成 → `succeeded`。
6. **人工处理**：`HumanTask` resolve 后恢复任务；拒绝则按类型回到上一阶段（例如评审退回修改 → 回到 `waiting_human` 的编辑态，而不是直接失败）。
7. **编辑联动**：Spec 在评审 / 编译 / dry-run 之后被修改 → 下游阶段重置为 `pending`，已生成的下游产物标记 `stale`，任务回到 `waiting_human`；必须重新评审 / 编译 / dry-run。
8. **取消**：任意非终态可取消；运行中的 Run 收到取消信号；已产出的证据与审计保留，不删除。
9. **重试**：仅基础设施 / 瞬时错误自动重试，`attempt + 1`，上限可配；断言失败不自动重试；flaky 走独立重跑策略并打标，不混入 Verdict 枚举。

---

## 4. 按任务类型的阶段编排

### 4.1 `generate` 生成任务（PRD / 口述）

| 顺序 | 阶段 key | 名称 | 执行者 | 输入 | 输出 | 人工节点 / 准出 |
|---|---|---|---|---|---|---|
| 1 | `intake` | 输入解析 + AI 拆解 + 确认点 | AI + Human | 来源原文、项目上下文 | 拆解卡、场景候选、确认点 | `confirm_cards`：采用 / 合并 / 忽略 / 改字 |
| 2 | `explore` | 探索取证 | Agent Runner | 已确认候选、环境、账号 | 探索轨迹、Network / Console、截图 | 可跳过（已有足够证据时） |
| 3 | `pre_review` | AI 预审 | AI | Case Spec 草稿、证据 | 预审建议、评分、风险 | 仅辅助，不替代人工 |
| 4 | `review` | 评审修订 | Human | 草稿、预审建议 | 评审结论、Spec 版本 | `review_spec`：通过 / 退回；空 expected 不可通过 |
| 5 | `compile` | 编译为 Playwright | Compiler | 已评审 Spec | 编译产物写入用例仓库 Git | 与 Spec 同版本、可 diff / 回滚 |
| 6 | `dry_run` | dry-run 校准 | Playwright Runner | 编译产物、数据模板 | 试跑记录、证据、flaky 标记 | 1–2 次通过；失败进入修订 |
| 7 | `commit` | 入库 | Control + Human | dry-run 结果 | active v1、集合引用、基线候选 | 空断言禁止入库；写审计 |

> 生成工作台对应阶段 1–6（+ commit 动作）；任务创建后落在 `waiting_human`，不自动执行 Runner。  
> 任一阶段失败可恢复重跑；已产出的草稿与证据不丢。

### 4.2 `diagnose` 诊断任务（PR / CI）

| 顺序 | 阶段 key | 名称 | 执行者 | 输入 | 输出 | 人工节点 / 准出 |
|---|---|---|---|---|---|---|
| 1 | `intake` | 拆解 + 匹配已有用例 + 确认点 | AI + Human | PR / CI 失败、已有用例 | 拆解点、匹配建议、去向 | `confirm_cards`：复测 / 入池 / 忽略 |
| 2 | `queue_run` | 待执行 | Control | 已确认复测项 | 待执行 Run（每个匹配用例一条） | 用户显式「开始执行」 |
| 3 | `reproduce` | 复现 / 复测 | Playwright / Agent Runner | 钉住的用例版本、环境、数据 | 运行结果、证据包、成本 | 失败 / 通过都进 Verifier |
| 4 | `verify` | 独立判定 | Verifier | Evidence Pack、断言 | Verdict（五态） | 缺证 → `cannot_verify` |
| 5 | `triage` | 有界归因 | Agent Runner（3–5 步） | 现场、证据、日志 / DB | 归因类别 + 补丁建议 + 证据 | 禁止自动弱化 / 删用例 |
| 6 | `human_confirm` | 人工确认 | Human | Verdict、归因、证据 | 确认 / 否决 / 备注 | `confirm_verdict` / `triage`；自用即本人确认 |
| 7 | `close` | 闭环 | Control | 确认结果 | 本地缺陷记录 / 用例修订 / 入池 / flaky 标记 | 缺陷修复后回归验证关闭 |

> PR / CI 创建任务后只到 `queue_run` 的「待执行」，不自动跑；用户到执行中心点「开始执行」才进入 `reproduce`。  
> 一个诊断任务可包含多个匹配用例：建议 **1 Task + N Run**（fan-out），每个 Run 有独立证据包与 Verdict，任务在所有 Run 完成后进入人工确认。

### 4.3 `reconcile` 对账任务（用例文档）

| 顺序 | 阶段 key | 名称 | 执行者 | 输入 | 输出 | 人工节点 / 准出 |
|---|---|---|---|---|---|---|
| 1 | `intake` | 列映射 + 语义匹配 | AI + Human | 用例文档 | 列映射、对账表、状态 | `reconcile_review`：确认映射与批量去向 |
| 2 | `match` | 去重 / 相似匹配 | AI | 存量场景、场景池 | 已覆盖 / 相似 / 新增 / 冲突 / 过期 | — |
| 3 | `apply` | 应用去向 | Control | 确认后的对账表 | 场景池条目 / 空断言草稿 / 丢弃留痕 | 默认 0 草稿；勾选才转草稿 |

### 4.4 `explore` 探索任务

| 顺序 | 阶段 key | 名称 | 执行者 | 输出 | 人工节点 |
|---|---|---|---|---|---|
| 1 | `intake` | 选模板 / 环境 / 预算 | Human + Control | 探索计划 | 用户显式开始 |
| 2 | `explore_run` | browser-use 探索 | Agent Runner | 轨迹、截图、Network、Console | — |
| 3 | `verify` | 独立判定 | Verifier | Verdict、证据包 | — |
| 4 | `report` | 探索报告 | Control | 报告、发现列表 | — |
| 5 | `to_draft` | 转回归草稿 | Human | 回归草稿 | `to_draft`：一键转草稿回 S1 |

### 4.5 `regression` 回归任务

| 顺序 | 阶段 key | 名称 | 执行者 | 输入 | 输出 | 人工节点 / 准出 |
|---|---|---|---|---|---|---|
| 1 | `intake` | 解析集合 + 生成运行清单 | Control | 集合 / 规则 / 选例、环境 | **RunManifest**（用例 ID + 版本） | 清单 hash 固化；报告绑定 |
| 2 | `queue_run` | 排队 / 调度 | Scheduler | 清单、优先级、预算 | 待执行 / 运行中 Run | 显式开始或定时/CLI `--start` |
| 3 | `execute` | Playwright 执行 | Playwright Runner | 编译产物、数据、环境 | 原始结果、证据包、成本 | 并行 / 分片 / 重试策略 |
| 4 | `verify` | 独立判定 | Verifier | Evidence Pack、断言 | Verdict 五态 | 缺证 → `cannot_verify` |
| 5 | `report` | 报告与证据 | Control | Verdict、证据 | 报告、失败列表 | — |
| 6 | `human_confirm` | 人工确认 | Human | 报告、Verdict | 确认 / 否决 / 备注 | `confirm_verdict`；自用即本人确认 |
| 7 | `baseline` | 基线（可选） | Control + Human | 运行清单 | 标记为基线 | 基线 = 被标记的运行清单，不冻结集合 |

> 用例在运行后被修改不会改变已生成的运行清单；要验证新版本需新建运行并生成新清单。  
> 集合只存引用；改集合只改引用，历史运行清单不变。

### 4.6 `eval` 评测任务

| 顺序 | 阶段 key | 名称 | 执行者 | 输出 | 人工节点 |
|---|---|---|---|---|---|
| 1 | `intake` | 选择基准集 / 回放集 | Human + Control | 评测计划 | — |
| 2 | `eval_run` | 评测执行 | Playwright / Agent Runner | 检出率、误报率、成本 | 显式开始 |
| 3 | `metrics` | 指标对比 | Control | 评测报告 | — |
| 4 | `review` | 人工 review | Human | 结论 / 是否升级 | `eval_review` |

---

## 5. 编排器设计

### 5.1 组件职责

| 组件 | 职责 | 不做什么 |
|---|---|---|
| **Task Service** | 创建 / 查询 / 取消任务；维护 Task 状态；接收 UI / CLI 请求 | 不直接跑浏览器、不直接调模型 |
| **Orchestrator / Planner** | 按任务类型生成阶段 DAG；创建 HumanTask；推进状态；处理拒绝 / 重试 / 取消 | 不承载具体执行逻辑 |
| **Scheduler** | 队列、优先级、并发配额、资源池（Agent / Playwright）、超时与重试调度 | 不判 Verdict |
| **Executors** | Agent Runner、Playwright Runner、Compiler、Verifier、Eval Runner | 不写业务表、不绕过 Evidence Gateway |
| **Human Task Service** | 人工待办创建、查询、resolve、留痕；提醒（可选） | 不自动代替人确认 |
| **Artifact / Evidence Service** | 产物版本、Git 写入、证据包、报告、运行清单、基线 | 不篡改已落库版本 |
| **Event / Audit** | 任务事件、Outbox、审计 hash 链、本地导出 | 不丢事件、不覆盖历史 |

### 5.2 存储与恢复

- 任务与阶段状态：本地 SQLite 任务表（WAL）；可选 PostgreSQL。
- 事件：本地事件表 / Outbox；规模化可选 NATS / Kafka。
- 产物：本地文件 / S3（内容寻址、只读）；Case Spec 与编译产物写入 Git 用例仓库。
- 恢复：任务状态 + 阶段 checkpoint 持久化；进程重启后从最后未完成阶段恢复；人工节点保持 `waiting_human`。
- 幂等：`stage_key + attempt` 唯一；`POST /tasks` 支持 `Idempotency-Key`；重复事件按 event id 去重。

### 5.3 调度规则

| 维度 | 规则 |
|---|---|
| 优先级 | P0 > P1 > P2；同优先级 FIFO；人工 resolve 后恢复的任务可提权 |
| 并发 | 一 Agent 一 Browser；Playwright 按 worker 池分片；项目级并发上限；队列背压 |
| 预算 | 任务级 / 阶段级：步数、墙钟、金额；触顶即中止并标 `blocked / budget_exceeded`，不自动重试 |
| 重试 | 仅基础设施 / 瞬时错误自动重试；断言失败不自动重试；flaky 独立重跑并打标 |
| 超时 | 阶段墙钟超时 → 阶段 `failed` / 任务 `failed` 或可重试；人工等待默认不超时，可配置提醒 |
| 取消 | 取消 Task → 取消运行中 Run + 取消未处理 HumanTask；保留已产出产物与审计 |
| 运行清单 | 回归 / 探索 / 诊断复现启动时生成并固化；报告、Verdict、成本绑定 manifest |

### 5.4 触发矩阵

| 触发方式 | 创建后行为 | 是否自动执行 | 备注 |
|---|---|---|---|
| UI 手动新建 | `draft` → 确认后 `waiting_human` / `pending_execution` | 否 | 默认；诊断/回归需显式「开始执行」 |
| UI「开始执行」 | `pending_execution` → `queued` | 是（显式） | 记录 actor / trigger |
| CLI `traceproof task create` | `draft` → 确认后 `pending_execution` | 否 | 默认不自动跑 |
| CLI `traceproof task create --start` | 确认后直接 `queued` | 是（显式） | 外部 CI 常用 |
| 本地定时 | 创建并 `auto_start=true` | 是（定时） | 首次启用建议人工确认；可配置为待执行 |
| 外部 CI 调 CLI | 等同 CLI `--start` | 是（显式） | 外部 CI 只调 CLI，不直连内部服务 |
| 失败自动重试 | 新 `attempt` | 仅瞬时错误 | 断言失败不自动重试 |

### 5.5 最小 API / CLI 契约

```http
POST /tasks
  { type, entry, project_id, app_id, env, journey, priority, tags, source, auto_start? }
  -> 201 { task_id, status, stages[], artifacts[] }

GET /tasks/{id}
  -> { task, stages[], runs[], human_tasks[], artifacts[], events[] }

POST /tasks/{id}/start
  -> 202 { task_id, status: "queued" }

POST /tasks/{id}/cancel
  -> 202 { task_id, status: "cancelled" }

POST /tasks/{id}/stages/{stage}/retry
  -> 202 { stage_id, attempt }

POST /human-tasks/{id}/resolve
  { decision, comment }
  -> 200 { human_task_id, task_status }
```

```bash
# 创建诊断任务：默认待执行，不自动跑
traceproof task create --type diagnose --entry ci --source "CI #1471" --env staging

# 显式开始
traceproof task start TASK-261225-013

# 创建并立即开始（外部 CI 场景）
traceproof task create --type regression --set core --env staging --start

# 查看任务
traceproof task get TASK-261225-013
```

### 5.6 事件与审计

核心事件：

`task.created`、`task.intake.updated`、`task.confirmed`、`task.start_requested`、`task.queued`、`stage.started`、`stage.completed`、`stage.failed`、`stage.waiting_human`、`human.requested`、`human.resolved`、`run.manifest.created`、`run.started`、`run.completed`、`verdict.computed`、`artifact.produced`、`task.succeeded`、`task.failed`、`task.cancelled`。

审计记录至少包含：`actor`、`action`、`resource`、`before/after`、`evidence_hash`、`timestamp`、`prev_hash`、`hash`；append-only，不可覆盖。

---

## 6. 人工节点与准出规则

| HumanTask kind | 触发时机 | 可选项 | 未处理的影响 | 处理后的效果 |
|---|---|---|---|---|
| `confirm_cards` | 入口 AI 拆解后 | 采用 / 合并 / 忽略 / 改字 / 整批采用 | 任务停在 `draft` | 进入对应去向（草稿 / 待执行 / 对账） |
| `review_spec` | 生成工作台草稿就绪 | 通过 / 退回 / 编辑 | 不能编译 | 通过后才能编译；退回回到编辑态 |
| `confirm_verdict` | Verifier 输出 Verdict | 确认 / 否决 / 备注 | 判定未最终确认 | 写入确认记录与审计 |
| `triage` | 诊断 / 失败归因 | 产品缺陷 / 数据 / 环境 / flaky / 脚本 / 误判 | 不能闭环 | 进入缺陷记录或修用例 |
| `assertion_diff` | 断言变更 / 修复提案 | 确认 / 驳回 | 不能改断言 | 变更入 Spec 新版本；禁止自动弱化 |
| `reconcile_review` | 对账表生成 | 确认映射 / 改批量去向 | 不能应用 | 写入场景池 / 转草稿 / 丢弃留痕 |
| `to_draft` | 探索 / 诊断产生新候选 | 转草稿 / 入池 / 忽略 | 候选留在池中 | 生成空断言草稿或入池 |
| `eval_review` | 评测完成 | 接受 / 重跑 / 不升级 | 评测不生效 | 记录结论，决定是否升级模型 / 模板 / 工具 |

**产物准出（自用场景，不设签字门禁）**：

- 生成任务：拆解卡确认 → Spec 评审通过 → 断言 expected 非空且带来源 → 编译产物入 Git → dry-run 通过 → 入库；空断言草稿不能入库。
- 诊断任务：Run 完成 → 证据包完整 → Verdict 产出 → 归因人工确认 → 缺陷记录 / 用例修订 / flaky 标记闭环。
- 回归任务：运行清单固化 → 所有用例有 Verdict → 报告生成 → 人工确认（按需）→ 基线标记（可选）。
- 对账任务：列映射确认 → 对账表逐行有去向 → 默认 0 草稿 → 汇总数字可追溯。

---

## 7. 与页面 / 原型的映射

| 页面 / 入口 | 编排语义 | 对应 Task 状态 | 原型当前实现 |
|---|---|---|---|
| 新建任务（弹窗 / 入口区） | Task Intake：目标、上下文、来源、AI 拆解、确认点 | `draft` | 当前为 4 步向导（任务信息 → 来源 → 核对拆解 → 确认创建）；目标 v0.6 为五入口独立面板，共用 AI 拆解 + 确认点 |
| 生成工作台 | 默认显示生成任务记录（含生成中），点击记录进入 `generate` 任务 workspace：编辑、评审、编译、dry-run、入库 | `running`（生成中）→ `waiting_human` → `running` → `waiting_human` → `succeeded` | 已实现任务列表 + 详情两级视图、生成中记录（AI 生成中 banner 与按钮禁用）、Spec 编辑、评审、编译、dry-run、入库；不自动执行 |
| 执行中心 | `diagnose` / `regression` / `explore` / `eval` 的队列与运行视图 | `pending_execution` / `queued` / `running` / `succeeded` | 已实现待执行行 + 「开始执行」；诊断任务不再自动跑 |
| 报告与证据 | Verdict、证据、人工确认 | `waiting_human`（`confirm_verdict`） | 已有确认 / 否决 / 备注 |
| 用例库与编辑器 | 产物资产管理：用例版本、集合、运行清单、基线 | `succeeded` 后长期资产 | 已有测试集树、用例详情、版本 / 追踪 |
| 评测与设置 | `eval` 任务、基准集、回放集、模型版本 | `pending_execution` → `running` → `waiting_human` | 已有评测页面（演示） |

### 7.1 对当前原型的落地建议

1. **新建任务入口按 v0.6 拆成五入口独立面板**（PRD 解析 / 口述拆解 / PR 线索 / 用例文档对账 / CI 失败诊断），共用 AI 拆解卡 + 确认点组件；不要继续用“一个向导走五入口”的共享向导，因为五个入口的输入形态、确认点、去向不同。
2. **进入入口即创建 `draft` Task**，而不是等到最后确认才生成 Task ID；这样中途关闭可恢复、审计链完整。
3. **确认页明确状态文案**：
   - 生成类：「创建后进入生成工作台，不自动执行」；
   - 诊断类：「创建待执行任务，需手动开始执行」；
   - 对账类：「创建对账任务，等待确认去向」。
4. **执行中心增加任务类型筛选**（生成 / 诊断 / 回归 / 探索 / 评测），并显示 `Task ID` 与 `Run ID` 的从属关系；待执行行保留「开始执行」。
5. **生成工作台顶部显示任务阶段条与状态**（与 §4.1 对齐），编辑保存后重置下游阶段；空断言显示「待补充 expected」。

---

## 8. 典型时序

### 8.1 生成任务（PRD）

```text
用户新建任务 → 选择 PRD 入口 → 输入 PRD → AI 拆解 + 确认点 → 确认
  Task: draft → waiting_human（草稿 TC-0152 就绪）
  生成工作台：编辑 Spec → 保存草稿 → 通过评审 → 编译（写 Git）→ dry-run → 入库
  Task: waiting_human → running（编译/dry-run）→ waiting_human（评审/确认）→ succeeded
  产物：case_spec / compiled_asset / evidence_pack（dry-run）/ 审计
```

### 8.2 诊断任务（CI 失败）

```text
用户新建任务 → 选择 CI 失败入口 → 输入失败记录 → AI 拆解 + 确认点 → 确认
  Task: draft → pending_execution
  执行中心：出现待执行行（0 / 1，开始执行按钮）
  用户点击「开始执行」
  Task: pending_execution → queued → running
  Playwright 复现 → Evidence Pack → Verifier → Verdict → 报告
  Task: running → waiting_human（归因 / 判定确认）
  用户确认归因 → 记本地缺陷 / 修订用例 / 标 flaky
  Task: waiting_human → succeeded
```

### 8.3 回归任务（测试集）

```text
用户选择集合 core → 运行 / 定时 / CLI --start
  Task: queued → running
  intake：解析集合当前成员 + 当前版本 → RunManifest（TC-xxxx@vN）
  Playwright 执行 → 证据 → Verifier → 报告
  Task: running → waiting_human（判定确认）→ succeeded
  可选：标记本次 RunManifest 为基线
```

---

## 9. 异常与边界

| 场景 | 编排行为 |
|---|---|
| 创建后用户不操作 | 生成任务停在 `waiting_human`；诊断/回归停在 `pending_execution`；不自动跑、不扣 Runner 资源 |
| 空断言草稿 | 允许生成、允许保存与编辑；评审 / 编译 / dry-run / 入库均阻断，必须补 expected 与来源 |
| 编辑已评审 / 编译 / dry-run 的 Spec | 下游阶段重置为 `pending`，产物标记 `stale`，任务回到 `waiting_human`；需重新评审 / 编译 / dry-run |
| 诊断任务无复测项（全部入池 / 忽略） | 任务直接 `succeeded`，产物为入池 / 忽略记录，不创建待执行 Run |
| 一个诊断任务命中多个用例 | 1 Task + N Run（fan-out）；每个 Run 独立证据包 / Verdict；全部完成后再人工确认 |
| 运行中用例被修改 | 已生成的 RunManifest 不变（钉住旧版本）；新版本需新运行 / 新清单 |
| 证据缺失 | Verifier 输出 `cannot_verify`，不得 pass；任务进入人工确认或补证 |
| Runner 超时 / 崩溃 | 阶段 `failed`；仅基础设施类自动重试（`attempt + 1`），超限后任务 `failed`；已采集证据保留 |
| 人工拒绝 | 回到上一阶段 / 编辑态；不自动降级断言、不自动删用例、不自动改 expected |
| 用户取消 | 取消运行中 Run 与未处理 HumanTask；产物与审计保留；任务 `cancelled` |
| 本地进程重启 | 从持久化 TaskStage 恢复；运行中 Run 按 checkpoint 恢复或标记失败重试；`waiting_human` 保持不变 |

---

## 10. 分阶段落地

| 阶段 | 范围 | 验收 |
|---|---|---|
| **Phase 0（P0）** | `Task` / `TaskStage` / `TaskRun` / `HumanTask` / `Artifact` 模型；入口创建 `draft` Task；确认后分岔；`pending_execution` 与显式开始；生成工作台阶段（评审 / 编译 / dry-run / 入库）；编辑重置下游；审计与事件 | 新建任务不自动执行；诊断任务显示待执行；生成工作台可编辑并完成准入；空断言不能入库 |
| **Phase 1（P1）** | Scheduler 队列 / 优先级 / 并发 / 重试 / 超时 / 预算；CLI；本地定时；RunManifest / 基线；人工待办提醒；诊断 fan-out；任务列表 / 筛选 | 手动 / CLI / 定时 / 外部 CI 均可触发；运行清单可复现；失败可归因闭环 |
| **Phase 2（P2）** | 多项目队列与限流；评测任务；依赖图 / 并行阶段；事件总线规模化；任务模板 | 多项目并发可控；评测任务可对比；编排可扩展 |

---

## 11. 待确认问题

1. **任务列表 / 任务中心是否独立页面**，还是在执行中心加 tab、项目总览聚合即可？
2. **进入入口即创建 `draft` Task** 是否接受？（推荐接受：可恢复、可审计、任务 ID 从入口开始贯穿）
3. **诊断任务多命中**：1 Task + N Run 的 fan-out 是否符合预期？还是每个命中用例一个独立 Task？
4. **本地定时回归**默认自动开始，还是也先进入待执行等待确认？推荐定时任务 `auto_start=true`，首次启用需确认。
5. **人工节点超时与提醒**：默认不超时，是否需要 24h 未处理提醒？
6. **取消 / 重跑语义**：阶段重试创建新 attempt；跨类型重跑创建新 Task，是否接受？
7. **生成任务入口**：是否按 v0.6 拆成五入口独立面板，并统一复用 AI 拆解卡 + 确认点组件？

---

## 12. 实施状态（2026-12-25）

- 原型 `docs/prototype/index.html` 已按本方案 P0 落地（原型阶段实施记录已并入原型 v0.6）；工程执行计划见 [project-execution-plan.md](./project-execution-plan.md)。
- 已实现：Task / TaskStage / TaskRun / HumanTask / Artifact 内存模型；入口创建 `draft` Task；五入口独立面板；确认后分岔；生成工作台任务绑定与空断言四道阻断；诊断 1 Task + N Run；待执行显式开始；回归 RunManifest；对账确认；探索 / 评测任务化；执行中心筛选；最近任务；任务事件与审计。
- 原型阶段的简化：Task / Run / Manifest 存于内存，草稿恢复仅限会话内；调度器、真实 Runner、CLI、本地定时、外部 CI 与持久化按 §10 Phase 1 / Phase 2 与工程化交接后续实施。
- 默认决策 D1–D8 已按本方案执行：不新增一级任务中心页面；诊断采用 1 Task + N Run；五入口拆为独立面板并复用拆解卡 / 确认点。
