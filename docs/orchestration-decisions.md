# 多智能体编排决策记录（MS3–MS6 / Phase 0）

- 依据：[multi-agent-execution-plan.md](./multi-agent-execution-plan.md) §1–§11（Integrator 维护的计划与执行记录）、`docs/project-execution-plan.md` 里程碑/门禁、`git log`（截至 `v0.1.0` 发布 commit，2026-12-27）与各 wave 交付记录。
- 性质：解释“为什么这样拆分/合并/取舍”，供复盘与 Phase 1 复用；**不替代**计划文档中的任务卡、门禁勾选与状态表。T6-4 未修改 `docs/project-execution-plan.md`、`docs/multi-agent-execution-plan.md`、`docs/retrospective-v0.1.md`（T6-5 负责）。

## 1. 组织与硬规则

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

## 2. 共享文件与前置波次（冲突治理）

**共享文件唯一写者（Integrator）**：`backend/traceproof/db/models.py`、`backend/migrations/versions/*`（每里程碑一次迁移，由 `T*-P0` 完成）、`api/app.py`、`api/errors.py`、`config.py`、`config.toml`、`cli.py`、`pyproject.toml`、`uv.lock`、`web/src/api/client.ts`、`web/src/router/routes.ts`、`web/src/index.css`、`Makefile`、`docs/multi-agent-execution-plan.md`、`docs/project-execution-plan.md`。

| 里程碑 | 预备波次（串行） | 预备内容 | 效果/取舍 |
|---|---|---|---|
| MS3 | T3-P0 | 迁移 `0003_ms3_generation`、依赖锁定、路由骨架、3 契约冻结（`docs/ms3-api-contract.md`）、fake gateway/fixtures、CLI 桩、配置 | 把 schema/依赖/路由注册一次定型，Wave 3.1/3.2 才能 5+4 lane 并行 |
| MS4 | T4-P0 | 迁移 `0005_ms4_prep`（从 `0004_ms3_case_source_task` 顺延）、16 路由 501 桩、`docs/ms4-api-contract.md`、fixtures、Runner 配置、CLI 桩 | 16 路由骨架统一错误信封；避免 T4-1..T4-8 写共享路由注册 |
| MS5 | T5-P0 | 迁移 `0006_ms5_prep`（计划原写 `0005_ms5`，因已占用顺延）、`eval_routes` 501 桩、`docs/ms5-api-contract.md`、benchmark fixture、`[sandbox]`/保留配置、CLI eval/cleanup 桩、`make bench` 接线 | 评测/沙箱/证据保留并行开发时不抢共享 schema；`core/contracts/eval.py` 不进 v0 schema 导出以保持 13 项 |
| MS6 | W6.1 无需大预备 | T6-1（试点接入，Integrator 主导）+ T6-2（打包运维，Docs/Infra）并行；`Makefile` 运维目标仍由 Integrator 加 | T6-2 独占 `docker/control.Dockerfile`、`scripts/*`、`docs/operations.md`、`docs/known-limitations.md`；README 最终合并明确留给 T6-4 |

## 3. 波次编排与关键交付（MS3–MS6）

### MS3 可生成（5 lane → 4 lane → 集成）
- **W3.1**：T3-1 ModelGateway（网关/预算/记账）、T3-2 项目/应用/环境/密钥/PRD 来源、T3-3 browser-use Adapter/候选去重、T3-4 Sources 前端、T3-5 黄金集/evaluate；提交 `e4ee11c`（596 unit/contract/golden、integration 51）。
- **W3.2**：T3-6 拆解/候选确认、T3-7 Spec 评审/diff/守卫、T3-8 编译/dry-run/入库/回滚、T3-9 生成工作台；提交 `a3a5233`（753 / 53）。
- **W3.3**：Integrator 接线 budget `blocked/budget_exceeded`、真实模型黄金集标定、一次集中 review；review 修复 `85876e8`（迁移 `0004_ms3_case_source_task`、V4 重置链路、预算预留/结算、dry-run 同事务写完、golden 未映射候选显式记录、502 不回显上游原文）→ `0e913ca` 真实标定（16/16 引用、3/3 空断言拦截、0 泄漏、5/14 adoption、约 $0.005091）。

### MS4 管得住（5 lane → 3 lane → 集成）
- **W4.1**（`3dbb436`）：T4-1 用例库、T4-2 断言库/定位器、T4-3/T4-4 Runner 并行分片与重试/flaky、T4-5 用例库/执行页前端（多轮按原型截图返工）。
- **W4.2**（`3ea5588`）：T4-6 集合规则求值、T4-7 清单/基线、T4-8 等接口。
- **W4.3**（`d1d5d66`）：T4-8 多 Run 编排/写回/CLI `run`、补齐 ms2 多用例聚合、`docs/ms4-api-contract.md` 更新。
- **T4-9**（`76da85f`）：原型 v0.7–v0.9 UI 对齐、`reporting.py`、JUnit、集合求值锁/归档集合/五态累计修复；G4 门禁勾选（unit+contract+golden 1057、integration 126）。

### MS5 护栏与评测（4 lane 并行 → 串行基准/门禁）
- **W5.1/W5.2**：T5-1 Docker 沙箱（每任务容器 + 负向验收）、T5-2 browser-use/Playwright 精确 pin + 契约测试 + 升级文档、T5-3 证据分层保留/清理、T5-4 只读评测页；T5-5 种子缺陷基准、`docs/g5-3-benchmark-report.md`；同时落地真实 browser-use 演示页 `ExploreDemoPage` + `/api/explore-demo/*`（真实模型 deepseek-v4.1-flash-1214 经 browser-use 驱动 demo SUT，9 步 ok、8 截图、52.5s）并修复无 URL 步骤误标 `domain_not_allowed`（`8efaebc`）。
- **T5-6/门禁**：V8 沙箱接入与负向、V9 `EVAL-261227-004`（repeat=2；detection 1.0、FP 0.0、evidence 1.0、consistency 1.0）、版本锁定/契约测试、证据保留清理；定向 180、unit+contract+golden 1259、integration 148（历史记录）；真实环境开关保持默认关、评测页只读。

### MS6 试点与发布（并行 2 → 串行试点 → 并行 2 → 串行门禁）
- **W6.1**：T6-1 试点接入（Integrator 主导；真实应用/账号/域名未就绪 → 按计划降级 demo SUT，项目 `traceproof`/应用 `demo-sut`/环境 `demo`、PRD 锚点 36、凭据 `CRD-000001`、健康 ok/200/60ms；`docs/pilot-g6-1.md`）与 T6-2 打包运维并行（scripts/Docker/compose/operations/known-limitations；`Makefile` 运维目标由 Integrator 在 `720de3c` 补齐：`setup`、`start`、`backup`、`restore`、`package`）。
- **W6.2**：T6-3 G6-2 试点运行；按缺陷动态派生 fix 子代理（demo SUT `GET /__demo/reset`、集合回归 enqueue→start、J2 场景类型改 `exception`、Spec 重跑逻辑、去掉 `POST /api/runs` 禁止字段），Integrator 整合；J1 `TC-PILOT-J1-01@v3`、J2 `TC-PILOT-J2-01@v1`，3 轮 6 Run `pass`、3/3 matched、证据完整度 1.0、VRD/HT 002–007、audit 213/96；真实模型拆解 200/26.09s/3 候选但质量 P1 未采纳。
- **W6.3**：T6-4（文档与发布：README + 发布说明/变更记录/PRD 关联/架构偏差/编排决策/operations/known-limitations 同步）与 T6-5（复盘 `docs/retrospective-v0.1.md`）并行；两者互不写对方文件，均不 commit/tag。
- **W6.4**：T6-6 最终门禁 + `v0.1.0` tag + 发布 commit（2026-12-27 由 Integrator 完成；最终 HEAD 复验 1259/148/84 passed、contracts 13、E2E PASS、audit 213/96 OK，版本 0.1.0；本地带偏差发布，G6 第 1/3 项保留未勾）。

## 4. 关键取舍与决策理由

1. **预备波次优先于扩 lane**：把迁移、路由注册、契约、依赖、配置集中到 `T*-P0`，宁可里程碑开头多一个串行前置，也不让 4–5 个 lane 争抢 `models.py`/`app.py`/`cli.py`；MS4/MS5 的迁移编号顺延（0005/0006）就是“每个里程碑一次迁移、按实际 head 追加”的直接结果，不是需求变更。
2. **前端接口契约 + mock 先行**：前端 lane 不等后端实现，按冻结契约与 mock 开发，后端合入后一次联调；代价是原型/真实接口对齐返工（MS4 多轮原型 UI 对齐），收益是后端并行期间前端不阻塞。
3. **一次集中 review + 1 轮修复**：按波次而不是逐任务 review；MS3 用一次集中 review 集中修复（`85876e8`），MS4/MS5 同样以集中门禁收口；同一意见两轮不收敛即停止，防止把并行收益耗在 review 往返上。
4. **路由字段默认继承**：早期计划把模型路由写进 brief；现行全局规则改为默认不写、继承当前模型/档位，只在确需切换时成对指定。这样派发模板更稳定，档位调整集中在显式场景；保留旧计划文字作为历史记录，由 Integrator 决定是否更新。
5. **真实试点降级而非伪造完成**：外部真实应用/账号/域名未就绪时按计划降级 `demo-sut` 并记录顺延；试点 Spec 由脚本按 PRD 锚点构造并走完整 Spec 链路，真实模型候选质量不足单列 P1，不把试点包装成“真实模型自动生成成功”；检出率/误报率引用 `seed-demo` 基准 `EVAL-261227-004`，不冒充实测真实业务缺陷。
6. **安全默认值与验证边界不降级**：真实环境开关默认关、沙箱默认关、评测页只读；Docker 镜像构建受网络限制时只记录 compose 静态校验通过，并明确“镜像/栈未构建验证”；热缓存临时副本验证不等同裸机新机验证。
7. **文档责任拆分**：T6-2 交付 `operations.md`/`known-limitations.md`/脚本与 Docker 交付物（并登记由 T6-4 合并 README）；T6-4 独占 `README.md` 与发布类 docs（发布说明、变更记录、PRD 关联、架构偏差、编排决策）；T6-5 独占 `retrospective-v0.1.md`；计划/执行记录与共享 Makefile 始终归 Integrator。这样避免文档 lane 与打包 lane 并发互改。
8. **提交与发布权集中**：lane 只交改动与证据，由 Integrator 统一提交；tag 与版本收口在 T6-6，避免各 lane 自行打 tag 造成发布状态不一致。

## 5. 遗留与待 Integrator 处理

- **T6-5 复盘**：`docs/retrospective-v0.1.md` 已由 T6-5 产出，本 lane 不改；需在 README/发布说明索引中引用（已索引）。
- **T6-6 最终门禁与发布**：已逐条核对 `docs/project-execution-plan.md` §2.3 DoD、G0–G6 门禁与 `make e2e`；发布版本号已同步为 `0.1.0`，本地 tag `v0.1.0` 已创建（带偏差发布：新机 30 分钟冷启动未实测，G6 第 1/3 项与 DoD 第 6 条保留未勾；Docker 控制面/bash/人工耗时等见发布说明）。`e2e_smoke.py` 实跑 PASS。
- **P1/P2 遗留**（详见 `release-notes-v0.1.0.md` §4、`known-limitations.md`）：真实模型候选质量 P1；Docker 控制面镜像/compose 未构建运行验证；`GET /api/runs/{id}` summary 缺 run 级 verdict 字段（P2）；试点缺陷注入未做；真实环境/沙箱默认关；Linux/macOS bash 脚本与冷启动未验证。
- **计划文档同步**：`docs/multi-agent-execution-plan.md` 的基线、路由规则与 T6-4/T6-5/T6-6 执行记录已由 Integrator 在 T6-6 同步；本 lane 未改计划/执行日志。
- **Makefile/代码差异**：T6-4 仅核对 README 命令与实际入口，未发现需改代码/测试/配置/Makefile 才能对齐文档的项（运维入口已在 `720de3c` 增加）；本 lane 未 commit/tag。
