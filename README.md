# TraceProof

自用、本地优先的 UI 测试用例生成与管控工具（Playwright Python + browser-use）。

当前仓库处于 **Phase 0 发布完成态（`v0.1.0`，带偏差发布，demo/本地单用户范围）**：MS0–MS6 的实现与 G0–G6 主要能力已落地，最终发布 tag 为本地 `v0.1.0`（最终提交见 `git describe --tags`）。发布版本号已同步为 `0.1.0`（`backend/pyproject.toml`、`traceproof/__init__.py`、`web/package.json`、打包清单与侧栏/健康显示），旧虚拟环境执行 `uv sync --frozen --directory backend` 后元数据同步刷新。真实新机 30 分钟冷启动未实测、Docker 控制面镜像构建未验证等偏差见已知限制；完整门禁证据与偏差记录见 [release-notes-v0.1.0.md](./docs/release-notes-v0.1.0.md) 与 [project-execution-plan.md](./docs/project-execution-plan.md)。Phase 1 遗留与排期见 [retrospective-v0.1.md](./docs/retrospective-v0.1.md)。

安全边界：单用户、仅绑定 `127.0.0.1`、无认证/RBAC/多租户；真实环境开关与 Docker 沙箱默认关闭，Phase 0 默认只对内置 demo SUT 执行。

## 文档索引

| 文档 | 用途 |
|---|---|
| [project-execution-plan.md](./docs/project-execution-plan.md) | 执行计划（v2.0）、DoD 与 MS0–MS6 门禁验收基准（由 Integrator 维护） |
| [multi-agent-execution-plan.md](./docs/multi-agent-execution-plan.md) | 多智能体并行开发计划、lane 分工与执行记录（由 Integrator 维护） |
| [release-notes-v0.1.0.md](./docs/release-notes-v0.1.0.md) | v0.1.0 版本内容、关键能力、门禁证据、已知边界与升级注意 |
| [changelog.md](./docs/changelog.md) | G0–G6 里程碑变更记录 |
| [prd-traceability.md](./docs/prd-traceability.md) | PRD / 功能基线章节与验收项 → 实现/测试/证据/报告/试点追踪 |
| [architecture-deviations.md](./docs/architecture-deviations.md) | 实现相对架构 v0.3 / PRD 的偏差、依据与影响 |
| [orchestration-decisions.md](./docs/orchestration-decisions.md) | MS3–MS6 多智能体 lane 分工、路由继承、review/修复取舍与遗留 |
| [retrospective-v0.1.md](./docs/retrospective-v0.1.md) | T6-5 复盘（指标 vs 门槛、遗留与 Phase 1 建议；T6-5 维护） |
| [operations.md](./docs/operations.md) | 安装、启动、升级、备份恢复、打包、Docker 与故障排查 |
| [known-limitations.md](./docs/known-limitations.md) | 已知限制、验证边界与缓解方式 |
| [pilot-g6-1.md](./docs/pilot-g6-1.md) / [pilot-g6-2.md](./docs/pilot-g6-2.md) | G6-1 试点接入 / G6-2 两旅程连续 3 次一致性运行与指标记账 |
| [g3-8-golden-report.md](./docs/g3-8-golden-report.md) / [g5-3-benchmark-report.md](./docs/g5-3-benchmark-report.md) | 黄金集标定报告 / 种子缺陷基准（V9）报告 |
| [ms3-api-contract.md](./docs/ms3-api-contract.md)、[ms4-api-contract.md](./docs/ms4-api-contract.md)、[ms5-api-contract.md](./docs/ms5-api-contract.md) | MS3 / MS4 / MS5 API 与 CLI 契约 |
| [browser-use-upgrade.md](./docs/browser-use-upgrade.md) | browser-use / Playwright 版本锁定与升级流程 |
| [ui-test-platform-feature-map.md](./docs/ui-test-platform-feature-map.md) | 产品功能基线（PRD-lite v0.6） |
| [architecture-optimization-v0.3.md](./docs/architecture-optimization-v0.3.md) | 架构基线 v0.3 |
| [task-orchestration-plan.md](./docs/task-orchestration-plan.md) | 任务类型 / 状态机 / 阶段编排设计 |
| [generation-flows-by-source.md](./docs/generation-flows-by-source.md)、[test-scenario-sources.md](./docs/test-scenario-sources.md) | 生成入口与测试场景来源说明 |
| [spike-g0-6-report.md](./docs/spike-g0-6-report.md)、[prototype-pm-review-v0.7.md](./docs/prototype-pm-review-v0.7.md) | G0-6 技术 spike 结论、原型评审 |
| [project-workbench.html](./docs/project-workbench.html) | 执行看板（G0-0） |

## 环境要求

- Python 3.12（由 `uv` 管理，见 `backend/.python-version`）
- [uv](https://docs.astral.sh/uv/) ≥ 0.11
- Node 22 + pnpm 9（仅构建/开发前端；运行期不需要 Node，`docker/control.Dockerfile` 固定 `node:22-slim`）
- Playwright Chromium（浏览器回归与 browser-use 探索；`scripts/setup.py` 会尝试安装）
- Docker（可选）：仅 `docker compose` 栈与 Runner 沙箱使用；默认开关关闭，demo/eval 不依赖 Docker
- GNU make（可选；所有操作都可直接调用 `uv run ...` / 脚本，下文同时给等价入口）

## 安装与启动

### 1. 一键安装（推荐）

从仓库根执行（不依赖 `make`；脚本入口等价）：

```powershell
# Windows PowerShell
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

```bash
# Linux / macOS（bash 包装脚本本机未实跑，见 known-limitations）
chmod +x scripts/*.sh
./scripts/install.sh
```

或直接执行 Python 安装器 / Makefile 包装：

```bash
make setup
# 等价：uv run --directory backend python ../scripts/setup.py
```

安装器依次执行：`uv sync --frozen --directory backend` → `pnpm --dir web install --frozen-lockfile` → `pnpm --dir web build` → `playwright install chromium`（失败只告警）→ `traceproof doctor`（有 FAIL 退出码 1）。可选参数：`--skip-backend`、`--skip-web`、`--skip-browser`、`--skip-doctor`、`--doctor-best-effort`、`--repo PATH`。

只同步后端依赖（默认组）+ 安装前端依赖（不构建 `web/dist`、不跑 doctor）可用：

```bash
make install   # uv sync --directory backend + pnpm --dir web install --frozen-lockfile
```

### 2. 启动

```bash
make start             # 控制面 127.0.0.1:8765 + 内置 demo SUT 127.0.0.1:8790
make dev               # 控制进程 8765 + Vite dev server 127.0.0.1:5173
make demo-sut          # 单独启动 demo SUT 127.0.0.1:8790（8 个缺陷开关）
```

- `make start` 等价于 `uv run --directory backend python ../scripts/start_local.py`，包装脚本为 `scripts/start.ps1`（Windows）与 `scripts/start.sh`（Linux/macOS）。
- `start_local.py` 常用选项：`--host`、`--port`、`--demo-port`、`--no-demo`、`--config`、`--demo-base-url`、`--db`、`--evidence-root`、`--cases-repo`、`--docker`。Make 可透传参数：`make start ARGS="--port 18765 --demo-port 18790 --db <临时DB>"`；`ARGS=--no-demo` 只启动控制面；`ARGS=--docker` 改走 `docker compose`（compose 镜像未在本环境构建验证，见下文）。
- 浏览器打开 <http://127.0.0.1:8765>（构建后的单进程托管 `web/dist`，hash 路由如 `#/overview`）或开发期 <http://127.0.0.1:5173>。
- 健康检查：`curl http://127.0.0.1:8765/api/health` → `{"status":"ok","service":"traceproof","version":"0.1.0"}`。
- 停止：前台 `Ctrl+C`（`start_local.py` 会清理 demo SUT 子进程）；Docker 栈用 `docker compose -f docker/compose.yaml down`（保留卷；`down -v` 会删数据卷）。

### 3. 试点项目初始化（G6-1 / G6-2）

控制进程运行时：

```bash
make pilot-setup
# 等价：uv run --directory backend python ../examples/pilot/setup_pilot.py [--api-base URL] [--base-url URL] [--prd PATH] [--environment-id ID]
```

脚本幂等创建/复用试点项目、应用、环境、健康检查、凭据与 PRD 来源（当前试点应用为 `demo-sut`、环境 `demo`，详见 [pilot-g6-1.md](./docs/pilot-g6-1.md)）。注意：`pilot setup` 是上述脚本 / `make pilot-setup`，**不是** `traceproof pilot` 子命令；两旅程复跑脚本为 `examples/pilot/pilot_journeys.py`（见 [pilot-g6-2.md](./docs/pilot-g6-2.md)）。

## Web 页面（8 路由）

Vite + React 19 + TS 静态 SPA；`pnpm --dir web build` 产物由控制进程单进程托管。路由为轻量 hash 路由（空/非法回退 `#/overview`）。

| 路由 | 页面 | 当前能力 |
|---|---|---|
| `#/overview` | 项目总览 | 控制进程健康检查、总览与工作台入口 |
| `#/workbench` | 生成工作台 | PRD 锚点 → AI 拆解候选 → Spec 草案评审 → 编译 / dry-run / 入库 |
| `#/library` | 用例库 | 用例版本、断言库、定位器、测试集管理 |
| `#/exec` | 执行中心 | 回归任务/Run 触发与查看、SSE 事件流 |
| `#/explore` | UI 自动化 | 真实模型经 browser-use 驱动 demo SUT 的演示页（可选/手动演示；独立 explore 任务仍未接入） |
| `#/report` | 报告与证据 | 单 Run / 多 Run 报告、断言 expected/actual、证据包与人工确认 |
| `#/sources` | 数据源 | 项目 / 应用 / 环境、凭据、PRD 来源等项目数据 |
| `#/eval` | 评测与设置 | 评测结果与模型信息展示；**页面只读**，通过 API / CLI 触发评测（`POST /api/evals` 或 `traceproof eval`） |

前端检查与构建：

```bash
pnpm --dir web typecheck
pnpm --dir web build
```

## CLI 入口

全局选项（写在子命令前）：`--config PATH`（或 `TRACEPROOF_CONFIG`）、`--trace-id ID`（或 `TRACEPROOF_TRACE_ID`）、`--log-level LEVEL`。业务结果走 stdout，结构化 JSON 日志走 stderr。

```bash
uv run --directory backend traceproof --help
uv run --directory backend traceproof doctor [--json]                 # 7 项环境自检；有 FAIL 退出码 1
uv run --directory backend traceproof start --port 8765               # 单控制进程（仅回环监听）
uv run --directory backend traceproof db upgrade                      # 迁移到 Alembic head（0006_ms5_prep）

# 任务与生成 / 回归
uv run --directory backend traceproof task create --type generate --env demo \
  --project traceproof --entry prd --file ../examples/prd/settlement.md
uv run --directory backend traceproof task create --type regression --env demo --start
uv run --directory backend traceproof task get <TASK_ID> [--json]
uv run --directory backend traceproof task start <TASK_ID>
uv run --directory backend traceproof task cancel <TASK_ID> [--reason TEXT]
uv run --directory backend traceproof run --set <set> --env demo --start [--json]

# 评测（G5-3 种子缺陷基准，确定性 HTTP，不调用模型、cost=0）
uv run --directory backend traceproof eval --benchmark seed-demo --start [--repeat 2] [--json]

# 证据与审计
uv run --directory backend traceproof evidence verify [--root PATH] [--db PATH] [--json]
uv run --directory backend traceproof evidence gc [--dry-run] [--root PATH] [--db PATH]
uv run --directory backend traceproof evidence cleanup [--dry-run]   # 与 evidence gc 等价
uv run --directory backend traceproof audit verify [--db PATH] [--json]

# 报告与人工判定（只追加，不修改历史判定）
uv run --directory backend traceproof report get <TASK_ID> [--run RUN_ID] [--json]
uv run --directory backend traceproof verdict confirm|reject|override ...

# 契约
uv run --directory backend traceproof contracts export --check
uv run --directory backend traceproof contracts list
```

- `task create` 默认不自动执行：`generate` 停在 `waiting_human`，`regression`/`eval` 为 `pending_execution`；`--start` 才会启动（`generate` 仍需人工确认）。
- 模型密钥**不写入** `config.toml`；见下文「配置」。
- `task ...` / `run` / `eval` / `audit verify` / `evidence ...` / `report get` 均支持 `--db PATH`（默认取配置 `storage.db_path`）。
- 更完整的 API/CLI 参数见对应 `--help` 与 MS3/MS4/MS5 API 契约文档。

## 配置（`config.toml` + 环境变量）

根目录 [`config.toml`](./config.toml) 保存默认值。查找顺序：显式路径 → `TRACEPROOF_CONFIG` → `./config.toml` → 仓库根 `config.toml` → 代码默认值。环境变量覆盖使用 `TRACEPROOF_<SECTION>__<FIELD>`（如 `TRACEPROOF_SERVER__PORT=9000`），快捷别名 `TRACEPROOF_PORT` / `TRACEPROOF_HOST` 优先；**未知键会直接报错**（退出码 2）。相对路径按后端进程 cwd 解析；通过 `uv run --directory backend` 启动时，数据默认位于 `backend/data/`。

### `[model]`（已配置真实网关；密钥走环境变量/keyring）

当前默认：`provider = "openai_compatible"`、`base_url = "https://tokens.store/v1"`、`model = "deepseek-v4.1-flash-1214"`、`api_key_env = "AI_DASHSCOPE_API_KEY"`。

- 密钥通过环境变量提供，变量名以 `[model].api_key_env` 为准（当前为 `AI_DASHSCOPE_API_KEY`；**不是**旧 README 写的 `TRACEPROOF_MODEL_API_KEY`，旧写法已同步修正）。也可用 OS keyring（`[secrets] provider="keyring"`、service `traceproof`、key `model.default.api_key`）；容器/无桌面会话无 keyring，只能用环境变量。
- 真实模型调用已冒烟验证（T6-3）：`POST /api/generate/decompose` 返回 HTTP 200（约 26.09s）并生成 3 个候选；但候选缺少 `steps`/`suggested_expected`/有效锚点、质量不足，未用于试点入库，登记为 **P1**（见 [release-notes-v0.1.0.md](./docs/release-notes-v0.1.0.md) 与 [pilot-g6-2.md](./docs/pilot-g6-2.md)）。真实模型链路的黄金集标定另见 [g3-8-golden-report.md](./docs/g3-8-golden-report.md)。
- `[budget] task_usd = 1.0`、`day_usd = 10.0`；触顶返回 `blocked/budget_exceeded`，不重试。

### `[runner]` 与 `[sandbox]`（默认仅 demo SUT；沙箱默认关闭）

- `[runner]`：`parallel = 2`、`case_timeout_s = 120`、`max_retries = 1`（仅瞬时错误重试，断言失败不重试）、`allow_real_env = false`、`demo_base_url = "http://127.0.0.1:8790"`。Phase 0 默认唯一允许目标为 demo SUT；开启真实环境需先通过 V8 沙箱门禁并启用 Runner 沙箱。
- `[sandbox]`：`enabled = false`（默认关闭）；启用后生产回归经每任务 Docker 容器执行，`image = "traceproof-runner:local"`、只读根文件系统、tmpfs、CPU/内存/超时限制、出网白名单 `demo-sut`。`make test-v8` 校验 V8 测试且要求 **0 skipped**。Runner 镜像与版本锁定见 [browser-use-upgrade.md](./docs/browser-use-upgrade.md)。

### `[evidence]`（保留策略与清理）

`root = "data/evidence"`（相对 cwd 即 `backend/data/evidence/`）、`body_max_kb = 256`、`full_retention_days = 30`、`summary_retention_days = 180`、`hash_retention_days = 0`（长期保留）、`record_video = false`。

- `evidence verify`：重算全部证据包 manifest 哈希与每个 blob 的 sha256/size。
- `evidence gc` / `evidence cleanup`：按分层保留策略清理过期且未被引用的 blob；manifest 与被引用的 blob 永不删除；`--dry-run` 只列出不删除。
- 备份默认包含 DB、证据目录、cases-repo 与根 `config.toml`；详见 [operations.md](./docs/operations.md)。

### 其它配置键

`[server]`（`127.0.0.1:8765`）、`[worker]`（`concurrency=1`）、`[dry_run]`（`attempts=2`）、`[secrets]`、`[storage]`（`db_path="data/traceproof.db"`，即 `backend/data/traceproof.db`）、`[budget]`。逐键默认值与约束见 `config.toml` 与 [operations.md](./docs/operations.md) §5。

## 运维、备份恢复与打包

完整步骤、演练结果与故障排查见 [operations.md](./docs/operations.md)。最快入口（Makefile 目标已由 Integrator 在 `720de3c` 实际加入并核对）：

| 操作 | Make 入口 | 直接脚本 / 说明 |
|---|---|---|
| 一键安装 | `make setup` | `scripts/setup.py`（或 `install.ps1` / `install.sh`） |
| 启动 | `make start` | `scripts/start_local.py`；`ARGS=--no-demo` 等透传 |
| 备份 | `make backup [BACKUP_OUT=...]` | `uv run --directory backend python ../scripts/backup.py --out <tar.gz>`；默认 `backups/traceproof-backup-<UTC>.tar.gz` |
| 恢复 | `make restore ARCHIVE=<tar.gz> [DEST=<dir>] [FORCE=1]` | `scripts/restore.py --archive ... [--dest ...] [--force]`；`ARCHIVE` 必填 |
| 打包 | `make package [OUT=...]` | `scripts/package.py`；默认 `release/traceproof-<commit>.zip`（+ `.sha256`）；支持 `OUT` 与 `--skip-build` |
| 环境自检 | `uv run --directory backend traceproof doctor` | 7 项：python / uv / sqlite / build_chain / playwright / docker / model |
| 运维包装脚本 | — | `scripts/backup.ps1|sh`、`restore.ps1|sh`、`install.ps1|sh`、`start.ps1|sh` |

备份恢复要点：

- 备份 tar.gz 含 SQLite 在线快照、证据、cases-repo（含 `.git`）、`config.toml`、`manifest.json`；**不加密、不签名**，SQLite 与文件目录不是跨组件原子快照，严格一致性请先停写/停服务。备份文件含明文配置与数据，须限制权限。
- 恢复先校验白名单、manifest 大小/SHA-256 与 SQLite `integrity_check`，再落到目标目录；目标非空且无 `--force` 退出码 3，归档损坏退出码 4；`--force` 在校验通过后才清空目标。恢复后务必用显式 `--config/--db/--evidence-root/--cases-repo` 与隔离端口启动（见 [operations.md](./docs/operations.md) §7）。
- 打包为确定性 zip（固定时间戳 0644、路径排序、`PACKAGE-MANIFEST.json` 与 `<zip>.sha256`）；实测两次打包 397 文件且 SHA-256 一致（该数字为当时快照，本次文档更新后会变化，以实际重新执行输出为准）。
- 已验证边界（2026-12-27，干净临时副本）：热缓存安装 11.7s + `doctor` 7/7（本地模型 stub，非真实密钥）；启动到健康 6.93s，评测 3.57s，总 10.59s；备份/恢复/坏归档/`--force` 安全性演练通过。**非**真实裸机冷缓存验证；**Linux/macOS bash 脚本未在真实发行版实跑**；**Docker 控制面镜像未构建**（registry 不可达，仅 `docker compose config --quiet` 通过），详见 [known-limitations.md](./docs/known-limitations.md) 与 [operations.md](./docs/operations.md) §9、§11。

## 测试与质量门

```bash
make check        # 后端 ruff check + ruff format --check + unit/contract/golden + 契约新鲜度；前端 typecheck + build
make test         # 后端 unit / contract / golden
make test-int     # 后端集成测试（runner 组；需 Chromium）
make test-v8      # V8 沙箱测试（Docker；要求 0 skipped）
make contracts    # 重新导出 schemas/ 并校验
make bench        # traceproof eval --benchmark seed-demo --start（等价 G5-3 基准）
make eval-golden  # 用已有黄金集生成结果计算指标（不调用模型）
make golden-calibrate  # 真实模型拆解黄金集并评测（需配置模型密钥/网关）
make e2e          # 对运行中的实例做 Playwright 冒烟（scripts/e2e_smoke.py；需试点数据）
make clean        # 清理构建与缓存（保留 data/）
```

> `make e2e` 已接线到 `scripts/e2e_smoke.py`（需控制进程运行且已有试点任务/证据与 Verdict；脚本只读业务数据，不提交人工确认）。本次 T6-4 未运行该冒烟，不计为已验证门禁证据；MS6 最终验收以 [project-execution-plan.md](./docs/project-execution-plan.md) 门禁、[pilot-g6-2.md](./docs/pilot-g6-2.md) 与 T6-6 记录为准。

### 已记录的关键门禁证据（2026-12-27）

- **G6-2 试点（两旅程 × 连续 3 轮）**：J1 `TC-PILOT-J1-01@v3`、J2 `TC-PILOT-J2-01@v1`；`RUN-261227-002`~`007` 共 6 次全 `pass`、**3/3 matched**、证据完整度 **1.0**（每包 5 项必备证据、`missing_required=[]`）；6 个 Verdict `VRD-261227-002`~`007` 均已确认、6 个人工待办 `HT-261227-002`~`007` 已解析、6 个任务 `succeeded`；`audit verify` 事件链 **213** 条、审计链 **96** 条 OK；V9 基准 `EVAL-261227-004`：`detection=1.0`（16/16）、`false_positive=0.0`（0/26）、`evidence=1.0`（42/42）、`repeat_consistency=1.0`、`cost=0.0 USD`。详见 [pilot-g6-2.md](./docs/pilot-g6-2.md)。
- **G6-3 打包与运维**：见上文与 [operations.md](./docs/operations.md)。
- **MS5 门禁**：记录于 [project-execution-plan.md](./docs/project-execution-plan.md) §5（定向 180 passed；全量 unit+contract+golden 1259 passed；integration 148 passed；V8/V9 等门禁逐项勾选）。本次 T6-4 只做文档与 CLI 帮助核对，未重跑全量测试。

## 已知边界摘要（完整列表见 [known-limitations.md](./docs/known-limitations.md)）

- 单用户、仅回环、无认证/RBAC/多租户；SQLite 单机单写；cases-repo 是本地 Git 目录、无远端同步；无内置服务守护与日志轮转。
- 真实环境开关 `runner.allow_real_env=false`、沙箱 `sandbox.enabled=false` 默认关闭；Phase 0 只对 demo SUT 运行；真实业务应用接入、账号/域名验证与试点缺陷注入顺延 Phase 1。
- browser-use 真实模型链路只用于演示页及可选的生成探索验收；**没有**独立 explore 任务路由；评测页只读。
- 真实模型拆解候选质量不足（P1）；Docker 控制面镜像/compose 栈未构建运行验证（P1）；`GET /api/runs/{id}` 的 summary 缺 run 级 verdict/verdicts（P2）；试点两旅程为正路径验收，检出率/误报率引用 V9 基准。
- Linux/macOS 包装脚本未实跑；新机 30 分钟目标基于热缓存干净副本，非真实冷启动新机。
- 发布与收口：`v0.1.0` 为本地带偏差发布 tag（demo/本地单用户，G6 第 1/3 项保留未勾选）；T6-6 最终门禁已在最终 HEAD 复验（1259 unit/contract/golden、148 integration、84 V8、13 contracts、E2E PASS、audit 213/96 OK）；T6-5 复盘见 [retrospective-v0.1.md](./docs/retrospective-v0.1.md)，剩余 P1/P2 与 Phase 1 路线见其 §5/§6。

## 目录结构（当前实现）

```text
TraceProof/
├─ docs/                   计划 / 基线 / 契约 / 试点 / 发布 / 运维 / 限制 / 复盘（T6-5）
├─ examples/
│  ├─ benchmark/           种子缺陷基准数据（seed-demo，8 缺陷 + 5 回归）
│  ├─ cases/               手写/样例用例
│  ├─ cases-repo/          编译产物 Git 仓库（本地，无远端）
│  ├─ contracts/           契约 v0 样例 JSON
│  ├─ demo-sut/            demo SUT（结算应用，8 缺陷注入开关）
│  ├─ golden/              黄金集数据
│  ├─ ms4/                 MS4 用例/断言/集合/清单等样例
│  ├─ pilot/               setup_pilot.py / pilot_journeys.py（G6-1/G6-2）
│  ├─ prd/settlement.md    PRD-142 示例（AC-1~AC-4，含行号锚点）
│  └─ spikes/              G0-6 技术 spike 样例/入口
├─ schemas/                契约 v0 JSON Schema（make contracts 生成）
├─ config.toml             默认配置（可被环境覆盖）
├─ backend/
│  ├─ alembic.ini
│  ├─ migrations/versions/ 0001_ms1_schema … 0006_ms5_prep（线性迁移）
│  ├─ traceproof/
│  │  ├─ cli.py / config.py / logging.py / doctor.py / reporting.py
│  │  ├─ api/              FastAPI 路由（tasks / project / generate / assets / runs / evals / explore-demo 等）
│  │  ├─ core/             契约、状态机、事件/审计、密钥、错误
│  │  ├─ db/               SQLite / ORM / Alembic 入口
│  │  ├─ orchestrator/     阶段模板、内嵌 worker、存储
│  │  ├─ generation/       PRD 锚点、拆解、Spec 评审、编译器、黄金集
│  │  ├─ assets/           用例版本、断言库、定位器、集合、清单、基线
│  │  ├─ runners/          Playwright Runner / browser-use Adapter / 沙箱
│  │  ├─ evidence/         network capture、Evidence Pack、断言、Verdict
│  │  ├─ evaluation/       种子缺陷基准与指标
│  │  ├─ gateway/          模型网关客户端与密钥适配
│  │  └─ spikes/           G0-6 原型（browser_env / s1 / s2 / s4）
│  └─ tests/               unit / contract / integration / golden
├─ web/                    Vite + React 19 + TS 静态 SPA（8 页面路由）
├─ docker/                 control.Dockerfile、runner.Dockerfile、compose.yaml、runner.digest
├─ scripts/                setup / dev / start_local / backup / restore / package / e2e_smoke（.py + .ps1/.sh）
└─ Makefile                安装、开发、启动、备份恢复、打包、检查、测试、契约、基准入口
```

## 默认约定

| 项 | 默认值 |
|---|---|
| 控制进程 | `127.0.0.1:8765`（`[server]` / `TRACEPROOF_HOST|PORT`；`--port` 覆盖） |
| Web dev server | `127.0.0.1:5173`（`pnpm --dir web dev`，`/api` 代理控制进程） |
| demo SUT | `127.0.0.1:8790`（8 个缺陷开关默认全关） |
| 模型 | `openai_compatible` · `https://tokens.store/v1` · `deepseek-v4.1-flash-1214` · 密钥变量 `AI_DASHSCOPE_API_KEY` |
| 预算 | `task_usd=1.0` / `day_usd=10.0`，触顶 `blocked/budget_exceeded` 不重试 |
| Runner | `parallel=2`、`case_timeout_s=120`、`max_retries=1`、`allow_real_env=false`、`demo_base_url=http://127.0.0.1:8790` |
| 沙箱 | `enabled=false`；启用时只读根 + tmpfs + CPU/内存/超时 + 出网白名单 `demo-sut` |
| 证据 | root `data/evidence`（相对 cwd）；全量 30 天 / 摘要 180 天 / 哈希长期；默认不录 video；body 上限 256KB |
| 存储 | `[storage] db_path="data/traceproof.db"`（`uv run --directory backend` 下即 `backend/data/traceproof.db`） |
| Worker | 内嵌控制进程；`concurrency=1`；租约默认 30s；阶段最大尝试 3 次 |
| Python / 依赖 | Python 3.12；browser-use 0.11.1 / Playwright 1.56.0 精确 pin（`uv.lock`、runner 分组） |

## 许可与状态

内部自用工具；当前无公开发布包或 wheel，仅提供仓库 zip 打包（见运维手册）。Phase 0 之外的入口（独立 explore、diagnose、reconcile、多租户/云端/CI 深度集成等）与遗留 P1/P2 见 [architecture-deviations.md](./docs/architecture-deviations.md) 与 [known-limitations.md](./docs/known-limitations.md)。
