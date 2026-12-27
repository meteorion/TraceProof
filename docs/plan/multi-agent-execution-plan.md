# TraceProof 多智能体并行开发执行计划

> 制定日期：2026-12-26
> 唯一验收真源：`docs/plan/project-execution-plan.md`（里程碑、G 编号、门禁、WBS 验收标准均不修改；本文件只做并行编排）
> 架构参考：`docs/design/architecture.md`（含任务编排附录 E）、`docs/reports/spike-g0-6-report.md`

## 0. 结论摘要

- **当前基线（2026-12-27，T6-6 收口）**：MS0–MS6 全部实现并已提交；最终发布 commit 带本地 tag **`v0.1.0`**（带偏差发布，demo/本地单用户范围）。最终 HEAD 复验：`ruff check`/`format --check` 通过（224 files）、unit+contract+golden **1259 passed**、integration **148 passed**、V8 定向 **84 passed**（0 skipped）、contracts export check 13 项、web `typecheck`/`build` 通过、`e2e_smoke.py` PASS（`version=0.1.0`、8 路由）、`audit verify` 213/96 OK；`doctor` 带 `AI_DASHSCOPE_API_KEY` 时 7/7（独立校验 shell 未带该变量时 model 项 FAIL）。G0/G1/G2/G3/G4/G5 门禁已勾；G6 第 2/4/5 项已勾，第 1/3 项因新机冷启动未实测保留未勾。
- **剩余工作量**：Phase 0 收口已完成并打带偏差 tag；剩余进入 Phase 1（真实新机/容器/CI 基线、真实环境接入、模型生成质量、缺陷注入与运维韧性），按 [v0.1.0 复盘与 Phase 1 排期](../release/v0.1.0.md#retrospective) §5–§6 的 M0（发布收口已执行）/M1–M4 排期推进。
- **并行策略**：
  1. 每个里程碑先做一次短前置（`T*-P0`：迁移、依赖、路由骨架、接口契约冻结、fixture、CLI 桩），把所有共享文件一次性定型，消灭多智能体写冲突；
  2. 里程碑内按“文件所有权互不重叠”的 lane 并发执行，同一消息并发派发；
  3. 里程碑门禁保持串行：合并 → 集中 review → 跑门禁命令/演练 → 提交 → 才进入下一里程碑；
  4. 前端按“接口契约 + mock 先行”，在后端落地后一次联调，不阻塞前端 lane。
- **预计墙钟**：理想并行且无外部等待时约 **4.5–6 周**（含缓冲约 **5–7 周**），较原 2 人 11–12 周显著压缩；真实模型 key、试点应用访问、人工确认等外部等待不可压缩。粗估，不是承诺，以门禁证据为准。
- **启动前阻塞/待确认**：
  1. `doctor model`：已配置 `https://tokens.store/v1` / `deepseek-v4.1-flash`（密钥变量 `AI_DASHSCOPE_API_KEY`，不落文件），`traceproof doctor` 实测 7 通过 / 0 警告 / 0 失败；**原模型 key 阻塞已解除**（提交 `0e913ca`）；
  2. 报告页“确认判定后任务仍停留 `human_confirm/waiting_human`”为已知 UX 限制，是否在 MS2 收尾联动 `resolve human_task` 需确认（默认不在收尾顺手改，记录待决）；
  3. MS6 试点目标应用与账号信息需在 MS5 门禁前确认，否则按计划降级 demo 试点并记录。

---

## 1. 并发角色与硬约束

| 角色 | 职责 | 建议档位 |
|---|---|---|
| Integrator（主代理/lead） | 共享文件唯一写者、派发、合并、集中 review、门禁验证、提交、最终答复 | high |
| Backend 实现代理 | 各 G 任务后端服务/路由/测试，独占文件 | high |
| Runner 实现代理 | `traceproof_runner/`、browser-use adapter、Docker 沙箱 | high |
| Frontend 实现代理 | 各页面 + 独立 api/style 文件，mock-first | high |
| Quality/Test 代理 | 黄金集、种子缺陷基准、验收脚本/契约测试 | high（数据整理可 low） |
| Docs/Infra 代理 | 打包、运维/升级文档、发布文档 | high（格式化/整理可 low） |

- 并发上限：同一波次 **≤ 6 个执行子代理**（系统上限 8，给 Integrator 和 review 留余量）。
- 路由（现行规则，2026-12-27 更新）：派发**默认不写** `provider`/`model`/`reasoning_effort`，继承当前模型与推理档位；仅在允许列表内确需切换模型时成对写 `provider` + `model`（可附 `reasoning_effort`：实现/审查/设计 high、协调/检索/文档 low、max 仅硬算法/疑难缺陷）。早期 `ling-tuo` + `deepseek-v4.1-flash` 写法作为历史记录保留。
- **禁止 `wait_agent` 阻塞等待**：全部 lane 在同一条消息内并发派发后结束回合，完成通知作为新回合到来。
- 子代理 brief 必须自包含（目标、当前基线、独占文件、只读文件、契约、验收命令、禁止事项、路由说明），参考 `~/.dsh/templates/subagent-brief.md` 骨架；默认继承模型，不写路由字段。
- **门禁不可跳**：每个里程碑的全部门禁项必须当场演示或贴出命令输出，全部通过才开下一里程碑；本计划不改任何验收标准。
- **审计与提交**：默认由 Integrator 集中提交（同目录执行时子代理不执行 `git commit`）；如需审计链，可按 lane 使用独立分支/worktree，但共享文件仍归 Integrator。
- **修复循环上限 1 轮**：同一 review 意见两轮不收敛即停下报告卡点，不空转。

---

## 2. 共享文件与冲突治理

### 2.1 唯一所有者

| 共享文件/目录 | 唯一所有者 | 规则 |
|---|---|---|
| `backend/traceproof/db/models.py`、`backend/migrations/versions/*` | Integrator | 每个里程碑仅一次迁移，由 `T*-P0` 完成；lane 不写迁移、不改 models |
| `backend/traceproof/api/app.py`、`api/errors.py` | Integrator | `T*-P0` 一次性注册新 router；lane 只写各自 route 文件 |
| `backend/traceproof/config.py`、`config.toml` | Integrator | 所需配置键在 `T*-P0` 预置 |
| `backend/pyproject.toml`、`backend/uv.lock` | Integrator | 依赖在 `T*-P0` 一次性添加/锁定；lane 只提需求 |
| `backend/traceproof/cli.py` | Integrator | 新 CLI 命令在 `T*-P0` 建桩并挂接服务函数 |
| `backend/traceproof/orchestrator/*` | 各里程碑指定单 owner（见任务卡） | 其余 lane 只读；跨模块调用走服务接口 |
| `web/src/api/client.ts`、`web/src/router/routes.ts`、`web/src/index.css` | Integrator | 页面样式由各页面 TSX 直接 `import '../styles/xxx.css'`，不改 `index.css`；已有路由对应页面已存在，不改 `routes.ts` |
| `web/src/pages/<页面>.tsx` + 对应 `web/src/api/<domain>.ts` + `web/src/styles/<domain>.css` | 单个前端 lane | 一个页面只归一个 lane；两个前端 lane 不共享这些文件 |
| `docs/plan/multi-agent-execution-plan.md`（本文件） | Integrator | 任务状态/决策由 Integrator 更新 |

### 2.2 测试与运行隔离（避免并发互相干扰）

- 所有测试使用 `tmp_path`/临时 SQLite 文件/临时 evidence 目录，**禁止写 `backend/data/traceproof.db`**。
- 不启动/占用默认端口 8765、5173、8790；集成测试自带的 demo SUT fixture 若使用固定端口，则只允许 Integrator 串行运行 `make test-int`，各 lane 只跑定向单测/契约测试。
- 所有验证使用 `uv run --directory backend --group runner pytest ...`（需要 runner 组时）。
- Web lane 完成后跑 `pnpm --dir web typecheck`；`pnpm --dir web build` 由 Integrator 串行执行（避免 `web/dist` 竞争）。
- lane 交付必须包含：改动文件清单、定向测试命令与输出、已知限制/未完成项；不提交 git。

### 2.3 合并与审查节奏

1. 波次内 lane 各自交付；
2. Integrator 按依赖顺序合并/整合（同目录情况下检查 diff 并保留改动）；
3. 每波次一次集中 review（只覆盖 diff 关键点 + 验收标准，不重读全仓）；
4. Integrator 串行跑 `make check` + 相关集成/门禁测试，失败由对应 lane 修复（最多 1 轮），仍不收敛则停下报告；
5. 门禁全部有证据后提交并进入下一里程碑。

---

## 3. 波次总览

```text
Wave 0  MS2 收尾（串行）
  T0-1 全量验证 + 提交，固化基线
        │
        ▼
MS3 可生成（门禁：V2/V3/V4 + 预算 + 黄金集指标）
  3.0 Prep（串行）：T3-P0 迁移/依赖/路由骨架/契约冻结/fixtures/CLI 桩
  3.1 并行：T3-1 G3-1 │ T3-2 G3-2后端 │ T3-3 G3-5 │ T3-4 G3-2前端 │ T3-5 G3-8数据与评估器
  3.2 并行：T3-6 G3-3 │ T3-7 G3-4 │ T3-8 G3-6 │ T3-9 G3-7前端
  3.3 串行：T3-10 集成 + 预算 blocked 接线 + V2/V3/V4 + 黄金集标定（T3-5 续）→ MS3 门禁
        │
        ▼
MS4 管得住（门禁：V5/V6/V7）
  4.0 Prep：T4-P0 迁移/MS4 路由骨架/契约冻结/CLI 桩
  4.1 并行：T4-1 G4-1 │ T4-2 G4-2 │ T4-3 G4-6a │ T4-4 G4-5a │ T4-5 G4-6b
  4.2 并行：T4-6 G4-3 │ T4-7 G4-4 │ T4-8 G4-5b
  4.3 串行：T4-9 联调 + V5/V6/V7 + 运行清单留存统计 → MS4 门禁
        │
        ▼
MS5 护栏与评测（门禁：V8/V9 + 证据保留）
  5.0 Prep：T5-P0 迁移/评测路由骨架/契约/fixture/Makefile bench/CLI 桩/沙箱配置
  5.1 并行：T5-1 G5-1沙箱 │ T5-2 G5-2版本锁定与契约 │ T5-3 G5-0证据保留 │ T5-4 G5-4评测页UI
  5.2 串行：T5-5 G5-3种子缺陷基准
  5.3 串行：T5-6 联调 + V8/V9 + 真实环境开关默认关检查 → MS5 门禁
        │
        ▼
MS6 试点与发布（门禁：DoD + 两条旅程×3 次一致 + 新机 30 分钟 + v0.1.0）
  6.1 并行：T6-1 G6-1试点接入 │ T6-2 G6-3打包运维
  6.2 串行：T6-3 G6-2试点运行与缺陷修复（按缺陷动态派生 fix 子代理）
  6.3 并行：T6-4 G6-4文档与发布 │ T6-5 G6-5复盘
  6.4 串行：T6-6 最终门禁验收 + tag v0.1.0
```

---

## 4. 任务卡

> 以下每张任务卡均以 `docs/plan/project-execution-plan.md` 对应 G 条目的验收标准为准；此处只补充并行拆分、文件所有权、依赖与命令。时间均为粗估。

### Wave 0 — MS2 收尾（串行）

#### T0-1 MS2 全量验证与提交
- **owner/档位**：Integrator / high
- **目标**：在干净验证下固化 MS2（G2-1~G2-5，含 G2-4 报告页），形成后续并行基线 commit。
- **动作**：
  1. `git status` 检查；确认临时进程未占用 8765/8790；
  2. 串行执行 `make check`、`make test-int`；记录 G2-4 报告页冒烟结论与 MS2 V1 三场景测试结果；
  3. 不夹带生成数据（`data/`、`backend/data/` 应被 gitignore）；
  4. 提交（建议消息：`feat: MS2 可信判定 G2-1~G2-5 + G2-4 report page`），记录基线 commit hash 到本计划。
- **验收**：`git status` clean；`make check` 全通过；`make test-int` 通过；提交包含 G2-1~G2-5 与 G2-4。
- **粗估**：0.5–1 天。

#### T0-2 已知限制登记（不阻塞）
- **owner/档位**：Integrator / low
- **内容**：记录“报告页确认/否决/改判只追加审计，不自动 resolve `human_task`；任务停留 `human_confirm/waiting_human`”；默认不在 T0-1 顺手改。若产品确认需要联动，再单开 0.5 天小任务（Web 在确认成功后调用 `POST /api/human-tasks/{id}/resolve` 并处理重复审计语义）。

---

### MS3 可生成 — Wave 3.0 公共前置（串行）

#### T3-P0 MS3 公共前置：schema、依赖、路由骨架、契约冻结、fixture、CLI 桩
- **owner/档位**：Integrator / high
- **依赖**：T0-1
- **工作内容**：
  1. **迁移 0003_ms3**（唯一 revision）：按 `docs/design/architecture.md` §4.3 与 MS3 WBS 落表：`project`、`application`、`environment`、`credential_ref`、`source`、候选/确认点持久化、CaseSpec 草稿/评审/版本/stale 状态、模型调用记账表（如 `model_usage`，供 G3-1 预算与记账）；同步 `db/models.py`；验证新库 `upgrade head` 与已有库升级。
  2. **依赖与配置**：`backend/pyproject.toml` + `uv.lock` 添加 `openai`、`keyring`；按 `docs/reports/spike-g0-6-report.md` 已验证版本**精确 pin** `browser-use`（并记录版本）；`config.toml`/`config.py` 预置 gateway（provider/base_url/model/超时/预算上限：单任务 $1、每日 $10）、keychain/secret 配置键。
  3. **路由骨架**：新建并注册到 `api/app.py`：
     - `api/project_routes.py`（G3-2：projects/apps/envs/health/sources）
     - `api/decompose_routes.py`（G3-3：candidates/confirm）
     - `api/spec_routes.py`（G3-4：spec/review）
     - `api/compile_routes.py`（G3-6：compile/dry-run/commit）
     - `api/internal_routes.py`（G3-1：`POST /internal/model`，如需）
     统一复用 `api/errors.py` 的错误信封。
  4. **接口与契约冻结**：产出 `docs/contracts/ms3-api-contract.md`：每个端点的请求/响应 JSON、状态码、错误信封；候选卡、确认动作、CaseSpec 草稿、评审动作、编译/dry-run/commit 的 Pydantic schema；`ModelGateway.complete(task_id, schema, messages, budget)` 接口及异常（如 `BudgetExceeded`）；**fake gateway fixture**（`backend/tests/fixtures/fake_gateway.py`）与样本 PRD/候选/草稿 fixture，供并行 lane 使用；前端 mock 数据结构约定。
  5. **前端骨架**：确认 `SourcesPage.tsx`、`WorkbenchPage.tsx` 路由已存在；约定前端 lane 各自创建 `web/src/api/projects.ts`、`web/src/api/generation.ts` 和页面级 CSS，从页面 TSX 直接 import CSS。
  6. **CLI/Makefile 桩**：`cli.py` 增加 `traceproof task create --type generate` 所需参数校验/命令接线（或先建桩）；Makefile 增加 `eval-golden` 目标占位。
  7. **fixtures**：统一测试临时 DB/evidence dir 的 fixture；不写共享 `data/`。
- **独占可写文件**：`backend/traceproof/db/models.py`、`backend/migrations/versions/0003_ms3_*.py`、`backend/pyproject.toml`、`backend/uv.lock`、`backend/traceproof/api/app.py`、上述新建路由文件、`backend/traceproof/config.py`、`config.toml`、`backend/traceproof/cli.py`、`backend/tests/fixtures/*`、`docs/contracts/ms3-api-contract.md`、`web/src/api/client.ts`（仅必要时）、`web/src/router/routes.ts`（仅必要时）、`Makefile`。
- **验收**：`make check` 通过；`alembic` 升级 head 通过；契约文档与 fixture 齐全；提交或作为可合并基线留给下一波。
- **粗估**：1 天。

---

### MS3 — Wave 3.1（并行 5 lane）

#### T3-1 G3-1 ModelGateway
- **owner/档位**：Backend / high
- **依赖**：T3-P0；密钥提供方接口由 T3-2 提供（先按 `ModelGateway` 注入抽象/测试 fake，合并后接 keyring）
- **独占可写文件**：`backend/traceproof/gateway/*`；`backend/traceproof/api/internal_routes.py`（如尚未由 prep 写入则只读骨架/按其约定实现）；`backend/tests/unit/test_gateway*.py`；`backend/tests/contract/test_model_gateway*.py`
- **必须实现**：OpenAI 兼容提供方（`openai` SDK）；结构化输出 + Pydantic 校验 + 最多 2 次修复重试；记录 token/费用/延迟/模型版本到记账表；预算硬上限（单任务 $1、每日 $10），触顶抛 `BudgetExceeded` 且不自动重试；原始 prompt 可选留存、密钥不落日志；`/internal/model` 若实现需最小 token 校验；默认不配置真实 key 时测试用 fake provider。
- **验收**：定向单测（重试/校验/预算/脱敏/记账）全过；契约测试通过；真实 provider 验证在配置 key 后补做（见风险）。
- **粗估**：1.5–2 天。

#### T3-2 G3-2 后端：项目/应用/环境 + 密钥保险箱 + PRD 接入与锚点
- **owner/档位**：Backend / high
- **依赖**：T3-P0
- **独占可写文件**：`backend/traceproof/core/projects.py`、`backend/traceproof/core/secrets.py`、`backend/traceproof/generation/sources.py`、`backend/traceproof/api/project_routes.py`、`backend/tests/unit/test_projects*.py`、`backend/tests/unit/test_secrets*.py`、`backend/tests/unit/test_sources*.py`、相关集成测试
- **必须实现**：project/application/environment CRUD + 健康检查（`POST /api/environments/{id}/health`）；密钥入 OS keychain（`keyring`），API 只写不读回、日志脱敏，提供 `get_secret` 接口给 gateway/工具层；PRD 粘贴/上传，解析章节/行号/原句锚点并持久化到 `source`；数据源配置最小版后端。
- **验收**：定向单测/集成测试通过；`make check` 定向文件通过；密钥不出现在响应/日志（测试断言）；API 与 `docs/contracts/ms3-api-contract.md` 一致。
- **粗估**：2 天。

#### T3-3 G3-5 browser-use Adapter（探索取证薄版）
- **owner/档位**：Runner / high
- **依赖**：T3-P0
- **独占可写文件**：`backend/traceproof/runners/explorer.py`（或 `browser_use_adapter.py`）、`backend/tests/contract/test_browser_use_adapter.py`、`backend/tests/unit/test_explorer*.py`
- **必须实现**：精确锁版本（使用 T3-P0 pin）；Adapter 接口（探索计划、步数/时间预算、域名白名单）；输出步骤/截图/Network/Console 证据；发现回流候选池（L3，仅候选）；失败可跳过；不直接写库/不绕过 ModelGateway 策略。
- **验收**：契约测试通过（browser-use/LLM 边界用 mock）；定向单测通过；真实冒烟留到模型 key 配置后由 Integrator 补录证据。
- **粗估**：2 天。

#### T3-4 G3-2 前端：数据源配置页最小版
- **owner/档位**：Frontend / high
- **依赖**：T3-P0 契约冻结（可 mock 先行）；最终联调在 Wave 3.3
- **独占可写文件**：`web/src/pages/SourcesPage.tsx`、`web/src/api/projects.ts`、`web/src/styles/sources.css`
- **必须实现**：项目/应用/环境列表与表单、密钥只写输入、健康检查按钮与状态；不改 `client.ts`/`routes.ts`/`index.css`；API 类型对齐 `docs/contracts/ms3-api-contract.md`。
- **验收**：`pnpm --dir web typecheck` 通过；mock 状态下无阻塞；联调后端后功能可用。
- **粗估**：1–1.5 天。

#### T3-5 G3-8 黄金集与标定评估器（数据 + 评估逻辑；真实标定在 Wave 3.3 续）
- **owner/档位**：Quality/Test / high
- **依赖**：T3-P0；真实运行依赖 T3-1/T3-2/T3-6 与模型 key
- **独占可写文件**：`examples/golden/*`（10–20 条 AC 黄金集）、`backend/traceproof/generation/golden_eval.py`、`backend/tests/golden/*`、`docs/reports/g3-8-golden-report.md`
- **必须实现**：黄金集含 AC 原文、引用锚点、预期候选覆盖、是否无依据 expected 标记；指标计算器：引用准确率、候选采纳率、空断言拦截率、无依据 expected 泄漏数；用合成 fixture 测试指标逻辑；在 Wave 3.1 完成数据与评估器单测，Wave 3.3 接真实拆解输出运行并出报告。
- **验收**：数据格式校验/评估器单测通过；Wave 3.3 报告给出每指标数值并对比 MS3 门槛（引用准确率 ≥95%、空断言拦截 100%、无依据泄漏 0）。
- **粗估**：1.5 天（数据+评估器）+ 0.5–1 天（真实标定，在 3.3）。

---

### MS3 — Wave 3.2（并行 4 lane）

#### T3-6 G3-3 AI 拆解 + 确认点 + 候选池
- **owner/档位**：Backend / high
- **依赖**：T3-1、T3-2（若先启动则按 T3-P0 fake gateway 与 fixture，合并后再切真实）
- **独占可写文件**：`backend/traceproof/generation/decompose.py`、`backend/traceproof/generation/candidates.py`、`backend/traceproof/api/decompose_routes.py`、`backend/tests/unit/test_decompose*.py`、`backend/tests/unit/test_candidates*.py`、相关集成测试
- **必须实现**：按 AC 产出候选（标题/前置/动作/数据/建议 expected 带引用或标“无依据”留空/默认仅“正常”/去向）；确认点与动作（采用/合并/忽略/改字）；整批采用排除冲突/多匹配/改过 expected 的卡；候选池去重合并、取最高权威级；已覆盖场景只建议补断言；预算触顶时遵循 blocked 语义（不自动重试）。
- **验收**：单测（含 fake gateway 下全链路候选/确认/入池/预算）通过；API 与契约一致；模型非确定性部分用 fixture 断言，真实模型冒烟在 key 配置后补。
- **粗估**：2 天。

#### T3-7 G3-4 Case Spec 草稿 + 评审修订 + 空断言四道守卫
- **owner/档位**：Backend / high
- **依赖**：T3-P0 契约/fixture（T3-6 合并后完成端到端联调）
- **独占可写文件**：`backend/traceproof/generation/spec_draft.py`、`backend/traceproof/generation/guards.py`、`backend/traceproof/api/spec_routes.py`、`backend/tests/unit/test_spec_draft*.py`、`backend/tests/unit/test_guards*.py`、相关集成测试
- **必须实现**：缺 expected 存空断言草稿；四道守卫（评审/编译/dry-run/入库）后端强制 4xx + 原因；编辑保存重置下游、旧产物标 stale、回 `waiting_human`；版本 diff；评审通过/退回 + 评论；与 `core/contracts/case_spec.py` 对齐。
- **验收**：单测覆盖四道守卫、重置/ stale /状态回退、diff；集成测试（弱依赖 T3-6，可用 fixture 候选）通过。
- **粗估**：1.5–2 天。

#### T3-8 G3-6 编译器 + dry-run + 提交入库
- **owner/档位**：Backend / high
- **依赖**：T3-P0 契约/fixture（G3-4 守卫接口冻结；合并后联调）
- **独占可写文件**：`backend/traceproof/generation/compiler.py`、`backend/traceproof/generation/dry_run.py`、`backend/traceproof/generation/cases_repo.py`、`backend/traceproof/api/compile_routes.py`、`examples/cases-repo/*`、`backend/tests/unit/test_compiler*.py`、`backend/tests/unit/test_cases_repo*.py`、相关集成测试
- **必须实现**：CaseSpec → 可执行 pytest 测试（调用 `traceproof_runner`）写入 `examples/cases-repo`；单次提交含 `spec.json` + 测试文件（可 diff/回滚）；编译服务是唯一 Git 写者；dry-run 失败 1–2 次回到修订；flaky 仅打标；入库前调用 G3-4 守卫；复用现有 MS2 Runner 执行产物。
- **验收**：针对 `examples/demo-sut`（8765/wait 端口规则见测试 fixture）跑通编译产物；单测覆盖提交内容/回滚/dry-run 失败路径；定向集成通过。
- **粗估**：2 天。

#### T3-9 G3-7 生成工作台 UI
- **owner/档位**：Frontend / high
- **依赖**：T3-P0 契约冻结（mock 先行）；联调在 Wave 3.3
- **独占可写文件**：`web/src/pages/WorkbenchPage.tsx`、`web/src/api/generation.ts`、`web/src/styles/workbench.css`
- **必须实现**：PRD 入口 → 拆解卡/确认点 → 草稿编辑（步骤/断言/元信息）→ 阶段条 → 评审/编译/dry-run/入库；空断言高亮与阻断提示；开始执行与任务状态一致；不改共享文件。
- **验收**：`pnpm --dir web typecheck` 通过；mock 交互完整；后端合并后联调 V2 主链可用。
- **粗估**：2–2.5 天。

---

### MS3 — Wave 3.3 集成与门禁（串行）

#### T3-10 MS3 集成、接线与门禁验收
- **owner/档位**：Integrator（+ 各 lane 修复轮）/ high
- **依赖**：Wave 3.1 + 3.2 全部合并
- **动作**：
  1. 合并/整合各 lane；把 `BudgetExceeded` → 任务 `blocked/budget_exceeded` 不自动重试接入 `orchestrator`（由 Integrator 负责 orchestrator 接线，避免 lane 冲突）；
  2. 串行跑 `make check`、`make test-int` 新增用例、契约导出检查；
  3. 演示/验证 MS3 门禁：V2 示例 PRD 两条 AC 全链；V3 空断言草稿可存且四道守卫 4xx，补齐 expected 通过；V4 修改保存下游重置/stale/回 waiting_human；预算触顶 blocked 不自动重试；编译单提交可 diff/回滚；CLI `traceproof task create --type generate --entry prd --project demo --env demo --file examples/prd/settlement.md`；
  4. 运行 T3-5 黄金集真实标定（需已配置模型 key），记录指标与首轮失败样本/耗时/采纳率；不达标则按最多 1 轮修复（prompt/接口/测试）后复测；
  5. 集中 review 一次；修复轮 ≤1；提交 MS3 commit 并记录 hash。
- **验收**：MS3 原计划门禁全部勾选并附命令输出/记录；`make check` 通过；黄金集指标达标。
- **粗估**：2–3 天（含测试/修复/标定）。

---

### MS4 管得住 — Wave 4.0 公共前置（串行）

#### T4-P0 MS4 公共前置
- **owner/档位**：Integrator / high
- **依赖**：MS3 门禁通过
- **工作内容**：
  1. **迁移 0004_ms4**：`case_entity`、`case_version`、`assertion_def`、`locator`、`test_set`、`test_set_ref`、`test_set_rule`、`baseline`、`case_execution`、`attempt`（若 MS2 尚无）等；同步 models；验证升级。
  2. **路由骨架**（注册到 `app.py`）：`api/case_routes.py`（G4-1）、`api/assertion_routes.py`（G4-2）、`api/set_routes.py`（G4-3）、`api/manifest_routes.py`（G4-4）、`api/run_routes.py`（G4-5）。
  3. **契约冻结**：`docs/contracts/ms4-api-contract.md`（请求/响应、状态码、错误信封、集合求值输入输出、manifest/baseline 结构、run 结果结构）；fixtures：集合规则样例、用例版本样例、manifest/baseline 样例。
  4. **CLI/配置桩**：`traceproof run --set ... --start` 命令接线桩；runner 并发/重试/超时配置键（默认并行 2）在 `config.py`/`config.toml` 预置。
  5. **测试 fixture**：临时 SQLite/临时 cases-repo/临时 manifest。
- **验收**：`make check` 通过；迁移可升级/回退；契约文档/fixture 就绪。
- **粗估**：0.5–1 天。

---

### MS4 — Wave 4.1（并行 5 lane）

#### T4-1 G4-1 用例库与版本
- **owner/档位**：Backend / high
- **依赖**：T4-P0
- **独占可写文件**：`backend/traceproof/assets/cases.py`、`backend/traceproof/api/case_routes.py`、`backend/tests/unit/test_cases*.py`、相关集成测试
- **必须实现**：`case_entity` + 不可变 `case_version`；状态机 draft→reviewed→active→deprecated；标签/优先级/负责人/状态搜索筛选；版本 diff；弃用在动态集求值中消失、静态集标不可执行；承接 G3-4/G3-6 的产物。
- **验收**：单测覆盖状态机/版本不可变/搜索/diff/弃用语义；API 与契约一致。
- **粗估**：1.5–2 天。

#### T4-2 G4-2 断言库 + 定位器注册表
- **owner/档位**：Backend / high
- **依赖**：T4-P0
- **独占可写文件**：`backend/traceproof/assets/assertions.py`、`backend/traceproof/assets/locators.py`、`backend/traceproof/api/assertion_routes.py`、`backend/traceproof/evidence/assertions.py`（如需扩展；须保留 MS2 规则回归测试）、`backend/tests/unit/test_assertion_library*.py`、`backend/tests/unit/test_locators*.py`、相关集成测试
- **必须实现**：断言模板（UI/Network/API JSON）；定位器优先级 role→testid→css、登记、复用、静态失效检查与候选替换建议；保留既有 MS2 断言判定行为（回归测试必须继续通过）。
- **验收**：单测通过；MS2 判定相关单测/集成回归通过；API 与契约一致。
- **粗估**：1.5–2 天。

#### T4-3 G4-6a 用例库/测试集 UI
- **owner/档位**：Frontend / high
- **依赖**：T4-P0 契约（mock 先行）
- **独占可写文件**：`web/src/pages/LibraryPage.tsx`、`web/src/api/library.ts`、`web/src/styles/library.css`
- **必须实现**：集合树（动态/静态/归档、解析方式、引用条数、基线清单、差异）；规则查看；成员编辑；用例详情 4 Tab；引用反查展示；mock 对齐契约，后端合并后联调。
- **验收**：`pnpm --dir web typecheck` 通过；联调后 V5 相关界面可用。
- **粗估**：2–2.5 天。

#### T4-4 G4-5a Runner 库能力增强
- **owner/档位**：Runner / high
- **依赖**：T4-P0（清单条目契约已冻结）；与 T4-7/T4-8 通过接口衔接
- **独占可写文件**：`backend/traceproof_runner/*`（runner 库内文件）、`backend/tests/unit/test_runner_parallel*.py`、`backend/tests/unit/test_runner_retry*.py`、对应集成测试文件
- **必须实现**：按清单并行分片（默认并发 2）；仅瞬时错误自动重试、断言失败不重试；单用例超时；flaky 独立重跑打标；提供确定性返回结构供 G4-5b 写回 `case_execution/attempt/verdict` 并推进任务。
- **验收**：runner 库单测/契约测试通过；与 G4-5b 的接口按约定对齐。
- **粗估**：2 天。

#### T4-5 G4-6b 执行中心 UI
- **owner/档位**：Frontend / high
- **依赖**：T4-P0 契约（mock 先行）
- **独占可写文件**：`web/src/pages/ExecPage.tsx`、`web/src/api/exec.ts`、`web/src/styles/exec.css`
- **必须实现**：运行弹窗（选集合、环境、清单号/成本展示）；SSE 实时进度消费（只读复用 `api/sse.ts`，不改）；运行行展示清单号；报告绑定入口；与 `docs/contracts/ms4-api-contract.md` 对齐。
- **验收**：`pnpm --dir web typecheck` 通过；mock 完整；联调后 V6/V7 界面可用。
- **粗估**：1.5–2 天。

---

### MS4 — Wave 4.2（并行 3 lane）

#### T4-6 G4-3 测试集（静态/动态规则求值）
- **owner/档位**：Backend / high
- **依赖**：T4-1（case_entity 模型就绪）
- **独占可写文件**：`backend/traceproof/assets/sets.py`、`backend/traceproof/api/set_routes.py`、`backend/tests/unit/test_sets*.py`、相关集成测试
- **必须实现**：静态集存 `case_entity_id` 引用；动态集按 priority/tag/journey/status 规则求值（并/差/嵌套）；纯函数 + 确定性单测；改成员只改引用不升版本；引用反查“被 N 个集合引用”；删除/废弃前列受影响集合。
- **验收**：单测覆盖并/差/嵌套/空集/确定性/引用计数/删除保护；API 与契约一致。
- **粗估**：1.5 天。

#### T4-7 G4-4 运行清单 + 基线
- **owner/档位**：Backend / high
- **依赖**：T4-6 的集合求值服务接口（按 T4-P0 冻结的 `resolve_set` 契约可先开发持久化/哈希/diff，合并后联调）
- **独占可写文件**：`backend/traceproof/assets/manifests.py`、`backend/traceproof/assets/baselines.py`、`backend/traceproof/api/manifest_routes.py`、`backend/tests/unit/test_manifests*.py`、`backend/tests/unit/test_baselines*.py`、相关集成测试
- **必须实现**：按集求值生成 `run_manifest` + `manifest_entry`（用例 ID + 版本）并以 hash 固化；baseline 只指向 run_manifest；本次 vs 基线 diff（新增/缺失/版本差异）；历史清单查询与重放。
- **验收**：单测覆盖固化哈希/不可变/版本差异 diff/重放；API 与契约一致。
- **粗估**：1.5–2 天。

#### T4-8 G4-5b Runner 结果写回与任务推进
- **owner/档位**：Backend / high
- **依赖**：T4-4、T4-7（接口按 T4-P0 契约衔接）
- **独占可写文件**：`backend/traceproof/orchestrator/regression.py`、`backend/traceproof/orchestrator/executor.py`、`backend/traceproof/orchestrator/worker.py`、`backend/traceproof/api/run_routes.py`（CLI 接线由 Integrator 在 T4-P0 桩基础上确认）、`backend/tests/integration/test_ms4_runs*.py`
- **必须实现**：CLI `traceproof run --set ... --start` 创建/推进任务；按清单运行并写回 `case_execution`/`attempt`/`verdict`；聚合多 Run 的判定/报告/成本；与 T4-4 的并行/重试/超时/flaky 结果结构一致。
- **验收**：集成测试（临时 DB + demo SUT）覆盖清单运行→写回→任务推进→报告聚合；不破坏 MS1/MS2/MS3 回归。
- **粗估**：2 天。

---

### MS4 — Wave 4.3 集成与门禁（串行）

#### T4-9 MS4 集成与门禁验收
- **owner/档位**：Integrator（+ lane 修复）/ high
- **动作**：
  1. 合并各 lane；后端 API 与两位前端 lane 联调；
  2. 串行跑 `make check`、相关集成测试、`make test-int`；
  3. 验证 MS4 门禁：V5 同一用例被 2 集合引用，更新为 v2 后两集当前视图自动生效、历史清单仍钉 v1；V6 按集运行生成清单→标记基线→再次运行给新增/缺失/版本差异；V7 1 个回归任务按集运行聚合多 Run 的 Verdict/报告/成本；集合求值单测覆盖并/差/嵌套/空集/确定性；引用反查“被 N 个集合引用”；删除/废弃前列受影响集合；运行清单留存率 100%；
  4. review 一次；修复轮 ≤1；提交并记录 hash。
- **粗估**：2 天。

---

### MS5 护栏与评测 — Wave 5.0 公共前置（串行）

#### T5-P0 MS5 公共前置
- **状态**：已完成（提交 `2767976`，2026-12-27；校验记录见 §11）。
- **owner/档位**：Integrator / high
- **依赖**：MS4 门禁通过
- **工作内容**：
  1. **迁移 0005_ms5**：`seed_defect`、`eval_run`、`eval_metric`（及基准所需字段）；同步 models；验证升级。
  2. **依赖/配置**：沙箱配置键（镜像名、只读根、tmpfs、CPU/内存/超时、出网白名单、真实环境开关默认 `false`）；证据保留配置（全量 30 天、摘要 180 天、哈希长期）确认或补齐；`[model]` 配置状态确认。
  3. **路由/CLI/Makefile**：新建并注册 `api/eval_routes.py`（G5-3/G5-4）；`cli.py` 增加 `traceproof eval --benchmark seed-demo --start` 与证据清理命令（如 `traceproof evidence cleanup`）的桩/接线；替换 Makefile `bench` 占位为调用真实目标。
  4. **契约/数据**：`docs/contracts/ms5-api-contract.md`（eval 运行/指标/模型版本只读信息、DTO）；fixture：基准结果样例；`examples/benchmark/` 骨架（与 demo SUT 的 8 个缺陷开关对应）；契约测试骨架。
- **验收**：`make check` 通过；迁移升级通过；CLI/Makefile 桩存在；契约文档就绪。
- **粗估**：0.5–1 天。

---

### MS5 — Wave 5.1（并行 4 lane）

#### T5-1 G5-1 Runner 沙箱（每任务容器）
- **owner/档位**：Runner/Infra / high
- **依赖**：T5-P0
- **独占可写文件**：`backend/traceproof/runners/sandbox.py`、`docker/runner.Dockerfile`、`backend/tests/unit/test_sandbox*.py`、`backend/tests/integration/test_sandbox*.py`
- **必须实现**：控制面经 Docker Engine 为每个任务起 `runner` 容器：非 root、`--read-only` + tmpfs 工作区、无宿主挂载、无 docker socket、CPU/内存/超时限制、出网仅白名单代理、任务结束 `--rm`；真实环境开关默认关（V8 通过后才可开，代码默认必须 false）。
- **验收**：单测（参数/配置/开关默认值）；Docker 集成测试通过（非白名单域名失败、宿主目录与密钥不可见、非 root/只读根、任务后容器销毁）；若 CI/本机 Docker 暂不可用需如实报告并作为门禁阻塞项，不得绕过。
- **粗估**：2–3 天。

#### T5-2 G5-2 browser-use 版本锁定 + 契约测试
- **owner/档位**：Runner/Test / high
- **依赖**：T5-P0；读取 T5-1 产出的镜像（版本 pin 在 T3-P0 已精确锁定）
- **独占可写文件**：`backend/tests/contract/test_browser_use_contract.py`、`docs/operations/browser-use-upgrade.md`（升级演练/README 草稿）、`docker/runner.digest`（若采用独立 digest 记录文件）；镜像 pin/依赖修改提交给 Integrator
- **必须实现**：验证 `browser-use` 精确 patch pin + `uv.lock`；记录镜像 digest；Adapter 契约测试（含版本/接口断言）；升级演练步骤文档。
- **验收**：契约测试通过；pin 与 digest 记录齐全；与 T5-1 协同完成（不改 T5-1 独占文件，如有冲突提给 Integrator）。
- **粗估**：1 天。

#### T5-3 G5-0 证据分层保留与清理命令（门禁补充项）
- **owner/档位**：Backend / high
- **依赖**：T5-P0
- **独占可写文件**：`backend/traceproof/evidence/retention.py`、`backend/tests/unit/test_retention*.py`、`backend/tests/integration/test_evidence_cleanup*.py`
- **必须实现**（来自 MS5 门禁）：全量证据保留 30 天、摘要保留 180 天、哈希/审计长期保留；清理命令可用且对分层正确；清理不破坏哈希可校验性/审计链；不误删未过期数据。
- **验收**：单测覆盖各分层边界/幂等；集成/CLI 冒烟通过（CLI 接线由 Integrator 在 T5-P0 处理）。
- **粗估**：1–1.5 天。

#### T5-4 G5-4 评测与设置页（最小版）UI
- **owner/档位**：Frontend / high
- **依赖**：T5-P0 契约（mock 先行）；联调在 Wave 5.3
- **独占可写文件**：`web/src/pages/EvalPage.tsx`、`web/src/api/eval.ts`、`web/src/styles/eval.css`
- **必须实现**：基准结果/最近评测/模型与版本信息只读展示；对齐 `docs/contracts/ms5-api-contract.md`；不改共享文件。
- **验收**：`pnpm --dir web typecheck` 通过；联调后只读展示正常。
- **粗估**：1–1.5 天。

---

### MS5 — Wave 5.2（串行）

#### T5-5 G5-3 种子缺陷基准与指标
- **owner/档位**：Quality/Backend / high
- **依赖**：T5-1（沙箱）、G4-3/G4-4（已通过门禁）、G3-1（模型）
- **独占可写文件**：`backend/traceproof/evaluation/*`（新包：benchmark 运行/指标）、`backend/traceproof/api/eval_routes.py`、`examples/benchmark/*`、`backend/tests/unit/test_benchmark*.py`、`backend/tests/integration/test_benchmark*.py`、`docs/reports/g5-3-benchmark-report.md`
- **必须实现**：demo SUT 8 缺陷开关 + 回归集；`traceproof eval --benchmark seed-demo --start` 一键评测生成 `eval_run`/`eval_metric`：检出率/误报率/证据完整率/成本/人工耗时；同条件重复一致；记录模型/版本/镜像 digest。
- **验收**：V9 指标达标（检出率 ≥70%、误报率 ≤10%、证据完整率 100%、重复一致）；命令输出与报告落盘。
- **粗估**：2–3 天。

---

### MS5 — Wave 5.3 集成与门禁（串行）

#### T5-6 MS5 集成与门禁验收
- **owner/档位**：Integrator（+ lane 修复）/ high
- **动作**：
  1. 合并各 lane；评测页与 API 联调；
  2. 串行跑 `make check`、集成测试、`make bench`；
  3. 验证 MS5 门禁：V8 沙箱负向（非白名单域名失败、宿主目录与密钥不可见、非 root/只读根报错、任务后容器销毁）；真实环境开关默认关且有测试；V9 种子缺陷基准指标达标且重复一致；版本锁定 + 契约测试通过；证据分层保留与清理命令可用；
  4. review 一次；修复轮 ≤1；提交并记录 hash。
- **粗估**：2 天。

---

### MS6 试点与发布

> 进入条件：MS5 门禁全部通过。MS6 的前置信息（试点应用/账号/域名白名单）应在 MS5 门禁前收集确认。

#### Wave 6.1（并行 2 lane）

##### T6-1 G6-1 试点接入
- **owner/档位**：Integrator（主导）+ 必要时 Backend 支持 / high
- **依赖**：MS5 门禁
- **可写范围**：仅配置/初始化数据与试点相关脚本/文档（如 `examples/pilot/` 或配置项由 Integrator 修改；按项目规则管理密钥，不入库）；不顺手重写核心代码。
- **工作内容**：接入真实应用或 demo 作为试点：项目/应用/环境/账号密钥、2 条核心旅程（J1 结算主路径、J2 支付失败重试）、健康检查、白名单覆盖测试域名；信息未就绪则落 demo 试点并记录顺延项。
- **验收**：健康检查通过；2 条旅程具备可执行生成/回归入口；密钥不进日志/仓库。
- **粗估**：1–2 天（取决于外部信息）。

##### T6-2 G6-3 打包与运维
- **owner/档位**：Docs/Infra / high
- **依赖**：MS5 门禁；可与 T6-1 并行
- **独占可写文件**：`docker/control.Dockerfile`、`scripts/` 下打包/安装/备份脚本（若需）、`docs/operations/operations.md`（或 README 运维章节草稿）、`docs/release/v0.1.0.md`；`Makefile` 由 Integrator 修改
- **工作内容**：一键安装/启动；备份恢复说明；已知限制；按 README 在新机（干净临时环境）30 分钟内完成 `doctor` + demo 流程的可执行步骤与实测记录。
- **验收**：新机/干净环境按步骤可在 30 分钟内完成 doctor + demo；打包脚本可复现；恢复步骤经过演练；与 G6-4 明确分工（README 最终合并由 T6-4 完成）。
- **粗估**：1.5–2.5 天。

#### Wave 6.2（串行）

##### T6-3 G6-2 试点运行与缺陷修复
- **owner/档位**：Integrator（主导）+ 按缺陷动态派发 fix 子代理（Backend/Frontend 各独占对应文件）/ high
- **依赖**：T6-1、G4-5、G4-6
- **工作内容**：J1/J2 各完成“生成→回归→报告”；同用例版本+环境+commit 连续 3 次判定一致；指标记账（检出/误报/证据完整/成本/人工耗时）；P0 缺陷清零、P1/P2 归档；修复只动对应 lane 文件，Integrator 合并。
- **验收**：2 条旅程全链跑通；连续 3 次一致；P0 清零；缺陷与遗留清单归档；证据/报告/审计完整。
- **粗估**：3–5 天（依赖修复量）。

#### Wave 6.3（并行 2 lane）

##### T6-4 G6-4 文档同步与发布
- **owner/档位**：Docs / high
- **依赖**：T6-3（G6-2 完成）
- **独占可写文件**：`README.md`、`docs/*` 发布相关文档（方案与架构偏差、编排决策、变更记录、PRD 关联、发布说明）；`git tag` 由 Integrator 执行
- **工作内容**：同步 PRD 关联、架构偏差、编排决策、README、变更记录；产出 v0.1.0 发布说明；整理文档与代码一致。
- **验收**：文档与实现一致；发布说明完整；Integrator 确认后打 `v0.1.0` tag。
- **粗估**：1 天。

##### T6-5 G6-5 复盘
- **owner/档位**：Quality/Reviewer 或 Integrator / low–high
- **依赖**：T6-3
- **独占可写文件**：`docs/release/v0.1.0.md`
- **工作内容**：指标 vs 原定门槛对照；遗留 P1/P2 与风险归档；Phase 1 排期建议。
- **验收**：复盘文档完整，遗留项有 owner/优先级/下一阶段建议。
- **粗估**：0.5 天。

#### Wave 6.4（串行）

##### T6-6 MS6 最终门禁验收
- **owner/档位**：Integrator / high
- **动作**：逐条核对 `docs/plan/project-execution-plan.md` §2.3 DoD；2 条旅程连续 3 次一致；新机 README 30 分钟 doctor + demo 实测记录；v0.1.0 tag 与文档同步；遗留清单归档与 Phase 1 排期确认；最终 `make check` + 全套测试/基准证据；提交并记录发布 commit/tag。
- **验收**：MS6 门禁全通过，无未勾选门禁项。
- **粗估**：1 天。

---

## 5. 接口与契约冻结（MS3+）

> 详细请求/响应 JSON 在 `docs/contracts/ms3-api-contract.md`、`docs/contracts/ms4-api-contract.md`、`docs/contracts/ms5-api-contract.md` 由各 `T*-P0` 产出；本节冻结路由文件所有权与关键语义，避免多 lane 改同一文件。

### 5.1 API 路由所有权（MS3 `T3-P0` 建立骨架）

| 路由文件 | 前缀/端点（参考执行计划 §6.2） | owner lane |
|---|---|---|
| `api/project_routes.py` | `GET/POST /api/projects`、`POST /api/projects/{id}/applications`、`POST /api/applications/{id}/environments`、`POST /api/environments/{id}/health`、`POST /api/tasks/{id}/sources`（PRD 接入与锚点） | T3-2 (G3-2) |
| `api/decompose_routes.py` | `GET /api/tasks/{id}/candidates`、`PATCH /api/tasks/{id}/candidates/{cid}`、`POST /api/tasks/{id}/confirm` | T3-6 (G3-3) |
| `api/spec_routes.py` | `GET/PUT /api/tasks/{id}/spec`、`POST /api/tasks/{id}/review` | T3-7 (G3-4) |
| `api/compile_routes.py` | `POST /api/tasks/{id}/compile`、`/dry-run`、`/commit` | T3-8 (G3-6) |
| `api/internal_routes.py` | `POST /internal/model`（如实现） | T3-1 (G3-1) |

### 5.2 关键接口冻结

- **ModelGateway**：`complete(task_id, schema, messages, budget)`；结构化输出 + Pydantic 校验 + 最多 2 次修复重试；密钥不落日志；预算超限抛 `BudgetExceeded`（orchestrator 捕获后置 `blocked/budget_exceeded`，不自动重试）；记账字段：token/费用/延迟/模型版本。
- **错误信封**：复用 `api/errors.py`，4xx 响应含明确 `code`/原因；守卫拒绝必须能区分四道守卫（review/compile/dry-run/commit）。
- **CaseSpec**：与 `backend/traceproof/core/contracts/case_spec.py` 对齐；缺 expected 的草稿允许保存；`spec.json` 进入 cases-repo 单次提交。
- **候选卡**：字段包含 AC 引用锚点、expected 建议（有依据带引用/无依据留空）、类型标签（动作/数据）、覆盖去向；确认动作枚举（采用/合并/忽略/改字）。
- **测试隔离**：所有新增测试使用临时目录与独立 SQLite，不触碰共享 `data/`；集成测试默认只由 Integrator 串行运行。

### 5.3 MS4 / MS5 路由所有权

| 阶段 | 路由文件 | 端点 | owner lane |
|---|---|---|---|
| MS4 | `api/case_routes.py` | `GET /api/cases`、`GET /api/cases/{id}`、版本 diff/状态操作 | T4-1 (G4-1) |
| MS4 | `api/assertion_routes.py` | `GET/POST /api/assertions`、`GET/POST /api/locators` | T4-2 (G4-2) |
| MS4 | `api/set_routes.py` | `GET/POST /api/sets`、`PATCH /api/sets/{id}`、`GET /api/sets/{id}/resolve`、引用反查 | T4-6 (G4-3) |
| MS4 | `api/manifest_routes.py` | `GET /api/manifests/{id}`、`POST /api/baselines`、`GET /api/runs/{id}/baseline-diff` | T4-7 (G4-4) |
| MS4 | `api/run_routes.py` | `POST /api/runs`、`GET /api/runs/{id}`（与现有 `report_routes` 衔接） | T4-8 (G4-5b) |
| MS5 | `api/eval_routes.py` | `POST /api/evals`、`GET /api/evals/{id}`、只读模型/版本信息 | T5-5 (G5-3)（评测页只读消费） |

---

## 6. 验证命令与门禁证据清单

### 6.1 通用命令（每个里程碑门禁执行）

```bash
# 全量静态检查 + 单测/契约测试 + 前端类型检查/构建
make check

# 后端集成测试（需 runner 组；由 Integrator 串行执行）
make test-int

# 契约导出校验（已包含在 make check 中，可单独用于契约变更验证）
uv run --directory backend traceproof contracts export --check

# 前端（web lane 完成时）
pnpm --dir web typecheck
# build 由 Integrator 串行执行
pnpm --dir web build

# 新增/门禁相关占位目标（各 Prep 任务接入后可用）
make eval-golden   # MS3 T3-P0 接入
make bench         # MS5 T5-P0 接入
make e2e           # MS6 前接入（按 G6 计划）
```

### 6.2 各阶段门禁证据

| 阶段 | 门禁验证内容 | 负责波次 |
|---|---|---|
| MS2 收尾 | V1 三场景（pass / 注入缺陷 fail 且定位证据 / 去抓包 cannot_verify）；缺 expected 不得 pass；确认/否决/改判写审计、Verdict 不可改、改判追加；报告定位证据 ≤2 次点击；证据 sha256 可复算、authorization/cookie 不落盘 | T0-1 |
| MS3 | V2（示例 PRD 两条 AC 全链）、V3（空断言草稿可存、四道守卫 4xx、补齐通过）、V4（修改保存下游重置/旧产物 stale/回 waiting_human）；黄金集指标（引用准确率 ≥95%、空断言拦截 100%、无依据 expected 泄漏 0）；预算 $1/$10 触顶 blocked 不自动重试；编译单次提交可 diff/回滚；首轮人工耗时/草稿采纳率记录；CLI `task create --type generate ...` | T3-10 |
| MS4 | V5（两集合引用同一用例，更新 v2 后当前视图生效、历史清单钉 v1）、V6（按集运行→清单→基线→新增/缺失/版本差异）、V7（1 回归任务聚合多 Run 判定/报告/成本）；集合求值单测（并/差/嵌套/空集/确定性）；引用反查“被 N 个集合引用”；删除/废弃前列受影响集合；运行清单留存率 100% | T4-9 |
| MS5 | V8（沙箱负向：非白名单域名失败、宿主目录/密钥不可见、非 root/只读根、任务后容器销毁）；真实环境开关默认关且有测试；V9（种子缺陷检出率 ≥70%、误报率 ≤10%、证据完整率 100%、重复一致）；版本锁定 + 契约测试通过；证据分层保留（30 天/180 天/长期）与清理命令可用 | T5-6 |
| MS6 | DoD 全满足；2 条旅程（J1/J2）各一次全链且同用例版本+环境+commit 连续 3 次判定一致；新机 README 30 分钟 doctor+demo 实测；v0.1.0 tag 与文档同步；遗留清单归档与 Phase 1 排期确认 | T6-6 |

---

## 7. 风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| `doctor model` 未配置 / 无模型 API key | G3-1 真实验证、G3-3/G3-8 标定阻塞 | 在 T0-1 后立即配置 provider/key（或使用可用的 OpenAI 兼容端点）；实现/单测全部用 fake provider，真实验证在 key 就绪后第一时间补做 |
| 共享文件写入冲突（`app.py`/`models.py`/迁移/配置/依赖/`client.ts`/`routes.ts`/`index.css`） | 多 lane 互相覆盖 | `T*-P0` 全部骨架化；共享文件仅 Integrator 可写；每里程碑一次迁移；每 lane 独立 route/API/CSS 文件；lane 不执行 commit |
| 测试并发互相干扰（共享 DB/端口/evidence） | 假失败、数据污染 | 强制临时目录/独立 DB；`make test-int` 只由 Integrator 串行；web build 只由 Integrator 串行；web lane 只跑 typecheck |
| 前端 mock 与后端实际契约漂移 | 联调返工 | 每里程碑冻结契约文档 + Pydantic schema + fixture；变更需 Integrator 批准并同步通知前端/后端 owner |
| 模型非确定性/成本超限 | 门禁指标不稳定、费用 | 单测全部 mock/fixture；黄金集/基准记录 provider/model/prompt 版本与重复次数；预算硬上限生效；真实调用集中在 Integrator 门禁时段 |
| 真实模型回归失败（黄金集指标不达标） | MS3 门禁阻塞 | 最多 1 轮 prompt/修复循环（AGENTS 规则）；记录首轮失败样本；仍不达标则停下来报告卡点，不空转 |
| Docker/浏览器环境不稳定（Windows、无头 Chromium） | G5-1/V8 阻塞 | MS5 前置确认 Docker engine/镜像可构建；集成测试如实报告失败；不伪造门禁通过 |
| 真实试点信息/账号/测试域名延迟 | MS6 阻塞 | MS5 门禁前收集确认；未就绪则按计划降级 demo 试点并记录顺延 |
| 子代理上下文丢失/过度探索 | 返工、耗时 | 每张 brief 自包含（本计划相关章节 + 契约路径 + 验收命令 + 独占文件）；只读必要文件 |
| 审查瓶颈/多轮修复空转 | 并行收益被抵消 | 每波次集中 review 一次；修复轮上限 1 轮；不收敛即报告卡点 |

---

## 8. 时间估算与并行收益

- 计划总量：MS3 20.5 + MS4 14 + MS5 6 + MS6 5.5 = **46 人日**（不含 MS2 收尾）；原全量 76.5 人日、含 15% 缓冲 88 人日 ≈ 单人 17–18 周 / 2 人 11–12 周。
- 多智能体并行后的粗估墙钟（假设 4–6 lane 并行、接口冻结顺利、无外部等待）：
  - T0 MS2 收尾：0.5–1 天；
  - MS3：Prep 1 天 + 3.1 约 2 天 + 3.2 约 2.5 天 + 3.3 约 2–3 天 ≈ **7–9 天**（受模型 key 与黄金集回归影响）；
  - MS4：Prep 0.5–1 天 + 4.1 约 2.5 天 + 4.2 约 2 天 + 4.3 约 2 天 ≈ **7–8 天**；
  - MS5：Prep 0.5–1 天 + 5.1 约 2–3 天 + 5.2 约 2–3 天 + 5.3 约 2 天 ≈ **6–9 天**（Docker/基准稳定性风险最高）；
  - MS6：6.1 约 2 天 + 6.2 约 3–5 天 + 6.3 约 1 天 + 6.4 约 1 天 ≈ **7–9 天**（取决于试点与缺陷修复量）。
  - **合计约 4.5–6.5 周**，加 15% 缓冲与外部等待约 **5.5–8 周**。这是编排目标，不是承诺；以门禁证据和实际外部依赖为准。
- 加速来源：里程碑内 4–6 lane 并行；公共前置消灭冲突；前端 mock 先行与后端并行；质量/基准/测试并行准备；review 批处理。
- 不可压缩项：门禁串行验证与人工确认；真实模型 key 配置；真实试点账号与测试应用可达性；人工确认/验收；Docker 沙箱环境搭建。
- 可选进一步加速（**默认不做，需负责人显式批准且不得替代门禁**）：在 MS3 进行中提前准备 MS4 无状态纯函数（如集合求值）、G6-3 文档/打包草稿；或拆更多前端子页 lane。当前计划保持“门禁后再进入下一里程碑”。

---

## 9. 启动前待确认 / 待决策

| # | 事项 | 建议 | 需谁确认 |
|---|---|---|---|
| 1 | 模型提供方/base_url/模型 id 与 API key 的配置方式（env 还是 keyring；`doctor model` 目前 FAIL） | 尽快在本地配置并确保不写日志/不进仓库；单测仍用 fake provider | 用户/负责人 |
| 2 | 报告页确认判定是否联动 `resolve human_task`（当前只追加审计，任务停留 `human_confirm/waiting_human`） | 默认不在 MS2 收尾顺手改；如产品要求再单开 0.5 天任务 | 用户/产品 |
| 3 | MS6 试点对象：真实应用 vs demo 试点，及账号、测试域名、白名单信息 | MS5 门禁前确认；未就绪则按计划 demo 降级并记录顺延 | 用户/负责人 |
| 4 | 是否允许跨里程碑预研（默认不允许，严格门禁边界） | 默认按本计划串行门禁；如需加速另议 | 用户/负责人 |
| 5 | 提交策略：同目录由 Integrator 集中提交（默认）还是每 lane 独立 worktree/分支 | 默认集中提交；如并行度提高再切 worktree | 用户/Integrator |

---

## 10. 子代理派发 brief 模板

```markdown
## 任务：<T*-* / G-编号 标题>

### 背景与现状
- 仓库：E:\WorkSpace\GitHub\TraceProof（当前基线 commit：<hash>）
- 已合并前置：<T*-P0 / 依赖任务>
- 参考文档（只读）：
  - docs/plan/project-execution-plan.md（验收以对应 G 条目为准）
  - docs/plan/multi-agent-execution-plan.md（本任务卡 §...、文件所有权）
  - docs/ms*-api-contract.md（接口契约）
  - docs/design/architecture.md

### 目标与范围
- 只实现：<G 目标摘要 + 关键验收点>
- 仅可写这些文件：<独占文件清单>
- 只读/禁止修改：<共享文件、其他 lane 文件、数据/临时产物>
- 不执行 git commit；完成后返回改动清单、测试输出、已知限制。

### 关键约束
- 不改 `docs/plan/project-execution-plan.md` 的门禁/标准；
- 测试用 tmp_path/临时 DB，不写 backend/data/traceproof.db；
- 不修改共享文件（如确需变更，在报告中提出，由 Integrator 修改）；
- 遵守 AGENTS.md 全局规则（不空转、修复轮 ≤1）。

### 验收命令（必须实际运行并贴出输出）
- <定向 pytest 命令>
- <typecheck/build（如适用）>

### 路由
- 默认继承当前模型与推理档位（不写 provider/model/reasoning_effort）
- 仅在允许列表内确需换模型时：`provider` + `model` 成对指定，可附 `reasoning_effort`（实现/审查/设计 high；协调/文档 low；max 仅硬算法/疑难缺陷）
```

---

## 11. 执行记录（由 Integrator 更新）

| 日期 | 里程碑 | 事件/commit/门禁结论 | 备注 |
|---|---|---|---|
| 2026-12-26 | 规划 | 制定本多智能体并行计划 | 已按用户确认进入执行 |
| 2026-12-26 | T0-1 | MS2 基线提交 `a07677c`（39 files, +9730/-93）；`ruff check`/`ruff format --check` 通过；unit+contract 429 passed；contracts export check 通过（13 schema）；`pnpm --dir web typecheck`/`build` 通过；integration 51 passed；G2-4 报告页冒烟 14/14 通过 | 修复集成测试子进程 Windows 管道编码（conftest 为子进程设置 `PYTHONUTF8=1`/`PYTHONIOENCODING=utf-8`）；更新 MS1 测试对 schema head `0002_ms2_report` 和新表的断言 |
| 2026-12-26 | T0-2 | 已知限制登记：报告页确认/否决/改判只追加审计，不自动 resolve `human_task`，任务停留 `human_confirm/waiting_human`；默认不顺手改 | 产品确认需要联动时单开 0.5 天任务，调用 `POST /api/human-tasks/{id}/resolve` 并处理重复审计语义 |
| 2026-12-26 | T3-P0 | 提交 `c2806ba`：迁移 `0003_ms3_generation` + `ms3.py` 契约 + ModelGateway 冻结接口与 fake gateway fixture + 5 个路由骨架（注册到 `create_app`）+ 样本 PRD/候选/草稿 fixture + CLI generate 校验桩 + `eval-golden` 占位 + `docs/contracts/ms3-api-contract.md`；`make check` 等效检查通过（ruff、429 unit/contract、contracts export 13 个、web typecheck/build）；新库 upgrade→downgrade→upgrade 通过，已有库 `0002_ms2_report`→`0003_ms3_generation` 升级通过；integration 51 passed；新增契约冒烟 5 passed | `openai==2.54.0` / `keyring==25.7.0` pin；`browser-use==0.11.1` 已在 runner 组 pin；接口冻结与 lane 独占范围见 `docs/contracts/ms3-api-contract.md` §6/§8 |
| 2026-12-26 | T3 Wave 3.1 | 提交 `e4ee11c`（38 files, +11132/-15）：T3-1 ModelGateway（provider/runtime/schemas/usage + keyring 接密钥）、T3-2 项目/应用/环境/密钥/来源 + 24 路由 + 锚点解析、T3-3 browser-use 探索 Adapter + 候选去重、T3-4 数据源配置页、T3-5 黄金集（16 条）与评估器 + `eval-golden` 接入 Makefile；全量 `ruff check`/`ruff format --check` 通过（123 files）；unit+contract+golden **596 passed**；integration **51 passed**；web `typecheck`/`build` 通过 | lead 修复 `errors.py` trace_id 非法值导致错误信封 500 的问题并加契约测试；`test_logging.py` 加 trace_id 复位；T3-2 记录来源标题非唯一、upload 同步读内存、健康检查 3xx=ok 等限制；真实模型与黄金集标定留待 Wave 3.3 |
| 2026-12-26 | T3 Wave 3.2 | 提交 `a3a5233`（23 files, +16408/-13）：T3-6 拆解/候选确认（decompose.py、candidates.py、decompose_routes 5 端点 + 38 测试）、T3-7 CaseSpec 守卫/草稿/评审/diff（guards.py、spec_draft.py、spec_routes 7 端点 + 26 测试）、T3-8 编译/dry-run/入库/回滚（compiler.py、dry_run.py、cases_repo.py、compile_routes + 95 测试含集成 2）、T3-9 生成工作台 UI（WorkbenchPage 3605 行、generation.ts 2079 行、workbench.css + mock 冒烟 15 项）；全量 `ruff check`/`ruff format --check` 通过（139 files）；unit+contract+golden **753 passed**；integration **53 passed**；web `typecheck`/`build` 通过 | 真实模型 key 仍未配置（G3-1/G3-8 待 Wave 3.3）；T3-9 未做真实浏览器点按（仅 typecheck/build/mock 冒烟）；T3-6 新增 `"decompose"` schema 名保留 `DecomposeOutput` 透传占位；T3-7 下游关联基于 case_id token；T3-8 回滚后同版本不可再编译、cases-repo 默认 `examples/cases-repo` |
| 2026-12-26 | T3-10 Wave 3.3（部分） | 提交 `44df4fd`：orchestrator worker 捕获 `BudgetExceeded` → 阶段/任务 `failed` + `error.code=budget_exceeded` + `error.details.blocked=true` 且不重试（按 `docs/contracts/ms3-api-contract.md` §6.2 的 v0 TaskStatus 映射）；新增集成测试 `test_ms3_budget_blocked.py`（单任务/单日预算 2 例）与 `test_ms3_v2_full_chain.py`（示例 PRD 两条 AC → 候选引用 → 确认 → 草稿 → 评审 → 编译 → 真实 Runner dry-run → 入库 active v1）；复核 V3/V4 既有单测（`test_guards.py` 四道守卫、`test_spec_draft.py` 下游重置/stale/waiting_human）；全量 `ruff check`/`ruff format --check` 通过（151 files）、contracts export 13 个通过、unit+contract+golden **753 passed**、integration **56 passed**、web `typecheck`/`build` 通过；CLI 门禁命令创建 generate 任务成功（`TASK-261226-001`，`waiting_human`） | **MS3 门禁未全过**：`traceproof doctor` 报 `model` FAIL（`model.base_url/model.model` 为空，无模型 API key），真实模型标定无法运行；因此黄金集指标、首轮人工耗时/草稿采纳率未记账，`docs/plan/project-execution-plan.md` G3 门禁项保持未勾选；待配置 `[model]` + `TRACEPROOF_MODEL_API_KEY` 后按 T3-10 第 4 步补跑并回填 |
| 2026-12-26 | T3-10 Wave 3.3（G3-8 真实入口） | 提交 `a3d5555`：新增 `backend/traceproof/generation/golden_run.py`（真实 gateway 调 `DecomposeOutput` → 候选/守卫映射 → `GenerationResult` → `evaluate_and_write`；CLI 退出码 0/1/2）与 `backend/tests/golden/test_golden_run.py`（4 passed，含 fake gateway 端到端、引用 miss、JSON 往返、锚点上下文）；`Makefile` 新增 `golden-calibrate` 并保留 `eval-golden` 帮助；未配置模型时 CLI 实测退出码 2（无假数值输出）；全量 `ruff check`/`ruff format --check` 通过（153 files）、unit+contract+golden **757 passed**、integration **56 passed**、contracts export 13 个通过、web `typecheck`/`build` 通过；更新 `docs/reports/g3-8-golden-report.md` §5/§6 | 真实模型 key 仍缺，G3 真实标定数值仍未记账；配置 `[model]` + `TRACEPROOF_MODEL_API_KEY` 后运行 `make golden-calibrate`，再回填 `docs/reports/g3-8-golden-report.md` 与 `docs/plan/project-execution-plan.md` G3 门禁 |
| 2026-12-26 | T3-10 Wave 3.3 集中 review 修复 | 提交 `85876e8`（25 files, +2707/-288）：修复 review 的 P1-1/P1-2 与 P2-1/P2-2/P3-1/F1–F6——`SpecDraftCreate.task_id` → `case_entity.source_task_id`（迁移 `0004_ms3_case_source_task`）建立真实链路 case↔task 关联，V4 按 case 粒度重置并新增端到端集成测试 `test_ms3_v4_reset_chain.py`（无手工 seed 下游）；decompose 按任务 `budget.limit_usd` + 恒用配置单日上限；gateway 并发预算预留/结算与 502 不回显模型原文；compile/dry-run 同事务写 artifact 并做失败补偿；golden_run 显式记录未映射候选与 usage、默认 24 字符 `task_scope`；`config.toml` 配 DashScope。全量校验：`ruff check`/`format --check` 通过（155 files）、unit+contract+golden **783 passed**、integration **57 passed**、contracts export 13 个通过、web `typecheck`/`build` 通过；迁移 0003→0004→0003 实测列增删通过；3 个硬编码旧 head 的 MS1 集成测试改为 `head_revision()` 后通过 | MS3 门禁 5/7 有自动化证据（V2/V3/V4、预算 blocked 不重试、编译单提交）；**仍阻塞**：有效模型 key（`AI_DASHSCOPE_API_KEY` 现值 401）导致黄金集真实标定与首轮人工耗时/草稿采纳率未记账；T3-9 真实浏览器点按未做。已知限制：预算预留孤儿行无回收、per-case 锁仅进程内、跨 case 并发 git 提交存在竞态风险 |
| 2026-12-26 | T3-10 Wave 3.3（真实模型标定） | 提交 `0e913ca`：`config.toml` 切换至 `https://tokens.store/v1` / `deepseek-v4.1-flash`（密钥变量 `AI_DASHSCOPE_API_KEY`，不落文件）；`traceproof doctor` 实测 7 通过 / 0 警告 / 0 失败；真实运行 `golden_run`（2026-12-26 21:53:32–21:54:26+08:00，约 54 秒）产出 `data/golden-generation.json` / `data/golden-report.json`（`run_id=RUN-GOLDEN-261226-135339-5d66a4`、`passed=True`）：`citation_accuracy=16/16=1.0`（≥0.95）、`empty_assertion_interception_rate=3/3=1.0`、`unsupported_expected_leaks=0`、`adoption_rate=5/14=0.3571`（信息性目标 0.60 未达，不门禁）、`candidate_adoption_rate=16/16=1.0`、`usage_cost_usd=0.005091`（`recorded_calls=2`）；逐 AC 差异明细与限制记入 `docs/reports/g3-8-golden-report.md` §5；`docs/plan/project-execution-plan.md` G3 门禁项全部勾选 | 真实模型单次标定已跑通并解除 MS3 阻塞；`adoption_rate` 未达信息性目标、人工编辑工时未单列（待 MS6 试点补充）；`data/` 产物已被 `.gitignore` 忽略、未提交 |
| 2026-12-26 | T4-P0 MS4 公共前置 | 提交 `c4ca321`（21 files, +1268/-1）：迁移 `0005_ms4_prep`（从 `0004_ms3_case_source_task` 顺延；新表 `assertion_def` / `locator` / `test_set` / `test_set_ref` / `test_set_rule` / `baseline` / `case_execution` / `attempt` / `human_confirmation`，`case_entity` 增 `tags_json/owner/journey`）+ models；注册 5 个路由文件（case/assertion/set/manifest/run，共 16 个端点，T4-P0 统一返回 `501 ms4_not_implemented` 错误信封，`manifest_id` 查询复用 `report_routes.py`）；`docs/contracts/ms4-api-contract.md` v1.0 冻结 + `examples/ms4/fixtures/`（静态/动态集合、用例版本、manifest+baseline）与 README；`runner.max_retries=1` 配置键；新增 `test_ms4_prep.py`（迁移往返 + 16 路由 501）与 `test_ms4_fixtures.py`；`ruff check` / `format --check` 通过、contracts export 13 个通过、unit+contract+golden **786 passed**、targeted 集成 18 passed、MS1 API + MS2 集成 9 passed、web `typecheck`/`build` 通过 | MS4 公共前置就绪，下一步进入 Wave 4.1（T4-1/T4-2/T4-3/T4-4/T4-5 并行） |
| 2026-12-26 | MS4 Wave 4.1 | 提交 `3dbb436`（23 files, +18444/-68）：T4-1/T4-2（用例与断言库/定位器 + 路由 + 单测/集成）、T4-3/T4-4（清单并行分片与重试/flaky 独立重跑）、T4-5（执行/用例库页面与 API 层，含原型对齐返工）；定向 **173 passed**；`web typecheck`/`build` 通过 | 多轮返工后页面按原型截图复核通过 |
| 2026-12-26 | MS4 Wave 4.2 | 提交 `3ea5588`（13 files, +4640/-48）：T4-6 集合规则求值（`assets/sets.py` + `set_routes` 4 端点）、T4-7 运行清单与基线（`assets/manifests.py`、`assets/baselines.py` + 3 端点）；`ruff check`/`format --check` 通过；MS4 相关 **153 passed** | T4-8 并行等待 R4-6/R4-7 接口 |
| 2026-12-27 | MS4 Wave 4.3 | 提交 `d1d5d66`（8 files, +2196/-113）：T4-8 `POST /api/runs`、`GET /api/runs/{id}`、`orchestrator/regression.py` 多 Run 编排与写回、CLI `run`；补齐 `ms2_store.build_report` 多用例聚合（`case_results[]` 当前判定/证据/成本、`by_outcome`/`total_verdicts` 按用例执行计、`total_cost_usd`）并更新 `docs/contracts/ms4-api-contract.md`；新增 `test_ms4_runs_api.py`（5 场景，含单 Run 多用例聚合）与 `test_regression_runs.py`；`ruff check`/`format --check` 通过（187 files）；MS4 相关 + MS2 回归 **305 passed**；`test_ms4_runs_api.py` **5 passed** | 报表/聚合未触碰 `web/`（用户正在调整 UI）；`docs/design/prototype/index.html` 与 PM 评审说明（后并入 `docs/design/product-requirements.md` 附录 C）保留未提交 |
| 2026-12-27 | MS4 T4-9 门禁 + 原型 v0.7–v0.9 对齐 | 提交 `76da85f`（33 files, +6052/-199）：按用户更新的原型与 PM 评审说明（后并入 `docs/design/product-requirements.md` 附录 C）对齐 UI（项目上下文/切换器/新建项目、工作台/用例库/执行中心/报告页、评测占位与文案、五态 error/断言级证据/JUnit 说明）；后端新增 `traceproof/reporting.py` 与报告指标扩展（`effective_pass_rate`、断言级 `required_evidence`/`evidence_satisfied`）、JUnit XML 端点与导出，更新 `docs/contracts/ms4-api-contract.md` v1.2；修复门禁缺陷：`sets.resolve_set` 复用 session 消除 `set_id+task_id` 嵌套 `BEGIN IMMEDIATE` 自锁、归档集合运行返回 `409 invalid_state`、`Run.summary.verdicts` 五态累计进入任务 `run_summary`；`docs/plan/project-execution-plan.md` G4 门禁全部勾选。校验：`ruff check`/`format --check`（193 files）、contracts export 13 个、unit+contract+golden **1057 passed**、integration **126 passed**、MS4 定向 **134 passed**、web `typecheck`/`build` 通过 | 原型 `docs/design/prototype/index.html` 与 PM 说明已随提交入库；MS5 尚未开始；真实浏览器点按仍未做 |
| 2026-12-27 | MS5 T5-P0 公共前置 | 提交 `2767976`（18 files, +882/-12）：迁移 `0006_ms5_prep`（计划写 `0005_ms5`，因 head 已是 `0005_ms4_prep` 按序顺延；新表 `seed_defect`/`eval_run`/`eval_metric` + models）；`api/eval_routes.py` 登记 `POST /api/evals`、`GET /api/evals`、`GET /api/evals/model-info`、`GET /api/evals/{eval_id}` 四端点统一返回 `501 ms5_not_implemented`（`details.work_package=T5-5`）；`core/contracts/eval.py` DTO（不进 v0 schema 导出，保持 13 项）；`docs/contracts/ms5-api-contract.md` v1.0 + `examples/benchmark/`（8 缺陷 catalog 对应 demo SUT 开关、`sample-result.json`）；`[sandbox]` 配置段（镜像/只读根/tmpfs/CPU/内存/超时/出网白名单，真实环境开关仍为 `runner.allow_real_env=false`）与 `evidence.hash_retention_days=0`（长期保留）；CLI `eval` 桩 + `evidence cleanup` 别名；`make bench` 改为调用 `traceproof eval --benchmark $(BENCHMARK) --start`。校验：`ruff check`/`format --check` 通过（198 files）、contracts export 13 个通过、unit+contract+golden **1063 passed**、integration **133 passed**（修复 `test_ms1_store` 表集合与 `test_ms4_prep` 硬编码旧 head）、web `typecheck`/`build` 通过 | 真实基准评测实现留待 T5-5；Docker 沙箱实现留待 T5-1；评测路由当前为 501 桩；契约文档与 fixture 已冻结 |
| 2026-12-27 | MS5 Wave 5.1–5.2 + 真实 browser-use 演示 + 原型 v0.7–v0.9 对齐 | 提交 `8efaebc`（62 files）：T5-1 Docker 沙箱（`runners/sandbox.py`/`traceproof_runner/sandbox_job.py`/代理与真实镜像 `docker/runner.Dockerfile`，`docker/runner.digest` 回填本机 image_id）；T5-2 browser-use/playwright 精确 pin、`uv.lock` 与 `test_browser_use_contract.py` + `docs/operations/browser-use-upgrade.md`；T5-3 证据分层保留（`evidence/retention.py`、`store.py`、CLI 清理）；T5-4 评测与设置页（`web/src/pages/EvalPage.tsx`、`web/src/api/eval.ts`）；T5-5 种子缺陷基准（`evaluation/`、`api/eval_routes.py` 5 端点、`cli eval`、`docs/reports/g5-3-benchmark-report.md`：repeat=2 检出率 16/16、误报 0/26、证据完整 42/42、一致性 1.0、门禁通过）；V8 沙箱接入生产 execution 与门禁负向测试；新增 `ExploreDemoPage` + `/api/explore-demo/*`，真实 `deepseek-v4.1-flash-1214`（`https://tokens.store/v1`）经 browser-use 驱动 demo SUT 跑通：9 步全 `ok`、8 张截图、52.5s，优惠券 CUT30 + 会员折扣后实付 ¥169.20 已支付；修复探索步骤无 URL 时被误标 `domain_not_allowed`。同时按原型对齐 Overview/Report/Workbench/Topbar。校验：`ruff check`/`format --check` 通过（224 files）、contracts export 13 个、unit+contract+golden **1259 passed**、integration **148 passed**、web `typecheck`/`build` 通过、真实浏览器与可见页面截图复核通过 | MS5 退出共 `T5-6` 仍需汇总 V8/V9/版本锁定/保留清理门禁证据并勾选 G5；真实环境开关保持默认关闭；评测页仍只读；演示页为 Phase 0 可选 `generate` 探索/手动演示的 browser-use 真实链路，独立 `explore` 任务仍不做 |
| 2026-12-27 | MS5 T5-6 门禁 + MS6 G6-1 试点接入 | 提交 `8efaebc` 后续文档：`docs/plan/project-execution-plan.md` G5 五项勾选并登记验收证据（MS5 定向 **180 passed**；`EVAL-261227-004` detection=1.0/false_positive=0.0/evidence=1.0/consistency=1.0；unit+contract+golden 1259 passed、integration 148 passed）；按用户指示试点项目采用当前开发项目 **TraceProof** 自身目标，复制并试点被测应用为内置 demo SUT（外部应用未就绪，按计划降级并顺延）：新增 `examples/pilot/setup_pilot.py`（幂等创建项目 `traceproof` / 应用 `demo-sut` / 环境 `demo` / 凭据引用 `CRD-000001` / PRD 源 `SRC-WE4EXZ9Y` 锚点 36；刷新 health check `ok`、HTTP 200、60ms；secret 仅 keyring 不回显）与 `docs/pilot/pilot-g6-1.md`，`Makefile` 新增 `pilot-setup`；浏览器刷新复核项目切换器/总览显示 `TraceProof · 本地 demo SUT`、数据源 1 个/锚点 36/密钥 1 个、环境健康。J1/J2 生成入口 `traceproof task create --type generate --project traceproof --env demo --entry prd --file examples/prd/settlement.md`，回归入口 `traceproof run --set <set> --env demo --start`（集合由用例库/API 创建） | T6-2/G6-3 打包运维、T6-3/G6-2 两条旅程生成→回归→报告连续 3 次一致、T6-4/T6-5/T6-6 尚未开始；试点外部真实应用/账号与真实域名按 `docs/pilot/pilot-g6-1.md` §5 顺延 |
| 2026-12-27 | T6-2 G6-3 打包与运维 | 子代理完成 + Integrator 整合：新增 `docker/control.Dockerfile`（多阶段、非 root uid 10001、HEALTHCHECK、数据卷）、`docker/compose.yaml`、`docker/control.Dockerfile.dockerignore`、`docs/operations/operations.md`、`docs/release/v0.1.0.md`、`scripts/{setup,start_local,backup,restore,package}.py` 及 `install/start/backup/restore` 的 `.ps1`/`.sh` 包装；将 `python-multipart==0.0.37` 提升为 `backend/pyproject.toml` 直接依赖并刷新 `uv.lock`，移除 `scripts/setup.py` 与 Dockerfile 中临时补装。验证：脚本 `ruff check`/`py_compile` 通过；打包两次同 SHA-256（397 文件）；备份/恢复演练与坏归档错误码通过；热缓存干净临时副本 `install.ps1 --doctor-best-effort` 耗时 11.7s、doctor 7/7 PASS、启动+eval 10.59s | Docker build 因无法访问 Docker Hub 失败（镜像/容器未验证，P1 归档）；Linux/macOS bash 脚本未实际执行（无 bash/WSL）；「30 分钟新机」为热缓存临时副本，非真实新机；README 运维入口待 T6-4 合并 |
| 2026-12-27 | T6-3 G6-2 试点运行与缺陷修复 | 提交 pilot 驱动脚本 `examples/pilot/pilot_journeys.py` 与报告 `docs/pilot/pilot-g6-2.md`；修复 P0：demo SUT `GET /__demo/reset` + 用例首步重置、集合回归 enqueue 后调用 `start`、J2 `scenario_type=exception`、spec 重跑逻辑、去掉 `POST /api/runs` 禁止字段；J1 `TC-PILOT-J1-01@v3`、J2 `TC-PILOT-J2-01@v1` 经 PRD 锚点草稿→评审→编译→dry-run(2 attempts)→commit（cases-repo `6c94cc5` / `6698fc7`）；3 轮 6 次回归 `RUN-261227-002`~`007` 全部 `pass`、3/3 断言匹配、证据完整度 1.0、证据包 5 项；确认 verdict `VRD-261227-002`~`007`、解析人工待办 `HT-261227-002`~`007`，6 个任务 `succeeded`；`traceproof audit verify` 事件链 213 条/审计链 96 条 OK；`project-execution-plan.md` G6-2 门禁勾选 | 真实模型 `POST /api/generate/decompose` 返回 200（26.09s）生成 3 个候选，但标题冗长、steps 为空、无锚点，未采纳（质量 P1 归档）；试点两条旅程为正路径，检出/误报沿用 V9 `EVAL-261227-004`；run summary 缺 run 级 verdict 字段（P2）；模型候选质量、Docker 构建与试点缺陷注入列为 Phase 1 待办 |
| 2026-12-27 | T6-4 G6-4 文档同步 | T6-4 子代理完成：新增发布说明、变更记录、PRD 追溯、架构偏差、编排决策；重写 README；同步 operations/known-limitations；Integrator 并行同步版本号 `0.1.0`、`e2e_smoke.py` 接线、WorkbenchPage 项目上下文 | 未 commit/tag；T6-4 只核对文档/CLI 帮助，测试与 E2E 由 Integrator 后续实跑；文档中待收口状态由 T6-6 更新 |
| 2026-12-27 | T6-5 G6-5 复盘 | T6-5 子代理产出 `docs/release/v0.1.0.md`：按部件指标 vs 门槛、风险 R-1–R-4 / I-1–I-6、P-1–P-4、K-1–K-18 归档，给 M0–M4 Phase 1 排期 | 未改代码/共享文件；未 commit/tag；不把未验证项写为通过 |
| 2026-12-27 | T6-6 最终门禁与发布（Integrator） | 最终 HEAD 复验：`ruff check`/`format --check` 通过（224 files）、unit+contract+golden **1259 passed**、integration **148 passed**、V8 定向 **84 passed**（0 skipped）、contracts export check 13、web typecheck/build 通过、`audit verify` 事件链 213/审计链 96 OK、`e2e_smoke.py` PASS（version=0.1.0/8 routes）、打包清单 version=0.1.0/405 文件；版本号 0.1.0；创建本地 **带偏差发布 tag `v0.1.0`** | `doctor` 带 `AI_DASHSCOPE_API_KEY` 7/7，独立校验 shell 未带 key 时 model 项 FAIL；G6 第 1/3 项与 DoD 第 6 条（真实新机 30 分钟冷启动）保留未勾；Docker 控制面、bash 脚本、人工耗时、真实模型候选等偏差如实保留；本机无 `make`，用等价命令；Phase 1 遗留见复盘 |
| 2026-12-27 | 文档合并清理（Integrator） | 设计文档收敛为 `docs/design/product-requirements.md`（PRD v0.6 + 五入口流程/场景来源/原型评审）与 `docs/design/architecture.md`（架构 v0.3 + 证据/安全/流程/ADR/任务编排）；移除 8 个旧设计文档与 `project-workbench.html`，同步 README、执行计划、偏差/追溯/限制文档与代码 docstring 引用；本地链接检查 148 项无缺失，ruff 通过，两轮确定性打包一致（399 文件） | 工作树改动待提交；历史变更记录中保留旧文件名仅作来源说明 |

---

<a id="orchestration-decisions"></a>
## 附录：编排决策记录（原 orchestration-decisions.md）

> 合并说明（2026-12-27）：本附录由原 `orchestration-decisions.md` 并入，保留原章节编号与历史执行记录；附录中的“本文件/本文”仍指该原文档。

- 依据：[multi-agent-execution-plan.md](./multi-agent-execution-plan.md) §1–§11（Integrator 维护的计划与执行记录）、`docs/plan/project-execution-plan.md` 里程碑/门禁、`git log`（截至 `v0.1.0` 发布 commit，2026-12-27）与各 wave 交付记录。
- 性质：解释“为什么这样拆分/合并/取舍”，供复盘与 Phase 1 复用；**不替代**计划文档中的任务卡、门禁勾选与状态表。T6-4 未修改 `docs/plan/project-execution-plan.md`、`docs/plan/multi-agent-execution-plan.md`、`docs/release/v0.1.0.md`（T6-5 负责）。

### 1. 组织与硬规则
| 决策 | 内容 | 理由 | 落地/例外 |
|---|---|---|---|
| 唯一共享写者 | Integrator（lead）是共享文件唯一写者，并负责派发、合并、集中 review、串行门禁、提交与最终答复 | 多 lane 并行时最容易互相覆盖的是 schema/路由注册/配置/依赖/CLI/前端公共层 | 共享文件清单见 §2；lane 不写共享文件，只提需求由 Integrator 在预备波次落地 |
| 文件所有权隔离 | 每个 lane 独占一组服务/路由/测试/页面/API 文件与页面级 CSS；页面样式由页面 TSX 直接 import CSS，不改 `index.css` | 让同一消息内并发派发可无冲突合并 | 路由/模型/迁移/依赖/配置/CLI/`client.ts`/`routes.ts`/`index.css` 例外归 Integrator |
| 并发与派发 | 同一波次并发子代理 ≤ 6（系统上限 8，为 Integrator 和集中 review 留余量）；brief 必须自包含（现状、独占文件、只读文件、契约、验收、禁止项） | 降低上下文返工与探索空转；不阻塞等待 | 计划要求同一消息并发派发后结束回合，完成通知作为新回合；禁止 `wait_agent` 空等 |
| 路由（模型/档位） | 计划 §1 早期写法是显式 `provider: ling-tuo` + `model: deepseek-v4.1-flash`（实现/审查 high、协调/检索/文档 low、max 只给硬算法/疑难缺陷）。**现行执行规则**：子代理 brief 默认不写 `provider`/`model`/`reasoning_effort`，继承当前模型与推理档位；只有确需在允许列表内换模型时成对写 `provider`+`model`（可带档位） | 避免旧计划路由字段与现行继承规则冲突，减少无效换模/档位约定 | T6-4 本轮按现行规则派发（未写路由字段）；计划文档 §1 的旧写法由 Integrator 决定是否同步；这不是能力/门禁变更 |
| 集中 review 与修复上限 | 每一波/里程碑只做**一次集中 review**，只覆盖 diff 关键点 + 验收标准，不重读全仓；失败由对应 lane 修复**最多 1 轮**，同一意见两轮不收敛即停下报告卡点 | 防审查瓶颈与修复空转；并行收益不被逐任务 review 吃掉 | MS3 Wave 3.3 review 修复（`85876e8`）为典型一次集中修复；未收敛项转遗留/阻断，不继续空转 |
| 提交/tag 策略 | 同目录由 Integrator 集中合并与提交；lane 默认不 `git commit`、不打 `git tag`，交付清单+验证输出 | 避免同仓并发写与历史分叉；审计链可用独立 worktree/分支但不改共享文件 | T6-4 明确不 commit/tag；`v0.1.0` 本地带偏差发布 tag 已由 Integrator/T6-6 创建 |
| 门禁串行边界 | 里程碑门禁保持串行（合并 → 集中 review → 跑门禁/演练 → 提交 → 下一里程碑）；不跨里程碑预研（默认禁止，除非负责人明确批准） | 防止前一阶段未验收即扩大并行面 | 计划 §8/§9；预备波次可按计划提前准备无状态/文档粗稿，但不替代门禁 |
| 测试与运行隔离 | 集成测试（固定端口/共享 `data/` 风险）只由 Integrator 串行跑 `make test-int`；lane 只跑定向单测/契约测试；Web lane 跑 `typecheck`，`pnpm build` 由 Integrator 串行执行；集成测试默认不触碰共享 `data/` | 避免固定端口、SQLite/目录与 `web/dist` 竞争 | 见计划 §2.2；T6-4 只做文档与 CLI 帮助核对 |

### 2. 共享文件与前置波次（冲突治理）
**共享文件唯一写者（Integrator）**：`backend/traceproof/db/models.py`、`backend/migrations/versions/*`（每里程碑一次迁移，由 `T*-P0` 完成）、`api/app.py`、`api/errors.py`、`config.py`、`config.toml`、`cli.py`、`pyproject.toml`、`uv.lock`、`web/src/api/client.ts`、`web/src/router/routes.ts`、`web/src/index.css`、`Makefile`、`docs/plan/multi-agent-execution-plan.md`、`docs/plan/project-execution-plan.md`。

| 里程碑 | 预备波次（串行） | 预备内容 | 效果/取舍 |
|---|---|---|---|
| MS3 | T3-P0 | 迁移 `0003_ms3_generation`、依赖锁定、路由骨架、3 契约冻结（`docs/contracts/ms3-api-contract.md`）、fake gateway/fixtures、CLI 桩、配置 | 把 schema/依赖/路由注册一次定型，Wave 3.1/3.2 才能 5+4 lane 并行 |
| MS4 | T4-P0 | 迁移 `0005_ms4_prep`（从 `0004_ms3_case_source_task` 顺延）、16 路由 501 桩、`docs/contracts/ms4-api-contract.md`、fixtures、Runner 配置、CLI 桩 | 16 路由骨架统一错误信封；避免 T4-1..T4-8 写共享路由注册 |
| MS5 | T5-P0 | 迁移 `0006_ms5_prep`（计划原写 `0005_ms5`，因已占用顺延）、`eval_routes` 501 桩、`docs/contracts/ms5-api-contract.md`、benchmark fixture、`[sandbox]`/保留配置、CLI eval/cleanup 桩、`make bench` 接线 | 评测/沙箱/证据保留并行开发时不抢共享 schema；`core/contracts/eval.py` 不进 v0 schema 导出以保持 13 项 |
| MS6 | W6.1 无需大预备 | T6-1（试点接入，Integrator 主导）+ T6-2（打包运维，Docs/Infra）并行；`Makefile` 运维目标仍由 Integrator 加 | T6-2 独占 `docker/control.Dockerfile`、`scripts/*`、`docs/operations/operations.md`、`docs/release/v0.1.0.md`；README 最终合并明确留给 T6-4 |

### 3. 波次编排与关键交付（MS3–MS6）
#### MS3 可生成（5 lane → 4 lane → 集成）- **W3.1**：T3-1 ModelGateway（网关/预算/记账）、T3-2 项目/应用/环境/密钥/PRD 来源、T3-3 browser-use Adapter/候选去重、T3-4 Sources 前端、T3-5 黄金集/evaluate；提交 `e4ee11c`（596 unit/contract/golden、integration 51）。
- **W3.2**：T3-6 拆解/候选确认、T3-7 Spec 评审/diff/守卫、T3-8 编译/dry-run/入库/回滚、T3-9 生成工作台；提交 `a3a5233`（753 / 53）。
- **W3.3**：Integrator 接线 budget `blocked/budget_exceeded`、真实模型黄金集标定、一次集中 review；review 修复 `85876e8`（迁移 `0004_ms3_case_source_task`、V4 重置链路、预算预留/结算、dry-run 同事务写完、golden 未映射候选显式记录、502 不回显上游原文）→ `0e913ca` 真实标定（16/16 引用、3/3 空断言拦截、0 泄漏、5/14 adoption、约 $0.005091）。

#### MS4 管得住（5 lane → 3 lane → 集成）- **W4.1**（`3dbb436`）：T4-1 用例库、T4-2 断言库/定位器、T4-3/T4-4 Runner 并行分片与重试/flaky、T4-5 用例库/执行页前端（多轮按原型截图返工）。
- **W4.2**（`3ea5588`）：T4-6 集合规则求值、T4-7 清单/基线、T4-8 等接口。
- **W4.3**（`d1d5d66`）：T4-8 多 Run 编排/写回/CLI `run`、补齐 ms2 多用例聚合、`docs/contracts/ms4-api-contract.md` 更新。
- **T4-9**（`76da85f`）：原型 v0.7–v0.9 UI 对齐、`reporting.py`、JUnit、集合求值锁/归档集合/五态累计修复；G4 门禁勾选（unit+contract+golden 1057、integration 126）。

#### MS5 护栏与评测（4 lane 并行 → 串行基准/门禁）- **W5.1/W5.2**：T5-1 Docker 沙箱（每任务容器 + 负向验收）、T5-2 browser-use/Playwright 精确 pin + 契约测试 + 升级文档、T5-3 证据分层保留/清理、T5-4 只读评测页；T5-5 种子缺陷基准、`docs/reports/g5-3-benchmark-report.md`；同时落地真实 browser-use 演示页 `ExploreDemoPage` + `/api/explore-demo/*`（真实模型 deepseek-v4.1-flash-1214 经 browser-use 驱动 demo SUT，9 步 ok、8 截图、52.5s）并修复无 URL 步骤误标 `domain_not_allowed`（`8efaebc`）。
- **T5-6/门禁**：V8 沙箱接入与负向、V9 `EVAL-261227-004`（repeat=2；detection 1.0、FP 0.0、evidence 1.0、consistency 1.0）、版本锁定/契约测试、证据保留清理；定向 180、unit+contract+golden 1259、integration 148（历史记录）；真实环境开关保持默认关、评测页只读。

#### MS6 试点与发布（并行 2 → 串行试点 → 并行 2 → 串行门禁）- **W6.1**：T6-1 试点接入（Integrator 主导；真实应用/账号/域名未就绪 → 按计划降级 demo SUT，项目 `traceproof`/应用 `demo-sut`/环境 `demo`、PRD 锚点 36、凭据 `CRD-000001`、健康 ok/200/60ms；`docs/pilot/pilot-g6-1.md`）与 T6-2 打包运维并行（scripts/Docker/compose/operations/known-limitations；`Makefile` 运维目标由 Integrator 在 `720de3c` 补齐：`setup`、`start`、`backup`、`restore`、`package`）。
- **W6.2**：T6-3 G6-2 试点运行；按缺陷动态派生 fix 子代理（demo SUT `GET /__demo/reset`、集合回归 enqueue→start、J2 场景类型改 `exception`、Spec 重跑逻辑、去掉 `POST /api/runs` 禁止字段），Integrator 整合；J1 `TC-PILOT-J1-01@v3`、J2 `TC-PILOT-J2-01@v1`，3 轮 6 Run `pass`、3/3 matched、证据完整度 1.0、VRD/HT 002–007、audit 213/96；真实模型拆解 200/26.09s/3 候选但质量 P1 未采纳。
- **W6.3**：T6-4（文档与发布：README + 发布说明/变更记录/PRD 关联/架构偏差/编排决策/operations/known-limitations 同步）与 T6-5（复盘 `docs/release/v0.1.0.md`）并行；两者互不写对方文件，均不 commit/tag。
- **W6.4**：T6-6 最终门禁 + `v0.1.0` tag + 发布 commit（2026-12-27 由 Integrator 完成；最终 HEAD 复验 1259/148/84 passed、contracts 13、E2E PASS、audit 213/96 OK，版本 0.1.0；本地带偏差发布，G6 第 1/3 项保留未勾）。

### 4. 关键取舍与决策理由
1. **预备波次优先于扩 lane**：把迁移、路由注册、契约、依赖、配置集中到 `T*-P0`，宁可里程碑开头多一个串行前置，也不让 4–5 个 lane 争抢 `models.py`/`app.py`/`cli.py`；MS4/MS5 的迁移编号顺延（0005/0006）就是“每个里程碑一次迁移、按实际 head 追加”的直接结果，不是需求变更。
2. **前端接口契约 + mock 先行**：前端 lane 不等后端实现，按冻结契约与 mock 开发，后端合入后一次联调；代价是原型/真实接口对齐返工（MS4 多轮原型 UI 对齐），收益是后端并行期间前端不阻塞。
3. **一次集中 review + 1 轮修复**：按波次而不是逐任务 review；MS3 用一次集中 review 集中修复（`85876e8`），MS4/MS5 同样以集中门禁收口；同一意见两轮不收敛即停止，防止把并行收益耗在 review 往返上。
4. **路由字段默认继承**：早期计划把模型路由写进 brief；现行全局规则改为默认不写、继承当前模型/档位，只在确需切换时成对指定。这样派发模板更稳定，档位调整集中在显式场景；保留旧计划文字作为历史记录，由 Integrator 决定是否更新。
5. **真实试点降级而非伪造完成**：外部真实应用/账号/域名未就绪时按计划降级 `demo-sut` 并记录顺延；试点 Spec 由脚本按 PRD 锚点构造并走完整 Spec 链路，真实模型候选质量不足单列 P1，不把试点包装成“真实模型自动生成成功”；检出率/误报率引用 `seed-demo` 基准 `EVAL-261227-004`，不冒充实测真实业务缺陷。
6. **安全默认值与验证边界不降级**：真实环境开关默认关、沙箱默认关、评测页只读；Docker 镜像构建受网络限制时只记录 compose 静态校验通过，并明确“镜像/栈未构建验证”；热缓存临时副本验证不等同裸机新机验证。
7. **文档责任拆分**：T6-2 交付 `operations.md`/`known-limitations.md`/脚本与 Docker 交付物（并登记由 T6-4 合并 README）；T6-4 独占 `README.md` 与发布类 docs（发布说明、变更记录、PRD 关联、架构偏差、编排决策）；T6-5 独占 `retrospective-v0.1.md`；计划/执行记录与共享 Makefile 始终归 Integrator。这样避免文档 lane 与打包 lane 并发互改。
8. **提交与发布权集中**：lane 只交改动与证据，由 Integrator 统一提交；tag 与版本收口在 T6-6，避免各 lane 自行打 tag 造成发布状态不一致。

### 5. 遗留与待 Integrator 处理
- **T6-5 复盘**：`docs/release/v0.1.0.md` 已由 T6-5 产出，本 lane 不改；需在 README/发布说明索引中引用（已索引）。
- **T6-6 最终门禁与发布**：已逐条核对 `docs/plan/project-execution-plan.md` §2.3 DoD、G0–G6 门禁与 `make e2e`；发布版本号已同步为 `0.1.0`，本地 tag `v0.1.0` 已创建（带偏差发布：新机 30 分钟冷启动未实测，G6 第 1/3 项与 DoD 第 6 条保留未勾；Docker 控制面/bash/人工耗时等见发布说明）。`e2e_smoke.py` 实跑 PASS。
- **P1/P2 遗留**（详见 `release-notes-v0.1.0.md` §4、`known-limitations.md`）：真实模型候选质量 P1；Docker 控制面镜像/compose 未构建运行验证；`GET /api/runs/{id}` summary 缺 run 级 verdict 字段（P2）；试点缺陷注入未做；真实环境/沙箱默认关；Linux/macOS bash 脚本与冷启动未验证。
- **计划文档同步**：`docs/plan/multi-agent-execution-plan.md` 的基线、路由规则与 T6-4/T6-5/T6-6 执行记录已由 Integrator 在 T6-6 同步；本 lane 未改计划/执行日志。
- **Makefile/代码差异**：T6-4 仅核对 README 命令与实际入口，未发现需改代码/测试/配置/Makefile 才能对齐文档的项（运维入口已在 `720de3c` 增加）；本 lane 未 commit/tag。
