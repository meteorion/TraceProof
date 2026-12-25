# TraceProof 系统架构评审与优化（v0.3）

> 版本：v0.3 · 2026-12-25  
> 作者：首席解决方案架构师  
> 状态：**提议（待实施）**  
> 基线：[功能基线 v0.6](./ui-test-platform-feature-map.md)、[任务编排方案](./task-orchestration-plan.md)、[项目执行计划](./project-execution-plan.md)、[五入口流程 v3](./generation-flows-by-source.md)、[原型 v0.6](./prototype/index.html)  
> 评审对象：[系统架构 v0.2（HTML）](./traceproof-system-architecture-2026.html)  
> 变更范围：**技术选型为主** + 数据模型对齐 v0.6 + 部署单元收敛。安全边界、证据不可变、独立判定三类原则全部保留，功能范围不变。

---

## 0. 执行摘要

**结论：v0.2 的安全架构方向是对的，不需要重画边界；需要优化的是“为了边界清晰而把组件拆得过多、运行时用了两套语言”，以及数据模型停在 PRD v0.3、未跟上 v0.6 的测试集 / 运行清单模型。**

推荐基线可以压成一句话：

> **Python 3.12 单运行时**（FastAPI 控制面 + Playwright Python 执行/编译 + browser-use 探索 + pytest 驱动生成测试）+ **Vite + React + TS 静态 SPA**（Node 只在构建期出现）+ **SQLite WAL + 本地内容寻址文件 + Git 用例仓库** + **一个 Runner 镜像双入口（每任务容器）**；Model Gateway、Evidence 校验与打包先是控制进程内的显式模块，接口保持可替换；**不引入 Redis / Celery / Temporal / NATS / LiteLLM Proxy / S3 / Node 运行时**。

### 关键变化（v0.2 → v0.3）

| # | v0.2 选型 | v0.3 优化 | 解决什么问题 |
|---|---|---|---|
| 1 | 控制面 Python，执行/编译为 Playwright 泛称；执行计划落地成 TS + `runner-js` | **Playwright Python**：生成 `pytest` + Playwright Python 测试，Runner 亦是 Python | 去掉 Node 运行时、第二套依赖、第二个证据采集实现；一个人只维护一套语言栈 |
| 2 | 前端 React + **Next.js** | **Vite + React + TypeScript 静态 SPA**，由 FastAPI 直接托管 | 单用户本地工具不需要 SSR / SEO；少一个 Node 服务进程与构建/部署复杂度 |
| 3 | Model Gateway、Evidence Gateway 倾向独立容器/服务 | **进程内模块**（显式接口 + 独立包边界），Runner 仍是独立容器 | Phase 0 压到 2 个镜像、1 个常驻服务；边界靠接口和 token 而不是多起容器 |
| 4 | 工作流“SQLite 任务表 + 可恢复；可选 Temporal / Redis / NATS” | **SQLite 持久化状态机 + 单控制进程内嵌 worker + 租约恢复**；事件表即 Outbox | 不引入 Redis/Celery；恢复语义可测试、可迁移 |
| 5 | 数据模型：`Baseline / RegressionSet` 存 `case_versions` 快照、发布即不可变 | **对齐 PRD v0.6**：CaseVersion 唯一可复用；TestSet 只存引用/规则；RunManifest 钉版本；Baseline 指向清单 | 消除架构文档与产品基线之间的矛盾；保证“改用例 v2 自动生效、历史清单不变” |
| 6 | 证据/产物/元数据“本地文件 / S3 可选”、全量留存 90–180 天 | **仅本地文件系统**；分层保留（全量 30 天 / 摘要 180 天 / 哈希长期）；对象存储到触发条件再上 | 控制磁盘与备份成本；避免早期云依赖 |

**代价（如实说明）**：放弃 Node 版 Playwright Test 自带的 projects / 分片 / HTML 报告，需要自己写一层薄 Runner（约 300–500 行量级）；放弃 Next.js 的 SSR（自用场景用不到）；进程内网关与控制面共享故障域（可接受，接口已预留拆分）；`browser-use` 精确版本号需在 MS0 核实 PyPI 实际可用版本。

**预期收益**：运行期语言 2 → 1；常驻服务 1 个（control）+ 按需 Runner 容器；镜像 2 个（control / runner）；新增第三方常驻组件 0 个；启动链路与排障面显著缩短，对 15–16 周单人交付更现实。

---

## 1. 约束与质量属性场景

### 1.1 约束（设计输入，不可违背）

| 类别 | 约束 |
|---|---|
| 使用者 | 自己（SDET / QA）+ 可选 1–2 名协作者；无 RBAC / 审批流 / 多租户 |
| 交付 | 单人全职约 15–16 周跑通 Phase 0（1 应用、2 条核心旅程、24 项 P0）；**一人可维护**是硬约束 |
| 形态 | 本地优先、单机 / 常驻机器、一条命令启动；不对接也不依赖任何企业 ALM / 测试平台 |
| 安全 | Agent 执行在独立沙箱容器；非 root、只读根、无宿主挂载、出网白名单；数据源只读；密钥不进模型、不进 Runner |
| 可信 | 没有证据不得 `pass`；Verdict 五态且不由执行者自评；`flaky` 是独立标签；断言修改与入库必须人工确认 |
| 资产 | 用例是唯一可复用实体；测试集只存引用；运行清单钉版本；基线标记某次清单；Git 管理编译产物，可 diff / 回滚 |
| 范围 | Phase 0 只做 PRD 生成入口 + 资产管控 + 执行 + 证据 + 报告；其余 4 个入口与 DB/日志/repo 证据在 Phase 1 |
| 预算 | 模型调用有任务 / 日硬上限；单用例运行成本目标 ≤ $0.2；运行成本与人工耗时分开统计 |

### 1.2 质量属性场景（架构驱动力）

> 评分与门槛沿用 PRD §8 / 执行计划 §6.3；未实测前均为**目标值（假设）**，在 MS3 / MS5 校准。

| 编号 | 场景（刺激 → 响应） | 度量 | 验证方式 |
|---|---|---|---|
| QAS-1 | 任意一条 Verdict 产生时，必须能取到 expected 来源、actual、Network 证据与证据包哈希 | 证据完整率 100%；缺证 → `cannot_verify` | 集成测试 + 报告抽查 + 完整性校验 |
| QAS-2 | 审查者从报告定位一条失败断言并打开对应证据（Network / 截图 / trace） | ≤ 2 次点击、≤ 3 秒（300 条用例规模） | E2E 冒烟 + 手工计时 |
| QAS-3 | 被攻破或被提示注入的 Runner 尝试读宿主目录 / 密钥 / 访问白名单外域名 | 100% 失败；宿主无泄露；任务后容器销毁 | 沙箱负向测试（演练 V8）+ 网络日志 |
| QAS-4 | 控制进程在阶段执行中被杀，重启后恢复 | ≤ 30 秒内回到可继续状态；不重复完成已提交阶段；已产出证据不丢 | 杀进程恢复测试 |
| QAS-5 | 同一用例版本 + 同环境 + 同 commit 重跑 3 次 | 非 flaky 用例 Verdict 3/3 一致；flaky 只打标签不改写判定 | 基准重放脚本 |
| QAS-6 | 单任务模型/浏览器花费逼近预算 | 达到任务上限立即中止并标 `blocked/budget_exceeded`，不自动重试 | 预算单测 + 限额注入 |
| QAS-7 | 新机器按 README 从克隆到跑通 demo SUT | ≤ 30 分钟；运行时语言 1 种、镜像 2 个、常驻服务 1 个 | 安装演练（MS6） |

### 1.3 假设（待验证）

| 编号 | 假设 | 不成立时的处理 |
|---|---|---|
| A1 | `browser-use 1.0.x` 存在可安装的精确版本，兼容 Python 3.12 与 Chromium | MS0 第一天核实；不可用则锁当前可用稳定版并记录偏差（不阻塞主链，探索可跳过） |
| A2 | 本机 / 常驻机器可运行 Docker 与 Chromium | 不可用则只允许 demo SUT 运行；真实环境执行顺延（不降级隔离） |
| A3 | 被测应用可通过测试域名访问，测试账号可准备 | 试点继续使用 demo SUT，真实接入顺延至 MS6 后 |
| A4 | 模型服务提供 OpenAI 兼容接口（云或本地） | 用适配器接第二协议；不在业务模块直连厂商 SDK |
| A5 | 单次回归 ≤ 100 条用例、单机并发 ≤ 2 个 Runner 容器 | 超限时再评估拆分 worker / PostgreSQL / Redis（见 §4.6 触发条件） |

---

## 2. 现状评审（架构 v0.2）

**总体结论：有条件通过。** 安全边界（控制 / 执行 / 证据 / 数据四平面分离）、Evidence Pack 不可变、Verifier 独立、确定性回归优先这四条是资产，保留；技术选型与数据模型需按本文修订后再进入实施。

| 编号 | 级别 | 问题 | 证据 / 位置 | 影响 | 建议 |
|---|---|---|---|---|---|
| R1 | **P0** | 数据模型与 PRD v0.6 冲突：`Baseline / RegressionSet` 保存 `case_versions 快照`、称“发布即不可变” | 架构 v0.2 §5.1 / §5.2 实体表 vs PRD §M3 测试集与用例复用模型 | 若照此建表，会复现“集合快照分叉”：改用例后多个集合各存旧版；与“集合只存引用、清单钉版本”直接矛盾 | 改为 `TestSet（静态引用 / 动态规则）` + `RunManifest / ManifestEntry` + `Baseline(manifest_id)`（§5.3、ADR-21） |
| R2 | **P1** | 运行期两套语言栈：控制面 / browser-use 是 Python，执行与编译产物却是 Playwright TS + Node（执行计划 §5.1 / P3） | 架构 v0.2 §8.1“Playwright”；执行计划 §5.1、§5.2 | 两个运行时、两份镜像、两套证据采集实现；单人维护成本与升级面翻倍 | 统一 Python：生成 Playwright Python 测试，Runner 共用 Python 镜像（ADR-17） |
| R3 | **P1** | 前端选 Next.js，但自用本地工具无 SSR / SEO / 多路由服务需求 | 架构 v0.2 §8.1 | 多一个 Node 运行时与服务进程；构建部署更重，违背“组件最少” | 改 Vite + React + TS 静态 SPA，由 FastAPI 托管（ADR-18） |
| R4 | **P1** | 架构文档版本落后：仍对齐 PRD v0.3（80 项、S0–S5 旧资产模型），没有 Task / Stage / HumanTask / Artifact，也没有五入口、运行清单 | 架构 v0.2 顶部“对齐功能基线 v0.3”、§6 流程 | 按文档实现会漏掉任务编排与 v0.6 测试集模型 | 数据模型以本文 §5.3 为准；阶段/状态机引用 `task-orchestration-plan.md` |
| R5 | **P1** | 网关层过早物理拆分：Model Gateway、Evidence Gateway 被写成独立服务 / 容器 | 架构 v0.2 §2 容器图、§8.1 表 | Phase 0 实际只需 `network.capture` 一类证据、单模型提供方；多两个进程对单人无收益 | 逻辑边界保留、物理上先做进程内模块；P1 出现多模型 / 多数据源再拆（ADR-19） |
| R6 | **P1** | 备选重型组件（Redis / NATS / Temporal / Kubernetes）散落在选型表里，没有“什么时候才上”的明确门槛 | 架构 v0.2 §8.1、§8.3 | 容易在实现期被“顺手引入”，违背简单优先 | 写死触发条件（§4.6），Phase 0/1 默认全部不引入（ADR-20） |
| R7 | P2 | “LiteLLM 作为起点”未说明是 SDK 还是 Proxy | 架构 v0.2 §8.1 模型接入行 | 团队会纠结是否多部署一个代理 | 明确：默认用 `openai` SDK 做进程内 ModelGateway；多提供方 / 本地模型路由时再换 LiteLLM Proxy（ADR-19） |
| R8 | P2 | `browser-use==1.0.x` 不是合法精确 pin；无依赖哈希 / 锁文件要求 | 架构 v0.2 §3.1、§8.1 | “精确锁定”落空，升级不可控 | 锁到 patch 版本 + `uv.lock` / constraints + 镜像 digest；契约测试（ADR-23） |
| R9 | P2 | 证据全量保留 90–180 天，没有大小上限与分层 | 架构 v0.2 §5.4 | trace / video / 响应体膨胀后磁盘不可控 | 全量 30 天、摘要 180 天、哈希长期；body 上限、默认不录 video（ADR-24） |
| R10 | P2 | 可观测性同时写本地日志 + 审计 hash 链 + OpenTelemetry，主次未分 | 架构 v0.2 §8.1 | 早期接入 OTel 增加依赖但不解决核心问题 | Phase 0 用结构化 JSON 日志 + `trace_id` + 审计哈希链；OTel 延后 |
| R11 | P2 | 资产真相源表述为“SQLite 索引 + 本地文件 + Git”，双写边界未定义 | 架构 v0.2 §5.4、§5 | 编译产物进 Git、Spec 在 SQLite 时，可能出现漂移或两处都可写 | 定义单写者：编译服务一次提交 `spec.json + 测试文件` 到 Git，Git 为制品记录，SQLite 为事务状态与索引（ADR-22） |

---

## 3. 候选方案与加权选型

> 权重沿用方法论默认（业务契合 20% / 成熟度 15% / 团队匹配 15% / 性能扩展 15% / TCO 15% / 生态 10% / 运维 5% / 锁定退出 5%）；评分为 1–5 的**架构判断**，不是压测基准；得分差 < 0.3 视为相当，再看定性条件。

### 3.1 总体技术栈：三种组合

| 维度 | 权重 | A 单 Python 栈（推荐） | B 双栈（v0.2 + TS Runner） | C 全 TS 栈 |
|---|---|---|---|---|
| 说明 | — | Python 控制 + Playwright Python + browser-use；Vite SPA | Python 控制 + Next.js + Playwright TS/Node；browser-use 独立 | Node 控制（Fastify / Nest）+ Playwright TS + Next.js；browser-use 仍需 Python 边车 |
| 业务契合度 | 20% | 5（1.00） | 5（1.00） | 4（0.80） |
| 成熟度与稳定性 | 15% | 4（0.60） | 5（0.75） | 5（0.75） |
| 团队匹配度 | 15% | 5（0.75） | 3（0.45） | 2（0.30） |
| 性能与扩展 | 15% | 4（0.60） | 4（0.60） | 4（0.60） |
| 总拥有成本 | 15% | 5（0.75） | 3（0.45） | 2（0.30） |
| 生态与集成 | 10% | 4（0.40） | 5（0.50） | 5（0.50） |
| 运维复杂度 | 5% | 5（0.25） | 3（0.15） | 3（0.15） |
| 锁定与退出 | 5% | 5（0.25） | 4（0.20） | 4（0.20） |
| **加权总分** | 100% | **4.60** | 4.10 | 3.60 |

**结论：选 A。** 关键理由：`browser-use` 本身是 Python，控制面已选 Python，再把执行/编译留在 Python 可以消掉整个 Node 运行期；B 的成熟度优势（Playwright Test 内置能力）抵不过双语言、双镜像的长期维护成本；C 因 browser-use 仍需 Python 边车，等于双栈且丢掉了 Django / 测试生态的既有匹配。  
**成立条件**：A1（browser-use 可用）、团队以 Python 为主、单机 ≤ 2 并发。**对应 ADR-17、18。**

### 3.2 确定性执行与编译产物

| 维度 | 权重 | A Playwright Python + pytest（推荐） | B Playwright TS + `@playwright/test` | C 声明式 YAML DSL + 通用解释器 |
|---|---|---|---|---|
| 业务契合度 | 20% | 5（1.00） | 5（1.00） | 3（0.60） |
| 成熟度与稳定性 | 15% | 4（0.60） | 5（0.75） | 3（0.45） |
| 团队匹配度 | 15% | 5（0.75） | 3（0.45） | 4（0.60） |
| 性能与扩展 | 15% | 4（0.60） | 4（0.60） | 5（0.75） |
| 总拥有成本 | 15% | 5（0.75） | 3（0.45） | 5（0.75） |
| 生态与集成 | 10% | 4（0.40） | 5（0.50） | 3（0.30） |
| 运维复杂度 | 5% | 5（0.25） | 3（0.15） | 4（0.20） |
| 锁定与退出 | 5% | 5（0.25） | 4（0.20） | 3（0.15） |
| **加权总分** | 100% | **4.60** | 4.10 | 3.80 |

**结论：选 A。**
- 编译产物 = 用例仓库里的 **Python 测试模块**（`pytest` 用例 + `traceproof_runner` 库：Playwright sync API、步骤记录、Network / Console / 截图 / trace 采集）。仍是“真实 Playwright 代码”，可读、可 diff、可回滚，符合 PRD M3-2；不是 C 那种把逻辑困在 DSL 里。
- 自建薄 Runner 补足 `pytest` 没有的能力：按清单分片（多进程）、单用例超时、基础设施重试（仅瞬时错误）、结果 JSON + trace 路径回传。Playwright Python 官方支持 trace viewer、video、codegen、多浏览器上下文，证据能力不缺。
- 放弃 B 的理由：只为“内置 test runner 特性”多养一个 Node 运行时与镜像不划算；B 作为 Runner Adapter 的替换路径保留（将来若团队要求 TS 用例，只需替换执行适配层，不重写控制面）。
- 硬约束：生成测试必须通过受控 helper 采集证据，禁止在测试里直接写数据库或访问非白名单域名；Runner 进程只信任务 token。

### 3.3 前端交付方式

| 维度 | 权重 | A Vite + React + TS SPA（推荐） | B Next.js | C Jinja2 + HTMX / Alpine |
|---|---|---|---|---|
| 业务契合度 | 20% | 5（1.00） | 3（0.60） | 4（0.80） |
| 成熟度与稳定性 | 15% | 5（0.75） | 5（0.75） | 5（0.75） |
| 团队匹配度 | 15% | 4（0.60） | 4（0.60） | 4（0.60） |
| 性能与扩展 | 15% | 5（0.75） | 4（0.60） | 5（0.75） |
| 总拥有成本 | 15% | 5（0.75） | 2（0.30） | 5（0.75） |
| 生态与集成 | 10% | 4（0.40） | 5（0.50） | 3（0.30） |
| 运维复杂度 | 5% | 5（0.25） | 2（0.10） | 5（0.25） |
| 锁定与退出 | 5% | 5（0.25） | 4（0.20） | 5（0.25） |
| **加权总分** | 100% | **4.75** | 3.65 | 4.45 |

**结论：选 A。** 单用户本地部署不需要 SSR / SEO / 多区域；工作台有拖拽、抽屉、实时进度、diff、证据联动等重交互，纯 HTMX 写起来更费劲。Vite 构建产物是静态文件，由 FastAPI 直接托管；Node 只在开发机和 CI 构建时使用，**运行时不依赖 Node**。前端状态：服务端数据用 TanStack Query，跨页轻状态用 React context / 少量 Zustand，不引入大型 UI 框架，样式沿用原型 CSS 变量。  
**退路**：若后续想进一步减依赖，HTMX 方案保留为候选，但不是当前主线。

### 3.4 模型接入（Model Gateway）

| 维度 | 权重 | A 进程内 ModelGateway 模块（推荐） | B LiteLLM Proxy 独立服务 | C 业务模块直连厂商 SDK |
|---|---|---|---|---|
| 业务契合度 | 20% | 5（1.00） | 4（0.80） | 2（0.40） |
| 成熟度与稳定性 | 15% | 4（0.60） | 4（0.60） | 5（0.75） |
| 团队匹配度 | 15% | 5（0.75） | 4（0.60） | 4（0.60） |
| 性能与扩展 | 15% | 5（0.75） | 4（0.60） | 5（0.75） |
| 总拥有成本 | 15% | 5（0.75） | 3（0.45） | 3（0.45） |
| 生态与集成 | 10% | 4（0.40） | 5（0.50） | 4（0.40） |
| 运维复杂度 | 5% | 5（0.25） | 3（0.15） | 4（0.20） |
| 锁定与退出 | 5% | 4（0.20） | 4（0.20） | 2（0.10） |
| **加权总分** | 100% | **4.70** | 3.90 | 3.65 |

**结论：选 A。** 一个显式模块：`ModelGateway.complete(task_id, schema, messages, budget)` + 提供方适配（默认 OpenAI 兼容 `openai` SDK）；强制结构化输出（JSON Schema / Pydantic 校验，最多 2 次修复重试）；统一记录 token、费用、延迟、模型版本；模型白名单与预算硬上限在模块内执行。**Runner 不直接出网调用模型**：它拿任务级 token 调控制面的 `/internal/model`（或等价内部端点），由 ModelGateway 转发，这样模型密钥只存在控制进程可读的密钥存储中。  
**触发换成 B**：需要同时路由 ≥ 2 家模型或本地模型 + 云模型按任务分流、或需要跨进程共享配额时，再把同一接口后面换成 LiteLLM Proxy；不改变调用方契约（ADR-19）。

### 3.5 工作流与队列

| 维度 | 权重 | A SQLite 持久化状态机 + 内嵌 worker（推荐） | B Celery + Redis | C Temporal |
|---|---|---|---|---|
| 业务契合度 | 20% | 5（1.00） | 4（0.80） | 3（0.60） |
| 成熟度与稳定性 | 15% | 4（0.60） | 5（0.75） | 5（0.75） |
| 团队匹配度 | 15% | 5（0.75） | 4（0.60） | 2（0.30） |
| 性能与扩展 | 15% | 4（0.60） | 4（0.60） | 4（0.60） |
| 总拥有成本 | 15% | 5（0.75） | 3（0.45） | 2（0.30） |
| 生态与集成 | 10% | 4（0.40） | 5（0.50） | 5（0.50） |
| 运维复杂度 | 5% | 5（0.25） | 2（0.10） | 1（0.05） |
| 锁定与退出 | 5% | 5（0.25） | 4（0.20） | 3（0.15） |
| **加权总分** | 100% | **4.60** | 4.00 | 3.25 |

**结论：选 A。** 直接实现 `task-orchestration-plan.md` 的 `Task / TaskStage / HumanTask / Event` 状态机：SQLite 表 + 一个内嵌 worker（asyncio 任务或独立协程）+ 阶段租约（`lease_until`、`attempt`）+ 幂等键；运行浏览器/Playwright 的工作一律在外部 Runner 容器，worker 本身只做状态推进与轻量 AI 调用，不会长时间阻塞。重启扫描 `running` 且租约过期的阶段 → 新 attempt。  
**触发升级**：单控制进程队列积压 > X、需要多机 worker、或跨机恢复要求出现时才评估 B / C；目前均为“不做”。

### 3.6 其他层选型决议

| 层 | v0.3 决定 | 理由 | 何时改（触发） |
|---|---|---|---|
| 元数据 | SQLite 3（WAL）+ SQLAlchemy 2 + Alembic；FTS5 可选 | 单文件、随项目备份、零运维；并发写只有控制进程 | 多协作者常驻服务 / 并发写冲突 → PostgreSQL |
| 证据 / 产物 | 本地内容寻址目录（`data/evidence/<sha256>`）；默认不启用 S3 | 一条命令可跑、无云依赖、可校验 | 需要跨机共享或备份到远端 → 对象存储（S3 / MinIO） |
| 资产 | Git CLI 子进程写用例仓库；`compile` 服务是唯一写者 | 无额外库；提交记录天然审计；可 diff / 回滚 | 用例规模或子模块复杂化 → 轻量 Git 库封装 |
| 密钥 | `keyring`（Windows Credential Manager / macOS Keychain / Linux Secret Service），容器场景用环境变量注入短时 token | 不落明文；密钥只在控制进程 | 多机部署 → Vault / 云 KMS |
| 沙箱 | Docker Engine 本机启动 Runner 容器；非 root、只读根、tmpfs 工作区、无宿主挂载、出网白名单、任务后 `--rm` | 与执行计划门禁一致；无需 K8s | 多机并发 / 强化隔离 → gVisor / Kata / K8s（P2） |
| CLI | Typer，与后端同包 | 与领域模型同源，无重复定义 | — |
| 测试 | pytest + pytest-asyncio + httpx；E2E 用 Playwright Python；前端 `tsc --noEmit` + `vite build` | 单语言测试链；不需要额外 Node 测试框架 | 前端逻辑复杂到需要单测 → Vitest（构建期） |
| 依赖 / 打包 | `uv` + `pyproject.toml` + `uv.lock`；前端 `pnpm`（仅构建） | 可复现、快；前端产物打进控制包 | — |
| 可观测 | 结构化 JSON 日志 + `trace_id` / `task_id` / `run_id` + 审计 hash 链；不接 OTel | 单人排障够用；审计独立 | 多进程 / 多机 → OpenTelemetry + 导出 |
| 模型 | 进程内 ModelGateway（§3.4） | 少一个服务；预算 / 审计集中 | ≥2 提供方或本地路由 → LiteLLM Proxy |
| 前端运行时 | 静态 SPA 由 FastAPI `StaticFiles` 托管，不加 Node | 运行时单进程 | 需要 SEO / 多端 → 再说（不会发生） |

---

## 4. 目标架构（v0.3）

### 4.1 容器视图（C4 L2）

```mermaid
flowchart LR
  U["用户 / 本地 CLI / 外部 CI"] --> WEB["Web 工作台<br/>Vite React TS 静态 SPA"]
  U --> CLI["traceproof CLI (Typer)"]
  WEB --> API["Control 进程<br/>FastAPI + 内嵌 Worker + 静态资源"]
  CLI --> API

  subgraph CONTROL["Control 进程（单机常驻，仅监听 127.0.0.1）"]
    API --> CORE["领域模块<br/>任务编排 / 生成 / 资产 / 证据校验 / 验证 / 报告"]
    CORE --> ORCH["SQLite 状态机 + 租约恢复<br/>事件 / 审计哈希链"]
    CORE --> MODELS["ModelGateway 模块<br/>预算 / 脱敏 / 审计"]
  end

  ORCH --> DB[("SQLite WAL<br/>任务 / 资产 / 判定 / 审计")]
  CORE --> CAS[("本地证据与产物<br/>内容寻址 只读")]
  CORE --> GIT[("Git 用例仓库<br/>spec.json + Python Playwright 测试")]
  MODELS --> LLM["模型服务<br/>OpenAI 兼容 API / 本地模型"]

  CORE -->|"创建临时容器 + 任务 token"| RUN["Runner 容器（每任务一个，用后销毁）<br/>非 root · 只读根 · 无宿主挂载<br/>Python 3.12 + Chromium<br/>Playwright / browser-use 双入口"]
  RUN -->|"状态 / 原始证据上传"| API
  RUN -->|"模型推理经控制面"| API
  RUN -->|"仅白名单代理"| SUT["被测 Web 系统（SUT）"]
```

**文字解读**：
- **控制进程**：API、worker、Web 静态资源、ModelGateway、Evidence 校验 / 封装都在同一个 Python 进程里；这是 Phase 0 唯一常驻服务。模块之间保持包边界与 schema 隔离，禁止跨模块直接写表，统一经应用服务与事件。
- **Runner 容器**：真正的执行面边界。每任务启动一个，拉取任务包与编译产物，执行 Playwright 回归或 browser-use 探索，上传原始证据与结果；拿不到元数据库、用例仓库写权限、模型密钥与数据源凭证。
- **不再有独立 Model Gateway / Evidence Gateway 容器**：ModelGateway 是控制进程里的模块，Runner 只能通过带任务 token 的内部端点间接调用；Evidence 的入库、校验、封装、哈希由控制进程负责，`network.capture` 由 Runner 在浏览器上下文采集后上传。接口契约保留，P1 需要接 DB / 日志 / 仓库证据时再评估是否独立成服务。
- **Git 用例仓库**与**本地证据目录**是数据面；外部只有 SUT（Runner 经白名单访问）与模型服务（控制进程访问）。

### 4.2 部署与隔离（Phase 0）

| 项 | 设计 |
|---|---|
| 启动 | `traceproof start`（或 `make dev`）起一个控制进程：FastAPI + 内嵌 worker + 静态 SPA；浏览器打开 `http://127.0.0.1:<port>` |
| 外部入口 | 本地 Web / CLI；外部 CI 只能调 CLI；不暴露公网、不做多租户鉴权 |
| Runner | 控制面通过 Docker Engine 启动 `traceproof-runner`（或 runner 镜像）临时容器；`--rm`；非 root 用户；`--read-only` + `--tmpfs /tmp`；不挂载宿主目录 / docker socket；CPU / 内存 / 超时限制 |
| 网络 | Runner 出网默认拒绝：只允许经本地白名单代理访问 SUT 域名 + 控制面内网端点；禁止云元数据地址；模型端点不从 Runner 直连 |
| 凭证 | 控制进程用 OS keychain 存模型 / 数据源密钥；Runner 只拿任务级短时 token（请求控制面与上传证据用），不接触任何长期密钥 |
| 数据 | `data/traceproof.db`（SQLite WAL）、`data/evidence/<sha256>/`、`data/artifacts/`、`cases-repo/`（Git）；全部随项目目录备份；不落生产 PII |
| 降级 | 没有 Docker 时只允许 demo SUT / 测试用本地执行；真实环境执行被门禁阻断（沿用执行计划 MS5 准入） |

### 4.3 数据模型（对齐 PRD v0.6 与任务编排）

```mermaid
erDiagram
  PROJECT ||--o{ APPLICATION : has
  APPLICATION ||--o{ ENVIRONMENT : has
  PROJECT ||--o{ SOURCE : registers
  PROJECT ||--o{ TASK : runs
  TASK ||--o{ TASK_STAGE : has
  TASK_STAGE ||--o{ HUMAN_TASK : requires
  TASK_STAGE ||--o{ STAGE_RUN : attempts
  PROJECT ||--o{ CASE_ENTITY : owns
  CASE_ENTITY ||--o{ CASE_VERSION : versions
  CASE_VERSION ||--o{ ASSERTION_DEF : contains
  LOCATOR_ENTRY }o--o{ CASE_VERSION : used_by
  PROJECT ||--o{ TEST_SET : defines
  TEST_SET ||--o{ TEST_SET_REF : static_members
  TEST_SET ||--o{ TEST_SET_RULE : dynamic_rules
  TEST_SET_REF }o--|| CASE_ENTITY : references
  RUN ||--|| RUN_MANIFEST : pins
  RUN_MANIFEST ||--o{ MANIFEST_ENTRY : contains
  MANIFEST_ENTRY }o--|| CASE_VERSION : pins_version
  RUN ||--o{ CASE_EXECUTION : executes
  CASE_EXECUTION ||--o{ ATTEMPT : retries
  ATTEMPT ||--|| EVIDENCE_PACK : produces
  EVIDENCE_PACK ||--|| VERDICT : judged_by
  VERDICT ||--o{ HUMAN_CONFIRMATION : confirmed_by
  RUN ||--o{ REPORT : reports
  RUN_MANIFEST ||--o{ BASELINE : marked_as
```

**硬不变量（写入数据库约束与测试）**

| 编号 | 不变量 |
|---|---|
| I1 | `case_version` 不可变；修订只新增版本；`expected` 必须来自 L1 原文或人工确认，空断言草稿不得评审通过 / 编译 / dry-run / 入库 / 进回归 |
| I2 | `test_set` 不保存用例副本；静态集只存 `case_entity_id` 引用，动态集只存规则（支持并 / 差 / 嵌套）；解析在运行时求值，改用例不动集合 |
| I3 | `run_manifest` 在运行启动时生成并固化 `manifest_entry(case_version_id)`；报告、Verdict、成本、统计只引用清单 ID + hash，不读“当前最新版本” |
| I4 | `baseline` 只存 `run_manifest_id`（被标记的某次运行清单），不冻结用例、不冻结集合；用例修复后重跑生成新清单再对比 |
| I5 | `evidence_pack` 内容寻址（sha256）、写后不可变；`completeness < 1` 或缺必需证据 → `cannot_verify`，不得 `pass`；`flaky` 是独立属性标签，不进入 Verdict 枚举 |
| I6 | `verdict` 不可变；改判追加新记录并保留原记录；`human_confirmation` 只追加，记录确认人、证据哈希、时间 |
| I7 | Git 用例仓库的单写者是编译服务：一次提交写入 `cases/<TC-ID>/vN/spec.json` + 生成的 Python 测试文件；Git 是制品记录，SQLite 是状态与索引，不允许其他模块写 Git |
| I8 | 任务所有状态迁移必须经 `task_transition` 并写 append-only 事件（带前序哈希）；阶段尝试用 `(task_id, stage_key, attempt)` 幂等 |
| I9 | 长期密钥只进 OS keychain 与控制进程内存；Runner、生成的测试代码、模型请求中不出现长期密钥 |
| I10 | 模型调用只经 ModelGateway；预算硬上限触顶即 `blocked` 并停止，不自动重试 |

> 与 v0.2 的差异：删除 `RegressionSet / Baseline 保存 case_versions 快照`；新增 `Task / TaskStage / HumanTask / StageRun`、`TestSetRef / TestSetRule`、`RunManifest / ManifestEntry`、`Baseline(manifest_id)`。阶段状态机与任务类型以 `docs/task-orchestration-plan.md` 为准。

### 4.4 关键执行时序（回归）

```mermaid
sequenceDiagram
  autonumber
  participant H as 用户 / CLI
  participant C as Control（API + Worker）
  participant R as Runner 容器
  participant S as SUT
  H->>C: 创建回归任务并显式开始
  C->>C: 求值 TestSet → 生成 RunManifest（用例 ID + 版本）
  C->>R: 启动容器 + 任务 token + 清单 + 编译产物包
  R->>C: 拉取任务包 / 按需请求模型
  R->>S: Playwright 执行（白名单代理）
  R->>C: 上传原始证据与步骤结果（任务 token）
  C->>C: 封装 EvidencePack（归一化 / 脱敏 / hash / 完整性）
  C->>C: Verifier 断言引擎 → Verdict 五态
  H->>C: 人工确认 / 否决 / 备注
  C->>C: 写报告与审计；可标记清单为基线
  C->>R: 任务结束 → 销毁容器
```

### 4.5 代码与镜像组织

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
│  │  ├─ generation/     # PRD 锚点解析 / AI 拆解 / 确认点 / 编译（生成 pytest 测试）
│  │  ├─ assets/         # 用例版本 / 断言库 / 定位器 / 集合 / 清单 / 基线 / Git 写入
│  │  ├─ gateway/        # 进程内 ModelGateway（预算 / 脱敏 / 审计）
│  │  └─ db/             # SQLAlchemy 模型 / Alembic 迁移
│  └─ tests/             # 单测 / 契约 / 集成 / 黄金集
├─ web/                  # Vite + React + TypeScript（构建产物由 FastAPI 托管）
├─ docker/
│  ├─ control.Dockerfile # Python + 构建好的 web 静态资源，无 Chromium
│  └─ runner.Dockerfile  # Python + Chromium + Playwright + browser-use，无控制面依赖
├─ examples/
│  ├─ demo-sut/          # 演示应用 + 8 个缺陷注入开关
│  ├─ prd/
│  └─ cases-repo/        # 示例 Git 用例仓库（spec.json + 生成的 Python 测试）
├─ schemas/              # Pydantic 导出的 JSON Schema
├─ Makefile
└─ README.md
```

### 4.6 演进触发条件（写死，不提前做）

| 当前形态 | 升级形态 | 触发条件（满足才评估） |
|---|---|---|
| 单控制进程 + 内嵌 worker | 独立 worker 进程 / 多 worker | 队列积压持续 > 5 分钟，或 API 延迟影响交互 |
| SQLite | PostgreSQL | 多机共享或并发写冲突成为实际问题（1–2 协作者通常不触发） |
| 本地证据文件 | S3 / MinIO | 证据 > 50 GB 或需要跨机共享 / 远端备份 |
| 进程内 ModelGateway | LiteLLM Proxy | ≥ 2 个模型提供方按任务路由，或本地模型 + 云模型混用 |
| 内嵌 Evidence 模块 | 独立 Evidence Gateway / Connector 服务 | 接入 DB / 日志 / 仓库等 ≥ 2 类只读数据源并需要独立凭证域（P1） |
| Docker 单机 Runner | gVisor / Kata / K8s | 真实环境要求强化隔离或多机并发 Runner |
| Playwright Python Runner | 增补 TS Runner Adapter | 外部协作方要求消费 TS 用例，或 Python 版关键能力缺失（需先跑 benchmark） |
| 结构化日志 + 审计链 | OpenTelemetry + 指标看板 | 多进程 / 多机排障或 SLO 需求出现 |

---

## 5. 架构决策记录（ADR 摘要）

| ADR | 决策 | 取代 / 备选 | 关键代价 | 成立条件与复审触发 |
|---|---|---|---|---|
| **ADR-17** | 运行时统一 Python 3.12：控制面、Playwright 执行、编译产物（pytest 测试）、browser-use 全部 Python | 取代执行计划 P3（TS）；备选 TS Runner | 自建薄 Runner；缺 Playwright Test 内置报告 / 分片 | 假设 A1；外部要求 TS 用例时加 Runner Adapter，不重写控制面 |
| **ADR-18** | 前端 Vite + React + TS 静态 SPA，由 FastAPI 托管；Node 仅构建期 | 取代 v0.2 的 Next.js；备选 HTMX | 无 SSR（用不到）；需自管构建产物 | 单用户本地部署；需要 SEO / 多端时复审（不预期） |
| **ADR-19** | ModelGateway 与 Evidence 校验 / 封装先做控制进程内模块，保持显式接口；Runner 经任务 token 调内部模型端点；Evidence 逻辑边界保留 | 取代 v0.2 的独立网关倾向；备选 LiteLLM Proxy | 与控制面共享故障域；接口须自律 | 单模型提供方 + 仅 `network.capture`；触发条件见 §4.6 |
| **ADR-20** | 工作流与队列用 SQLite 状态机 + 内嵌 worker + 租约恢复 + 事件表；不引入 Redis / Celery / Temporal | 保留 v0.2 方向并明确不做项 | 自研状态机需严格测试（迁移 / 恢复 / 幂等） | 单机 ≤ 2 并发 Runner、≤ 100 用例 / 批；触发见 §4.6 |
| **ADR-21** | 数据模型对齐 PRD v0.6：TestSet 只存引用 / 规则；RunManifest 钉版本；Baseline 指向清单；任务编排实体并入 | 取代 v0.2 §5 的 Baseline / RegressionSet 快照 | 需要重写数据模型文档；查询稍复杂（求值） | 产品基线 v0.6 冻结；用例复用不可退让 |
| **ADR-22** | 资产分层：SQLite 负责事务状态 / 索引；Git 保存 `spec.json` + 生成测试（一次提交）；Evidence 内容寻址本地只读；编译服务是 Git 唯一写者 | 明确 v0.2 未定义的双写边界 | Git 体积增长；需提交事务补偿 | 单用户本地 + Git；大产物不进 Git（无 video 入库） |
| **ADR-23** | 单一 Runner 镜像双入口（Playwright / browser-use），Python 3.12 + Chromium 同基线；`browser-use` 精确 patch + `uv.lock` + 镜像 digest；升级先跑契约测试 + 黄金集 | 取代 `==1.0.x` 写法与双镜像 | 探索与回归共享依赖版本，升级需联动验证 | 版本可用性需 MS0 核实；不兼容时拆分两个镜像（触发） |
| **ADR-24** | 证据仅本地文件系统；分层保留：全量 30 天、摘要 180 天、哈希 / 判定长期；响应体上限、默认不录 video；不引入 S3 | 取代 v0.2 “S3 可选 / 90–180 天全量” | 超 30 天后重放需看摘要；审计需留存哈希与 manifest | 单机磁盘 < 50 GB 证据；触发见 §4.6 |

> 安全硬约束（沙箱基线、只读数据源、证据不可变、Verdict 独立、防弱化）沿用架构 v0.2 §4 / §7 与 ADR-01 ~ 16，本次不变。

---

## 6. 成本与价值（自用场景，不做财务 ROI 模型）

自用非商业化项目，3 年 TCO / NPV 没有决策意义；用**单位成本 + 维护负担**衡量：

| 项 | v0.2 方案 | v0.3 优化 | 说明 |
|---|---|---|---|
| 运行时语言 | Python + Node/TS（2） | **Python 1 套**（Node 仅前端构建） | 依赖升级、镜像、排障面减半 |
| 常驻服务 | 控制 + 可能的网关 / 队列组件 | **1 个控制进程** + 按需 Runner 容器 | 无 Redis / NATS / Temporal / LiteLLM Proxy |
| 镜像 | 控制 + Agent Runner + Playwright Runner（可能 3 个） | **2 个**（control / runner） | Runner 双入口共用 Chromium 基线 |
| 许可成本 | 0 | 0 | 全部开源 / 本地 |
| 可变成本 | 模型 API + 人工时间 | 相同，但模型预算硬上限、单位成本目标 ≤ $0.2 / 用例运行 | 实测在 MS3 / MS5 校准；人工耗时单列 ≤ 10 分钟 / 用例 |
| 存储 | 全量 90–180 天 | 分层：全量 30 天 / 摘要 180 天 / 哈希长期 | 按 50 用例 / 批、5–25 MB / 用例估算，单批 0.25–1.25 GB（假设，待真实测量） |

---

## 7. 风险登记

| 编号 | 级别 | 风险 | 影响 | 缓解 | 验证 |
|---|---|---|---|---|---|
| RK1 | **P1** | Playwright Python 缺 `@playwright/test` 的内置分片 / projects / HTML 报告，自建 Runner 有缺陷 | 回归结果或证据缺失；返工 | 薄 Runner 只做最小必要能力（分片 / 重试 / 超时 / 证据）；MS0 做技术 spike；Playwright 官方 trace / 截图 / 视频仍可用 | MS2 演练 V1；单测覆盖分片 / 超时 / 重试 |
| RK2 | **P1** | `browser-use` 精确版本与 Python 3.12 / Chromium 版本冲突，或上游破坏性变更 | 探索不可用；runner 镜像构建失败 | 精确 patch + lock + 镜像 digest；Adapter 隔离；MS0 第一天核实 A1；探索失败可跳过，不阻塞 PRD → 编译主链 | 契约测试 + 黄金集；升级演练 |
| RK3 | **P1** | 证据体积失控（trace / 响应体 / 截图） | 磁盘满、备份慢 | body 上限、默认不录 video、分层保留、定期清理、大小指标 | 基准跑后看 evidence 目录体积 |
| RK4 | P1 | 提示注入 / 沙箱逃逸导致数据泄露 | 安全事故 | 沿用 v0.2 沙箱基线；Runner 无宿主挂载、无长期密钥、出网白名单；敏感操作确认 | 负向安全测试（V8）+ 审计抽检 |
| RK5 | P2 | 单控制进程故障域：API / worker / ModelGateway 一起挂 | 短时不可用 | 状态全在 SQLite，重启即恢复；接口预留，触发时可拆 worker / 网关 | 杀进程恢复测试（QAS-4） |
| RK6 | P2 | SQLite 写竞争（API + worker 同进程多协程） | 偶发 `database is locked` | WAL + 单写队列串行化 + 短事务；`busy_timeout` | 并发单测；持续出现再换 PostgreSQL |
| RK7 | P2 | 模型成本 / 额度 | 预算超支 | 任务 / 日硬上限；模型白名单；缓存相同 prompt；预算触顶 `blocked` | 预算单测 + 记账报表 |
| RK8 | P2 | 范围蔓延（P1 入口 / 网关服务提前做） | 交付延期 | P0 冻结；新增项必须等量换出；触发条件表写死 | 每周 WBS 评审 |

---

## 8. 落地影响与下一步

### 8.1 对现有文档的修订（本轮已同步）

| 文档 | 修订 |
|---|---|
| `docs/project-execution-plan.md` | 技术选型表、仓库结构、WBS（G0-1 / G2-1 / G3-6）、主链、默认决策 P3 由 Next.js / TS Runner 改为 Vite SPA / Python Playwright；其余范围、里程碑、验收不变 |
| `docs/ui-test-platform-feature-map.md` §10 | 关联文档增加本架构优化文档链接 |
| 架构 v0.2 HTML | **不重写**；保留安全 / 证据 / 判定 / 流程内容，**§5 数据模型与 §8.1 选型以本文为准**（后续统一重绘时并入） |
| 执行计划中的 `docs/project-workbench.html`（项目工作面板） | 属于交付计划内容，不在本次架构变更范围；已在执行计划 v2.0 的 G0-0 交付，见 [project-workbench.html](./project-workbench.html) |

### 8.2 需在 MS0 完成的技术验证（限时 spike，最长 1 天）

| 编号 | 验证项 | 通过标准 | 不通过的处理 |
|---|---|---|---|
| S1 | 在 `runner.Dockerfile` 基线上安装 Python 3.12 + Playwright Python + Chromium + `browser-use` 精确版本 | 同一镜像内跑通一条 Playwright 测试（含 trace / network 采集）和一次 browser-use 有界探索 | 版本冲突则先拆镜像或锁定可用 patch；记录偏差 ADR |
| S2 | 自建薄 Runner：按清单分片、单用例超时、结果 JSON + 证据目录 | 3 条用例 2 个进程执行，结果与证据完整 | 回退到单进程顺序执行，分片延后（不阻塞 MS2） |
| S3 | 控制进程 `traceproof start` 托管 Vite 构建产物 + 内嵌 worker | 单进程启动、浏览器可访问、任务状态可推进 | 静态托管 / worker 拆分排期 |
| S4 | SQLite WAL + 租约恢复 | 杀掉进程重启后任务可恢复且不重复 | 调整租约 / 幂等策略后再继续 |

### 8.3 行动项

| 编号 | 行动 | 负责角色 | 完成标准 |
|---|---|---|---|
| A1 | 用本文件 §5 数据模型更新 MS0 契约 v0 与迁移设计 | 架构 / 后端 | `TestSet` / `RunManifest` / `Baseline` / `Task` 表结构与不变量测试就位 |
| A2 | 按 §4.5 建仓库骨架（`backend` / `web` Vite / `docker` 两镜像） | 后端 + 前端 | `make check` 通过；`traceproof doctor` 可报缺项 |
| A3 | 执行 §8.2 四项 spike | 后端 | S1–S4 结论写入 `docs/`，偏差回写 ADR |
| A4 | 校准预算默认值与证据保留策略 | 架构 | `config` 默认值 + 说明写入 README |
| A5 | Phase 1 时复审触发条件表（§4.6） | 架构 | 每里程碑末检查一次，无触发不改选型 |

---

## 9. 待核实清单

1. `browser-use` 当前 PyPI 可用的精确版本（是否 1.0.x、与 Python 3.12 / Playwright Python 的兼容性）。
2. 运行机器是否可常驻 Docker、是否可配置本地代理做域名白名单。
3. 真实被测应用的测试环境域名、测试账号 / 2FA、可访问性（影响白名单与试点排期）。
4. 模型提供方（云 API / 本地）与单价，用于校准 $0.2 / 用例与预算上限。
5. 证据体量实测（单条用例的 trace / 截图 / 响应体大小），校准保留策略与磁盘规划。

---

## 10. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.3 | 2026-12-25 | 架构评审与优化：统一 Python 运行时（Playwright Python 执行 / 编译）、Vite SPA 替代 Next.js、Model / Evidence 网关进程内模块化、SQLite 状态机不引入队列组件、数据模型对齐 PRD v0.6（集合 / 运行清单 / 基线）、单 Runner 镜像双入口、证据分层保留；新增 ADR-17 ~ 24、加权选型矩阵、质量属性场景、触发条件表 |
