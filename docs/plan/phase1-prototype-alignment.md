# Phase 1 原型对齐与真实性计划

> 制定日期：2026-12-27  
> 基准：`docs/design/prototype/index.html`（v0.9，8 页）与 `docs/release/v0.1.0.md`（Phase 0 已知偏差）  
> 触发：用户确认「按规划进行」（2026-12-27）  
> 目标：先消除「页面上像支持、实际靠 mock/占位」的真实性缺口，再逐页补齐原型能力和 Phase 1 工程项。

## 0. 结论

- Phase 0（v0.1.0）已经形成可运行的 PRD → 生成 → 用例库 → 回归 → 证据/判定 → 报告主链，但**前端与原型差距分为两类**：一类是「后端已有能力、前端未接线/被 mock 掩盖」，另一类是「原型有交互、后端尚缺契约或数据模型」。
- 第一类问题会误导对系统真实能力的判断，优先级高于补新页面。Phase 1 先做 **阶段 A：真实性修复**，再做 **阶段 B：原型能力补齐**，最后把 **阶段 C：Phase 1 工程与质量项**（真实环境/安全、模型生成质量、缺陷注入/运维）纳入正式门禁。
- 任何页面默认不得因接口失败而静默切换到 mock；演示数据只能通过显式 `?mock=1`（或等价显式开关）启用，并在界面上标注「演示数据」。
- 能力若后端尚未提供（例如删除用例、批量导入、集合级基线、PRD/文档/CI 入口），前端应禁用/隐藏并诚实说明，不得用占位 toast 或假数据冒充。

## 1. 差距分类

### 1.1 真实性 / 数据链路（阶段 A 解决）

| 问题 | 现状 | 处理 |
|---|---|---|
| 运行列表缺失 | 无 `GET /api/runs`；Exec 首屏请求 404 后自动降级 mock 并粘住 | 新增列表 API；Exec 默认走真实 API，仅显式 `?mock=1` 只读演示 |
| 执行创建被 mock 兜底 | `createRun` 单条写接口失败也可能回退 mock | 写操作只提交真实 API，失败展示错误；演示模式禁止写入 |
| 用例库写入口占位 | 新建用例、编辑 Spec、运行用例/集合、查看报告、删除、导入等靠 `notifyPending`/本地 mock | 接通用例创建、版本编辑、真实运行与报告跳转；无接口项禁用并说明；去除静默 mock 降级 |
| Report 任务列表未按项目 | `GET /api/tasks` 无 project 过滤；Report 使用全量任务 | tasks API 增加 `project_id`；Report/Overview/Exec 按当前项目加载 |
| 项目上下文只在部分页面生效 | Sources 页面自管项目；其他页各自 mock/全量 | 统一使用 `useProject()`，切换项目后数据页重载；`ReportPage` 支持 `runId`/`taskId` 别名 |
| Eval 默认可能静默降级 mock | 评测页面/API 封装存在自动 mock 分支 | 默认真实 API，仅显式演示开关；平台级基准语义在页面标注 |
| 端到端测试对 404 放行 | `scripts/e2e_smoke.py` 忽略 `GET /api/runs` 404 | 去掉豁免，并断言 Exec 真实列表已加载、项目切换生效、报告别名入口可用 |

### 1.2 原型能力缺口（阶段 B 及以后逐项补齐）

- **导航与页面**：原型为 8 页（总览、工作台、PR/评审、用例库、执行、报告、数据源、评测/设置）；当前实现以 `#/explore` 替代 PR 页（独立 explore 任务尚未接入，`#/explore` 仅手动演示）。是否引入 `#/prs` 需先定义 PR 模型、来源与集成方式，不先做纯前端页面。
- **五入口与生成工作台**：工作台当前真正可用的入口为 PRD 与听写；PR/文档/CI 入口为 P1 占位卡。AI 预审、browser-use 探索轨迹、编译产物预览尚未接入。
- **总览**：环境就绪状态（应用/环境/健康检查/依赖）与待人工处理队列的完整聚合尚未齐全；总览行目前不完全可点击。
- **数据源**：缺少连通性测试、KPI 筛选、审计视图、保管库等原型的完整交互；目前只保留项目/应用/环境/密钥/来源 CRUD 的真实 API。
- **报告与执行**：PDF 导出（P1）、JUnit 导出、报告 runId 入口与运行级汇总仍缺；运行级 `verdict` 字段在 Phase 0 有意后置。
- **评测**：页面只读，不提供原型中的「运行评测」按钮；评测运行由 API/CLI 触发。

### 1.3 Phase 1 工程项（阶段 C）

- 可复现构建与容器化：Docker 控制面/runner 镜像、bash 入口、CI 门禁。
- 真实环境与安全：真实环境开关、凭据/隔离、V8 沙箱验收。
- 模型生成质量：真实模型拆解质量、黄金集标定与验收（目标 ≥60%）。
- 缺陷注入与运维：试点缺陷注入、故障分类、成本/指标、审计与备份恢复演练。

## 2. 推进顺序

### 阶段 A：真实性修复（已完成，2026-12-27）

| 编号 | 内容 | 主要范围 | 验收 |
|---|---|---|---|
| A1 | 运行列表 API 与 Exec 真实链路 | `backend/traceproof/api/run_routes.py`、`web/src/api/exec.ts`、`web/src/pages/ExecPage.tsx` | `GET /api/runs` 契约/测试；Exec 默认真实列表；接口失败不回退 mock；显式演示只读 |
| A2 | 用例库真实读写与运行接线 | `web/src/api/library.ts`、`web/src/pages/LibraryPage.tsx` | 新建/编辑/运行用例与按集合运行走真实 API；删除/导入/基线诚实标注；无静默 mock |
| A3 | 项目上下文贯穿 | `web/src/context/ProjectContext.tsx`、`web/src/api/report.ts`、Overview/Report/Sources/Eval 页面 | 切换项目后各页按当前项目重载；tasks/runs 过滤正确；Eval 明确平台级语义 |
| A4 | E2E 与报告入口强化 | `scripts/e2e_smoke.py`、`web/src/pages/ReportPage.tsx` | 删除 `/api/runs` 404 豁免；断言 Exec 真实列表、项目切换、`runId` 入口 |
| A5 | 文档与验收记录 | 本文件、README、相关契约文档 | 计划/偏差/验证命令与结果可追溯 |

**阶段 A 验收命令**

```bash
uv run --directory backend ruff check .
uv run --directory backend ruff format --check .
uv run --directory backend pytest -q tests/unit tests/contract tests/golden
uv run --directory backend --group runner pytest -q tests/integration
uv run --directory backend traceproof contracts export --check
pnpm --dir web typecheck
pnpm --dir web build
make e2e   # 需启动控制进程并具备带证据+判定的试点数据
```

### 阶段 B：原型能力补齐（B1/B2/B3/B5 已交付，B4 延后）

按依赖排序，先补「后端已有、页面缺失」，再补「需新契约/新模型」：

1. **B1 执行与报告完善**：运行进度/成本/判定汇总在列表与详情一致；JUnit/PDF 导出；报告按 run/task 深链与空态。
2. **B2 数据源与总览**：来源连通性测试、健康状态聚合、环境就绪清单、待人工任务直达；审计视图（P1）。
3. **B3 生成工作台补齐**：任务列表、五入口状态、AI 预审、探索轨迹与编译产物预览（依赖后端事件/产物契约）。
4. **B4 PR/评审页**：先确定 PR 数据源与模型（平台 PR API/仓库集成/手工导入），再决定是否上线 `#/prs`。
5. **B5 交互细节**：原型中的导航徽标、空态/错误态、可点击旅程、深链、可访问性回归。

> 交付状态（2026-12-27）：B1、B2、B3、B5 已实现并通过验证；B4 按 §3 决策延后，未新增 `#/prs`。验收证据见 §5。

### 阶段 C：Phase 1 工程与质量（与 B 并行但独立门禁）

1. Docker 控制面与 Runner 镜像构建、bash 入口、CI 复现。
2. 真实环境接入与安全门槛（真实应用/账号/域名就绪后启用）。
3. 模型生成质量：拆解候选的 steps/断言/锚点完整度、黄金集标定（当前 35.7%，目标 ≥60%）。
4. 缺陷注入与运维：试点缺陷注入、失败归因、成本与稳定性指标、备份恢复演练。

## 3. 关键决策与边界

- **Eval 为平台级基准**：`EvalRunRow` 无 `project_id`，MS5 契约定义评测为 `seed-demo` 平台级只读视图。阶段 A 不伪造项目过滤，不新增迁移；页面只显示当前项目上下文并标注「平台级基准，不随项目隔离」。这是相对最初设想的**已记录偏差**。
- **mock 仅显式启用**：默认数据源为真实 API；`?mock=1`（或 `?mock=true`）仅用于演示，优先只读；真实请求失败必须展示错误和重试，不得自动切换。
- **无接口能力不假装**：删除用例、批量导入、集合级基线、PR 页等在后端契约/数据模型就绪前保持禁用或隐藏，并给出清晰说明。
- **B4 PR/评审页延后（调研结论）**：当前没有 PR 实体、PR API 或可运行的 `PR_ISSUE` 入口（`CreateTaskRequest.type` 仅 `generate|regression|eval`）；原型中的 PR 列表/差异/评论/一键生成与 PRD 的 L3 线索语义（PR 号必填、默认 0 草稿、只重测既有用例或进入候选池）也不一致。阶段 B 不新增 `#/prs`，保留 `#/explore`；如后续确需 PR 信息，先由产品确认数据源（手工链接 / 本地评审记录 / GitHub/GitLab 集成）与边界，再设计契约。不得用假数据占位。
- **B4 最低风险方案（基于现有数据模型）**：
  - 现状约束（已核对）：`TaskType.DIAGNOSE`、`Entry.PR_ISSUE`、`SourceType.PR_ISSUE` 已在 `backend/traceproof/core/contracts/enums.py` 声明（`ALLOWED_ENTRIES[Diagnose] = {pr_issue, ci_failure}`），但可运行路径被关闭——`CreateTaskRequest.type` 仅允许 `generate|regression|eval`（`backend/traceproof/api/task_routes.py:34`），`ensure_supported` 仅放行 `PHASE0_TASK_TYPES`（`backend/traceproof/orchestrator/planner.py:97-100`），`SourceKind` 仅 `prd|dictation|upload|manual|url`（`backend/traceproof/core/contracts/ms3.py:36`），无 PR 实体/表/API。
  - **方案 0（当前采用，风险最低）**：不上线 `#/prs`；PR 线索仅通过现有任务 `source` 自由文本（如 `PR-88`）或来源 `meta` 留存；工作台 PR/文档/CI 入口保持 P1 禁用并给出说明。不新增表/迁移/契约，不造假。
  - **方案 1（若产品确认需要 PR 页面）**：先做只读「PR 线索」视图——在来源模型中新增 `pr_issue` 类型（或约定 `meta.kind=pr_issue` + `meta.url/ref`，字段先由产品确认，需新增迁移/契约版本/测试），`GET /api/...` 只读列出线索及其关联任务/最近报告；`#/prs` 只渲染这些真实记录。不承载评论/差异抓取/一键生成；`diagnose` 任务的阶段模板与去向（`STAGE_TEMPLATES`/`_CONFIRM_TARGET` 尚未覆盖）待作为独立里程碑，不随该页面启用。
  - **方案 2（平台集成）**：GitHub/GitLab PR API 拉取标题/差异/评论并回写状态，需要凭证管理、网络权限与真实仓库，成本/风险最高，不进入 Phase 1。
  - 推荐：保持方案 0；若试点确实需要 PR 上下文，先按方案 1 立项只读线索。
- **不覆盖历史发布记录**：`docs/release/v0.1.0.md` 保留 Phase 0 事实；Phase 1 的新计划、偏差与验证结果记录在本文件及 README 状态中。

## 4. 风险与依赖

| 风险/依赖 | 影响 | 应对 |
|---|---|---|
| 真实模型质量不足 | 生成工作台仍依赖人工修整候选 | 阶段 C 单独做黄金集与候选完整度验收，不用 UI 掩盖 |
| PR/文档/CI 入口缺后端模型 | 原型 5 入口无法全部真实化 | B4 已延后；待产品确认 PR 数据源与 L3 语义边界后再补契约，其余入口保持诚实说明 |
| 真实环境/账号未就绪 | 真实环境开关无法验证 | 阶段 A 只解决 demo 路径真实性；真实环境按阶段 C 门禁推进 |
| E2E 依赖试点数据 | 无证据+判定数据时 e2e 会按设计失败 | 运行前先 `make pilot-setup` 与试点旅程；CI 中准备最小 fixture |
| 多页并行修改 | 共享 API 类型/导出冲突 | 阶段 A 按文件所有权拆分；合并后统一 `typecheck`/`build`/review |

## 5. 执行记录

| 日期 | 事项 | 结论/证据 |
|---|---|---|
| 2026-12-27 | 用户确认按规划推进 | 启动阶段 A；并行实现后端 API / Exec / 用例库 / 上下文与报告页；E2E 与文档同步修改 |
| 2026-12-27 | 阶段 A 实现 | A1 新增 `GET /api/runs` 与 Exec 真实链路；A2 用例库真实读写/运行接线；A3 项目上下文贯穿与 Report 深链；A4 E2E 去除 `/api/runs` 404 豁免；A5 文档同步 |
| 2026-12-27 | 阶段 A 验证（通过） | `ruff check`/`format --check` 通过（224 files）；unit/contract/golden **1259 passed**（224.61s）；integration **150 passed**（331.42s）；契约新鲜度校验通过（13 contracts）；`pnpm typecheck`/`build` 通过；E2E PASS：project=`traceproof`、task=`TASK-261227-009`、run=`RUN-261227-007`、routes=8、elapsed=3.09s（项目切换、`GET /api/runs?project_id=` 200、报告 `runId` 深链、证据截图与人工确认面板） |
| 2026-12-27 | 环境备注与偏差 | 当前 Windows 会话无 `make` 命令，按 Makefile 等价命令逐项执行；旧 14:02 启动的 8765 控制进程已重启以加载新代码。Eval 仍为平台级基准（无 `project_id`，不伪造过滤）；阶段 B/C 尚未启动。 |
| 2026-12-27 | 阶段 B 启动与 B4 决策 | 并行调研 B1–B5；B4 结论为延后 `#/prs`（无 PR 模型/接口，原型与 PRD 语义冲突），保留 `#/explore`，待产品确认 PR 数据源后再评估；其他 B 项进入实现。 |
| 2026-12-27 | 阶段 B 实现（B1/B2/B3/B5） | B1：运行 summary 的 run 级 `verdicts`/`verdict` 与用例状态规范化（API `pending→queued`/`pass→passed`/`fail→failed`），报告 run/task 深链、JUnit/打印、`case` 定位；B2：总览就绪检查与人工队列直达、真实来源连通性说明、`deleteCredential` 路径修复；B3：工作台任务列表/新建拆解/探索与编译元数据时间线（AI 预审标为待契约，不伪造）；B4：延后并给出基于现有数据模型的最低风险方案（§3）；B5：顶栏去原始 hash、Report `case` 与 Library `journey` 深链、Overview 旅程链接、通用对话框焦点陷阱/Esc/ARIA。 |
| 2026-12-27 | 阶段 B 验证（通过） | `ruff check` 通过、`ruff format --check` 通过（224 files）；unit/contract/golden **1259 passed**（250.10s）；integration **156 passed**（360.72s）；契约新鲜度校验通过（13 contracts）；`pnpm typecheck`/`build` 通过；E2E PASS：`routes=8`、`checks=12`、3.15s（项目切换、Exec 真实运行列表、报告证据/人工确认、`runId`、`case` 定位、`journey` 空态、顶栏无原始 hash）。 |
| 2026-12-27 | 阶段 B 环境与边界 | 重启 8765 控制进程以加载新后端（旧进程为增量实现前的版本）；B4 仍未上线；无数据库迁移；阶段 C 未启动；阶段 B 改动尚未提交。 |
