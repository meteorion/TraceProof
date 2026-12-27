# TraceProof v0.1.0 发布说明（Phase 0）

- 日期：2026-12-27
- 状态：**已发布本地 tag `v0.1.0`（带偏差发布，demo/本地单用户范围）**。本文件由 MS6 T6-4（G6-4 文档同步与发布）编写，T6-6 完成后由 Integrator 更新收口；真实新机 30 分钟冷启动未实测等偏差明确列于 §4/§6，不宣称 G6 全部通过。
- 文档同步基准：`720de3c`（`build: add setup/start/backup/restore/package make targets`）+ 发布收口改动；最终发布 commit 以 tag `v0.1.0` 指向的提交为准（本文件随发布提交，不自引用其 hash）。
- 版本号：发布版本已同步为 `0.1.0`（`backend/pyproject.toml`、`traceproof/__init__.py`、`web/package.json`、`scripts/package.py` 清单、前端默认显示与测试），`uv.lock` 随版本变更刷新；旧虚拟环境执行 `uv sync --frozen --directory backend` 后安装元数据才显示 `0.1.0`（未同步的旧环境可能仍报 `0.0.1`）。`docker/runner` 与依赖版本见 `backend/pyproject.toml` / `uv.lock`。`v0.1.0` tag 已创建。
- 适用范围：自用、本地优先、单用户（仅绑定 `127.0.0.1`）。安全边界与已知限制必须与 [known-limitations.md](./known-limitations.md) 一并阅读。

## 1. 版本内容

Phase 0 覆盖 MS0–MS6：可追溯的 UI 测试用例生成、资产管控、隔离执行、证据与人工判定、报告、种子缺陷评测、试点与运维打包。

| 里程碑 | 主要内容 | 入口 / 依据 |
|---|---|---|
| MS0 / G0 | 工程骨架、`doctor`、Web 壳、契约 v0、demo SUT + PRD-142、S1–S4 技术 spike | `docs/spike-g0-6-report.md`、`examples/demo-sut/` |
| MS1 / G1 | SQLite WAL + Alembic、任务/阶段状态机、事件/审计哈希链、内嵌 worker + 租约恢复、task API/CLI、幂等/取消/恢复测试 | `backend/traceproof/orchestrator/`、`core/`、`migrations/versions/0001_ms1_schema.py` |
| MS2 / G2 | network.capture、Evidence Pack、断言引擎、5 态 Verdict、人工确认/否决/改判（append-only）、报告与证据页、CLI `report`/`verdict` | `backend/traceproof/evidence/`、`reporting.py`、`api/` |
| MS3 / G3 | 项目/应用/环境与密钥保险箱、PRD 锚点解析、AI 拆解与确认点、候选池、Spec 评审与编译、dry-run/入库 Git、生成工作台、ModelGateway、黄金集评测 | `backend/traceproof/generation/`、`gateway/`、`api/*_routes.py` |
| MS4 / G4 | 用例版本/断言库/定位器注册表/测试集、运行清单与基线、Playwright Runner（并行/超时/重试）、多 Run 报告聚合、JUnit、CLI `run` | `assets/`、`runners/`、`reporting.py`、`tests/unit/test_ms4_*` |
| MS5 / G5 | 每任务 Docker 沙箱（默认关）、browser-use 版本锁定与升级说明、种子缺陷基准 `seed-demo` + 只读评测页、证据分层保留与清理、真实 browser-use 演示页 | `runners/sandbox.py`、`evaluation/`、`api/eval_routes.py`、`docs/g5-3-benchmark-report.md` |
| MS6 / G6 | 试点接入（G6-1）、两旅程连续 3 次一致性（G6-2）、打包/运维脚本与 Docker/compose（G6-3）、文档同步与发布（G6-4）、复盘（G6-5，T6-5 产出 `docs/retrospective-v0.1.md`） | `docs/pilot-g6-1.md`、`docs/pilot-g6-2.md`、`docs/operations.md`、`docs/retrospective-v0.1.md` |

## 2. 关键能力

- **可追溯编排**：任务/阶段/事件/审计 append-only 哈希链，`traceproof audit verify` 逐条复算；内嵌 worker 支持租约/过期恢复、幂等创建、取消保留产物与审计。
- **证据优先判定**：证据内容寻址存储，`evidence verify` 重算 manifest 与 blob 哈希；证据不完整不得判 `pass`；Verdict 固定 5 态（`pass/fail/blocked/cannot_verify/error`），`flaky` 是独立标签；人工确认/否决/改判只追加，不修改历史判定。
- **用例资产管控**：用例版本不可变；测试集只存引用/规则不存副本；运行清单钉住 `case_id@vN` 版本；基线只引用 `manifest_id`；编译/入库写本地 cases-repo Git。
- **生成链路**：PRD 原文锚点引用（行号校验）、AI 拆解候选（真实网关 + 结构化输出重试）、Spec 草案评审、编译与 dry-run（`attempts=2`）、人工确认后入库。
- **执行与报告**：Playwright Runner 并行分片/超时/瞬时重试、Browser-use Adapter、多 Run 聚合报告、JUnit 输出；报告页与 CLI `report get`、`verdict confirm|reject|override`。
- **评测与沙箱**：`seed-demo` 确定性 HTTP 基准覆盖 demo SUT 8 个缺陷开关与 5 条回归用例，不调用模型；每任务沙箱可启用 Docker 只读非 root 容器 + 出网白名单，`make test-v8` 要求 0 skipped；`browser-use==0.11.1` / `playwright==1.56.0` 精确锁定并有升级文档。
- **试点与运维**：pilot setup/journeys 脚本、一键安装/启动/备份/恢复/打包脚本及 `make` 包装、`docker/control.Dockerfile` + `compose.yaml`、`docs/operations.md` 与 `docs/known-limitations.md`。

## 3. 门禁证据摘要（2026-12-27 记录）

> 下列数据引用仓库已有记录与报告；T6-4 只核对文档与 CLI 帮助，未重跑全量测试或真实模型/试点。T6-6 已在最终 HEAD 重跑全量测试与门禁检查（见 §6）。

| 证据 | 结果 | 出处 |
|---|---|---|
| G6-2 两旅程 × 3 轮 | J1 `TC-PILOT-J1-01@v3`、J2 `TC-PILOT-J2-01@v1`；`RUN-261227-002`~`007` 共 6 次全 `pass`，**3/3 matched**，证据完整度 **1.0**（每包 5 项必备证据，`missing_required=[]`） | [pilot-g6-2.md](./pilot-g6-2.md) §2 |
| G6-2 人工与审计 | `VRD-261227-002`~`007` 已确认，`HT-261227-002`~`007` 已解析，6 任务 `succeeded`；`audit verify` 事件链 **213** 条 / 审计链 **96** 条 OK | [pilot-g6-2.md](./pilot-g6-2.md) §2 |
| V9 基准 | `EVAL-261227-004`（`seed-demo`，repeat=2）：`detection_rate=1.0`（16/16）、`false_positive_rate=0.0`（0/26）、`evidence_completeness=1.0`（42/42）、`repeat_consistency=1.0`、`cost_usd=0.0`，门禁通过 | [g5-3-benchmark-report.md](./g5-3-benchmark-report.md)、[pilot-g6-2.md](./pilot-g6-2.md) §4 |
| MS5 门禁测试记录 | 定向 180 passed；unit+contract+golden 1259 passed；integration 148 passed；V8/V9 等逐项勾选 | [project-execution-plan.md](./project-execution-plan.md) §5（由 Integrator 维护） |
| G3 黄金集真实模型标定 | 真实模型拆解黄金集，引用准确率 16/16=1.0、空断言拦截 3/3=1.0、泄漏 0、采纳率 5/14=35.7%（低于 PRD 信息性目标 60%）、成本约 $0.005091；详见历史报告 | [g3-8-golden-report.md](./g3-8-golden-report.md)（历史记录） |
| G6-1 试点接入 | 试点项目 `traceproof`、应用 `demo-sut`、环境 `demo`、PRD 源与凭据已按脚本幂等创建；健康检查 ok/200 | [pilot-g6-1.md](./pilot-g6-1.md) |
| G6-3 安装/启动/备份/打包 | 干净临时副本（热缓存）安装 11.7s、`doctor` 7/7（本地模型 stub）；启动→健康 6.93s、评测 3.57s、合计 10.59s；备份/恢复/坏归档/`--force` 演练通过；打包两次相同 SHA-256 的 397 文件产物；`docker compose config --quiet` 通过 | [operations.md](./operations.md) §2、§7、§8、§9 |
| T6-6 最终 HEAD 复验 | unit+contract+golden **1259 passed**、integration **148 passed**、V8 沙箱定向 **84 passed**（0 skipped）；`ruff check`/`format --check` 通过；`contracts export --check` 13 项通过；Web `typecheck`/`build` 通过；`audit verify` 事件链 213 条/审计链 96 条 OK；`scripts/e2e_smoke.py` PASS（`version=0.1.0`、8 路由） | 本轮 Integrator 实测输出 / §6 |
| T6-6 打包版本 | `scripts/package.py` 清单验证 `version=0.1.0`、405 文件（打包两次同 SHA-256 的演练见上） | §6 |

## 4. 已知边界、遗留 P1/P2

完整 18+ 条见 [known-limitations.md](./known-limitations.md)，实现偏差见 [architecture-deviations.md](./architecture-deviations.md)。

| 级别 | 项 | 影响 / 处理 |
|---|---|---|
| P1 | 真实模型拆解候选质量不足 | `POST /api/generate/decompose` 实测 200（约 26.09s）生成 3 个候选，但缺 `steps` / `suggested_expected` / 有效锚点（L3），未用于试点入库；试点 J1/J2 的 Spec 由脚本按 PRD 锚点构造并经公开评审/编译/dry-run/入库链路。owner：Backend/生成质量；Phase 1 优化 prompt/schema/引用提取并试点候选采纳 |
| P1 | Docker 控制面镜像与 compose 栈未构建/运行验证 | `docker build -f docker/control.Dockerfile` 因 Docker Hub 不可达失败，仅静态 `compose config` 通过；不能把 compose 当已验证部署方式，见 [operations.md](./operations.md) §9、§11 |
| P2 | `GET /api/runs/{id}` 的 `summary` 缺 run 级 `verdict`/`verdicts` | 数据在 Verdict/报告 API 中完整；脚本/前端可用 `case_executions[].verdict_id` 聚合或后续统一 summary 字段 |
| P2 | 试点两旅程为正路径验收，缺陷注入未做 | 检出率/误报率依据 V9 基准 `EVAL-261227-004`，不来自两旅程本身；Phase 1 增加试点缺陷注入专项 |
| 边界 | 真实环境/沙箱默认关闭、仅 demo SUT | 默认 `runner.allow_real_env=false`、`sandbox.enabled=false`；真实业务应用/账号/域名接入、V8 之后的真实环境验证顺延 Phase 1 |
| 边界 | browser-use 探索范围有限 | 真实 browser-use 链路仅演示页与可选生成探索验收；**无**独立 `explore` 任务路由；评测页只读（通过 API/CLI 触发） |
| 边界 | 部署与平台验证 | 单用户/仅回环/无认证；SQLite 单写；cases-repo 本地 Git 无远端；备份不加密、非跨组件事务一致；Linux/macOS bash 脚本未实跑；新机 30 分钟仅热缓存干净副本验证，非裸机冷启动 |
| 发布偏差（已接受） | 真实新机 30 分钟冷启动未实测 | G3-3 仅热缓存干净临时副本（安装 11.7s/启动 6.93s/评测 3.57s）；G6 第 3 项与 DoD §2.3 第 6 条保留未勾选；`v0.1.0` 以 demo/本地单用户带偏差发布；Phase 1 M1 负责复验。DoD 第 4 条人工耗时亦无正式统计 |

## 5. 升级注意

1. **先备份**：使用 `make backup [BACKUP_OUT=...]`（或 `scripts/backup.*`）并确认归档可读；升级/迁移前停止控制进程或至少避免并发写。恢复演练使用隔离端口/临时目录，不要指向共享实例。
2. **数据库迁移**：线性迁移 `0001_ms1_schema` → `0002_ms2_report` → `0003_ms3_generation` → `0004_ms3_case_source_task` → `0005_ms4_prep` → `0006_ms5_prep`。升级后执行 `uv run --directory backend traceproof db upgrade`；迁移不提供自动降级，回滚依赖备份。历史环境若只跑过 `0001`，按 Alembic 线性链逐步升级。
3. **依赖与 lock**：`browser-use==0.11.1`、`playwright==1.56.0` 精确 pin；`python-multipart==0.0.37` 已为直接依赖（旧锁/旧虚拟环境须重新 `uv sync --frozen --directory backend`）；`runner` 分组用于集成测试与浏览器执行。安装用 `make setup` / `scripts/install.*`。
4. **配置变化**：
   - 模型密钥环境变量名以 `config.toml` 的 `[model].api_key_env` 为准（当前 `AI_DASHSCOPE_API_KEY`），旧 README 的 `TRACEPROOF_MODEL_API_KEY` 示例已移除；密钥不写入配置文件，也可存 OS keyring。
   - 新增/需确认的配置段：`[sandbox]`（默认 `enabled=false`）、`[runner]`（`allow_real_env=false`）、`[evidence]`（保留/清理策略）、`[secrets]`。未知键会被拒绝；升级后如自定义配置含旧/拼错键会启动失败，按 stderr 中文原因修正。
   - 数据路径相对后端进程 cwd 解析：`uv run --directory backend ...` 下默认是 `backend/data/traceproof.db`、`backend/data/evidence/`、`examples/cases-repo/`；容器内为卷路径。自定义部署建议显式传 `--db`/`--evidence-root`/`--cases-repo`。
5. **运行入口变化**：CLI `run`、`eval` 已实现（旧 README 的“骨架/退出码 2”已过时）；`pilot setup` 是 `make pilot-setup` / `examples/pilot/setup_pilot.py`，无 `traceproof pilot` 子命令；`make e2e` 已接线到 `scripts/e2e_smoke.py`（需运行中控制进程 + 试点数据，只读冒烟），T6-6 已实跑通过（`version=0.1.0`、8 路由、报告证据与人工确认面板）；本机无 `make` 时以等价 `uv run --no-sync --directory backend --group runner python ../scripts/e2e_smoke.py` 执行。
6. **发布收口（已执行）**：已创建本地带偏差发布 tag `v0.1.0`；T6-6 最终门禁与偏差记录见 §6；剩余 P1/P2 与 Phase 1 排期见 [retrospective-v0.1.md](./retrospective-v0.1.md) 与 [project-execution-plan.md](./project-execution-plan.md)；包/Web 版本已同步为 `0.1.0`。

## 6. T6-6 最终核对与发布结论（2026-12-27）

- **最终 HEAD 复验**：`ruff check` / `ruff format --check` 通过（224 files）；unit+contract+golden **1259 passed**、integration **148 passed**、V8 沙箱定向 **84 passed**（0 skipped）；`traceproof contracts export --check` 13 项通过；`pnpm --dir web typecheck` 与 `build` 通过；`traceproof audit verify` 事件链 213 条 / 审计链 96 条 OK；`scripts/e2e_smoke.py` PASS（`version=0.1.0`、`routes=8`、报告证据与人工确认面板）；`scripts/package.py` 清单验证 `version=0.1.0`、405 文件。`traceproof doctor` 在配置 `AI_DASHSCOPE_API_KEY` 时 7/7；最终独立校验 shell 未携带该变量时 6 通过 / 1 失败（`model`），启动真实模型前需设置该环境变量。本机无 `make`，`make` 目标均以等价命令实测。
- **发布结论**：创建本地 **带偏差发布 tag `v0.1.0`**，范围为 demo SUT + 本地单用户 + 试点正路径；真实新机 30 分钟冷启动、Docker 控制面构建、bash 脚本实跑、真实模型候选质量等未验证/未达标项如实保留，不宣称 G6 全部门禁通过。
- **接受偏差与后续**：G6 第 1/3 项与 DoD 第 6 条（新机冷启动）保留未勾选；DoD 第 4 条人工耗时无正式统计；其余 P1/P2 缺口按 `retrospective-v0.1.md` M0–M4 进入 Phase 1 排期，发布 tag 不代表这些项已完成。
