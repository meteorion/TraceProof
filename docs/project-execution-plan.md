# TraceProof 项目执行计划

> 版本：v2.0（架构师重写）· 2026-12-25  
> 依据：[功能基线 v0.6（PRD-lite）](./ui-test-platform-feature-map.md)、[五入口流程 v3](./generation-flows-by-source.md)、[场景来源梳理](./test-scenario-sources.md)、[系统架构优化 v0.3](./architecture-optimization-v0.3.md)（安全 / 证据 / 判定原则沿用 [架构 v0.2](./traceproof-system-architecture-2026.html)）、[任务编排方案](./task-orchestration-plan.md)、[原型 v0.6](./prototype/index.html)  
> 配套工作面板：[docs/project-workbench.html](./project-workbench.html) —— 与本文同一口径的里程碑甘特、WBS 看板、门禁 / 演练 checklist、风险与决策；离线可用、本地持久化、可导入导出。  
> 范围：从当前仓库（只有文档 + 单文件原型）到 **可日常自用的 TraceProof v0.1（Phase 0）**，并给出 Phase 1 / Phase 2 路线。  
> 定位：单人 / 1–3 人自用、本地优先、非商业化；不对接也不竞争任何企业 ALM / 测试平台。

---

## 0. 一页结论

| 项 | 结论 |
|---|---|
| 交付目标 | 1 个应用、2 条核心旅程，跑通“PRD → AI 拆解 → 确认点 → 草稿 → 评审 → 编译 → dry-run → 入库 → 按测试集回归 → 运行清单 → 证据 → 独立判定 → 人工确认 → 报告 → 基线” |
| 范围 | Phase 0 交付 PRD 中全部 **24 项 P0**（归属见 §2.1）；只做 PRD 生成入口 + `generate / regression / eval` 三类任务；口述文本可复用同一拆解管线但不设验收门槛；其余 4 个入口、DB / 日志 / 代码仓库证据、AI 预审、归因、JUnit 进 Phase 1 |
| 技术基线 | 架构 v0.3：**Python 3.12 单运行时**（FastAPI + 内嵌 worker + 进程内 ModelGateway / Evidence 校验）+ **Vite + React + TS 静态 SPA**（由控制进程托管）+ **Playwright Python**（pytest + `traceproof_runner`）编译 / 执行 + browser-use 探索 + SQLite WAL + 本地内容寻址证据 + Git 用例仓库 + **单 Runner 镜像双入口**（Docker 每任务容器）。不引入 Node 运行期、Redis / Celery / Temporal、LiteLLM Proxy、S3 |
| 节奏 | 施工 **76.5 人日 ≈ 15.3 周**（W1–W16）+ 15% 缓冲（11.5 人日）→ **单人全职约 17–18 周**；2 人按 A / B 拆分约 **11–12 周**。周计划与缓冲消耗见 §4.2 |
| 关键路径 | 契约 v0 与 S1–S4 spike → 编排内核 → 薄 Runner / 证据 / 判定 → AI 拆解 → 编译 → dry-run → 集合求值 → 运行清单 → Runner 完整版 → 沙箱 / 基准 → 试点。**两个最大不确定项：MS0 的 S1–S4 spike、MS3 的 AI 拆解质量** |
| 验收硬线 | 证据完整率 100%；运行清单留存率 100%；入库断言 100% 有 L1 原文或人工确认；空断言可存但评审 / 编译 / dry-run / 入库四道阻断；种子缺陷检出率 ≥70%、误报率 ≤10%；V8 沙箱验收通过前只允许 demo SUT 运行 |
| 首个被测对象 | 随仓库 demo SUT（结算页，8 个缺陷注入开关，含 AC-3：期望 `(218−30)×0.9 = ¥169.20`、实际 `¥196.20`）+ 示例 PRD；真实应用 MS6 接入；未就绪则以 demo SUT 发布 v0.1，不降级隔离 |
| 本期不做 | 其余 4 个入口；DB / 日志 / repo 证据；AI 预审；归因 Agent；JUnit；多角色 / 多租户 / 审批流；真实环境执行（V8 前）；生产数据入模型；自动弱化断言 / 删除用例 |

**相对 v1.1 的 6 处优化**

1. **补齐漏项并重估**：v1.1 漏了 MS0 的 S1–S4 技术 spike（2.5 人日）与 Vite Web 壳（1.5 人日），并低估 Runner 完整版与页面工作量 → 由 67.5 重估为 **76.5 人日**（+9.0，明细见 §4.4）；工期由 15–16 周改为约 17–18 周，不靠隐藏加班凑数。
2. **单人资源加载**：v1.1 把 MS0 的 7 人日放进 W1（单人一周只有 5 人日），且 MS3 / MS4 周次重叠 → 改为 5 人日 / 周的周计划（§4.2），里程碑起止与周末演示一一对应；缓冲单独排到 W16–W18。
3. **工作面板落地**：`docs/project-workbench.html` 已交付并列为 MS0 `G0-0`，使用规则见 §9.2；不再只有文字计划。
4. **对齐架构 v0.3**：§3 增加技术基线、ADR-17~24 → 工作包 → 验证的追溯、I1–I10 不变量 → 测试 / 演练的追溯；数据模型补 `stage_run` / `case_execution` / `attempt` / `human_confirmation`，对齐 PRD v0.6 的集合 / 清单 / 基线。
5. **门禁可勾选**：每个里程碑给出 G0–G6 逐条门禁（§5）与 V1–V9 演练（§7.2）；工作面板里就是同一份 checklist。
6. **接口、风险与失败分支**：§6 明确 Phase 0 的 API / CLI 切片与默认配置；§8 把架构风险 RK1–RK8 并入计划风险登记，并给出 S1–S4 不通过时的处理。

---

## 1. 起点与差距

### 1.1 已有资产

| 资产 | 版本 / 位置 | 状态 | 本期用法 |
|---|---|---|---|
| 功能基线 | [PRD-lite v0.6](./ui-test-platform-feature-map.md) | 9 模块 85 项：P0 24（28.2%）/ P1 40 / P2 21；四切片 A / B / C / D | 范围与优先级的唯一来源；24 项 P0 全部在 Phase 0 验收 |
| 来源与流程 | [test-scenario-sources.md](./test-scenario-sources.md)、[generation-flows-by-source.md](./generation-flows-by-source.md) v3 | 6 族 35 项来源；五入口共用「AI 拆解 + 确认点」 | Phase 0 实现 PRD 入口；候选 / 确认点 / 去重规则的依据 |
| 测试集模型 | PRD §M3“测试集与用例复用模型” | 用例 = 唯一可复用实体；测试集只存引用 / 规则；运行清单钉版本；基线指向清单 | 数据模型与验收 V5 / V6 的依据 |
| 系统架构 | [架构优化 v0.3](./architecture-optimization-v0.3.md)（安全 / 证据原则沿用 [v0.2 HTML](./traceproof-system-architecture-2026.html)） | 技术选型、ADR-17~24、I1–I10、QAS-1~7、S1–S4、演进触发条件 | 施工基线；§3 是其施工化收敛 |
| 任务编排 | [task-orchestration-plan.md](./task-orchestration-plan.md) | Task / Stage / Run / HumanTask / Artifact、状态机、阶段编排、API / CLI | MS1 内核直接实现；Phase 0 取 3 类任务 |
| UI 原型 | [prototype/index.html](./prototype/index.html) v0.6 | 7 页可交互：五入口拆解卡、集合模型、运行弹窗、报告确认；数据均为演示数据 | **冻结为交互与文案规范**；数据全部换真 API，不再扩建 |
| 项目工作面板 | [project-workbench.html](./project-workbench.html) v2.0 | 本计划的执行视图：甘特 / 看板 / 门禁 / 风险与决策 | §9.2 的进度与门禁记录工具 |

### 1.2 真实缺口（Phase 0 要补的）

| 缺口 | 现状 | 本期补齐（WBS） |
|---|---|---|
| 无可运行代码 | 只有 docs 与单文件原型 | monorepo、Web 壳、`doctor` → G0-1 ~ G0-3 |
| 契约未固化 | 对象与文案散落在原型 HTML | 契约 v0 + JSON Schema 导出 → G0-4 |
| 无演示被测物 | 无 | demo SUT（8 个缺陷开关）+ 示例 PRD → G0-5 |
| 技术假设未验证 | browser-use 版本、自建薄 Runner 未实测 | S1–S4 → G0-6（§8.3） |
| 无持久化与任务内核 | 原型用内存 `state` | SQLite + 状态机 + 内嵌 worker + 租约恢复 → MS1 |
| 无真实执行与证据 | Runner / Evidence / Verdict 是演示文案 | 薄 Runner + Evidence Pack + 断言 / 判定引擎 → MS2 |
| 无真实 AI 拆解 | 拆解卡写死，改原文不重算 | ModelGateway + PRD 锚点解析 + 拆解 + 确认点 + 候选池 → MS3 |
| 无真实资产库 | 集合 / 版本 / 引用是前端演示 | 用例库 / 版本、集合求值、运行清单、基线 → MS4 |
| 无隔离与评测 | 无沙箱、无种子缺陷基准 | Runner 沙箱、8 缺陷基准、指标 → MS5 |

---

## 2. 范围与完成定义

### 2.1 P0 24 项按里程碑归属

| 里程碑 | 切片 | P0 功能（24 项全覆盖） | 对应工作包 |
|---|---|---|---|
| **MS0** | 地基（无直接 P0 验收项） | 为 M1-1 / M1-6 / M3-2 / M4-2 提供契约、demo 环境与镜像基线 | G0-1 ~ G0-6 |
| **MS1** | 内核（无直接 P0 验收项） | 为 M2-6 评审、M3-5 执行、M4-2 触发提供 Task / Stage / HumanTask / Event 底座 | G1-1 ~ G1-5 |
| **MS2** | **A 可信判定（6 项）** | M5-1 network.capture、M5-2 Evidence Pack、M6-1 断言引擎、M6-2 Verdict、M6-3 人工确认、M7-1 报告与证据查看 | G2-1 ~ G2-5（含薄版 M4-2） |
| **MS3** | **B 可生成（9 项）** | M1-1 项目 / 应用 / 环境、M1-6 账号与密钥、M2-1 PRD 解析与原文引用、M2-19 AI 拆解与确认点、M2-12 场景候选池、M2-4 探索取证、M2-6 评审修订、M3-2 编译、M3-6 dry-run | G3-1 ~ G3-8 |
| **MS4** | **C 管得住（6 项）** | M3-1 用例库、M3-3 断言库、M3-4 定位器注册表、M3-5 测试集（集合）+ 运行清单 / 基线、M4-1 Agent Runner、M4-2 Playwright Runner 与触发 | G4-1 ~ G4-6 |
| **MS5** | **D 护栏评测（3 项）** | M8-1 种子缺陷基准、M9-1 隔离运行与白名单、M9-2 版本锁定 | G5-1 ~ G5-4 |
| **MS6** | 试点发布 | — | G6-1 ~ G6-5 |

> 切片是**价值验收单元**，不是施工顺序：MS2 需要薄 Runner，MS4 需要用例库，因此共享组件“先薄后厚”，每项 P0 只在表中里程碑做完整验收。M4-1 的探索在 MS3 以 browser-use Adapter 薄版落地，MS4 补预算 / 隔离接线与完整验收。

### 2.2 Phase 0 任务类型与入口

| 任务类型 | Phase 0 | 阶段链路 | 创建后状态 | 说明 |
|---|---|---|---|---|
| `generate` | **做**（仅 `entry=prd`） | `intake`（AI 拆解 + 确认点）→ `[explore]`（可选）→ `review` → `compile` → `dry_run` → `commit` | `waiting_human` | 创建后不自动跑 Runner；dry-run 由用户显式触发 |
| `regression` | **做** | `intake`（求值集合 → 生成运行清单）→ `execute` → `verify` → `report` → `human_confirm` → `[baseline]` | `pending_execution` | 手动创建不执行；显式「开始执行」/ CLI `--start` 才入队 |
| `eval` | **做**（最小） | `intake`（选基准）→ `eval_run` → `metrics` | `pending_execution` | 种子缺陷基准一键评测；显式开始 |
| `diagnose` / `reconcile` / 独立 `explore` | **不做** | — | — | Phase 1；`generate` 内的探索阶段使用 browser-use Adapter，不代表独立 `explore` 任务上线 |

### 2.3 Phase 0 完成定义（DoD）

以下同时满足才算 v0.1：

1. 一条命令 `traceproof start`（开发态 `make dev`）起单控制进程：FastAPI + 内嵌 worker + 静态 SPA；浏览器访问 `http://127.0.0.1:8765`；`traceproof doctor` 全绿或给出可操作修复步骤。
2. 在 1 个应用、2 条核心旅程（J1 结算主路径含优惠券叠加；J2 支付失败重试 / 回滚）上走通全链：PRD → 候选 → 确认 → 草稿 → 评审 → 编译 → dry-run → 入库 active v1 → 动态集自动纳入 → 按集回归 → 运行清单 → 证据包 → Verdict → 人工确认 → 报告 → 标记基线。
3. 关键规则可自动验证：空断言四道阻断；编辑重置下游并回 `waiting_human`；运行清单钉版本；用例 v2 自动被所有引用集合生效；缺证 `cannot_verify`；`flaky` 只是标签；预算触顶 `blocked` 不重试。
4. 种子缺陷基准（8 个注入缺陷）产出：检出率、误报率、证据完整率、单用例成本、人工耗时；V1–V9 全部通过。
5. 沙箱验收（V8）通过：非 root、只读根、无宿主挂载、出网仅白名单、任务后销毁；真实环境执行开关默认关闭，仅 V8 后可开。
6. 新机器按 README 30 分钟内 `doctor` + demo 跑通；`v0.1.0` tag 已打。
7. 文档与实现一致（PRD 关联、架构偏差、编排决策、已知限制）；无 P0 缺陷，P1 / P2 有记录并列入 Phase 1 待办。

### 2.4 Phase 0 明确不做

- 其余 4 个生成入口：口述拆解、PR 线索、用例文档对账、CI 失败诊断；独立 `explore` / `diagnose` / `reconcile` 任务类型。口述文本可复用同一拆解管线，只作附带能力，不设验收门槛。
- DB 快照 / 日志查询 / 代码仓库查询 / 契约证据（P1）；AI 预审（P1）；失败归因 Agent（P1）；JUnit 输出（P1）。
- 视觉对比断言、参数化、造数模板、追踪矩阵（RTM）、趋势看板、通知、知识库运营。
- 外部平台对接 / 回写、多角色权限、审批流、多租户；Web 端以外只提供 CLI。
- 对真实环境执行（V8 前）；生产库 / 生产数据进模型；自动改断言 / 删用例 / 合并用例。

---

## 3. 架构基线与工程约束

### 3.1 技术基线（对齐架构优化 v0.3）

| 层 | 基线 | 施工约束 |
|---|---|---|
| 语言 / 运行时 | Python 3.12 单运行时 | `uv` + `pyproject.toml` + `uv.lock`；Node 只在构建前端时出现，运行期不依赖 |
| 控制面 | FastAPI + Pydantic v2 + SQLAlchemy 2 + Alembic | 只监听 `127.0.0.1`；单进程同时托管 API、SSE、静态 SPA、内嵌 worker；不暴露公网 |
| 任务 / 编排 | SQLite 3（WAL）+ 持久化状态机 + 租约恢复 + append-only 事件 | 单写队列串行化 + 短事务 + `busy_timeout`；所有迁移经 `task_transition()`；事件带 `prev_hash` |
| 确定性执行 | Playwright Python（pytest + `traceproof_runner` 库）+ Chromium | 编译产物 = `cases-repo` 内 Python 测试；薄 Runner 负责分片 / 超时 / 瞬时重试 / 结果 JSON；断言失败不自动重试 |
| Agent 探索 | `browser-use`（精确 patch，S1 核实后写死）+ Adapter | 只做探索与取证；有界步数 / 时间；失败可跳过，不阻塞生成主链 |
| 模型 | 进程内 ModelGateway（`openai` SDK，OpenAI 兼容） | 结构化输出 + Pydantic 校验 + 最多 2 次修复；预算硬上限；Runner 不直连模型，经任务 token 调 `/internal/model`；≥2 提供方或本地路由再评估 LiteLLM Proxy |
| 前端 | Vite + React + TS 静态 SPA（`pnpm`），FastAPI 托管构建产物 | TanStack Query 管服务端状态；样式沿用原型 CSS 变量（浅 / 暗、紧凑）；不引入大型 UI 框架 |
| 存储 | SQLite + 本地内容寻址证据 `data/evidence/<sha256>/` + Git 用例仓库 | 全量 30 天 / 摘要 180 天 / 哈希长期；响应体上限 256 KB；默认不录 video；不引入 S3 |
| 沙箱 | 单 Runner 镜像双入口；Docker 每任务容器，任务后 `--rm` | 非 root、只读根、tmpfs、无宿主挂载、无 docker socket、白名单代理；无 Docker 只允许 demo |
| 可观测 | 结构化 JSON 日志 + `trace_id` / `task_id` / `run_id` + 审计哈希链 | 不接 OTel；日志与 `data/` 随项目目录备份 |
| CLI / 测试 | Typer CLI；pytest + pytest-asyncio + httpx；前端 `tsc --noEmit` + `vite build` | `make check` 一条命令跑 ruff + 后端测试 + 前端类型 / 构建；不引入 Node 测试运行时 |

### 3.2 架构决策 → 工作包 → 验证

| ADR | 决策 | 落地点（WBS） | 验证 |
|---|---|---|---|
| ADR-17 | Python 单运行时；Playwright Python 编译 / 执行 | G0-1、G2-1、G3-6、G4-5 | S1 / S2；V1；`make check` 无 Node 运行期 |
| ADR-18 | Vite SPA 由 FastAPI 托管，Node 仅构建期 | G0-3、G3-7、G4-6、G5-4 | S3；`traceproof start` 单进程可访问 7 页 |
| ADR-19 | ModelGateway / Evidence 校验为进程内模块，接口可替换 | G2-2、G3-1 | 预算单测（G3-1）；Runner 无模型密钥（V8） |
| ADR-20 | SQLite 状态机 + 内嵌 worker + 租约恢复，不引入队列组件 | G1-1 ~ G1-5 | S4；恢复 / 幂等 / 取消测试 |
| ADR-21 | 数据模型对齐 v0.6：集合只存引用 / 规则，清单钉版本，基线指向清单 | G0-4、G4-3、G4-4 | 集合求值单测；V5 / V6 |
| ADR-22 | SQLite 状态 + Git 制品；编译服务是 Git 唯一写者 | G3-6、G4-1 | 编译一次提交含 `spec.json` + 测试；diff / 回滚演练 |
| ADR-23 | 单 Runner 镜像双入口 + 精确锁定 + 镜像 digest | G0-6、G5-1、G5-2 | S1；契约测试；镜像 digest 记录 |
| ADR-24 | 证据本地分层保留；响应体上限；默认不录 video | G2-2、G5-3 | 清理命令；基准跑后记录证据体积 |

### 3.3 不变量 I1–I10 → 落点 → 验证

| 编号 | 不变量（摘要） | 落点 | 验证 |
|---|---|---|---|
| I1 | `case_version` 不可变；`expected` 必须来自 L1 原文或人工确认；空断言四道阻断 | G0-4、G3-4、G4-1 | V3；每道守卫各 1 条 4xx 单测 / 集成测试 |
| I2 | `test_set` 只存引用 / 规则，不存副本；运行时求值 | G4-3 | 集合单测（并 / 差 / 嵌套 / 确定性）；V5 |
| I3 | 运行清单钉 `case_version_id`；报告 / Verdict / 成本只引用清单 | G4-4、G4-5 | V5 历史清单不变；V6 |
| I4 | `baseline` 只指向 `run_manifest` | G4-4 | V6；diff 新增 / 缺失 / 版本差异 |
| I5 | 证据内容寻址不可变；缺证 → `cannot_verify`；`flaky` 不进 Verdict 枚举 | G2-2、G2-3 | V1；Verdict 枚举测试（恰 5 态） |
| I6 | `verdict` 不可变；改判追加；确认只追加 | G1-2、G2-4 | 确认 / 改判测试；V1 |
| I7 | Git 单写者 = 编译服务；SQLite 为状态与索引 | G3-6、G4-1 | 非编译模块写 Git 被拒的集成测试 |
| I8 | 状态迁移只经 `task_transition`；事件带前序哈希；阶段 attempt 幂等 | G1-2、G1-3 | 迁移表驱动测试；恢复测试；哈希链校验 |
| I9 | 长期密钥只进 keychain 与控制进程；Runner / 用例 / 模型请求无长期密钥 | G3-2、G5-1 | V8 负向测试；日志扫描测试 |
| I10 | 模型调用只经 ModelGateway；预算触顶 `blocked` 不重试 | G3-1 | 预算单测 + 限额注入 |

### 3.4 演进触发条件（不提前做）

| 当前形态 | 升级形态 | 触发条件 |
|---|---|---|
| 单控制进程 + 内嵌 worker | 独立 / 多 worker 进程 | 队列积压持续 > 5 分钟，或 API 延迟影响交互 |
| SQLite | PostgreSQL | 多机共享或并发写冲突成为实际问题 |
| 本地证据目录 | S3 / MinIO | 证据 > 50 GB 或需跨机共享 / 远端备份 |
| 进程内 ModelGateway / Evidence 校验 | LiteLLM Proxy / 独立 Evidence 服务 | ≥2 模型提供方按任务路由，或接入 ≥2 类只读数据源（P1） |
| Docker 单机 Runner | gVisor / Kata / K8s | 真实环境要求强化隔离或多机并发 Runner |
| Playwright Python Runner | 增补 TS Runner Adapter | 外部要求消费 TS 用例（先跑 benchmark，不改控制面） |

> 每里程碑末按本表复核一次（架构 §8.3 A5）；未触发不改选型。

### 3.5 运行形态与关键默认值

- 启动：`traceproof start` → 控制进程监听 `127.0.0.1:8765`（可配），浏览器打开即工作台；`make dev` = 前端 dev server 代理 + 控制进程（仅开发态）。
- 目录（`data/` gitignore）：`data/traceproof.db`、`data/evidence/<sha256>/`、`data/artifacts/`；用例仓库 `cases-repo/` 为独立 Git 仓库，编译服务是唯一写者（I7）。

| 配置（`config.toml`，可被环境变量覆盖） | 默认值 | 说明 |
|---|---|---|
| `server.port` | 8765 | 仅绑定 `127.0.0.1` |
| `worker.concurrency` | 1 | 同时推进的任务数（单机默认 1） |
| `runner.parallel` | 2 | 单个回归任务的 Runner 进程 / 分片上限 |
| `runner.case_timeout_s` | 120 | 单用例墙钟超时 |
| `budget.task_usd` / `budget.day_usd` | 1.0 / 10.0 | 模型调用硬上限；触顶 `blocked` 不重试 |
| `evidence.body_max_kb` | 256 | 单响应体截断上限（截断标缺项） |
| `evidence.retention_days` | 30 / 180 | 全量证据 / 摘要保留天数；哈希长期 |
| `evidence.record_video` | false | 默认不录 video |
| `dry_run.attempts` | 2 | 最多试跑 1–2 次 |
| `runner.allow_real_env` | false | 仅 V8 沙箱验收通过后可置 true |

---

## 4. 里程碑、资源与时间线

### 4.1 里程碑总览

| 里程碑 | 周次 | 人日 | 主题 | 核心交付 | 准出门禁（摘要） | 演练 |
|---|---|---|---|---|---|---|
| MS0 | W1–W3 初 | 11.0 | 地基 | monorepo + Web 壳 + 契约 v0 + demo SUT + S1–S4 结论 | G0：单进程可启动 / 契约样例过 / 8 缺陷可切 / spike 有结论 | — |
| MS1 | W3–W4 | 8.0 | 内核 | SQLite 迁移 + 状态机 + 内嵌 worker + 租约恢复 + API / CLI 切片 | G1：3 类任务不自动执行 / 显式 start / 恢复 + 幂等 + 取消 / 审计链 / 10 并发 | 编排冒烟 |
| MS2 | W4–W7 | 11.5 | A 可信判定 | 薄 Runner + network.capture + Evidence Pack + 断言 / Verdict + 报告 / 确认 | G2：缺证不得 pass / 报告→证据 ≤2 次点击 / 改判留痕 | V1 |
| MS3 | W7–W11 | 20.5 | B 可生成 | ModelGateway + PRD 锚点 + 拆解 / 确认点 + 候选池 + 草稿 + 探索 + 编译 + dry-run + 工作台 | G3：2 条 AC 全链入库 active v1 / 空断言四道阻断 / 黄金集达标 / 预算触顶 | V2 V3 V4 |
| MS4 | W11–W13 | 14.0 | C 管得住 | 用例库 / 版本 + 断言 / 定位器 + 集合（并差嵌套）+ 清单 / 基线 + Runner 完整版 + UI | G4：集合复用 v2 自动生效 / 旧清单钉 v1 / 基线 diff / 一任务多 Run / 清单留存 100% | V5 V6 V7 |
| MS5 | W14–W15 | 6.0 | D 护栏评测 | Runner 沙箱 + 版本锁定 + 种子缺陷基准 + 评测页 | G5：V8 沙箱负向 / V9 检出 ≥70% 误报 ≤10% / 真实环境开关 / 精确锁定 | V8 V9 |
| MS6 | W15–W16 | 5.5 | 发布 | 试点接入 + 运行 + 打包运维 + 文档 + v0.1.0 + 复盘 | G6：DoD 全满足 / 2 旅程连续 3 次一致 / 新机 30 分钟 | 全链回归 |
| BUF | W16 后半–W18 | 11.5 | 缓冲 | 15% 缓冲（返工、缺陷、文档、外部依赖等待） | — | — |
| **合计** | W1–W18 | **88.0** | 施工 76.5 + 缓冲 11.5 | 约 17.6 周 ≈ 17–18 周（单人全职） | — | V1–V9 |

### 4.2 资源加载的周计划（单人全职，5 人日 / 周）

| 周 | 周一 | 人日分配 | 周末应可见（演示 / 门禁） |
|---|---|---|---|
| W1 | 2026-12-28 | MS0 5.0 | monorepo 骨架 + Web 壳 + 契约 v0 + demo SUT 起；S1–S4 启动 |
| W2 | 2027-01-04 | MS0 5.0 | 契约 v0 定稿、`doctor` 可用、S1–S4 出结论 |
| W3 | 2027-01-11 | MS0 1.0 · MS1 4.0 | **G0 通过**；SQLite 迁移 + 状态机 |
| W4 | 2027-01-18 | MS1 4.0 · MS2 1.0 | **G1 通过**；薄 Runner 起步 |
| W5 | 2027-01-25 | MS2 5.0 | 证据包 + 断言 / 判定引擎 |
| W6 | 2027-02-01 | MS2 5.0 | 报告 / 证据查看 / 人工确认（春节 2/6，若休假用缓冲抵消） |
| W7 | 2027-02-08 | MS2 0.5 · MS3 4.5 | **G2 通过（V1）**；ModelGateway + PRD 锚点 |
| W8 | 2027-02-15 | MS3 5.0 | 拆解卡 / 确认点 / 候选池 + 黄金集首轮 |
| W9 | 2027-02-22 | MS3 5.0 | 草稿 / 评审 / 空断言规则 + 编译器 |
| W10 | 2027-03-01 | MS3 5.0 | dry-run + 生成工作台 UI 联调 |
| W11 | 2027-03-08 | MS3 1.0 · MS4 4.0 | **G3 通过（V2 / V3 / V4）**；用例库 / 版本 + 集合求值 |
| W12 | 2027-03-15 | MS4 5.0 | 运行清单 + 基线 + Runner 完整版 |
| W13 | 2027-03-22 | MS4 5.0 | 用例库 / 集合 / 执行中心 UI → **G4 通过（V5 / V6 / V7）** |
| W14 | 2027-03-29 | MS5 5.0 | 沙箱 + 版本锁定 + 种子基准 |
| W15 | 2027-04-05 | MS5 1.0 · MS6 4.0 | **G5 通过（V8 / V9）**；试点接入与运行 |
| W16 | 2027-04-12 | MS6 1.5 · BUF 3.5 | **G6 通过 + v0.1.0**；缓冲消耗 |
| W17 | 2027-04-19 | BUF 5.0 | 缓冲：返工 / 缺陷 / 文档 |
| W18 | 2027-04-26 | BUF 3.0 | 缓冲：收尾（约 W18 中旬全部完成） |

> 周计划按 5 人日 / 周连续排（2026-12-28 为 W1 周一），不含法定节假日与休假 —— 2027 春节（2 月 6 日）落在 W6–W7，若休 5 天，用缓冲 5 人日抵消，收口从 W18 中旬顺延到 W18 末；W18 只排 3 人日。  
> 「周末应可见」列就是当周演示 / 验收口径；未达到即当周未完成，不滚动“下周补”。

### 4.3 关键路径与并行

- **关键路径**（单人，不可压缩）：

```text
S1–S4 + 契约 v0 ─▶ 编排内核 ─▶ 薄 Runner / 证据 / 判定 ─▶ AI 拆解 ─▶ 编译 + dry-run ─▶ 集合 + 清单 ─▶ Runner 完整版 ─▶ 沙箱 + 基准 ─▶ 试点
```

- **可并行**：Web 壳（G0-3）与契约 / demo SUT 并行；黄金集（G3-8）与编译器并行；评测页、文档、打包在 MS6 前后穿插；前端页面可在契约后按 mock 先行。
- **2 人拆分**：A = 平台 / 执行（骨架、契约、编排、Runner、证据捕获、沙箱、基准），B = 生成 / 前端（Web、demo SUT、拆解、断言 / 判定、编译器、资产与工作台 UI、文档）。A 40.5 人日、B 36.0 人日；受 MS0 → MS1 → MS2 串行链与联调约束，不能简单 ÷2，预计 **11–12 周**。

| 里程碑 | A 平台 / 执行（人日） | B 生成 / 前端（人日） |
|---|---|---|
| MS0 | G0-1、G0-2、G0-4、G0-6（6.5） | G0-0、G0-3、G0-5（4.5） |
| MS1 | G1-1、G1-2、G1-3、G1-5（6.5） | G1-4（1.5） |
| MS2 | G2-1、G2-2（5.5） | G2-3、G2-4、G2-5（6.0） |
| MS3 | G3-1、G3-5（5.0） | G3-2、G3-3、G3-4、G3-6、G3-7、G3-8（15.5） |
| MS4 | G4-3、G4-4、G4-5（7.0） | G4-1、G4-2、G4-6（7.0） |
| MS5 | G5-1、G5-2、G5-3（5.5） | G5-4（0.5） |
| MS6 | G6-1、G6-2、G6-3（4.5） | G6-4、G6-5（1.0） |
| **合计** | **40.5 人日** | **36.0 人日** |

### 4.4 工作量估算与修订说明

| 里程碑 | v1.1 人日 | v2.0 人日 | 变化 | 修订原因 |
|---|---|---|---|---|
| MS0 | 7.0 | 11.0 | +4.0 | 补 S1–S4 spike 2.5、Vite Web 壳 1.5；G0-0 工作面板 0.5（已交付） |
| MS1 | 8.0 | 8.0 | 0 | — |
| MS2 | 10.5 | 11.5 | +1.0 | 薄 Runner 超时 / 分片 / 证据采集加固 |
| MS3 | 19.0 | 20.5 | +1.5 | ModelGateway 结构化输出与预算；拆解 / 工作台加厚 |
| MS4 | 12.0 | 14.0 | +2.0 | Runner 完整版；用例库 / 集合 UI |
| MS5 | 6.0 | 6.0 | 0 | — |
| MS6 | 5.0 | 5.5 | +0.5 | 打包 / 新机安装演练 |
| **合计** | **67.5** | **76.5** | **+9.0** | 施工 76.5 人日 ≈ 15.3 周（5 人日 / 周） |
| **含 15% 缓冲** | **约 78** | **88.0** | **+10.0** | 88.0 人日 ≈ 17.6 周 → 约 17–18 周（W1–W18） |

> 前提：单人熟悉 Python / Playwright / React；模型 API 可用；本机 Docker + Chromium 可用；5 有效人日 / 周；不含节假日与休假。  
> 置信度：MS0–MS2 ±15%；MS3 ±25%（AI 拆解质量）；MS4–MS6 ±15%。含 15% 缓冲后为 88.0 人日 ≈ 17.6 周（约 17–18 周）；2 人约 11–12 周（§4.3）。  
> 若要压回 16 周（含缓冲 80 人日），需再削约 8 人日 —— 只能砍 V1–V9 的验证或核心 UI，不建议；优先用缓冲吸收返工，超缓冲再走 §9.4 变更控制。

### 4.5 里程碑门禁规则

- G0–G6 的每条门禁（§5）都对应 §7 的演练 / 测试或工作包产出，必须能当场演示或给出命令输出；**全部勾选才算通过**（工作面板「门禁与验收」页同步勾选）。
- 未过门禁不进入下一里程碑；进入缓冲后仍未过，按 §9.4 变更控制处理，不得跳过门禁或把 P0 验收项顺延成“以后补”。

---

## 5. WBS（按里程碑）

> 估算单位：人日；「负责」列 A / B 为 2 人并行时的分工（单人时均自己做）。每个工作包完成需满足 DoD：代码 + 自动化测试 + Schema / 文案 + 演示可见；没有测试的工作包不算完成。

### MS0 工程地基与契约（11.0 人日，W1–W3 初）

| ID | 工作包 | 产出 / 验收 | 估算 | 依赖 | 负责 |
|---|---|---|---|---|---|
| `G0-0` | 项目工作面板（计划配套，已交付） | `docs/project-workbench.html`：里程碑甘特、WBS 看板、门禁 / 演练 checklist、风险与决策；本地持久化、导入导出、重置；与执行计划 v2.0 同口径；无控制台报错 | 0.5 | — | B |
| `G0-1` | Monorepo 骨架与构建入口 | `backend/`（uv + pyproject + `traceproof` 包骨架）、`web/`（pnpm + Vite + React TS）、`docker/` 两个 Dockerfile、`Makefile`（`dev` / `check` / `test-int` / `bench` / `e2e`）、`.gitignore`（`data/` 等）；`make dev` 可起、`make check` 通过 | 1.5 | — | A |
| `G0-2` | CLI 骨架 + 配置 + 日志 + `doctor` | Typer CLI（`start` / `doctor` / `task` / `run` / `eval` 骨架）；`config.toml` 加载与环境变量覆盖；结构化 JSON 日志带 `trace_id`；`doctor` 检查 Python / uv / SQLite / 构建链 / Playwright 浏览器 / Docker / 模型连通，缺项给可操作修复步骤 | 1 | G0-1 | A |
| `G0-3` | Web 壳（Vite + React TS） | 7 页路由占位、布局与导航、API client（fetch + SSE hook + 错误 toast）、浅 / 暗主题与紧凑密度（沿用原型 CSS 变量）；`pnpm build` 产物由 FastAPI 托管；`tsc --noEmit` 通过 | 1.5 | G0-1 | B |
| `G0-4` | 契约 v0（Pydantic v2 + JSON Schema 导出） | `CaseSpec`、`CompiledArtifact`、`EvidencePack`、`Verdict`（恰 5 态枚举，`flaky` 独立）、`RunManifest`、`Task`、`Stage`、`HumanTask`、`Event`、`TestSet` 规则；样例文件校验通过；`schemas/*.json` 生成 | 1.5 | G0-1 | A |
| `G0-5` | demo SUT + 示例 PRD | 本地可启动的结算应用（购物车 → 优惠券 → 支付结果）；8 个缺陷注入开关（含 AC-3 优惠叠加缺陷：期望 `(218−30)×0.9 = ¥169.20`，错误 `¥196.20`）；示例 PRD（AC-1~AC-4，含章节 / 行号锚点） | 2.5 | G0-1 | B |
| `G0-6` | 技术 spike S1–S4 | 按 §8.3 逐项限时验证并记录结论：S1 单镜像 Python + Chromium + Playwright Python + browser-use 精确版；S2 薄 Runner 两进程分片 + 超时；S3 单进程托管 SPA + 内嵌 worker；S4 杀进程后租约恢复不重复；偏差写入变更记录 | 2.5 | G0-1、G0-4 | A |

**退出门禁 G0**（全部勾选才算通过）

- [x] `make dev` 启动单控制进程（FastAPI + 内嵌 worker + 静态 SPA），浏览器可访问 7 页路由的 Web 壳
- [x] `make check` 通过：ruff + 后端测试收集 + `tsc --noEmit` + `vite build`
- [x] `traceproof doctor` 全绿；缺项给出可操作修复步骤
- [x] 契约 v0 导出 JSON Schema，样例文件校验通过；Verdict 枚举恰为 5 态（无 flaky）
- [x] demo SUT 8 个缺陷开关可复现 AC-3：正常 `¥169.20` / 注入缺陷 `¥196.20`
- [x] S1–S4 spike 均有结论（通过，或记录降级路径与排期调整）

> T6-6 受理核对（2026-12-27，最终 HEAD）：本机 Windows 无 `make` 命令，采用等价入口实测——`traceproof start` 启动控制进程；`ruff check` / `ruff format --check` 通过（224 files）、unit+contract+golden **1259 passed**、integration **148 passed**、`traceproof contracts export --check` **13 项通过**、`pnpm --dir web typecheck` 与 `build` 通过；`traceproof doctor` 在配置 `AI_DASHSCOPE_API_KEY` 时 7/7（最终独立校验 shell 未携带该变量时 `model` 项 FAIL，需用户配置环境变量）；demo SUT `/__demo/reset` 与 S1–S4 结论见 `docs/spike-g0-6-report.md`。G0 门禁按已有交付物与上述等价复验通过。

### MS1 编排内核（8.0 人日，W3–W4）

| ID | 工作包 | 产出 / 验收 | 估算 | 依赖 | 负责 |
|---|---|---|---|---|---|
| `G1-1` | SQLite schema v1 与 Alembic 迁移 | 任务 / 阶段 / 阶段运行 / 运行 / 清单 / 人工待办 / 产物 / 事件 / 审计表与约束（`(task_id, stage_key, attempt)` 唯一、外键）；WAL + `busy_timeout`；空库 upgrade → downgrade → upgrade 通过 | 1.5 | G0-4 | A |
| `G1-2` | 状态机 + 事件 + 审计哈希链 | `task_transition()` 单一入口；Task 9 态 / Stage 7 态 / HumanTask 4 态合法与非法迁移表驱动测试；事件 append-only 带 `prev_hash`；`traceproof audit verify` 可校验 | 2 | G1-1 | A |
| `G1-3` | 内嵌 worker + 调度 + 租约恢复 | 单进程 asyncio worker 从 `queued` 取任务；优先级 FIFO、并发上限默认 1；`lease_until` 心跳；重启扫描过期 `running` → 新 attempt；`waiting_human` 保持等待；取消发信号并保留产物 | 2 | G1-2 | A |
| `G1-4` | API + CLI 切片（编排 §5.5） | `POST /api/tasks`（`Idempotency-Key`）、`GET /api/tasks`、`GET /api/tasks/{id}`、`POST /api/tasks/{id}/start`、`POST /api/tasks/{id}/cancel`、`POST /api/human-tasks/{id}/resolve`；`traceproof task create / get / start / cancel`；创建不自动执行，`--start` 是唯一立即执行入口 | 1.5 | G1-2 | B |
| `G1-5` | 恢复、幂等、取消测试 | 杀进程重启后 `running` 从最后未完成阶段恢复、`waiting_human` 不丢；重复幂等键只建 1 个任务；取消保留产物与审计；10 并发创建无 `database is locked`；用假执行器验证多 Run 聚合 | 1 | G1-3、G1-4 | A |

**退出门禁 G1**（全部勾选才算通过）

- [x] `generate` 任务创建并确认后为 `waiting_human`；`regression` / `eval` 为 `pending_execution`；均不自动执行
- [x] 显式 `start` 后任务经 `queued → running`，由假执行器推进到终态；`--start` 是唯一立即执行入口
- [x] 杀进程重启：过期 `running` 阶段由新 attempt 恢复；`waiting_human` 不丢、不重复提交已完成阶段
- [x] 相同 `Idempotency-Key` 重复 `POST /tasks` 只生成 1 个任务
- [x] 取消任务保留已产出产物、事件与审计；`traceproof audit verify` 通过
- [x] 10 个并发创建请求全部成功，无 `database is locked`

> T6-6 受理核对（2026-12-27）：`tests/unit/test_state_machine.py`、`tests/unit/test_events_chain.py`、`tests/integration/test_ms1_*.py` 等覆盖上述状态/幂等/恢复/取消/并发项，包含在最终 HEAD 的 unit+contract+golden 1259 与 integration 148 全量通过中；`traceproof audit verify` 最终复核事件链 213 条、审计链 96 条 OK。

### MS2 Slice A 可信判定（11.5 人日，W4–W7）

| ID | 工作包 | 产出 / 验收 | 估算 | 依赖 | 负责 |
|---|---|---|---|---|---|
| `G2-1` | 薄 Runner 库 `traceproof_runner` + 执行骨架 | 输入 1 个 `case_version` + 环境 → 在 demo SUT 执行；封装上下文、单用例超时、trace、截图、Console；采集 DOM 快照 / 文本检查点 / Network；输出 `raw_result.json` + 证据目录；支持 `--shard i/n` | 3.5 | G0-6、G0-4、G0-5 | A |
| `G2-2` | 证据捕获与 Evidence Pack | 归一化 + 关键头过滤（`authorization` / `cookie` / `set-cookie` 等不进包）+ 脱敏 + 响应体上限 256 KB；`data/evidence/<sha256>` 内容寻址；`EvidencePack` manifest（每项 sha256 + `completeness`）；分层保留策略配置与清理命令 | 2 | G0-4、G2-1 | A |
| `G2-3` | 断言引擎 + 判定引擎 | UI 文本 / 状态、Network / API JSON 的 expected / actual 求值；判定规则：匹配 → `pass`、不匹配 → `fail`、缺 expected 或缺证据 → `cannot_verify`、环境 / 登录失败 → `blocked`、脚本异常 → `error`；规则表驱动单测全覆盖；`flaky` 仅标签不进枚举 | 2.5 | G0-4 | B |
| `G2-4` | 报告 + 证据查看 + 人工确认（最小 UI） | 报告页：总览、失败 / 缺证用例、断言 expected / actual、证据查看（截图 / Network / Console / trace 文件）、确认 / 否决 / 备注并写审计（确认人、证据 hash、时间）；Verdict 不可改，改判追加新记录 | 2.5 | G0-3、G1-4、G2-2、G2-3 | B |
| `G2-5` | 手写用例标定（V1） | 手写 1 条用例 3 场景：正常 `pass` / 注入缺陷 `fail` 且定位到证据 / 去掉抓包 `cannot_verify`；全程可复跑，报告逐条可追溯证据 | 1 | G2-1、G2-2、G2-3、G2-4 | B |

**退出门禁 G2**（全部勾选才算通过）

- [x] V1 三场景通过：正常 `pass` / 注入缺陷 `fail` 且定位到证据 / 去掉抓包 `cannot_verify`
- [x] 缺 expected 或缺必需证据时任何路径都得不到 `pass`
- [x] 从报告定位失败断言并打开对应证据（截图 / Network / Console / trace）≤2 次点击
- [x] 确认 / 否决 / 改判写审计（确认人、证据 hash、时间）；原 Verdict 不可改，改判追加新记录
- [x] 证据包 `sha256` 可复算；`authorization` / `cookie` 等关键头不落盘

> T6-6 受理核对（2026-12-27）：判定/缺证/确认改判/证据与敏感头规则由 `test_verdict_rules.py`、`test_evidence_store.py` 等单测与 `test_ms2_v1.py` 集成覆盖，并在最终 HEAD 全量通过；报告失败断言 ≤2 次点击为 MS2 历史验收，本轮 E2E 复核通过报告的证据与人工确认面板（未重做失败断言专项）。

### MS3 Slice B 可生成（20.5 人日，W7–W11）

| ID | 工作包 | 产出 / 验收 | 估算 | 依赖 | 负责 |
|---|---|---|---|---|---|
| `G3-1` | 进程内 ModelGateway | `complete(task_id, schema, messages, budget)`；OpenAI 兼容适配（`openai` SDK）；结构化输出 + Pydantic 校验 + 最多 2 次修复重试；token / 费用 / 延迟 / 模型版本记账；任务 $1 / 日 $10 硬上限，触顶 `blocked / budget_exceeded` 不自动重试；原始 prompt 可选留存、密钥不入日志 | 2 | G0-4 | A |
| `G3-2` | 项目 / 应用 / 环境 + 密钥保险箱 + PRD 接入 | 项目 / 应用 / 环境 CRUD 与健康检查；密钥进 OS keychain（`keyring`），仅 gateway / 工具层读取；PRD 粘贴或上传，解析章节 / 行号 / 原句锚点并持久化；数据源配置页最小版 | 2.5 | G1-4、G0-3 | B |
| `G3-3` | AI 拆解 + 确认点 + 候选池 | 每条 AC 拆为候选：标题 / 前置 / 动作 / 数据 / 建议 expected（带原文引用或明标“无依据”留空）/ 建议类型（默认仅「正常」）/ 去向；确认点为带选项卡（采用 / 合并 / 忽略 / 改字）；整批采用排除冲突、多匹配、改过 expected 的卡；入池去重合并取最高权威级；已覆盖场景只建议补断言 | 4 | G3-1、G3-2 | B |
| `G3-4` | Case Spec 草稿 + 评审修订 + 空断言规则 | 缺 expected 存为空断言草稿；评审 / 编译 / dry-run / 入库四道守卫由后端强制（各返回 4xx + 原因）；编辑保存重置下游、旧产物标 `stale` 并回 `waiting_human`；版本 diff；评审通过 / 退回 + 评论 | 2 | G0-4、G1-2、G3-3 | B |
| `G3-5` | browser-use Adapter（探索取证薄版） | 精确锁版本 + `uv.lock`；Adapter 接口（计划、步数 / 时间预算、域名白名单）；输出步骤、截图、Network、Console；发现回流候选池（L3 仅候选）；失败可跳过不阻塞主链；契约测试 | 3 | G0-6、G2-1 | A |
| `G3-6` | 编译器 + dry-run | `CaseSpec` → Python pytest 测试（调用 `traceproof_runner`）写入 `cases-repo`，一次提交含 `spec.json` + 测试文件（与 Spec 同版本，可 diff / 回滚）；编译服务独占 Git 写权限；dry-run 1–2 次，失败回修订；flaky 仅打标 | 2.5 | G2-1、G3-4 | B |
| `G3-7` | 生成工作台 UI | PRD 入口 → 拆解卡 / 确认点 → 草稿编辑（步骤 / 断言 / 元信息）→ 阶段条 → 评审 / 编译 / dry-run / 入库；空断言高亮与阻断提示；“开始执行”与任务状态一致 | 3.5 | G0-3、G1-4、G2-4、G3-3、G3-4 | B |
| `G3-8` | 黄金集与拆解质量标定 | 10–20 条 AC 黄金集：引用准确率、候选采纳率、空断言拦截率；改 prompt / 模型必须回归；记录首轮失败样本与实测耗时 / 采纳率 | 1 | G3-3 | B |

**退出门禁 G3**（全部勾选才算通过）

- [x] V2：示例 PRD 2 条 AC → 候选 100% 可点回原句 → 确认 → 草稿 → 评审 → 编译 → dry-run → 入库 active v1（自动化证据：`tests/integration/test_ms3_v2_full_chain.py`，integration 全量 57 passed，2026-12-26）
- [x] V3：空断言草稿可保存；评审 / 编译 / dry-run / 入库四道后端均返回 4xx 并给原因（自动化证据：`tests/unit/test_guards.py` + `tests/unit/test_spec_draft.py` + `tests/unit/test_compiler_routes.py` 61 passed；补齐 expected 后通过）
- [x] V4：评审 / 编译 / dry-run 后修改保存，下游产物标 `stale`、任务回 `waiting_human`（自动化证据：`tests/integration/test_ms3_v4_reset_chain.py`，真实公开链路无手工 seed 下游；`reset_stages==["compile","dry_run"]`、`artifacts_marked_stale>=2`）
- [x] 黄金集：引用准确率 ≥95%、空断言拦截 100%、无依据 expected 泄漏 0（**真实标定通过**：提交 `0e913ca`，`docs/g3-8-golden-report.md` §5；`data/golden-report.json` `passed=True`、`generated_at=2026-12-26T13:54:26Z`；`citation_accuracy=16/16=1.0`、`empty_assertion_interception_rate=3/3=1.0`、`unsupported_expected_leaks=0`；信息性 `adoption_rate=5/14=0.3571` 未达 0.60 目标但不门禁、`candidate_adoption_rate=16/16=1.0`；`usage_cost_usd=0.005091`；命令与逐 AC 明细见报告 §5）
- [x] 预算：单任务 $1 / 日 $10 触顶 → `blocked` 且不自动重试（自动化证据：`tests/integration/test_ms3_budget_blocked.py` 单任务/单日 2 例；`test_model_gateway_api.py` 覆盖任务上限不可被预算参数抬高）
- [x] 编译产物写入 `cases-repo` 的单次提交（`spec.json` + Python 测试），可 diff / 回滚（自动化证据：`tests/unit/test_compiler_routes.py` + `tests/integration/test_ms3_v2_full_chain.py`）
- [x] 首轮实测耗时与草稿采纳率已记账（真实标定 CLI `tokens.store/v1` / `deepseek-v4.1-flash` 于 2026-12-26 21:53:32–21:54:26+08:00 实测约 54 秒；`adoption_rate=5/14=35.7%`、`candidate_adoption_rate=16/16=100%`；记录于 `docs/g3-8-golden-report.md` §5.2；人工编辑工时未单列，待 MS6 试点真人样本补充）

### MS4 Slice C 管得住（14.0 人日，W11–W13）

| ID | 工作包 | 产出 / 验收 | 估算 | 依赖 | 负责 |
|---|---|---|---|---|---|
| `G4-1` | 用例库与版本 | `case_entity` + 不可变 `case_version`；标签 / 优先级 / 负责人 / 状态机（draft → reviewed → active → deprecated）；搜索筛选；版本 diff；弃用从动态集求值消失、静态集标不可执行 | 2 | G3-4、G3-6 | B |
| `G4-2` | 断言库 + 定位器注册表 | 断言模板（UI / Network / API JSON）；定位器优先级（role → testid → css）、登记、复用、静态失效检查与候选替换建议 | 1.5 | G3-3、G3-6 | B |
| `G4-3` | 测试集（集合）：静态 / 动态规则 / 并差嵌套 / 引用反查 | 静态集存 `case_entity_id` 引用；动态集规则求值（priority / tag / journey / status + 并 / 差 / 嵌套）；求值为纯函数并有确定性单测；改成员只改引用、不升版本；引用反查“被 N 个集合引用”；删除 / 废弃前列出受影响集合 | 2.5 | G4-1 | A |
| `G4-4` | 运行清单 + 基线 | 按集运行前求值并生成 `run_manifest` + `manifest_entry`（用例 ID + 版本），hash 固化；`baseline` 只指向 `run_manifest`；本次 vs 基线 diff（新增 / 缺失 / 版本差异）；历史清单查询与重放 | 1.5 | G4-3、G1-1 | A |
| `G4-5` | Runner 完整版：并行 / 重试 / 超时 / 触发 / flaky | 按清单并行分片（默认 2）；仅瞬时错误自动重试、断言失败不重试；单用例超时；flaky 独立重跑并打标；CLI `traceproof run --set ... --start`；按清单写回 `case_execution` / `attempt` / `verdict` 并推进任务 | 3 | G2-1、G1-3、G4-4 | A |
| `G4-6` | 用例库 / 测试集 / 执行中心 UI 与报告联调 | 集合树（动态 / 静态 / 归档、解析方式、引用条数、基线清单、差异）、规则查看、成员编辑、引用反查；用例详情 4 Tab；执行中心运行弹窗选集合、SSE 实时进度、清单号、成本；运行行展示清单号；报告绑定清单 | 3.5 | G0-3、G4-1、G4-3、G4-4、G4-5、G3-7 | B |

**退出门禁 G4**（全部勾选才算通过）

- [x] V5：同一用例被 2 个集合引用；改用例生成 v2 后两集当前视图自动生效；历史清单仍钉 v1（自动化证据：`backend/tests/integration/test_ms4_gate_v5_v7.py::test_v5_sets_follow_current_case_version_while_history_stays_pinned`）
- [x] V6：按集运行生成运行清单；标记基线；再次运行给出新增 / 缺失 / 版本差异（自动化证据：`backend/tests/integration/test_ms4_gate_v5_v7.py::test_v6_baseline_diff_reports_added_removed_and_version_changes`）
- [x] V7：1 个回归任务按集运行后聚合多条 Run 的 Verdict / 报告 / 成本（自动化证据：`backend/tests/integration/test_ms4_gate_v5_v7.py::test_v7_regression_task_aggregates_multi_run_verdicts_report_and_cost`、`::test_v7_set_run_under_shared_regression_task_enqueues`、`backend/tests/unit/test_ms4_gate_sets.py::test_gate_v7_task_run_summary_accumulates_regression_verdicts`）
- [x] 集合求值单测覆盖并集 / 差集 / 嵌套 / 空集 / 确定性；改成员只改引用不升版本（自动化证据：`backend/tests/unit/test_sets.py`、`backend/tests/unit/test_ms4_gate_sets.py`、`backend/tests/integration/test_ms4_sets.py::test_patch_members_and_metadata_without_bumping_case_version`）
- [x] 引用反查显示“被 N 个集合引用”；删除 / 废弃前列出受影响集合（自动化证据：`backend/tests/integration/test_ms4_gate_sets_api.py::test_case_reverse_lookup_counts_all_referencing_sets`、`::test_affected_sets_transitive_query_before_delete_or_archive`、`::test_delete_set_endpoint_absent_and_archive_still_returns_affected_sets`）
- [x] 运行清单留存率 100%（每次运行均可查到其 `run_manifest` 与 `manifest_entry`；自动化证据：`backend/tests/integration/test_ms4_gate_v5_v7.py::test_manifest_retention_is_100_percent_across_run_creation_modes`）

### MS5 Slice D 护栏评测（6.0 人日，W14–W15）

| ID | 工作包 | 产出 / 验收 | 估算 | 依赖 | 负责 |
|---|---|---|---|---|---|
| `G5-1` | Runner 沙箱（每任务容器） | 控制面经 Docker Engine 起 `runner` 容器：非 root、`--read-only` + tmpfs、无宿主挂载、无 docker socket、CPU / 内存 / 超时限制、出网仅白名单代理、任务后 `--rm`；真实环境开关（默认关，V8 通过后才可开） | 2.5 | G2-1、G4-5 | A |
| `G5-2` | browser-use 版本锁定 + 契约测试 | 精确 patch pin + `uv.lock` + 镜像 digest 记录；Adapter 契约测试；升级演练步骤写入 README | 1 | G3-5、G5-1 | A |
| `G5-3` | 种子缺陷基准 + 指标 | demo SUT 8 个缺陷 + 回归集；一键评测生成 `eval_run` / `eval_metric`：检出率、误报率、证据完整率、成本、人工耗时；同条件重复执行结果一致 | 2 | G4-3、G4-4、G5-1 | A |
| `G5-4` | 评测与设置页（最小版） | 基准结果、最近评测、模型与版本信息只读展示 | 0.5 | G0-3、G5-3 | B |

**退出门禁 G5**（全部勾选才算通过）

- [x] V8：非白名单域名访问失败；宿主目录与密钥不可见；非 root、只读根；任务结束后容器销毁
- [x] 真实环境执行开关默认关闭，且仅在 V8 通过后可开（有测试断言默认值）
- [x] V9：种子缺陷检出率 ≥70%、误报率 ≤10%、证据完整率 100%，同条件重复执行结果一致
- [x] 版本锁定：`browser-use` 精确 patch + `uv.lock` + 镜像 digest；Adapter 契约测试通过
- [x] 证据分层保留（全量 30 天 / 摘要 180 天 / 哈希长期）与清理命令可用

> G5 验收证据（2026-12-27）：MS5 门禁定向测试 **180 passed**；`traceproof eval --benchmark seed-demo --start --repeat 2` → `EVAL-261227-004 status=completed`，`detection_rate=1.0 / false_positive_rate=0.0 / evidence_completeness=1.0 / repeat_consistency=1.0`，CLI 退出码 0；全量 unit+contract+golden 1259 passed、integration 148 passed。

### MS6 试点发布（5.5 人日，W15–W16）

| ID | 工作包 | 产出 / 验收 | 估算 | 依赖 | 负责 |
|---|---|---|---|---|---|
| `G6-1` | 试点接入（真实应用或 demo） | 项目 / 应用 / 环境 / 账号密钥 / 2 条核心旅程；健康检查；白名单覆盖测试域名；真实信息未就绪则以 demo 试点并记录顺延 | 2 | G5-1、G5-3、G3-2 | A |
| `G6-2` | 试点运行与缺陷修复 | 2 条旅程（J1 结算主路径、J2 支付失败重试）各完成 生成 → 回归 → 报告；连续 3 次一致；指标记账；P0 清零、P1 / P2 归档 | 1.5 | G6-1、G4-5、G4-6 | A |
| `G6-3` | 打包与运维 | 一键安装 / 启动；备份恢复说明；已知限制清单；新机器按 README 30 分钟内 `doctor` + demo 跑通 | 1 | G5-1 | A |
| `G6-4` | 文档同步与发布 | PRD 关联、架构偏差、编排决策、README、变更记录同步；打 `v0.1.0` tag | 0.5 | G6-2 | B |
| `G6-5` | 复盘 | 指标 vs 门槛；遗留 P1 / P2 清单；Phase 1 排期确认 | 0.5 | G6-2 | B |

**退出门禁 G6**（全部勾选才算通过）

- [ ] §2.3 Phase 0 DoD 全部满足（保留未勾：新机 30 分钟冷启动未实测；DoD 第 4 条人工耗时无正式统计；带偏差发布口径见下）
- [x] 2 条核心旅程各完成一次 生成 → 回归 → 报告；同用例版本 + 同环境 + 同 commit 连续 3 次判定一致（真实模型拆解候选质量不足已归档 P1，详情见 `docs/pilot-g6-2.md`）
- [ ] 新机器按 README 在 30 分钟内跑通 `doctor` 与 demo SUT（保留未勾：仅热缓存干净副本验证，真实新机冷启动未测）
- [x] `v0.1.0` tag 已打；PRD 关联、架构偏差、编排决策、README 同步
- [x] 遗留 P1 / P2 清单归档；Phase 1 排期确认

> G6-2 验收证据（2026-12-27）：J1 `TC-PILOT-J1-01@v3`、J2 `TC-PILOT-J2-01@v1`；`RUN-261227-002` ~ `RUN-261227-007` 三轮 6 次全部 `pass`、3/3 matched、证据完整度 1.0、证据包均 5 项且 `missing_required=[]`；verdict `VRD-261227-002` ~ `VRD-261227-007` 已确认、人工待办 `HT-261227-002` ~ `HT-261227-007` 已解析、6 个任务 `succeeded`；`traceproof audit verify` 通过（事件链 213 条、审计链 96 条）。指标：V9 种子基准 `EVAL-261227-004` detection=1.0/false_positive=0.0/evidence=1.0/consistency=1.0；试点回归成本 0.0 USD。P0 清零；P1/P2（模型候选质量、Docker 镜像构建受网络阻塞、run-summary 字段一致性、试点缺陷注入）已归档。详见 `docs/pilot-g6-2.md`。

> T6-6 最终门禁与发布记录（2026-12-27）：在最终 HEAD 复跑得到 unit+contract+golden **1259 passed**、integration **148 passed**、V8 沙箱定向 **84 passed**（`--group runner`，无 skip）、`ruff check`/`format --check` 通过、`contracts export --check` 13 项通过、`pnpm --dir web typecheck`/`build` 通过、`traceproof audit verify` 事件链 213 条/审计链 96 条 OK、`scripts/e2e_smoke.py` 实跑 PASS（`version=0.1.0`、`routes=8`、报告证据与人工确认面板）；`uv run --no-sync --directory backend traceproof doctor` 在配置 `AI_DASHSCOPE_API_KEY` 时 7/7，最终独立校验 shell 未带该变量时 6 通过 / 1 失败（`model`，需用户设置密钥）。版本号统一为 `0.1.0`，打包清单（`scripts/package.py`）验证 `version=0.1.0`、405 文件（基于 `720de3c`）。最终发布提交后创建本地 **带偏差发布 tag `v0.1.0`**（demo/本地单用户范围；见 `docs/release-notes-v0.1.0.md`、`docs/known-limitations.md`）。
>
> **明确接受的发布偏差（不作为通过项）**：真实新机 30 分钟冷启动未实测（G6 第 3 项与 DoD 第 6 条保持未勾选，仅热缓存干净副本：安装 11.7s/启动 6.93s/评测 3.57s）；Docker 控制面镜像/compose 未构建运行；Linux/macOS bash 脚本未实跑；真实模型候选质量 P1、黄金集采纳率 5/14=35.7%、DoD 第 4 条人工耗时无正式统计、真实环境/沙箱默认关、真实业务应用与缺陷注入未做；`GET /api/runs/{id}` summary 缺 run 级 verdict 字段（P2）；独立 `explore` 任务、评测页只读等边界不变。上述均已归档并进入 `docs/retrospective-v0.1.md` 的 Phase 1 路线；不宣称 G6 全部通过。

---

## 6. 接口与数据契约

### 6.1 数据模型（对齐架构 v0.3 §4.3 与编排方案）

| 分组 | 表 |
|---|---|
| 接入 | `project`、`application`、`environment`、`credential_ref`、`source` |
| 任务 | `task`、`task_stage`、`stage_run`、`human_task`、`artifact`、`event`、`audit_log` |
| 资产 | `case_entity`、`case_version`、`assertion_def`、`locator`、`test_set`、`test_set_ref`、`test_set_rule` |
| 执行 | `run_manifest`、`manifest_entry`、`run`、`case_execution`、`attempt`、`evidence_pack`、`verdict`、`human_confirmation`、`report`、`baseline` |
| 评测 | `seed_defect`、`eval_run`、`eval_metric` |

> 命名映射：编排方案的 `TaskRun`（阶段的一次执行尝试）在本计划落为 `stage_run`；一次回归 / 评测 = 一条 `run`，含 N 条 `case_execution`（用例 + 钉住的版本），每条有 1–N 个 `attempt`（重试），每个 attempt 产 1 个 `evidence_pack` → `verdict`；人工确认 / 否决 / 改判都追加 `human_confirmation`。硬不变量见 §3.3 I1–I10。

### 6.2 Phase 0 API 切片（`/api`，仅本机）

| 域 | 端点 | 说明 |
|---|---|---|
| 任务 | `POST /api/tasks`、`GET /api/tasks`、`GET /api/tasks/{id}`、`POST /api/tasks/{id}/start`、`POST /api/tasks/{id}/cancel`、`POST /api/tasks/{id}/stages/{stage}/retry` | 创建支持 `Idempotency-Key`；`start` 仅接受 `pending_execution`；`GET` 返回任务 + 阶段 + 运行 + 人工待办 + 产物 + 事件 |
| 人工 | `GET /api/human-tasks`、`POST /api/human-tasks/{id}/resolve` | `{decision, comment}`；解析后恢复任务并写审计 |
| 接入 | `GET/POST /api/projects`、`POST /api/projects/{id}/applications`、`POST /api/applications/{id}/environments`、`POST /api/environments/{id}/health` | 项目 / 应用 / 环境与健康检查；密钥只写不读回 |
| 拆解 | `POST /api/tasks/{id}/sources`、`GET /api/tasks/{id}/candidates`、`PATCH /api/tasks/{id}/candidates/{cid}`、`POST /api/tasks/{id}/confirm` | PRD 粘贴 / 上传与锚点；候选确认 / 合并 / 忽略；确认后按去向推进 |
| 草稿 / 流水线 | `GET/PUT /api/tasks/{id}/spec`、`POST /api/tasks/{id}/review`、`POST /api/tasks/{id}/compile`、`POST /api/tasks/{id}/dry-run`、`POST /api/tasks/{id}/commit` | 编辑重置下游；空断言四道守卫在此强制 |
| 资产 | `GET /api/cases`、`GET /api/cases/{id}`、`GET /api/cases/{id}/sets`、`GET/POST /api/sets`、`PATCH /api/sets/{id}`、`GET /api/sets/{id}/resolve`、`GET/POST /api/assertions`、`GET/POST /api/locators` | `cases/{id}/sets` 为引用反查；`sets/{id}/resolve` 返回当前成员与规则求值 |
| 运行 | `POST /api/runs`（`{set_id \| manifest_id \| case_ids, env}`）、`GET /api/runs/{id}`、`GET /api/manifests/{id}`、`POST /api/baselines`（`{manifest_id}`）、`GET /api/runs/{id}/baseline-diff`、`GET /api/runs/{id}/report`、`GET /api/evidence/{sha256}` | 运行启动即生成清单并钉版本；报告 / 判定 / 成本只引用清单 |
| 评测 | `POST /api/evals`、`GET /api/evals/{id}` | 种子缺陷基准 |
| 事件 | `GET /api/events/stream?task_id=&run_id=`（SSE）、`GET /api/tasks/{id}/events` | 前端实时进度 |
| 内部（Runner 任务 token） | `POST /internal/model`、`POST /internal/evidence/upload`、`POST /internal/runs/{id}/result` | Runner 不直连模型、无长期密钥（I9 / I10） |

### 6.3 CLI 切片

```bash
traceproof start [--port 8765]
traceproof doctor
traceproof task create --type generate --entry prd --project demo --env demo --file examples/prd/settlement.md
traceproof task get TASK-261228-001
traceproof task start TASK-261228-002        # 仅 pending_execution 任务可 start；生成任务停在 waiting_human
traceproof task cancel TASK-261228-001
traceproof run --set core --env demo --start  # 求值集合 → 生成清单 → 执行
traceproof eval --benchmark seed-demo --start
traceproof audit verify
```

> 外部 CI 只调 CLI（`--start`），不直连内部 API；默认创建不执行。

### 6.4 事件与审计

- 核心事件：`task.created`、`task.confirmed`、`task.start_requested`、`task.queued`、`stage.started`、`stage.completed`、`stage.failed`、`stage.waiting_human`、`human.requested`、`human.resolved`、`run.manifest.created`、`run.started`、`run.completed`、`verdict.computed`、`artifact.produced`、`task.succeeded`、`task.failed`、`task.cancelled`。
- 审计记录字段：`actor`、`action`、`resource`、`before` / `after`、`evidence_hash`、`timestamp`、`prev_hash`、`hash`；append-only，不可覆盖。
- `event` 仅追加并带 `prev_hash`；人工动作（确认 / 否决 / 改判 / 改集合成员 / 改断言）同时写 `audit_log`；`traceproof audit verify` 校验哈希链（I8 / I6）。

### 6.5 仓库结构（目标）

```text
TraceProof/
├─ docs/
├─ backend/
│  ├─ pyproject.toml + uv.lock
│  ├─ traceproof/
│  │  ├─ api/            # FastAPI 路由 / SSE / 静态 SPA 托管
│  │  ├─ core/           # 领域模型 / 状态机 / 事件 / 审计
│  │  ├─ orchestrator/   # 阶段编排 / 内嵌 worker / 租约恢复
│  │  ├─ runners/        # Playwright Python runner、browser-use adapter、沙箱启动
│  │  ├─ evidence/       # network.capture 解析 / pack / 断言 / verdict / 报告
│  │  ├─ generation/     # PRD 锚点解析 / AI 拆解 / 确认点 / 编译
│  │  ├─ assets/         # 用例版本 / 断言库 / 定位器 / 集合 / 清单 / 基线 / Git 写入
│  │  ├─ gateway/        # 进程内 ModelGateway（预算 / 脱敏 / 审计）
│  │  └─ db/             # SQLAlchemy 模型 / Alembic 迁移
│  └─ tests/             # unit / contract / integration / golden
├─ web/                  # Vite + React + TypeScript（构建产物由 FastAPI 托管）
├─ docker/
│  ├─ control.Dockerfile # Python + 构建好的 web 静态资源，无 Chromium
│  └─ runner.Dockerfile  # Python + Chromium + Playwright + browser-use，无控制面依赖
├─ examples/
│  ├─ demo-sut/          # 演示应用 + 8 个缺陷注入开关
│  ├─ prd/               # 示例 PRD（AC-1 ~ AC-4）
│  └─ cases-repo/        # 示例 Git 用例仓库（spec.json + 生成的 Python 测试）
├─ schemas/              # Pydantic 导出的 JSON Schema
├─ Makefile
└─ README.md
```

---

## 7. 测试、验收与演练

### 7.1 分层

| 层 | 内容 | 何时跑 / 命令 |
|---|---|---|
| 单元测试 | 状态机合法 / 非法迁移、集合求值（并 / 差 / 嵌套）、清单固化、断言规则表、空断言四道守卫、预算、脱敏过滤 | 每次提交 / `make check` |
| 契约测试 | Case Spec / Evidence Pack / Verdict JSON Schema；browser-use Adapter；ModelGateway 结构化输出 | 每次提交 / 依赖升级 / `make check` |
| 集成测试 | demo SUT + 注入缺陷：运行 → 证据 → 判定 → 报告；重启恢复；幂等；取消 | 每次合并 / 每日 / `make test-int` |
| 黄金集 | 10–20 条 AC 的拆解结果（引用、类型、去向）；候选质量回归 | 每次改 prompt / 模型 / `make eval-golden` |
| 基准评测 | 8 个种子缺陷：检出率 / 误报率 / 证据完整率 / 成本 | 发版前 / 模型变更 / `make bench` |
| E2E 冒烟 | 启动 + 主链关键按钮（Playwright 驱动工作台） | 发版前 / `make e2e` |

### 7.2 门禁演练 V1–V9（必演，不只看单测）

| 编号 | 里程碑 | 演练 | 通过标准 |
|---|---|---|---|
| V1 | MS2 | 手写用例三态 | 正常 pass；注入缺陷 fail 且定位到证据；去掉抓包 cannot_verify |
| V2 | MS3 | PRD 生成全链 | 2 条 AC → 候选带原句引用 → 确认 → 草稿 → 评审 → 编译 → dry-run → 入库 active v1 |
| V3 | MS3 | 空断言护栏 | 空断言草稿可保存；评审 / 编译 / dry-run / 入库四道均被阻断；补齐 expected 后通过 |
| V4 | MS3 | 编辑重置 | 评审 / 编译 / dry-run 后修改保存：下游重置、旧产物 stale、任务回 waiting_human |
| V5 | MS4 | 集合复用 | 同一用例被 2 个集合引用；改用例生成 v2 后两集当前视图自动生效；历史清单仍钉 v1 |
| V6 | MS4 | 清单与基线 | 按集运行生成清单；标记基线；再次运行给出新增 / 缺失 / 版本差异 |
| V7 | MS4 | 一任务多 Run | 1 个回归任务按集运行后聚合多条 Run 的 Verdict / 报告 / 成本（Phase 0 用回归验证） |
| V8 | MS5 | 沙箱 | 非白名单域名失败；宿主目录与密钥不可见；非 root、只读根；任务后容器销毁 |
| V9 | MS5 | 种子缺陷基准 | 检出率 ≥70%、误报率 ≤10%、证据完整率 100%；重复执行结果一致 |

### 7.3 Phase 0 收口指标

| 指标 | 门槛 | 取数 |
|---|---|---|
| 核心旅程测试点覆盖率 | 100%（2 条旅程） | 双向追踪表 |
| 入库断言有据率 | 100%（L1 原文或人工确认） | `assertion_def` 依据字段审计 |
| 证据完整率 | 100% | Evidence Pack `completeness` + 报告抽查 |
| 运行清单留存率 | 100% | 运行数 vs `run_manifest` 数 |
| 场景类型覆盖数 | 发布前 ≥7 类（12 类口径） | 场景候选池统计 |
| 黄金集引用准确率 | ≥95%（MS3 校准，新增） | 黄金集回归 |
| 草稿采纳率 | ≥60% | 草稿审计 |
| dry-run 通过率 | ≥90% | dry-run 记录 |
| 种子缺陷检出率 | ≥70% | 基准评测 |
| 误报率 | ≤10% | 基准评测 |
| 单用例运行成本 | ≤$0.2 | Run 成本记录（模型 + 浏览器 + 重试） |
| 人工耗时 | ≤10 分钟 / 用例 | 确认与编辑时间戳（单列） |

> 门槛沿用 PRD §8 的建议值；在 MS3 / MS5 用实测校准并回写。场景类型覆盖数按 PRD §8：发布前 ≥7 类（12 类口径，拆解卡默认只给「正常」，按需加）。

### 7.4 里程碑演示脚本（每 2 周一次，5–10 分钟）

| 节点 | 现场演示 | 通过标准 |
|---|---|---|
| MS0 | `make dev` 打开工作台；`doctor`；demo SUT 切 8 个缺陷；展示 S1–S4 结论 | G0 全过 |
| MS1 | 建 `generate` / `regression` / `eval` 任务（不自动跑）→ 显式 start → 杀进程重启恢复；幂等键；取消留证 | G1 全过 |
| MS2 | V1 三场景；报告点开证据；确认 / 否决 / 改判留痕 | G2 全过 |
| MS3 | V2 / V3 / V4；预算触顶 `blocked`；黄金集指标 | G3 全过 |
| MS4 | V5 / V6 / V7；集合求值单测输出；清单留存统计 | G4 全过 |
| MS5 | V8 沙箱负向；V9 基准指标；真实环境开关默认关闭 | G5 全过 |
| MS6 | 新机器 30 分钟安装；2 条旅程全链；连续 3 次一致；`v0.1.0` | G6 全过 |

---

## 8. 依赖、风险与应对

### 8.1 需要你提供的输入（不阻塞开工）

| 编号 | 输入 | 最晚 | 未提供时默认 |
|---|---|---|---|
| I-1 | 真实应用与技术栈、2 条核心旅程 | W5 | 用 demo SUT 发 v0.1，真实接入顺延 |
| I-2 | 测试环境地址、测试账号、2FA / 验证码处理 | W5 | 同上 |
| I-3 | 是否有只读测试库 / 只读代码仓库 | Phase 1 前 | 不做 DB / repo 证据（本就在 Phase 1） |
| I-4 | 模型选型（云 / 本地）与预算上限 | W1（G3-1 联调前） | OpenAI 兼容默认 + 预算 $1 / $10 |
| I-5 | 缺陷记录方式 | MS6 前 | 仅本地记录 + JSON 导出 |
| I-6 | 运行机器、是否可常驻 Docker 与本地定时 | W1（S1 / S4 前） | 本机 Docker；不可用则只跑 demo |

### 8.2 风险登记

| 编号 | 风险 | 可能性 / 影响 | 架构对应 | 应对 | 触发后的动作 |
|---|---|---|---|---|---|
| R1 | AI 拆解质量不稳（引用错、拆太碎 / 太粗） | 高 / 高 | — | 结构化输出 + 原句锚点硬校验；默认仅「正常」；黄金集回归；确认点只给选项 | MS3 第 1 周 10–20 条 AC 反馈不达标 → 缩小拆解粒度 / 加规则后处理 / 降级为“候选 + 人工补 expected” |
| R2 | 自建薄 Runner 缺 pytest 没有的分片 / 超时 / 重试能力 | 中 / 高 | RK1 | 只做最小必要能力；S2 先行验证；分片可延后不阻塞主链 | S2 不通过 → 先单进程顺序执行，分片移到 MS4 并记录 |
| R3 | browser-use 精确版本不可用或 API 变化 | 中 / 高 | RK2 | MS0 D1 由 S1 核实；Adapter 隔离；探索失败可跳过 | 不可用 → 锁当前稳定版并记录 ADR 偏差；探索降级为手动补步骤 |
| R4 | 证据体积 / 敏感信息失控 | 中 / 高 | RK3 | 响应体上限 256 KB、默认不录 video、关键头过滤、分层保留与清理命令 | 超限 → 截断并标缺项，保留哈希与完整性字段；需要时判 `cannot_verify` |
| R5 | 沙箱逃逸 / 提示注入导致数据泄露 | 中 / 高 | RK4 | 非 root、只读根、无宿主挂载、无长期密钥、白名单代理；V8 负向测试 | V8 不通过 → 关闭真实环境开关、只跑 demo，修复前不试点 |
| R6 | 模型成本 / 额度超支 | 中 / 中 | RK7 | 任务 / 日硬上限；相同 prompt 缓存；触顶 `blocked` 不重试 | 调预算或换模型；不改流程 |
| R7 | 真实应用 / 环境 / 账号未就绪 | 高 / 中 | — | demo SUT 完成全部开发与验收；W5 前收集信息；真实接入放 MS6 | 继续用 demo SUT 发 v0.1，真实接入顺延并记录 |
| R8 | 范围蔓延（提前做 P1 入口 / 网关拆分 / 队列组件） | 高 / 高 | RK8 | P0 冻结；新增必须等量换出；架构 §4.6 触发条件写死 | 未走 §9.4 变更控制的需求一律入 Phase 1 池 |
| R9 | 单人中断 / 上下文丢失 | 中 / 中 | — | 工作包独立可交付；工作面板看板 + 周志；每 2 周可演示 | 以最近一次演示版本为起点续做 |
| R10 | 控制进程故障域 / SQLite 写竞争 | 低 / 中 | RK5 / RK6 | 状态全在 SQLite；WAL + 单写队列 + 短事务 + `busy_timeout`；杀进程恢复测试 | 触发条件满足（§3.4）再评估独立 worker / PostgreSQL |
| R11 | 本机 Docker 不可用 | 中 / 中 | A2 | 无 Docker 只允许 demo SUT 运行；镜像保持单一 | 真实环境执行顺延；不绕过隔离 |
| R12 | 原型与工程实现漂移 | 中 / 低 | — | 原型 v0.6 冻结为交互规范；工程以文档 + API 为准；文档同步进度门禁 | 每个里程碑末对照差异清单修正文档 |

### 8.3 技术 spike S1–S4（MS0，逐项 ≤1 天）

| 编号 | 验证项 | 通过标准 | 不通过的处理 |
|---|---|---|---|
| S1 | 单 Runner 镜像内安装 Python 3.12 + Playwright Python + Chromium + `browser-use` 精确版本 | 同一镜像跑通 1 条 Playwright 用例（含 trace / network）与 1 次 browser-use 有界探索 | 版本冲突 → 先拆两镜像或锁可用 patch，记录 ADR 偏差 |
| S2 | 薄 Runner：按清单分片、单用例超时、结果 JSON + 证据目录 | 3 条用例 2 个进程执行，结果与证据完整 | 回退单进程顺序执行，分片延后到 MS4（不阻塞 MS2） |
| S3 | `traceproof start` 单进程托管 Vite 构建产物 + 内嵌 worker | 单进程启动、浏览器可访问、任务状态可推进 | 静态托管 / worker 拆分排期，记录触发条件 |
| S4 | SQLite WAL + 租约恢复 | 杀掉控制进程重启后任务恢复且不重复提交已完成阶段 | 调整租约 / 幂等策略后再继续，不进入 MS1 收口 |

> spike 结论写入 `docs/` 与变更记录；不通过不阻塞其他工作包，但对应后续项按「不通过的处理」列调整排期并回写风险。S1 必须在 W1 D1 由 `Traceproof doctor` / 镜像构建脚本亲手验证，不能等到 MS2 才发现版本冲突。

---

## 9. 执行治理

### 9.1 角色与节奏

- **默认 1 人**：同时承担测试设计、后端、前端、评测；每个里程碑末自评门禁。2 人时按 §4.3 的 A / B 分工，以 §6 契约与 API 为交接面。
- **每天**：看工作面板，只保留一张「进行中」卡（WIP=1）；卡住就拖到「阻塞」并在备注写原因与等谁 / 等什么。
- **每周五**：更新工作面板状态 + 写 3 行周志（完成 / 下周 / 阻塞）+ 导出快照 `workbench-YYYYMMDD.json`。
- **每 2 周**：5–10 分钟演示（§7.4 对应节点）；**每个里程碑末**：逐条勾 G 门禁并记录证据位置，未过不进入下一里程碑。
- **DoD**：代码 + 自动化测试 + Schema / 文案 + 演示可见；没有测试的工作包不算完成。
- **需求变更**：P0 冻结；新需求入 Phase 1 池；插队必须在变更记录里等量换出（§9.4）。

### 9.2 项目工作面板（`docs/project-workbench.html`）

- **定位**：本计划的唯一进度视图，不是产品功能；单文件、无外部依赖、离线打开；数据与本文同一份生成（v2.0）。
- **页面**：
  - **总览**：当前焦点里程碑、加权进度（已完成 100% / 进行中 50% / 阻塞 0% / 待办 0%，按人日加权）、下一批工作包、验收硬线。
  - **里程碑甘特**：W1–W18 的周分配（含缓冲）与周计划表，标出当前周与本日。
  - **WBS 看板**：待办 → 进行中 → 阻塞 → 已完成；卡片可拖拽或点按钮改状态；点卡片看产出 / 验收 / 依赖 / 负责人，可写备注。
  - **门禁与验收**：DoD、G0–G6、V1–V9、收口指标，逐条可勾选。
  - **风险与决策**：R1–R12、S1–S4、P1–P10、演进触发条件。
- **规则**：
  - 门禁项只有在能指出证据（命令输出 / 演示 / 产物路径）后才勾选；G 门禁全部勾完，才把下一里程碑的第一张卡拖入「进行中」。
  - 阻塞卡必须写备注（原因 + 等谁 / 等什么 / 决策点）；每日站会式自检先看阻塞列。
  - 状态存浏览器 `localStorage`（键 `traceproof.workbench.v2`）；换机器或归档用「导出 / 导入」JSON 快照；**重置**清空状态回到初始（仅 `G0-0` 已完成），计划口径变更时先导出旧快照再重置。
  - 进度以工作面板为准，不另建表格；计划范围 / 工期 / 门禁以本文变更记录为准，面板不反向改文档。

### 9.3 默认决策（未确认则按此执行）

| 编号 | 决策项 | 默认 |
|---|---|---|
| P1 | 首个被测对象 | 随仓库 demo SUT + 示例 PRD；真实应用 MS6 接入；未就绪则以 demo 发 v0.1 |
| P2 | Phase 0 生成入口 | 只验收 PRD；口述文本可附带复用同一拆解管线，不设验收门槛 |
| P3 | 编译产物格式 | Playwright Python（pytest + `traceproof_runner` 库），Runner 与后端同语言、同一 Runner 镜像 |
| P4 | 断言范围 | UI 文本 / 状态 + Network / API JSON；DB / 日志 / 视觉进 Phase 1 / 2 |
| P5 | 预算默认值 | 单任务模型调用上限 $1、每日 $10（可配置，试点校准） |
| P6 | 原型是否继续改造 | 原型 v0.6 冻结为交互规范；不继续扩建单文件原型 |
| P7 | 真实环境执行门禁 | 只有 V8 沙箱验收通过后才允许对非 demo 环境执行；之前开关默认关闭 |
| P8 | Phase 0 任务类型 | `generate` / `regression` / `eval`；`diagnose` / `reconcile` / 独立 `explore` 进 Phase 1 |
| P9 | 排期与估算口径 | 5 有效人日 / 周；缓冲 15%；MS0–MS2 ±15%、MS3 ±25%、MS4–MS6 ±15%；节假日不预扣，用缓冲抵消 |
| P10 | 文档真相源 | 本计划 v2.0 管范围 / 工期 / 门禁；架构 v0.3 管选型 / 不变量；冲突以较新版本的变更记录为准 |

### 9.4 变更控制

- **触发**：门禁连续 2 周未过；spike 不通过；真实应用信息变化；新增 P0 级需求。
- **动作**：写变更记录 → 只重估受影响工作包 → 从缓冲扣或从 Phase 1 池等量换出 → 同步本文、PRD、架构文档 → 更新工作面板数据（重置或重新导入）→ 重新确认关键路径。
- **硬约束**：不得删除或弱化 V1–V9 门禁；不得绕过 V8 对真实环境执行；不得把 P0 验收项顺延为“以后补”。

---

## 10. Phase 1 / Phase 2 路线（不在本期承诺）

### Phase 1（约 6–8 周，按 3 个迭代；开启前先按 §3.4 复核触发条件）

| 迭代 | 主题 | 主要 P1 项 | 目的 |
|---|---|---|---|
| P1-a | 失败闭环 | M2-14 CI 失败诊断、M2-16 PR 线索、M4-7 失败归因、M7-2 JUnit / CLI 输出、M6-4 失败分类 | 让 CI / PR 失败能进来、能归因、能回写验证 |
| P1-b | 存量与质量 | M2-15 用例文档对账、M2-5 AI 预审、M2-7 追踪矩阵、M3-10 RTM、M3-4 定位器失效检测增强、M3-7 数据模板与清理 | 存量资产可对账；生成质量与维护成本改善 |
| P1-c | 证据与评测 | M1-2 / M1-3 / M1-4 只读证据源（repo / 日志 / DB）、M5-3 ~ M5-7、M4-3 并发与 flaky 隔离、M4-8 成本统计、M8-2 ~ M8-4、M9-3 / M9-4 / M9-5、M3-14 引用反查增强 | 判定更强；指标可度量；数据不出域可选 |

### Phase 2（有余力再做）

契约接入（M1-5）、不变量对账（M3-12 / M5-8 / M6-6）、独立 LLM Judge（M6-7）、根因聚类（M6-8）、异常注入（M2-17）、趋势 / 通知 / 导出（M7-3 ~ M7-5）、评测对比与 BadCase 飞轮（M8-5 / M8-6）、知识新鲜度（M8-7）、成本看板（M8-8）、提示注入与凭证轮换（M9-6 / M9-7）、多项目队列（M4-10）。

---

## 11. 与既有文档的关系

| 文档 | 关系 |
|---|---|
| `docs/ui-test-platform-feature-map.md` v0.6 | 功能范围与优先级来源；本计划 §2.1 覆盖其 P0 24 项 |
| `docs/generation-flows-by-source.md` v3 | Phase 0 实现 PRD 入口 + 共用拆解 / 确认点；其余入口在 Phase 1 |
| `docs/test-scenario-sources.md` | 场景类型、权威级与来源边界的规则来源 |
| `docs/traceproof-system-architecture-2026.html` | 安全边界、沙箱与证据原则来源；**技术选型与数据模型以 [架构优化 v0.3](./architecture-optimization-v0.3.md) 为准** |
| `docs/architecture-optimization-v0.3.md` | 技术基线、ADR-17~24、I1–I10、QAS-1~7、S1–S4、演进触发条件 |
| `docs/task-orchestration-plan.md` | 任务状态机、阶段编排、API / CLI 契约的直接依据 |
| `docs/prototype/index.html` v0.6 | 交互与文案规范（已冻结为规范；不再扩建演示数据） |
| `docs/project-workbench.html` | 本计划 v2.0 的执行工作面板（甘特 / 看板 / 门禁 / 风险与决策） |

---

## 12. 启动清单（W1，2026-12-28 起）

- [x] D1：建 monorepo 骨架与 `make dev` / `make check`（G0-1）；Web 壳起 7 页路由（G0-3 开工）
- [x] D1：核实 `browser-use` 精确可用版本，启动 S1（单镜像内 Playwright Python + browser-use）；预演 S4（SQLite 租约恢复）
- [x] D1–D2：契约 v0 + JSON Schema 导出（G0-4）；demo SUT 8 开关 + 示例 PRD（G0-5）
- [x] D2：`doctor` 可用（G0-2）；S2（薄 Runner 分片）/ S3（单进程托管 SPA）并记录结论
- [x] D3–D4：收口 G0 门禁；打开 `docs/project-workbench.html`，把第一张卡拖进「进行中」，导出初始快照
- [ ] 确认 §9.3 默认决策是否有异议；如已有真实应用 / PRD，开始按 §8.1 提供输入

> T6-6 核对（2026-12-27）：前 5 项已有实现/测试证据（“make dev/check”以等价命令实测）；工作面板卡拖动与导出初始快照无本轮证据，保留未勾；D3–D4 的默认决策按执行记录处理（用户指示试点项目为当前 TraceProof 开发项目，真实外部应用未提供，按计划降级 demo SUT）。

---

## 13. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-12-25 | 初版：Phase 0 里程碑 MS0–MS6、WBS 与工作量、工程方案、验收矩阵、风险、Phase 1 / 2 路线、治理与启动清单 |
| v1.1 | 2026-12-25 | 技术选型同步架构优化 v0.3：Python 3.12 单运行时、Playwright Python 编译 / 执行、Vite + React 静态 SPA、进程内 ModelGateway / Evidence 校验、单 Runner 镜像双入口；范围、里程碑与工作量不变 |
| v2.0 | 2026-12-25 | 架构师重写：补 S1–S4、Web 壳、Runner 完整版等漏项并重估 67.5 → 76.5 人日（15–16 周 → 约 17–18 周）；改为 5 人日 / 周的周计划与 2 人 A / B 拆分；交付 `docs/project-workbench.html`（G0-0）并写入治理；补 ADR / 不变量 / 门禁 / API / CLI / 默认配置 / spike 失败分支 / 风险登记 |
| v2.1 | 2026-12-27 | T6-6 最终门禁受理：G0/G1/G2 按证据勾选并补最终 HEAD 复验记录；G6 第 4 项与 §12 前 5 项勾选；G6 第 1/3 项与 DoD 新机冷启动保留未勾，明确带偏差发布 `v0.1.0` 口径 |
