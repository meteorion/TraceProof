# 实现 vs 架构 v0.3 / PRD v0.6 偏差登记

- 对照基线：架构 [architecture-optimization-v0.3.md](./architecture-optimization-v0.3.md)（§1.3 假设 A1/A2、§3.4、§4.2、ADR-23 等）与 PRD [ui-test-platform-feature-map.md](./ui-test-platform-feature-map.md)（v0.6，§2 M2-4/M4-1、M9-1/2 等）。
- 原则：偏差分“已记录/已接受”“能力范围收窄”“未验证缺口”三类；不将未执行的验证写成已通过。相关限制汇总见 [known-limitations.md](./known-limitations.md)，发布口径见 [release-notes-v0.1.0.md](./release-notes-v0.1.0.md)。
- 状态基准：`v0.1.0` 带偏差发布 commit（基于 `720de3c` + 发布收口提交）；门禁与测试数字以 `docs/project-execution-plan.md` 及试点/基准文档记录为准。

## 偏差清单

| ID | 架构 / PRD 基线依据 | 实际实现 | 影响与处置 | 证据 / 位置 |
|---|---|---|---|---|
| D-1 | A1：`browser-use 1.0.x` 可用则精确锁定；不可用则锁当前可用稳定版并记录偏差（架构 §1.3 A1、ADR-23） | 锁定 `browser-use==0.11.1`、`playwright==1.56.0`（精确 patch pin + `uv.lock`）；无 1.0.x | 符合 A1 的“不可用则锁当前可用稳定版并记录”兜底；探索/升级风险仍按 RK2 管理，升级需跑契约测试；真实 browser-use 场景范围收窄见 D-4 | `backend/pyproject.toml` 依赖组、`backend/uv.lock`、[browser-use-upgrade.md](./browser-use-upgrade.md)、[spike-g0-6-report.md](./spike-g0-6-report.md) |
| D-2 | 迁移编号按里程碑顺序预分配；实际 MS4 先占用 `0005` | 迁移线性链为 `0001_ms1_schema` → `0002_ms2_report` → `0003_ms3_generation` → `0004_ms3_case_source_task` → `0005_ms4_prep` → `0006_ms5_prep`；MS5 迁移顺延为 `0006` | 仅编号顺延，无功能偏差；升级必须按 Alembic 链按序执行，旧记录中 T5-P0 的编号预期需按实际 head 解读 | `backend/migrations/versions/`；[changelog.md](./changelog.md) G4/T4-P0、G5/T5-P0 |
| D-3 | 架构 §4.2：Runner 由控制面通过 Docker Engine 每任务起临时容器（非 root、只读根、无宿主挂载/出网白名单）；A2：无 Docker 时只允许 demo SUT，真实环境被门禁阻断 | 默认 `[runner].allow_real_env=false`、`[sandbox].enabled=false`，日常执行走本地 Runner；沙箱为可选的每任务 Docker Runner，V8 接入验收测试记录 0 skipped；控制面 `docker/control.Dockerfile` + `compose.yaml` 仅新增打包，Docker Hub 不可达导致镜像/栈**未构建运行验证**，只通过 `docker compose config --quiet` | 隔离不是默认运行路径，真实业务环境执行保持关闭；compose/Dockerfile 不能当作已验证部署方式；Fake/Stub 模型仅用于测试与安装体检（`make setup` 11.7s、doctor 7/7 为本地 stub，不代表真实模型全链耗时） | [operations.md](./operations.md) §9/§11、[known-limitations.md](./known-limitations.md)、[release-notes-v0.1.0.md](./release-notes-v0.1.0.md) §4、`config.toml` |
| D-4 | PRD M2-4/M4-1：browser-use 探索与取证 Recorder、Agent Runner（隔离运行/本地 Chromium/CDP/模型路由/预算，Judge 仅信号）；架构 §4.1–4.2 双入口 Runner | 真实 browser-use 链路仅用于 `ExploreDemoPage` 与 `/api/explore-demo/*` 演示页，以及生成验收中的可选探索入口；**没有独立 `explore` 任务的编排/路由**，未接入完整任务队列；模型 Judge 非 Phase 0 验收范围 | M2-4、M4-1 为“部分”；browser-use 升级/运行范围有限，探索回流候选与独立任务在 Phase 1 排期；不得将演示页说成完整探索任务闭环 | [known-limitations.md](./known-limitations.md)、[browser-use-upgrade.md](./browser-use-upgrade.md)、[release-notes-v0.1.0.md](./release-notes-v0.1.0.md) §4、`backend/traceproof/api/`、`web/src/` |
| D-5 | 架构 §4.2 / Phase 0 目标：在真实业务应用与真实环境校准；PRD 验收指标“需在 Phase 0 用真实应用与数据校准” | 真实环境开关默认关闭（`allow_real_env=false`），沙箱默认关闭；G6 试点因外部真实应用/账号/域名未就绪，应用降级为 `demo-sut`、环境 `demo`；`demo-sut` 为本地 HTTP 被测系统 | Phase 0 的端到端结论（pilot 6 Run、V9 `EVAL-261227-004`）均基于 demo SUT，不能外推为真实业务系统覆盖；真实环境接入与缺陷注入专项顺延 Phase 1 | [pilot-g6-1.md](./pilot-g6-1.md)、[pilot-g6-2.md](./pilot-g6-2.md)、[known-limitations.md](./known-limitations.md)、`config.toml [runner]` |
| D-6 | PRD 评测/基准操作通常期望页面可操作 | 评测页 `/eval` **只读**；评测通过 CLI `traceproof eval` / `make eval` / API 触发，页面展示结果 | 需用户/脚本从命令行启动评测；降低误触与权限面，但不符合“页面全操作”的直觉，已在文档显著说明 | [known-limitations.md](./known-limitations.md)、`backend/traceproof/api/eval_routes.py`、`web/src/` |
| D-7 | PRD M2-19 / M2-1 / M3-2：AI 拆解产出可确认候选并带原文引用，候选质量是生成链关键 | 真实模型 `POST /api/generate/decompose` 实测 HTTP 200（约 26.09s）产出 3 候选，但缺 `steps`/`suggested_expected`/有效锚点（P1）；试点 J1/J2 使用的 Spec 不是真实模型候选，而是脚本按 PRD 锚点构造后走评审/编译/dry-run/入库；G3-8 黄金集标定采纳 5/14=35.7%（低于 60% 建议门槛） | 真实模型拆解链路存在但不可作为可入库候选质量证明；属 P1 遗留（owner：Backend/生成质量）；Phase 1 优化 prompt/schema/引用提取与真实候选采纳；不夸大试点生成为“真实模型自动产出” | [release-notes-v0.1.0.md](./release-notes-v0.1.0.md) §4、[pilot-g6-2.md](./pilot-g6-2.md)、[g3-8-golden-report.md](./g3-8-golden-report.md)、[prd-traceability.md](./prd-traceability.md) §3 |
| D-8 | 架构 §4.2 数据默认路径示意：`data/traceproof.db`、`data/evidence/...`、`cases-repo/` | 相对路径相对后端进程 cwd 解析；CLI 从 `backend/` 运行时默认实际位于 `backend/data/traceproof.db`、`backend/data/evidence/`、`examples/cases-repo/`（仓库内）；容器路径为挂载卷路径 | 备份/恢复与迁移脚本已处理；手工操作/外部脚本必须使用实际路径或显式 `--db`/`--evidence-root`/`--cases-repo`，否则会写错数据目录；升级说明已注明 | [release-notes-v0.1.0.md](./release-notes-v0.1.0.md) §5、[operations.md](./operations.md)、`config.toml`、`backend/traceproof/cli.py` |
| D-9 | 架构 §4.5：仅列 `docker/control.Dockerfile`（控制面+静态 SPA）与 `docker/runner.Dockerfile`；未规划 compose 运维栈 | G6-3 新增 `docker/compose.yaml`、`scripts/backup.py`/`restore.py`/`package.py` 及跨平台包装脚本，`docker/control.Dockerfile` 未实际构建（见 D-3） | 属运维打包增强，不改变运行架构；本机脚本路径已验证记录，Docker 路径未验证；Linux/macOS bash 脚本未实跑属已知缺口 | [operations.md](./operations.md) §2/§7/§8/§9/§11、[known-limitations.md](./known-limitations.md) |

## 未验证缺口（不计为已实现）

- **冷启动新机验证**：G6-3 只在干净临时副本（热缓存）验证安装 11.7s、启动 6.93s、评测 3.57s；未在全新裸机/无缓存环境完整计时（已接受偏差：G6 第 3 项与 DoD §2.3 第 6 条保持未勾选，Phase 1 M1 复验）。
- **真实应用/真实环境链路与缺陷注入试点**：未做；检出率/误报率证据仅来自 `seed-demo` 基准。
- **Docker 构建/运行**：控制面镜像与 compose 栈未构建验证（Docker Hub 不可达）；Runner 沙箱测试与真实容器运行不是同一证据层级。
- **Linux/macOS 运行脚本**：`scripts/*.sh` 已提供但未实跑；Windows `.ps1` 与 PowerShell 路径有记录。
- **人工耗时与覆盖率指标**：PRD §8 多项无正式统计，逐项见 [prd-traceability.md](./prd-traceability.md) §3。
- **发布版本与 tag**：发布版本号已同步为 `0.1.0`（后端包/`/api/health`、Web 包/显示、打包清单与测试）；旧虚拟环境未重新 `uv sync` 时安装元数据可能仍显示 `0.0.1`。`v0.1.0` 已由 Integrator 创建为本地带偏差发布 tag（demo/本地单用户范围；未验证项仍保持未验证）。

## 与计划文档的关系

- 本文件只记录“架构/PRD 基线 ↔ 实际实现”的偏差与依据，不修改 `docs/project-execution-plan.md`、`docs/multi-agent-execution-plan.md` 或 T6-5 复盘文件；门禁最终关闭口径以 Integrator 的 `docs/project-execution-plan.md` 为准。
