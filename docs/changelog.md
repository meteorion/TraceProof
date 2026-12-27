# TraceProof 变更记录（G0–G6 / Phase 0）

- 本文件记录 Phase 0 各里程碑的关键变更，按时间倒序；整理自 `git log`（截至 `v0.1.0` 带偏差发布 commit，2026-12-27）与 `docs/project-execution-plan.md` / `docs/multi-agent-execution-plan.md` 的执行记录。
- 当前已创建本地 tag **`v0.1.0`**（带偏差发布，demo/本地单用户范围；见 [release-notes-v0.1.0.md](./release-notes-v0.1.0.md) 与 [known-limitations.md](./known-limitations.md)）；真实新机 30 分钟冷启动等未验证项不因打 tag 变为已通过。
- 更细的门禁测试与执行记录保留在 `docs/project-execution-plan.md`（由 Integrator 维护），本文件不重复归档完整日志。

## v0.1.0（2026-12-27，带偏差发布：demo/本地单用户）

- 重写 `README.md`：同步 MS0–MS6 实际能力（8 个 Web 路由、CLI `run`/`eval`/`report`/`verdict`/`evidence`、真实网关模型密钥配置、`[runner]`/`[sandbox]`/`[evidence]` 默认值）、Makefile 与脚本运维入口，并移除“MS1 进度/模型未配置/镜像待补验/runner 镜像待补”等过时描述。
- 新增发布与治理文档：`docs/release-notes-v0.1.0.md`、`docs/changelog.md`、`docs/prd-traceability.md`、`docs/architecture-deviations.md`、`docs/orchestration-decisions.md`。
- 同步 `docs/operations.md`（补充 `make setup/start/backup/restore/package` 入口、更新 README 已合并说明）与 `docs/known-limitations.md`（更新过时的 README 行号/CLI 骨架/环境变量名引用）。
- 发布收口（Integrator，已随 `v0.1.0` 提交并打本地 tag）：版本号同步为 `0.1.0`（`backend/pyproject.toml`、`backend/traceproof/__init__.py`、`backend/uv.lock`、`web/package.json`、前端默认版本显示、`scripts/package.py` 清单与 CLI boot 测试）；`make e2e` 由占位改为接线 `scripts/e2e_smoke.py`（Playwright 冒烟，已实跑 PASS：`version=0.1.0`、8 路由、报告证据与人工确认面板）；生成工作台接入当前项目上下文（`WorkbenchPage`）。
- T6-6 最终门禁复验：unit+contract+golden **1259 passed**、integration **148 passed**、V8 定向 **84 passed**（0 skipped）、`ruff check`/`format --check` 通过、contracts export check 13 项通过、Web `typecheck`/`build` 通过、`audit verify` 事件链 213 条/审计链 96 条 OK、E2E PASS；打包清单验证 `version=0.1.0`、405 文件。`doctor` 在配置 `AI_DASHSCOPE_API_KEY` 时 7/7，最终独立校验 shell 未带该变量时 `model` 项 FAIL。
- 带偏差发布：新机 30 分钟冷启动未实测、Docker 控制面镜像/compose 未构建、bash 脚本未实跑等边界见发布说明 §4/§6 与 `docs/known-limitations.md`；G6 第 1、3 项保留未勾。T6-5 复盘 `docs/retrospective-v0.1.md` 已产出并随发布提交。

## G6 / MS6 试点、打包与发布（2026-12-27）

### Added
- **G6-1 试点接入**：`examples/pilot/setup_pilot.py` 与 `docs/pilot-g6-1.md`；以 TraceProof 自身项目为试点，项目/应用（`demo-sut`）/环境（`demo`）/凭据/PRD 来源可幂等初始化；真实业务应用/账号/域名未就绪，按计划降级 demo SUT 并记录顺延（`bade257`）。
- **G6-2 试点运行**：`examples/pilot/pilot_journeys.py` 与 `docs/pilot-g6-2.md`；J1/J2 两条旅程完成 3 轮 × 6 Run 连续一致、判定/证据/人工确认/审计链记账（`a6839ef`）。
- **G6-3 打包与运维**：`docker/control.Dockerfile`、`docker/compose.yaml`、`docker/control.Dockerfile.dockerignore`、`docs/operations.md`、`docs/known-limitations.md`，以及 `scripts/{setup,start_local,backup,restore,package}.py` 与对应 `.ps1`/`.sh` 包装脚本（`a6839ef`）。
- **Makefile 运维目标**：`setup`、`start`（`ARGS` 透传）、`backup`、`restore`、`package`；`python-multipart==0.0.37` 列为后端直接依赖（Integrator 在 `720de3c` 收口）。
- **文档同步（T6-4，随 v0.1.0 发布）**：见上节。

### Fixed（G6-2 试点缺陷，P0 清零）
- demo SUT 增加幂等 `GET /__demo/reset`，试点旅程首步先重置状态，修复 dry-run 第二次尝试继承旧状态超时。
- 集合回归创建后补 `POST /api/tasks/{id}/start`；J2 `scenario_type` 由非法 `failure` 修正为 `exception`；Spec 重跑逻辑对 active 跳过、其余先保存新 draft 再评审/编译/入库；`POST /api/runs` 请求体修正为 `{set_id, env}`（不再传禁止字段 `actor`）。

### Docs
- MS5 门禁记录与 G6-1 文档（`bade257`）、G6-2 试点记录（`a6839ef`）、G6-3 运维手册与已知限制（`a6839ef`）、G6-4 发布文档（本次）。

## G5 / MS5 沙箱、评测与浏览器探索（2026-12-27）

### Added
- T5-P0：迁移 `0006_ms5_prep`、eval 路由骨架/契约、benchmark fixture、CLI eval skeleton（`2767976`）；当时 head 因 MS4 已占 `0005_ms4_prep` 顺延编号。
- T5-1/T5-2：Docker Runner 沙箱（`runners/sandbox.py`、`traceproof_runner/sandbox_job.py`、`docker/runner.Dockerfile`、`docker/runner.digest`）、版本锁定与契约测试、升级文档 `docs/browser-use-upgrade.md`。
- T5-3：证据分层保留与 `traceproof evidence gc/cleanup`；T5-4：只读 `EvalPage`；T5-5：`evaluation/`、5 个 eval API 端点、CLI `eval`、`docs/g5-3-benchmark-report.md`（真实基准 `EVAL-261227-004`：detection=1.0、false_positive=0.0、evidence=1.0、consistency=1.0）。
- 真实 browser-use 演示：`ExploreDemoPage` 与 `/api/explore-demo/*`，真实模型经 browser-use 驱动 demo SUT（可选/手动演示）；修复无 URL 步骤被误标 `domain_not_allowed`。
- 测试与门禁：V8 沙箱接入生产执行验收、V9 种子基准通过；记录定向 180 passed、全量 unit+contract+golden 1259 passed、integration 148 passed；真实环境开关保持默认关闭、评测页只读。

### Commits
`2767976` T5-P0 → `8efaebc` MS5 功能完成（沙箱/评测/browser-use 演示/原型对齐）→ `5210ade`/`d2d686c` 执行记录 → `bade257` MS5 门禁与 G6-1。

## G4 / MS4 资产管控、Runner 与报告（2026-12-26）

### Added
- T4-P0（`c4ca321`）：迁移 `0005_ms4_prep`、16 个 501 路由骨架、MS4 契约与 fixtures。
- W4.1（`3dbb436`）：用例/断言/定位器/测试集/清单/基线模型与 API、Playwright Runner 批处理、前端页面与用例库/执行中心。
- W4.2（`3ea5588`）：测试集规则求值、运行清单、基线差异、多 Run 与 JUnit 报告基础。
- W4.3（`d1d5d66`）：Run 执行、写回、多 Run 报告聚合、CLI `run`。
- T4-9（`76da85f`）：原型 v0.7–v0.9 对齐、`reporting.py`、JUnit、集合求值锁修复；G4 门禁勾选（unit+contract+golden 1057、integration 126）。
- `a96026f`/`908ee69`：执行记录与门禁文档。

## G3 / MS3 生成工作台与真实模型标定（2026-12-26）

### Added
- T3-P0（`c2806ba`）：迁移 `0003_ms3_generation`、MS3 路由骨架、契约与 fixtures；依赖锁定 `openai==2.54.0`、`keyring==25.7.0`、`browser-use==0.11.1`。
- W3.1（`e4ee11c`）：ModelGateway、项目/来源、探索适配、黄金集评测；记录 gate 596 passed / 集成 51。
- W3.2（`a3a5233`）：AI 拆解、Spec 评审、编译/dry-run/入库、生成工作台页面；记录 753 passed / 53。
- W3.3（`44df4fd` 等）：预算超限 `blocked/budget_exceeded` 不重试、V2 全链 gate；真实黄金集标定 runner（`a3d5555`）；集中 review 修复（`85876e8`：迁移 `0004_ms3_case_source_task`、V4 重置链路、预算预留/结算、dry-run 同事务、golden 未映射候选显式记录、错误不回显上游原文）。
- 真实模型标定（`0e913ca`）：`tokens.store/v1` 黄金集实测 16/16 引用、空断言拦截 3/3、泄漏 0、adoption 5/14=35.7%、成本约 $0.005091；G3 门禁勾选（详见 `docs/g3-8-golden-report.md`）。
- 记录：`6b0983f`、`1d85160`、`a41226b`、`799c37d`、`68087a4`、`56da0f0`。

## G2 / MS2 证据、判定与报告（2026-12-25）

- `a07677c`：Evidence Pack、Verdict、Runner 用例、报告 API 与报告页/CLI `report`、`verdict` 人工确认链路（写入 SQLite/证据存储与追加审计；报告页确认/否决/改判仅追加审计，任务不会自动 resolve human_task，见 `docs/known-limitations.md`）。
- 入口：`backend/traceproof/evidence/`、`reporting.py`、`api/`；测试 `tests/unit/test_evidence_store.py`、`test_verdict_rules.py`、`tests/integration/test_ms2_v1.py` 等。

## G1 / MS1 编排内核（2026-12-25）

- `9477c22`：SQLite/Alembic `0001_ms1_schema`（10 表）、状态机（Task/Stage/HumanTask）与事件/审计哈希链、内嵌 worker + 租约恢复/取消、task API/CLI、恢复与并发测试（原计划 G1-1~G1-5）。
- 测试：`tests/unit/test_state_machine.py`、`test_events_chain.py`、`test_runner_case.py` 等；`tests/integration/test_ms1_*` 覆盖 store/API/CLI/真进程恢复。

## G0 / MS0 工程基础与 spike（2026-12-24）

- `73528dc`：G0-1~G0-4 工程骨架、CLI `doctor`、Web 7 页壳、契约 v0。
- `a4683ba`：G0-5 demo SUT（8 缺陷开关）+ PRD-142 示例。
- `e480a7c`：G0-6 技术 spike S1–S4（Runner 依赖锁定 / 薄 Runner 分片 / 内嵌 worker / 租约恢复）。
- `f158d9a`：多智能体执行计划与 T0 基线执行记录。
- `869a9e3`：MS3 T3-P0 基线记录。

> 说明：以上提交号为短哈希；完整 diff 以 `git show <hash>` 为准。历史执行记录中的模型/测试数字是当时快照，不代表 T6-4 重新验测结果。
