# TraceProof 系统架构（v0.3 基线）

> 版本：v0.3（Phase 0 已实施，2026-12-27 合并整理）  
> 状态：**Phase 0 架构基线**；实际实现与偏差见 [架构与需求偏差](../release/v0.1.0.md#architecture-deviations)  
> 基线：产品需求 [product-requirements.md](./product-requirements.md)、[项目执行计划](../plan/project-execution-plan.md)、[原型 v0.9](prototype/index.html)  
> 合并来源：原架构优化 v0.3、系统架构 v0.2 保留章节（证据、流程、安全、ADR-01–16）与任务编排方案；安全边界、证据不可变、独立判定三类原则全部保留。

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
| R4 | **P1** | 架构文档版本落后：仍对齐 PRD v0.3（80 项、S0–S5 旧资产模型），没有 Task / Stage / HumanTask / Artifact，也没有五入口、运行清单 | 架构 v0.2 顶部“对齐功能基线 v0.3”、§6 流程 | 按文档实现会漏掉任务编排与 v0.6 测试集模型 | 数据模型以本文 §5.3 为准；阶段/状态机引用 本文件附录 E |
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

**结论：选 A。** 直接实现 本文件附录 E 的 `Task / TaskStage / HumanTask / Event` 状态机：SQLite 表 + 一个内嵌 worker（asyncio 任务或独立协程）+ 阶段租约（`lease_until`、`attempt`）+ 幂等键；运行浏览器/Playwright 的工作一律在外部 Runner 容器，worker 本身只做状态推进与轻量 AI 调用，不会长时间阻塞。重启扫描 `running` 且租约过期的阶段 → 新 attempt。  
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

> 与 v0.2 的差异：删除 `RegressionSet / Baseline 保存 case_versions 快照`；新增 `Task / TaskStage / HumanTask / StageRun`、`TestSetRef / TestSetRule`、`RunManifest / ManifestEntry`、`Baseline(manifest_id)`。阶段状态机与任务类型以 本文件附录 E 为准。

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

### 8.1 文档关系与合并说明（2026-12-27 整理）

| 文档 | 关系 |
|---|---|
| [product-requirements.md](./product-requirements.md) | 产品需求、五入口流程、场景来源与原型评审基线 |
| [项目执行计划](../plan/project-execution-plan.md) | Phase 0/1/2 里程碑、WBS、门禁与验收；任务落地排期以此为准 |
| [多智能体执行计划](../plan/multi-agent-execution-plan.md) | 并行 lane 分工、文件归属与集成流程 |
| [架构与需求偏差](../release/v0.1.0.md#architecture-deviations) | Phase 0 实现与架构/需求偏差、未验证缺口 |
| [原型](prototype/index.html) | v0.9 交互原型 |
| 本文件附录 A–D | 保留自系统架构 v0.2 的证据、流程、安全、ADR-01–16 与风险 |
| 本文件附录 E | 任务编排设计模型（来自原任务编排方案；落地状态见执行计划与偏差文档） |
| 原架构优化 v0.3 / v0.2 HTML / 任务编排方案 | 已于 2026-12-27 合并入本文件，原文件移除 |

### 8.2 Phase 0 已完成的技术验证（对应原 MS0 spike）

| 编号 | 验证项 | 结果 |
|---|---|---|
| S1 | 单一 Runner 镜像安装 Python 3.12 + Playwright Python + Chromium + browser-use | 已完成：`browser_use==0.11.1`、`playwright==1.56.0` 锁定并过契约测试；真实镜像构建与容器运行受网络限制，见偏差文档 |
| S2 | 薄 Runner 按清单分片、单用例超时、结果 JSON + 证据目录 | 已完成：本地 Runner 与按清单执行、证据落盘已实现并通过集成测试 |
| S3 | `traceproof start` 托管 Vite 构建产物 + 内嵌 worker | 已完成并写入 README / operations |
| S4 | SQLite WAL + 租约恢复 | 已实现并通过单元/集成测试；真实崩溃恢复演练边界见偏差文档 |

### 8.3 后续行动入口

- Phase 1 触发条件与遗留项：见 [project-execution-plan.md](../plan/project-execution-plan.md)、[架构与需求偏差](../release/v0.1.0.md#architecture-deviations)。
- 每里程碑末复核 §4.6 触发条件；无触发不提前拆组件。

---

## 9. 待核实清单（v0.3 编制时记录）

> Phase 0 核实结果与未验证项见 [架构与需求偏差](../release/v0.1.0.md#architecture-deviations)；以下保留为 Phase 1 复审输入。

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
| v0.3（合并整理） | 2026-12-27 | 状态更新为 Phase 0 已实施基线；合并系统架构 v0.2 的证据/流程/安全/ADR-01–16 章节与任务编排模型；文档关系更新，原架构/任务编排 HTML 文件移除 |

---

## 附录 A：证据面与独立验证（保留自系统架构 v0.2）

验证的可信度来自三件事： 预期有来源 （PRD / 验收标准 / 业务不变量，不是代码；契约仅作补充）、 实际有证据 （ network.capture 一等证据，脱敏、不可变、可追溯）、 判定有规则 （确定性断言 + 五态决策 + 人工确认）。Agent 的 success 与 Judge 只写诊断字段。

### A.4.1 独立验证流水线

### A.4.2 证据适配工具与护栏

| 工具（优先级） | 输入 → 输出 | 护栏 |
| --- | --- | --- |
| network.capture P0 | Runner 采集的请求 / 响应 / 状态码 / 耗时 / 关键头 + step_id → 归一化网络证据，关联用例步骤 | 域名白名单；关键头过滤；body 大小上限；PII 脱敏；只读落盘；作为一等证据与 API 断言数据源（不依赖契约） |
| repo.lookup P1 | 固定 commit + path / symbol / route → 片段、路径、团队、变更摘要 | 只读镜像 / API；路径白名单；输出截断；仅作上下文，不作预期来源 |
| log.query P1 | trace_id / 时间窗 / 关键字 → 结构化日志（脱敏） | 时间窗与条数上限；参数化；字段投影；PII 脱敏；审计 |
| db.snapshot P1 | table + key + before/after → 行 / 行集、hash、行数 | 表白名单；只读副本；参数化； LIMIT ；语句超时；字段掩码 |
| contract.get P2 | service + route / schema → OpenAPI / Protobuf 片段与约束 | 只读契约索引；版本固定；字段级引用；仅作补充 |
| db.assert_invariant P2 | rule_id + params → 通过 / 失败、证据行、差异 | 规则库预定义；只读事务；结果固化到 Evidence Pack |
| reconcile P2 | 多源 + 关联键 → 对账结果与差异 | 源白名单；规则版本化；跨源 key（order_id / trace_id）；审计 |

#### Evidence Pack 硬规则

- 内容寻址 + 只读；写入后不可变；Verdict 绑定 pack_id + hash 。
- 每条用例定义 evidence_required （含 network.capture 等）；缺失即 completeness < 1 ，不得 pass 。
- 查询原文、时间、来源、脱敏字段、hash 全部入包，支持重放与审计导出。
- Evidence Gateway 生成 manifest；Agent 不能伪造或补写证据；缺证即 cannot_verify 是一等状态。

#### 反弱化与信任控制

- 断言 / 预期修改必须生成 diff 并显式确认（自用即本人确认，留记录）；自动改动只允许新增，不允许删除 / 放宽。
- 禁止自动删除用例、自动 skip、自动降低断言强度。
- 周期性变异测试抽检（P1）：故意注入缺陷，验证断言能否捕获。
- 独立 LLM Judge（P2）使用异模型 / 独立 rubric，仅作解释或低风险补充。

---

## 附录 B：关键流程：从需求到资产沉淀的闭环（保留自系统架构 v0.2）

流程按功能基线 v0.3 的 S0–S5 展开；不再有签字 / 门禁 / 评审会，准出只看产物是否齐备，一个人即可完成。所有长流程由本地持久化工作流承载；人工节点是工作流中的显式等待任务，不是“提示一下”。

#### 场景 × 阶段适用矩阵

| 场景 | 走哪些阶段 | 说明 |
| --- | --- | --- |
| 新需求 / 新链路首次建用例 | S0 → S5 | 全流程 |
| 提交 / PR 级回归 | S3 → S4（选例） | 用已有基线，不做 S0–S2；本地或 CLI 触发 |
| 迭代内补用例（缺陷 / 遗漏） | S0 或 S1 → S2 → S5 | 轻量，直接进基线 |
| 发布前全量回归 | S3 → S4 → S5 | 全量 + 报告 + 缺陷验证 |
| 探索式验证 / 冒烟 | S1（探索）→ S3 → S4 | 探索结果可一键转草稿回到 S1 |

### B.6.1 S0–S2 用例生产（流程 A）

#### 输入与测试点

PRD / 验收标准 / 缺陷 → 测试点清单、验收标准映射

#### 输入解析草稿

M2-1 结构化 Case Spec 草稿

#### 探索取证

M2-4 browser-use 探索；Recorder 记录步骤 / Network / Console

#### AI 预审

M2-5 完整性 / 可执行性 / 断言强度 / 重复 / 可追溯（P1）

#### 自审修订

M2-6 状态机 / diff / 评论 / 批准或驳回

#### 编译 + dry-run

M3-2 写入用例仓库 Git；M3-6 试跑 1–2 次；标记 flaky

#### 基线与回归集

M3-5 CaseVersion / Baseline / smoke·core·full

#### 产物准出（非签字门禁）

自审通过、断言经确认、无重复 / 歧义用例；dry-run 通过且断言可执行；数据与账号可用；编译产物写入用例仓库 Git，与 Spec 同版本可 diff / 回滚；断言预期必须带来源（PRD / 验收标准 / 不变量）；AI 预审只是辅助，不能替代自审。生成工作流中任何一步失败都可恢复重跑，已产出的草稿与证据不丢。

### B.6.2 S3–S4 执行、证据与独立验证（流程 B）

| # | 参与方 | 动作 | 产物 / 事件 |
| --- | --- | --- | --- |
| 1 | 用户 / CLI | 手动、CLI、本地定时、外部 CI 调 CLI；选择全量或变更选例（P1） | run.requested |
| 2 | Scheduling | 变更选例、优先级、预算、环境就绪检查、并发配额 | Run / Attempt 计划 |
| 3 | Playwright Runner | 执行受影响回归；采集 trace / video / 截图 / Console / network.capture | 原始结果 + 网络证据 + 成本 |
| 4 | Agent Runner | 探索 / 冒烟任务（如配置）；Recorder 采集步骤与 Network / Console | 结构化观察 + 步骤证据 |
| 5 | Evidence Gateway | network.capture 归一化与步骤关联；按需查 DB 快照（P1）；脱敏；构建不可变 Evidence Pack | evidence.recorded |
| 6 | Verifier | 完整性 → 断言 → 不变量（P2）→ 五态决策 → 置信度 / 理由 / 失败分类 | Verdict |
| 7 | 人工确认 | 对 Verdict 确认 / 否决 / 备注；记录确认人、证据快照、时间 | confirmation.recorded |
| 8 | Reporting | HTML / JSON 报告、证据查看器、JUnit / CLI 输出（P1） | verdict.computed / 报告链接 |

### B.6.3 S5 失败归因与修复验证（流程 C）

#### 有界归因

- 失败进入 Triage 队列；Verifier 给出初步 failure_class 与证据引用。
- browser-use 归因任务 3–5 步：看现场、复现、查日志 / DB 证据。
- 输出类别（产品缺陷 / 数据 / 环境 / flaky / 脚本 / Agent 误判）+ 证据 + 补丁建议。
- 人工确认归因；禁止自动弱化断言 / 删用例；补丁进入评审。

#### 缺陷闭环 / 用例修订

- 分支一（产品缺陷）：记一条本地缺陷（含证据包），可选导出到表格 / 文档 / 外部工具；修复后自动回归验证并关闭。
- 分支二（用例 / 数据 / 环境 / flaky）：修订用例（断言变更需显式确认），重新 dry-run，更新基线；flaky 用例进隔离区并标记。
- 禁止自动弱化断言 / 删除用例；所有决策与证据写入本地审计链。
- 重复失败可聚类去重（P2），避免噪声淹没真实缺陷。

### B.6.4 探索 / 冒烟（流程 D）

#### 选模板

核心链路 / 新功能 / 风险区域

#### 探索

browser-use 隔离环境探索

#### 取证

步骤 / 截图 / Network / Console

#### 判定

独立 Verdict 判定

#### 报告

探索报告与证据包

#### 转草稿

一键转回归草稿 → 回 S1

### B.6.5 S5 管控、沉淀与评测（流程 E / F）

#### 资产管控

- 版本 / 基线 / 回归集维护；用例与编译产物同版本可 diff、可回滚（Git）。
- 断言与定位器变更审阅；失效定位器检测与替换；Page Object 生成。
- 追踪矩阵更新（需求 ↔ 测试点 ↔ 用例 ↔ 代码 ↔ 缺陷 ↔ 证据）；过期 / 冗余用例淘汰。

#### 评测与迭代

- 维护种子缺陷基准集（M8-1 P0）与回放集（20–30 条起步，滚动扩充至 50–300 条）。
- 调整 prompt / 模板 / 模型 / 工具前先跑评测，对比检出率、误报率、成本。
- 收集 BadCase 与人工修改；达标后再升级 browser-use 版本（先过契约测试）。

#### 评测纪律（非门禁）

prompt / 模型 / 工具 / browser-use 版本 / Verifier 规则变更前先跑评测集；指标（探索成功率、草稿采纳率、断言正确率、误报 / 漏报、运行成本、人工耗时）相对基线不得显著退化；不达标先修正再上线。指标口径按 v0.3：运行成本与人工耗时分开统计，北极星为每周处于 active 且连续两周判定一致的核心旅程数。

---

## 附录 C：部署与安全：把边界变成隔离与白名单（保留自系统架构 v0.2）

安全不是文档里的原则，而是本地部署分区、容器沙箱、出网代理与白名单。设计目标是 即使 Agent 被页面提示注入、即使 Runner 被攻破，也拿不到数据源凭证、写不了元数据库、出不了白名单 。默认单机 / 常驻机器、一条命令启动；不引入外部平台依赖。

### C.7.1 部署分区与网络策略

| 源 → 目标 | 允许 | 禁止 |
| --- | --- | --- |
| Runner → Control API | 结果 / 事件 / 状态回写（mTLS / 任务 token） | 直连元数据库、本地队列、密钥保险箱 |
| Runner → Evidence Gateway | 工具端点 + network.capture 上报（任务级 token + 白名单） | 直连日志 / DB / 仓库 |
| Runner → Model Gateway | 推理端点 | 直连模型厂商 / 默认云端点 |
| Runner → SUT | 白名单域名 / IP，经出网代理 | 任意公网、内网横向、云元数据地址 |
| Evidence → 数据源 | 只读副本 / 只读账号 / 只读 API | 写操作、DDL、生产写 |
| 控制面 → 数据面 | 元数据 / 本地文件 / Git / 队列 | 绕过 Evidence Gateway 取业务数据 |
| 外部 → 平台 | 本地 CLI 入口 / 本地 Web（无公网暴露） | 直接访问内部服务 / Runner |
| 出网 | 代理白名单（模型、依赖仓库如需要） | 默认拒绝；可全断网 |

### C.7.2 沙箱基线（Runner 必须全部满足）

#### 隔离与资源

- 每任务独立容器；不共享文件系统与浏览器；结束后销毁。
- 非 root；只读根文件系统；临时工作区；seccomp / AppArmor；可选 gVisor / Kata。
- CPU / 内存 / 磁盘 / 进程上限；墙钟超时；浏览器并发数限制。
- 镜像固定 digest；最小镜像；依赖扫描；精确锁 browser-use==1.0.x 与浏览器版本。

#### 凭证、产物与出网

- 不注入宿主密钥；任务级短时 token； sensitive_data 只放必要敏感字段替换值，不把密钥暴露给模型上下文。
- 敏感数据由 Tools 按需获取；2FA 验证码不进入模型上下文。
- 产物只上传本任务本地前缀 / 对象存储前缀；不挂载宿主目录；不接 Docker socket。
- 出网默认拒绝 + 白名单代理；禁止云元数据 IP；日志脱敏。

### C.7.3 威胁 → 控制映射

| 威胁 | 典型场景 | 架构控制 |
| --- | --- | --- |
| 提示注入 | 页面 / 文件 / 工具输出诱导 Agent 越权、泄露、执行恶意外动作 | 最小权限测试账号；域名 / 动作白名单；敏感操作显式确认；页面内容标记为不可信；监控注入信号并隔离任务（P2）；生产数据不入 Agent |
| 任意代码执行 | Agent 在持久 REPL 执行 Python，读写当前用户文件 | 每任务沙箱；非 root；只读根文件系统；临时工作区；无宿主挂载；资源 / 时间上限；任务后销毁 |
| 凭证泄露 | Agent 获取 DB / 日志 / 模型密钥 | 凭证只在 Gateway / Connector；任务级短时 token；本地密钥保险箱；业务侧无厂商密钥 |
| 数据外泄 | 页面数据 / 证据被发往外部模型或公网 | Model Gateway 脱敏；本地模型可选；出网拒绝；本地对象私有目录；短时签名 URL |
| 数据越权 | 跨项目访问 | 项目级隔离；单用户本地部署（无 RBAC）；本地目录 / DB 隔离；逐请求授权；审计 |
| 数据源写入 | SQL 注入、误写、DDL | 只读副本 / 只读账号；参数化；语句白名单；只读事务 + 超时；策略拒绝写；审计 |
| 证据 / 判定篡改 | 修改截图、篡改 Verdict、事后补证据 | Evidence Pack 内容寻址 + 只读；Verdict 引用 hash；审计 hash 链；关键记录只追加；复核机制 |
| 弱化断言 / 删用例 | 自动修复牺牲断言换通过 | 断言 diff 显式确认；禁止自动删 / skip / 放宽；变异测试抽检（P1） |
| 供应链 | browser-use / 依赖 / 镜像被投毒或破坏性升级 | 精确版本 + digest；依赖扫描 / SBOM；私有镜像仓库；升级演练 + 评测集 |
| 默认云误用 | 生产环境 Browser() 走云、模型走默认网关 | 启动自检拒绝；配置基线；部署校验；安全策略扫描 |
| SSRF / 内网探测 | Agent 访问元数据地址、内网服务 | 禁止元数据 IP；域名 / IP 白名单；网络策略；CDP 隔离 |

#### 审计与留痕（M9-4 · P1）

审计事件覆盖操作、数据源配置与查询、用例评审与基线、执行触发、证据采集、判定、人工确认、模型调用元数据、导出。确认记录、证据 hash、版本只追加不可覆盖；本地审计日志 hash 链长期保留，支持本地导出。

---

## 附录 D：架构决策记录（ADR-01–16）与风险登记（保留自系统架构 v0.2）

以下 ADR 是本次架构设计的核心取舍；每条都写清理由与代价，便于评审时逐条挑战。风险表给出架构视角的缓解与验证方式。

### D.9.1 架构决策记录（ADR 摘要）

| ADR | 决策 | 理由 | 代价 / 缓解 |
| --- | --- | --- | --- |
| 01 | 控制面与执行面分离，Runner 在独立容器沙箱运行 | Agent 执行 Python、无文件白名单；安全与稳定必需 | 调度与产物回传复杂度 → 本地持久化工作流 + 任务 token |
| 02 | Phase 0–1 模块化单体 + 本地优先单机部署，而非微服务 | 自用 / 小团队、流程未稳定；减少分布式与运维复杂度 | 后续拆分成本 → 严格模块边界 + schema 隔离 |
| 03 | 回归用 Playwright；Agent 仅探索 / 生成 / 归因 / 有界修复 | 确定性、成本、证据要求 | 维护编译器与双引擎 → 统一 Case Spec + 编译产物入 Git |
| 04 | Verifier 由平台拥有，输出五态（pass / fail / blocked / cannot_verify / error），不采信 Agent success / Judge；flaky 独立标签 | 自评不可用于判定；防止弱断言与假阳性 | 需要独立规则与证据模型 → 五态 + 人工确认 |
| 05 | Evidence Gateway 是数据源唯一入口 | 只读、脱敏、审计、最小权限 | 网关成为关键路径 → 水平扩展 + 超时熔断 |
| 06 | network.capture 为一等证据与 API 断言数据源 | 不依赖契约接入；覆盖最普适的接口行为 | 抓包体积与脱敏成本 → 关键头过滤 + body 上限 + 脱敏 |
| 07 | Evidence Pack 不可变 + 内容寻址 + hash 链 | 可审计、防篡改、可重放 | 存储成本 → 分层保留 + 摘要长期 |
| 08 | 锁定 browser-use==1.0.x 并包 Adapter | 上游破坏性变更频繁；保持可替换 | 升级滞后 → 契约测试 + 升级演练 + 评测集 |
| 09 | 本地持久化工作流（SQLite 任务表 + 可恢复执行；可选 Temporal） | 单机一条命令启动；人工确认、重试、恢复、超时 | 流程复杂时迁移 → 工作流抽象 + 幂等任务 |
| 10 | 早期存储收敛为 SQLite + 本地文件 + Git（可选对象存储 / Redis / NATS） | 降低运维与一致性成本；资产可 diff / 回滚 | 大数据分析受限 → P2 引入列存（可选） |
| 11 | 代码仓库只做上下文，不作预期 Oracle | 避免循环验证（代码错则预期错） | 需要 PRD / 验收标准 / 业务不变量输入 → S0 强制 |
| 12 | 编译产物写入用例仓库（Git）与 Spec 同版本 | 可 diff、可回滚、可追溯；避免资产漂移 | Git 体积增长 → 产物精简 + 大文件入对象存储 |
| 13 | 定位器注册表与断言库是资产（M3-4 / M3-3） | 定位器失效可检测 / 替换；断言强度可管控 | 维护成本 → 自动检测 + diff 审阅 + 只读 Runner |
| 14 | 人审确认与反弱化是硬约束（自用即本人确认，留记录） | 判定可信；防自动删用例 / 弱化断言 | 人工成本 → 聚焦异常 / 高风险 / cannot_verify |
| 15 | Model Gateway 统一模型访问与脱敏 | 数据不出域、预算、审计、可替换 | 额外一跳延迟 → 连接池 + 本地端点 |
| 16 | cannot_verify 作为一等状态 | 无证据不得 pass；诚实表达不确定 | 初期“通过率”下降 → 指标口径解释 |

### D.9.2 风险登记（架构视角）

| 风险 | 影响 | 缓解 | 验证 |
| --- | --- | --- | --- |
| browser-use 版本 / 行为变化 | Runner 失效、生成质量波动 | Adapter + 精确锁定 + 契约测试 + 升级演练 + 评测集 | 每次升级跑评测集 |
| Agent 非确定性 / flaky | 报告不稳定、人工介入高 | 回归走 Playwright；多次 Attempt 判定；flaky 隔离与标签；禁止无限重试 | flaky 率看板 |
| 证据源不可用 / 慢 | cannot_verify 增多、阻塞执行 | 超时 + 熔断 + 降级；健康检查；显式缺失；告警 | 查询 SLA 与缺失率 |
| 证据 / 判定被质疑 | 结论不可信、难以复盘 | 不可变证据 + 来源可追溯 + 人工确认 + 本地审计导出 | 抽检与审计演练 |
| 沙箱逃逸 / 越权 | 安全事故、数据泄露 | 非 root + 只读根 + 网络策略 + 无宿主挂载 + 任务级 token + 可选 gVisor | 渗透测试 / 红队 |
| 提示注入 | 越权操作、错误结论 | 白名单 + 敏感操作确认 + 不可信内容隔离 + 注入信号（P2）+ 生产数据隔离 | 注入用例回归 |
| 数据源合规（生产库） | 合规风险 | 默认只接测试库 / 只读副本；脱敏；最小化 | 安全评审 |
| 成本失控 | 不可持续 | 预算 + 路由 + 选例 + 缓存 + 成本看板（P2）+ 告警；运行成本与人工耗时分开 | 单用例运行成本指标 |
| 单机故障 / 本地资产丢失 | 证据与用例不可用 | Git 用例仓库 + 本地文件备份 + 证据摘要 + 一键恢复 | 恢复演练 |
| 模型能力不足 / 漂移 | 草稿质量下降 | 评测集 + 版本对比 + 模型路由 + 人工兜底 | 指标对比 |
| 多源契约漂移（P2） | 证据错误 | Connector 契约测试 + 版本化 + 样本回放 | 契约测试 CI |
| 生成代码逃逸 | 编译后的 Playwright 代码越权 | 与 Agent 同级沙箱 + 网络白名单 + 代码审查 / 扫描 | 沙箱基线检查 |

---

## 附录 E：任务编排模型（合并自任务编排方案）

以下保留任务、阶段、运行、状态机、阶段编排、编排器接口、人工节点与异常边界的设计模型；落地排期、原型映射、典型时序与实施状态不再保留，实际状态见 [project-execution-plan.md](../plan/project-execution-plan.md) 与 [架构与需求偏差](../release/v0.1.0.md#architecture-deviations)。

### E.0 结论先行

1. **任务 ≠ 运行。** `Task` 是业务意图与编排单元；`Stage` 是任务内的阶段；`Run` 是某个阶段的一次执行尝试；`HumanTask` 是人工待办；`Artifact` 是产物。
2. **创建 ≠ 执行。** 新建任务只创建 `Task` 和初始阶段/产物/待确认项；任何 Runner 执行都必须显式触发（UI「开始执行」/ CLI / 本地定时 / 外部 CI 调 CLI），默认不自动跑。
3. **生成工作台是生成类任务的 workspace**：默认先显示生成任务记录（含正在生成的记录），点击某条记录进入该任务的 Case Spec 工作区；把 AI 草稿加工成可评审、可编译、可 dry-run、可入库的 Case Spec；它不是执行页，也不自动发起回归。
4. **执行中心是执行类任务的队列与运行视图**：显示待执行 / 排队 / 运行中 / 完成；诊断、回归、探索、评测任务在这里启动和观察。
5. **统一主链**：`Intake（AI 拆解 + 确认点）→ Route（按来源去向）→ Stage Pipeline（按任务类型）→ Human Gate（人工确认）→ Artifact / Asset → Audit`。
6. **编排原则**：产物准出、证据不可变、人工确认留痕、任务可恢复、预算硬约束、禁止自动弱化断言 / 删除用例。

---

### E.1 任务模型

#### E.1.1 核心对象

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

#### E.1.2 关系

```text
Task 1 ─── N TaskStage 1 ─── N TaskRun
  │              │
  │              ├── N HumanTask
  │              └── N Artifact
  ├── N Artifact（任务级产物）
  ├── 1 RunManifest（执行类任务）
  └── N TaskEvent（审计 / 事件）
```

#### E.1.3 Task / Run / Manifest 的边界

- **Task**：用户视角的一件事。可以有多个阶段、多个人工节点、多个产物。
- **Stage**：编排器视角的一步。AI、Compiler、Verifier、Human、Runner 都可以是阶段执行者。
- **Run**：某个阶段真正交给 Runner 的一次尝试。重试产生新的 `attempt`，不新建 Task。
- **RunManifest**：执行类任务在启动时解析“集合当前成员 + 当前版本”的结果；报告、判定、成本都绑定这份清单。**基线 = 被显式标记的某次运行清单**，不冻结集合，也不冻结用例。
- **HumanTask**：不是“提示一下”，而是工作流中的显式等待任务；没有 `resolved` 就不能进入下一阶段。

---

### E.3 任务状态机

#### E.3.1 状态定义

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

#### E.3.2 状态迁移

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

#### E.3.3 迁移规则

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

### E.4 按任务类型的阶段编排

#### E.4.1 `generate` 生成任务（PRD / 口述）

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

#### E.4.2 `diagnose` 诊断任务（PR / CI）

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

#### E.4.3 `reconcile` 对账任务（用例文档）

| 顺序 | 阶段 key | 名称 | 执行者 | 输入 | 输出 | 人工节点 / 准出 |
|---|---|---|---|---|---|---|
| 1 | `intake` | 列映射 + 语义匹配 | AI + Human | 用例文档 | 列映射、对账表、状态 | `reconcile_review`：确认映射与批量去向 |
| 2 | `match` | 去重 / 相似匹配 | AI | 存量场景、场景池 | 已覆盖 / 相似 / 新增 / 冲突 / 过期 | — |
| 3 | `apply` | 应用去向 | Control | 确认后的对账表 | 场景池条目 / 空断言草稿 / 丢弃留痕 | 默认 0 草稿；勾选才转草稿 |

#### E.4.4 `explore` 探索任务

| 顺序 | 阶段 key | 名称 | 执行者 | 输出 | 人工节点 |
|---|---|---|---|---|---|
| 1 | `intake` | 选模板 / 环境 / 预算 | Human + Control | 探索计划 | 用户显式开始 |
| 2 | `explore_run` | browser-use 探索 | Agent Runner | 轨迹、截图、Network、Console | — |
| 3 | `verify` | 独立判定 | Verifier | Verdict、证据包 | — |
| 4 | `report` | 探索报告 | Control | 报告、发现列表 | — |
| 5 | `to_draft` | 转回归草稿 | Human | 回归草稿 | `to_draft`：一键转草稿回 S1 |

#### E.4.5 `regression` 回归任务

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

#### E.4.6 `eval` 评测任务

| 顺序 | 阶段 key | 名称 | 执行者 | 输出 | 人工节点 |
|---|---|---|---|---|---|
| 1 | `intake` | 选择基准集 / 回放集 | Human + Control | 评测计划 | — |
| 2 | `eval_run` | 评测执行 | Playwright / Agent Runner | 检出率、误报率、成本 | 显式开始 |
| 3 | `metrics` | 指标对比 | Control | 评测报告 | — |
| 4 | `review` | 人工 review | Human | 结论 / 是否升级 | `eval_review` |

---

### E.5 编排器设计

#### E.5.1 组件职责

| 组件 | 职责 | 不做什么 |
|---|---|---|
| **Task Service** | 创建 / 查询 / 取消任务；维护 Task 状态；接收 UI / CLI 请求 | 不直接跑浏览器、不直接调模型 |
| **Orchestrator / Planner** | 按任务类型生成阶段 DAG；创建 HumanTask；推进状态；处理拒绝 / 重试 / 取消 | 不承载具体执行逻辑 |
| **Scheduler** | 队列、优先级、并发配额、资源池（Agent / Playwright）、超时与重试调度 | 不判 Verdict |
| **Executors** | Agent Runner、Playwright Runner、Compiler、Verifier、Eval Runner | 不写业务表、不绕过 Evidence Gateway |
| **Human Task Service** | 人工待办创建、查询、resolve、留痕；提醒（可选） | 不自动代替人确认 |
| **Artifact / Evidence Service** | 产物版本、Git 写入、证据包、报告、运行清单、基线 | 不篡改已落库版本 |
| **Event / Audit** | 任务事件、Outbox、审计 hash 链、本地导出 | 不丢事件、不覆盖历史 |

#### E.5.2 存储与恢复

- 任务与阶段状态：本地 SQLite 任务表（WAL）；可选 PostgreSQL。
- 事件：本地事件表 / Outbox；规模化可选 NATS / Kafka。
- 产物：本地文件 / S3（内容寻址、只读）；Case Spec 与编译产物写入 Git 用例仓库。
- 恢复：任务状态 + 阶段 checkpoint 持久化；进程重启后从最后未完成阶段恢复；人工节点保持 `waiting_human`。
- 幂等：`stage_key + attempt` 唯一；`POST /tasks` 支持 `Idempotency-Key`；重复事件按 event id 去重。

#### E.5.3 调度规则

| 维度 | 规则 |
|---|---|
| 优先级 | P0 > P1 > P2；同优先级 FIFO；人工 resolve 后恢复的任务可提权 |
| 并发 | 一 Agent 一 Browser；Playwright 按 worker 池分片；项目级并发上限；队列背压 |
| 预算 | 任务级 / 阶段级：步数、墙钟、金额；触顶即中止并标 `blocked / budget_exceeded`，不自动重试 |
| 重试 | 仅基础设施 / 瞬时错误自动重试；断言失败不自动重试；flaky 独立重跑并打标 |
| 超时 | 阶段墙钟超时 → 阶段 `failed` / 任务 `failed` 或可重试；人工等待默认不超时，可配置提醒 |
| 取消 | 取消 Task → 取消运行中 Run + 取消未处理 HumanTask；保留已产出产物与审计 |
| 运行清单 | 回归 / 探索 / 诊断复现启动时生成并固化；报告、Verdict、成本绑定 manifest |

#### E.5.4 触发矩阵

| 触发方式 | 创建后行为 | 是否自动执行 | 备注 |
|---|---|---|---|
| UI 手动新建 | `draft` → 确认后 `waiting_human` / `pending_execution` | 否 | 默认；诊断/回归需显式「开始执行」 |
| UI「开始执行」 | `pending_execution` → `queued` | 是（显式） | 记录 actor / trigger |
| CLI `traceproof task create` | `draft` → 确认后 `pending_execution` | 否 | 默认不自动跑 |
| CLI `traceproof task create --start` | 确认后直接 `queued` | 是（显式） | 外部 CI 常用 |
| 本地定时 | 创建并 `auto_start=true` | 是（定时） | 首次启用建议人工确认；可配置为待执行 |
| 外部 CI 调 CLI | 等同 CLI `--start` | 是（显式） | 外部 CI 只调 CLI，不直连内部服务 |
| 失败自动重试 | 新 `attempt` | 仅瞬时错误 | 断言失败不自动重试 |

#### E.5.5 最小 API / CLI 契约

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

#### E.5.6 事件与审计

核心事件：

`task.created`、`task.intake.updated`、`task.confirmed`、`task.start_requested`、`task.queued`、`stage.started`、`stage.completed`、`stage.failed`、`stage.waiting_human`、`human.requested`、`human.resolved`、`run.manifest.created`、`run.started`、`run.completed`、`verdict.computed`、`artifact.produced`、`task.succeeded`、`task.failed`、`task.cancelled`。

审计记录至少包含：`actor`、`action`、`resource`、`before/after`、`evidence_hash`、`timestamp`、`prev_hash`、`hash`；append-only，不可覆盖。

---

### E.6 人工节点与准出规则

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

### E.9 异常与边界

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
