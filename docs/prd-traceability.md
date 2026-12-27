# PRD 需求 ↔ 实现 / 验证 / 证据追溯矩阵

- 基线：功能 PRD 见 [ui-test-platform-feature-map.md](./ui-test-platform-feature-map.md)（v0.6，PRD-lite，9 模块 · 85 项；**P0 共 24 项**，逐项追溯见 §2 与 §3 验收指标）；架构目标见 [architecture-optimization-v0.3.md](./architecture-optimization-v0.3.md)；测试与门禁口径见 [project-execution-plan.md](./project-execution-plan.md)（Integrator 维护的单一眼验收源）。
- 状态口径：**已验测** = 有对应单元/契约/集成测试或报告证据（数字为仓库已有记录，T6-4 仅核对 CLI 帮助与文档，未重跑全量测试）；**部分** = 已实现但有明确边界/偏差；**未统计/未验证** = Phase 0 没有正式测量。偏差逐条见 [architecture-deviations.md](./architecture-deviations.md)，限制见 [known-limitations.md](./known-limitations.md)。
- 通用证据路径：数据默认在 `backend/data/traceproof.db`、证据 `backend/data/evidence/`；报告通过报告页、`traceproof report get` 或 API 获取；审计通过 `traceproof audit verify`。试点证据引用 [pilot-g6-1.md](./pilot-g6-1.md)、[pilot-g6-2.md](./pilot-g6-2.md)，基准引用 [g5-3-benchmark-report.md](./g5-3-benchmark-report.md)。

## 1. 模块级实现与证据入口（M1–M9）

| PRD 模块 | 实现位置 | 验收/测试依据 | 证据 / 审计 / 报告 / 试点路径 |
|---|---|---|---|
| M1 接入（项目/应用/环境/账号密钥） | `backend/traceproof/api/`、`core/`、`generation/`；页面 `#/overview`、`#/sources` | G3 W3.1 单测/契约；`make pilot-setup` 幂等脚本 | `docs/pilot-g6-1.md`；`audit verify` 事件链；`config.toml`/OS keyring |
| M2 生成与评审（解析/拆解/候选池/探索/评审） | `backend/traceproof/generation/`、`gateway/`；页面 `#/workbench` | G3 W3.2 单测/契约；真实拆解与黄金集标定记录 | 真实拆解 200/26.09s/3 候选但质量 P1；`docs/g3-8-golden-report.md`；`docs/ms3-api-contract.md` |
| M3 用例资产与 Spec（用例库/Schema/断言/定位器/测试集/dry-run） | `backend/traceproof/assets/`、`generation/`、`db/`；页面 `#/library`、`#/exec` | G4 W4.1/W4.2；`tests/unit/test_ms4_*`、`tests/contract/`、MS4 集成 126（历史记录） | `examples/cases-repo/`；迁移 `0005_ms4_prep`；[ms4-api-contract.md](./ms4-api-contract.md) |
| M4 Runner（browser-use / Playwright） | `backend/traceproof/runners/`、`traceproof_runner/`；页面 `#/exec`、`#/explore` | G4 W4.3；G5 V8 沙箱门禁、T5-1/T5-2；`tests/unit/test_runner_case.py`、集成测试（历史 148） | `docs/ms5-api-contract.md`、`docs/browser-use-upgrade.md`、`docker/runner.Dockerfile`；真实 browser-use 演示页（`/api/explore-demo/*`） |
| M5 证据与网络取证 | `backend/traceproof/evidence/`、`runners/`；页面 `#/exec`、`#/report` | G2；`tests/unit/test_evidence_store.py`、`test_verdict_rules.py`、`tests/integration/test_ms2_v1.py` | `backend/data/evidence/`（内容寻址 + manifest）；试点 6 包证据完整度 1.0；`EVAL-261227-004` evidence 1.0（42/42） |
| M6 断言/判定/人工签收 | `evidence/`、`reporting.py`、`api/`；页面 `#/report` | G2；`test_verdict_rules.py`；G6-2 人工确认链路 | `traceproof verdict confirm/reject/override`；`VRD-261227-002`~`007`；`audit verify` 213 事件/96 审计 |
| M7 报告与证据查看器 | `reporting.py`、`api/`；页面 `#/report` | G2 报告；G4 W4.2/W4.3 多 Run 聚合与 JUnit；G6-2 报告 | `traceproof report get TASK_ID --run ... --json`；`RPT-261227-*`（引用 `docs/pilot-g6-2.md`） |
| M8 种子缺陷基准 | `evaluation/`、`examples/benchmark/`；页面 `#/eval`（只读） | G5 V9 门禁；`make eval` / `make bench` | `docs/g5-3-benchmark-report.md`：`EVAL-261227-004` detection 1.0 / FP 0.0 / evidence 1.0 / consistency 1.0 / cost $0.0 |
| M9 安全隔离、版本锁定与版本发布 | `runners/sandbox.py`、`traceproof_runner/sandbox_job.py`、`docker/`、`scripts/`；`docs/operations.md` | G5 V8；G6-3 安装/启动/备份恢复/打包记录 | `docs/operations.md` §2/§7/§8/§9；`docs/browser-use-upgrade.md`；`docs/release-notes-v0.1.0.md` |

## 2. PRD P0 逐项追溯（24 项，ID 与标题取自 feature-map v0.6）

| PRD 项 | 实现 / 入口 | 验收与测试 | 证据 / 审计 / 报告 / 试点证据 | 状态 |
|---|---|---|---|---|
| M1-1 项目 / 应用 / 环境管理 | `core/`、`api/`；`GET /api/projects`；`traceproof doctor`/`start`；`make pilot-setup` | G3 W3.1 单测/契约；试点脚本幂等创建 | `docs/pilot-g6-1.md`（项目 `traceproof`、应用 `demo-sut`、环境 `demo`）；健康检查 ok/200 | 已验测 |
| M1-6 测试账号与密钥保险箱 | `config.py`、`gateway/`、OS keyring；`[model].api_key_env`；页面 `#/sources` | 密钥脱敏/配置未知键拒绝单测；G3 密钥契约 | `config.toml`、`docs/operations.md`；无 2FA/验证码自动化验收记录 | 部分（密钥保险箱已验测；账号池/2FA 未单列验证） |
| M2-1 PRD / AC 解析与原文引用 | `generation/` 锚点解析；页面 `#/workbench` | 锚点校验单测/契约；G3-8 真实标定 | `docs/g3-8-golden-report.md`：引用准确率 16/16=1.0；试点 J1/J2 用 PRD 原文锚点 | 已验测 |
| M2-19 AI 拆解与确认点（全来源共用） | `POST /api/generate/decompose`、确认/拒绝路由；`gateway/`；页面 `#/workbench` | G3 W3.2 单测/契约；真实网关请求 200 | 真实拆解 26.09s 返回 3 候选，但缺 `steps`/`suggested_expected`/有效锚点（P1，未入库）；试点 Spec 由脚本按 PRD 锚点构造（`docs/pilot-g6-2.md`） | 部分（链路已验测；真实候选质量 P1） |
| M2-12 场景候选池与场景地图 | 候选池/场景实体持久化；页面 `#/workbench` | G3 W3.2 候选单测/契约；合并与 `origin` 规则 | `docs/ms3-api-contract.md`；`docs/project-execution-plan.md` G3 记录 | 部分（候选池/场景实体已验测；地图可视化未单列验收） |
| M2-4 browser-use 探索与取证 Recorder | `ExploreDemoPage`、`/api/explore-demo/*`；生成探索可选入口 | G5 真实 browser-use 演示记录；无独立 `explore` 任务路由 | `docs/known-limitations.md`；`docs/ms5-api-contract.md` 之外的演示入口（见 release-notes） | 部分（仅演示页与可选生成探索；无探索任务队列/回流闭环验收） |
| M2-6 用例评审与修订 | Spec 草案 review API；页面 `#/workbench` | G3 W3.2 单测/契约；试点评审链 | 试点 J1/J2 评审请求记录（`docs/pilot-g6-2.md`）；`docs/ms3-api-contract.md` | 部分（评审/批准链路已验测；diff/评论/批量等细化未单列） |
| M3-1 用例库 | `assets/`、`api/`；页面 `#/library` | G4 W4.1 单测/契约；MS4 集成（历史 126） | [ms4-api-contract.md](./ms4-api-contract.md)；迁移 `0005_ms4_prep`；用例/版本/状态 API | 已验测 |
| M3-2 Case Spec Schema 与编译 | `generation/` 编译/入库；`examples/cases-repo/` | G3 编译/dry-run/入库单测；G6-2 重跑入库链 | `TC-PILOT-J1-01@v3`、`TC-PILOT-J2-01@v1`；cases-repo Git | 已验测 |
| M3-3 断言库 | 断言引擎与模板（证据/判定链路）；Spec 空断言拦截 | 空断言拦截 3/3=1.0（G3-8）；V9 基准断言 | `docs/g3-8-golden-report.md`、`docs/g5-3-benchmark-report.md` | 已验测（Phase 0 验收覆盖的 HTTP/API 与 UI 断言子集） |
| M3-4 定位器策略与注册表 | `assets/` 定位器注册表/选择器解析；编译阶段引用 | G4 W4.1 单测/契约 | [ms4-api-contract.md](./ms4-api-contract.md)；契约测试 | 部分（注册表/解析已验测；Page Object 生成、失效检测未单列） |
| M3-5 测试集（集合）管理 | 测试集（动态规则/静态引用）、运行清单、基线 API；页面 `#/library`、`#/exec` | G4 W4.1/W4.2 单测；集合求值锁修复；MS4 门禁 | [ms4-api-contract.md](./ms4-api-contract.md)；试点 6 Run 钉住 `TC-PILOT-*@vN`；基线差异测试 | 已验测 |
| M3-6 dry-run 试执行与校准 | Spec dry-run（`attempts=2`）、Runner `flaky` 标签 | G3 dry-run 单测；G4 Runner 单测/集成 | `docs/project-execution-plan.md` G3/G4 门禁；试点执行记录 | 已验测（通过率无汇总统计） |
| M4-1 browser-use Agent Runner | browser-use 仅演练/演示页 + 可选生成探索；独立 explore 任务未路由 | 契约测试；真实 browser-use 演示页记录；无模型 Judge 验收 | `docs/browser-use-upgrade.md`、`docs/known-limitations.md`；`docs/release-notes-v0.1.0.md` §4 | 部分 |
| M4-2 Playwright Runner 与触发 | `runners/playwright_runner.py`、CLI `run`、API；页面 `#/exec` | G4 W4.3；集成测试（历史 148）；G6-2 6/6 pass | `traceproof run --set ... --env ... --start --json`；`RUN-261227-002`~`007`（`docs/pilot-g6-2.md`） | 已验测（trace/video 与本地定时/外部 CI 调用未单列验收） |
| M5-1 浏览器网络取证 `network.capture` | `evidence/`、`runners/` 网络采集，作为证据/API 断言数据源 | G2 单测/集成；试点证据包 | `backend/data/evidence/`；试点 5 项/包、缺失 `missing_required=[]` | 已验测 |
| M5-2 Evidence Pack 与完整性校验 | `evidence/store.py`、`traceproof evidence verify` | `test_evidence_store.py`；`tests/integration/test_ms2_v1.py`；G6-2 证据完整度 1.0 | `backend/data/evidence/`（内容寻址 + manifest）；`EVAL-261227-004` 42/42 | 已验测 |
| M6-1 确定性断言引擎 | `evidence/`、`reporting.py` 断言求值 | `test_verdict_rules.py`；V9 `EVAL-261227-004` detection 1.0、FP 0.0 | `docs/g5-3-benchmark-report.md`；`examples/benchmark/` | 已验测（真实模型 Judge 不在 Phase 0 范围） |
| M6-2 Verdict 判定 | 5 态 Verdict（`pass/fail/blocked/cannot_verify/error`），`flaky` 独立标签 | `test_verdict_rules.py`；G6-2 6/6 `pass`；V9 | `traceproof report get`、报告页；`docs/project-execution-plan.md` MS2 记录 | 已验测 |
| M6-3 人工确认与签收 | `traceproof verdict confirm/reject/override`、报告页确认/否决/改判 | G2 集成；G6-2 人工确认 6 条 | `VRD-261227-002`~`007`；`traceproof audit verify` 213 事件/96 审计 | 已验测 |
| M7-1 单次执行报告与证据查看器 | `reporting.py`、报告 API；页面 `#/report`；CLI `report get` | G2 报告测试；G4 多 Run 聚合/JUnit；G6-2 报告 | 报告页 + `traceproof report get TASK_ID --run ...`；`RPT-261227-*`、`HT-261227-002`~`007` | 已验测 |
| M8-1 种子缺陷基准集 | `seed-demo`（8 缺陷开关 + 5 条回归用例）、`evaluation/`、`make bench`/`eval` | V9 过门禁；`EVAL-261227-004`（repeat=2） | `docs/g5-3-benchmark-report.md`：detection 1.0(16/16)、FP 0.0(0/26)、evidence 1.0(42/42)、consistency 1.0、cost $0.0 | 已验测（缺陷为 `seed-demo` 注入，非真实应用） |
| M9-1 隔离运行与出网白名单 | `runners/sandbox.py`、`traceproof_runner/sandbox_job.py`、`docker/runner.Dockerfile`；`[sandbox].enabled=false` 默认关 | V8 沙箱接入验收（`make test-v8` 记录 0 skipped）；`docs/known-limitations.md` | `docs/browser-use-upgrade.md`；真实 Docker 镜像构建/真实环境验证缺口见 release-notes §4 | 部分（默认关闭；V8 接入测试已记录，真实 Docker 镜像构建与真实环境出网验证未做） |
| M9-2 版本锁定与适配层 | `browser-use==0.11.1`、`playwright==1.56.0` 精确 pin；Adapter；契约测试；升级文档 | 契约测试；`docs/browser-use-upgrade.md`；V8/G5 沙箱测试 | 依赖见 `backend/pyproject.toml`/`uv.lock`；升级演练与真实链路仅演示范围（偏差见 architecture-deviations） | 部分（依赖精确锁定与契约测试已做；版本选型与架构假设 1.0.x 的偏差已记录） |

## 3. PRD §8 验收指标对照（feature-map v0.6）

> PRD 原文声明“门槛为建议值，需在 Phase 0 用真实应用与数据校准”。Phase 0 实际基于 `demo-sut`/`seed-demo` 与试点 2 条旅程，因此下表只引用已有证据，未测项明确标出，不构成“用真实应用校准”的替代。

| PRD §8 指标 | 建议门槛 | Phase 0 实测/现状（引用） | 结论 |
|---|---|---|---|
| 核心旅程测试点覆盖率 | 100% | 无覆盖率统计；试点只覆盖 J1/J2 两条旅程 | 未统计 |
| 场景类型覆盖数 | 发布前 ≥ 7 类 | 试点/基准未给出 12 类覆盖数；拆解默认「正常」 | 未统计 |
| 权威来源覆盖率 | 入库/进回归 100% | 黄金集引用准确率 16/16=1.0；试点 Spec 按 PRD 锚点构造 | 有限证据达标（P1 真实候选缺锚点故未入库） |
| 探索成功率 | ≥ 80% | browser-use 真实链路仅演示页/可选探索，无任务成功率统计 | 未统计/范围受限 |
| 草稿采纳率 | ≥ 60% | G3-8 标定 5/14 = 35.7%（`tokens.store/v1`，历史记录） | **未达标** |
| dry-run 通过率 | ≥ 90% | 有 `attempts=2` 单测与试点执行；无汇总结论 | 未统计 |
| 断言正确率 | ≥ 80% | 无人工抽检统计；只有 16/16 引用准确率与空断言拦截 | 未统计 |
| 缺陷检出率（种子缺陷基准） | ≥ 70% 起步 | `EVAL-261227-004`：detection 1.0（16/16） | 达标（`seed-demo` 注入缺陷） |
| 误报率 | ≤ 5%–10% | `EVAL-261227-004`：false_positive 0.0（0/26） | 达标 |
| 证据完整率 | 100% | 试点 6 包完整度 1.0（每包 5 项）；EVAL 1.0（42/42） | 达标 |
| 运行清单留存率 | 100% | 试点 6/6 Run 钉住 `TC-PILOT-J1-01@v3` / `TC-PILOT-J2-01@v1`；EVAL 使用基准清单 | 达标（已有记录） |
| 用例复用度 | 观察项 | 无引用次数统计 | 未统计 |
| 修复回归验证率 | 100% | Phase 0 无缺陷修复→回归关闭的专项统计 | 未统计 |
| 单用例运行成本 | ≤ $0.2 | `EVAL-261227-004` cost $0.0（不调模型）；G3 黄金集标定约 $0.005091（历史记录，口径不同） | 有限证据达标 |
| 人工耗时 | ≤ 10 分钟/用例 | 无人工计时记录（仅 G6-2 人工确认已记录，未折算耗时） | 未验证 |
| 北极星（自用版） | 持续提升 | 仅 1 天试点：3 轮 × 2 旅程判定 3/3 matched、repeat_consistency 1.0；无连续两周 active 数据 | 未评估 |

## 4. 偏差与缺口

- 需求/架构到实现的偏差（真实环境/沙箱默认关、browser-use 范围、Docker 镜像未构建、试点降级 demo SUT、评测页只读、依赖版本偏差、编排/迁移编号顺延等）：[architecture-deviations.md](./architecture-deviations.md)。
- 未验证与 P1/P2 遗留：[known-limitations.md](./known-limitations.md)、[release-notes-v0.1.0.md](./release-notes-v0.1.0.md) §4。
- 门禁与复盘：T6-5 复盘、T6-6 最终门禁由相应 lane 负责；本文件不替代 `docs/project-execution-plan.md`，也不改动其记录。
