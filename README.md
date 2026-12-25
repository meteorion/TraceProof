# TraceProof

自用、本地优先的 UI 测试用例生成与管控工具（Playwright Python + browser-use）。当前进度：**Phase 0 / G0-1 骨架 + G0-2 CLI / 配置 / 日志 / `doctor` + G0-3 Web 壳（7 页路由）+ G0-4 契约 v0（Pydantic v2 + JSON Schema 导出）**。

- 计划与验收：[docs/project-execution-plan.md](./docs/project-execution-plan.md)（v2.0）
- 执行看板：[docs/project-workbench.html](./docs/project-workbench.html)
- 功能基线：[docs/ui-test-platform-feature-map.md](./docs/ui-test-platform-feature-map.md)（v0.6）
- 架构基线：[docs/architecture-optimization-v0.3.md](./docs/architecture-optimization-v0.3.md)

## 环境要求

- Python 3.12（由 `uv` 管理，见 `backend/.python-version`）
- [uv](https://docs.astral.sh/uv/) ≥ 0.11
- Node 22 + pnpm 9（仅构建期；运行期不需要 Node，ADR-17 / ADR-18）
- GNU make（Windows 可在 Git Bash / MSYS2 或包管理器安装；没有 make 时可直接执行 Makefile 中的命令）

## 快速开始

```bash
make install   # uv sync（backend）+ pnpm install（web）
make dev       # 控制进程 127.0.0.1:8765 + Web dev server 127.0.0.1:5173（/api 代理到 8765）
make check     # 后端 ruff + 单元 / 契约测试 + 契约 Schema 校验；前端 tsc --noEmit + vite build
make test-int  # 后端集成测试（应用装配 / 健康检查 / CLI start / doctor）
make contracts # 重新导出契约 v0 JSON Schema 到 schemas/ 并校验（G0-4）
```

打开 <http://127.0.0.1:5173>（或构建后单进程 <http://127.0.0.1:8765>）进入 Web 壳：默认落在 `#/overview` 项目总览，侧栏可切换 7 个页面；`curl http://127.0.0.1:8765/api/health` 返回：

```json
{"status":"ok","service":"traceproof","version":"0.0.1"}
```

## Web 壳（G0-3）

Vite + React 19 + TS 静态 SPA；`pnpm --dir web build` 产物（`web/dist`）由控制进程单进程托管（ADR-18）。

| 路由 | 页面 | 占位目标里程碑 |
|---|---|---|
| `#/overview` | 项目总览（唯一有真实数据的页：控制进程健康检查 + 页面地图 + 壳能力自检） | G0-3 |
| `#/workbench` | 生成工作台 | G3-7 |
| `#/library` | 用例库（测试集 / 用例 / 断言 / 定位器） | G4-6 |
| `#/exec` | 执行中心（含 SSE 连接探针） | G4-6 |
| `#/report` | 报告与证据 | G2-4 |
| `#/sources` | 数据源（项目 / 环境 / 密钥 / 脱敏白名单） | G3-2 |
| `#/eval` | 评测与设置 | G5-4 |

- **路由**：轻量 hash 路由（无额外依赖），空 hash / 非法路由回退 `#/overview`，标题随页面切换为 `<页面> · TraceProof`。
- **API client**（`web/src/api/client.ts`）：`api.get/post/put/patch/del`，`/api` 前缀、查询串拼接、`timeoutMs` 超时、`AbortSignal` 取消、`Idempotency-Key`；错误统一为 `ApiError { kind, status, code, message, traceId, details }`（兼容 G0-4 统一错误信封 `{error:{code,message}}` 与 FastAPI 默认 `{detail}`）。
- **SSE hook**（`web/src/api/sse.ts`）：`useEventStream({ taskId, runId, enabled })`，监听执行计划 §6.4 的 18 个核心事件，保留最近 N 条，断线指数退避重连（默认 3 次，`onopen` 后归零）；执行中心占位页有探针可手动连接验证。
- **错误 toast**（`web/src/components/Toast.tsx`）：`useToast().toast(kind, message)`，`ok / warn / err / info` 四类，自动消失（4–7s）且可手动关闭；控制进程不可达 / 恢复时由健康检查自动触发。
- **主题与密度**（`web/src/hooks/useAppearance.ts`）：沿用 `docs/prototype/index.html` 的 CSS 变量；`<html data-theme="light|dark">` 与 `<html data-density="comfortable|dense">`，存储键 `traceproof.theme` / `traceproof.density`，`index.html` 内联脚本首屏前恢复避免闪烁。
- **健康检查**：`useHealth()` 启动即查 `GET /api/health` 并每 15s 轮询（页面可见时），顶栏胶囊显示控制进程状态并可点击重查。
- **验收钩子**：`window.__tpShell`（`routes / navigate / currentRoute / toast / refreshHealth / request / errorMessage`），仅用于浏览器自动化验证与控制台调试。

```bash
pnpm --dir web typecheck   # tsc --noEmit
pnpm --dir web build       # 产物 → web/dist（由 traceproof start 托管）
```

## CLI（G0-2）

```bash
uv run --directory backend traceproof --help
uv run --directory backend traceproof start [--port 8765]     # 启动单控制进程（仅绑定 127.0.0.1）
uv run --directory backend traceproof doctor [--json]         # 7 项环境自检；有 FAIL 时退出码 1
```

全局选项（写在子命令前）：`--config PATH`（或 `TRACEPROOF_CONFIG`）、`--trace-id ID`（或 `TRACEPROOF_TRACE_ID`）、`--log-level LEVEL`。

- **业务结果走 stdout，结构化 JSON 日志走 stderr**，每条日志带 `trace_id`、`ts`、`level`、`logger`、`event`（可附 `task_id` / `run_id`）。
- 骨架命令已固定参数契约但尚未实现（退出码 2，并提示归属里程碑）：
  `task create --type generate --entry prd --project demo --env demo --file <path>`、`task get <id>`、`task start <id>`、`task cancel <id>`、
  `run --set <set> --env <env> --start`、`eval --benchmark <name> --start`、`audit verify`。
  （`task` / `audit verify` 在 MS1 接入；`run` 在 MS4；`eval` 在 MS5。）

### `doctor` 检查项

| 检查 | 内容 | 不通过时的修复方向 |
|---|---|---|
| `python` | 3.12 基线 | `uv python install 3.12` 并用 `uv run` / `make` 启动 |
| `uv` | 存在且可执行 | 安装 uv 并重开终端 |
| `sqlite` | ≥ 3.35 且 WAL 可用（临时文件实测） | 升级 Python / uv |
| `build_chain` | node / pnpm 可用、`web/dist` 已构建（缺 dist 为 WARN） | `corepack enable`；`pnpm --dir web build` |
| `playwright` | Playwright Python 包 + Chromium 浏览器 | 在 G0-6 S1 锁定精确版本后 `uv add playwright` 并 `playwright install chromium` |
| `docker` | Docker Engine 可达 | 启动 Docker Desktop；未装 Docker 时只允许 demo SUT，`runner.allow_real_env` 保持 false |
| `model` | `[model]` 已配置、非本地需 API Key、`GET {base_url}/models` 可达 | 配置 `config.toml` 的 `[model]` 与 `TRACEPROOF_MODEL_API_KEY`；密钥不进配置文件 |

> 在尚未完成 G0-6 S1、未启动 Docker Desktop、未配置模型时，`doctor` 会如实报 FAIL 并给出修复步骤（退出码 1）；G0 门禁要求三项都补齐后全绿。

## 契约 v0（G0-4）

`backend/traceproof/core/contracts/` 用 Pydantic v2（`extra="forbid"`、`frozen=True`、UTC 时间、sha256）定义领域契约，
并导出 JSON Schema（Draft 2020-12）到仓库根 [`schemas/`](./schemas)；样例文件在 [`examples/contracts/`](./examples/contracts)。

| 契约类型 | 模型 | 关键约束（契约层强制） |
|---|---|---|
| `case-spec` | `CaseSpec` | draft 允许空断言；`reviewed / active / deprecated` 必须 ≥1 条断言且 expected 全非空；expected 只能来自 `l1_source`（带 citation）或 `human_confirmed`（带 confirmed_by）；PRD 来源必须带 citation |
| `compiled-artifact` | `CompiledArtifact` | `committed` 必须带 `git_commit`；`generated` 不得带；路径固定 `cases/<TC>/vN/spec.json` 与 `test_*.py` |
| `evidence-pack` | `EvidencePack` | 缺项（`missing_required`）或证据截断（`truncated`）时 `completeness` 必须 < 1；`completeness=1` 必须有证据且无缺项 |
| `verdict` | `Verdict` | `VerdictOutcome` 恰 5 态（`pass / fail / blocked / cannot_verify / error`）；`flaky` 只是 `labels` 独立标签；证据不完整不得判 `pass` |
| `run-manifest` | `RunManifest` | 钉 `case_id@vN` 且按 `case_id` 升序；`hash` 由内容复算校验；`mode=set` 必带 `set_id`；`RunManifest.seal()` 规范化生成 |
| `baseline` | `Baseline` | 只指向 `manifest_id`（禁止内嵌用例 / 集合快照） |
| `test-set` | `TestSet` | 静态集只存 `case_id` 引用且不得带 rule；动态集只存规则（filter / ref / union / diff，嵌套 ≤ 8 层）且不得存 refs |
| `task` | `Task` | 9 态；入口必须匹配任务类型；终态必须有 `ended_at`，非终态不得有；`failed` 必须带 `error`；预算不得超硬上限 |
| `stage` | `Stage` | 7 态；`pending` 无时间戳；`running / waiting_human` 需 `started_at` 且 `attempt ≥ 1`；`done / failed` 需起止时间；`failed` 必须带 `error` |
| `human-task` | `HumanTask` | 4 态；`resolved` 必须有 `decision`（在 options 内）、`resolved_at`、`resolved_by`；`pending` 不得带处理结果 |
| `event` | `Event` | 18 个核心事件；`hash` 由事件体 + `prev_hash` 复算校验（`Event.seal()` 生成）；篡改即校验失败 |
| `audit-record` | `AuditRecord` | append-only；`hash` 复算校验（`AuditRecord.seal()` 生成） |
| `error-envelope` | `ErrorEnvelope` | `{error: {code, message, details?}, trace_id?}`，与前端 `ApiClient` 解析一致 |

**空断言四道守卫**（I1）：`ensure_assertions_ready(spec, GuardStage.REVIEW | COMPILE | DRY_RUN | COMMIT)`，
空断言（含零断言）抛 `AssertionGuardError`（`code="empty_assertion"`，带 `stage / case_id / missing_assertions`）。
后续 API 层（G3-4）在这四个动作入口调用它并转 4xx。

```bash
make contracts                                        # 重新导出 schemas/*.schema.json 并校验最新
uv run --directory backend traceproof contracts list  # 列出 13 个契约类型
uv run --directory backend traceproof contracts export --check
uv run --directory backend traceproof contracts validate ../examples/contracts/case-spec.json --type case-spec
# 退出码：0 通过 / 1 校验失败（stderr 给「路径: 原因」，或 --json 输出 errors）/ 2 输入错误（坏 JSON、未知类型、文件不存在）
```

- `schemas/` 与 `examples/contracts/` 已入库；`tests/contract/` 对每个样例做 **Pydantic 模型 + JSON Schema（jsonschema Draft202012Validator）双重校验**，并测试各条不变量与负向用例。
- 契约类型与模型清单只在 `traceproof/core/contracts/schema_export.py` 的 `SCHEMA_MODELS` 登记；改模型后必须重新 `make contracts`（否则 `make check` 的 `contracts export --check` 会失败）。
- 样例文件约定（`examples/contracts/<type>.json`，变体加后缀：`case-spec-empty-assertion-draft`、`evidence-pack-incomplete`、`verdict-cannot-verify`、`event-chained`、`test-set-static`）；新增样例时在 `tests/contract/test_samples.py` 的 `SAMPLE_TYPES` 登记前缀即可。
- `jsonschema` 只作为 dev 依赖（`uv` dev group），运行期不引入。

## 配置（`config.toml` + 环境变量）

根目录 [`config.toml`](./config.toml) 存放全部默认值（对齐执行计划 §3.5）；查找顺序：
显式路径 → `TRACEPROOF_CONFIG` → `./config.toml` → 仓库根 `config.toml` → 代码默认值。

- 文件覆盖：`[server] port = 9000`、`[evidence] record_video = true` 等；**未知键会直接报错**（防止拼错键名被静默忽略）。
- 环境变量覆盖：`TRACEPROOF_<SECTION>__<FIELD>`，如 `TRACEPROOF_SERVER__PORT=9000`、`TRACEPROOF_BUDGET__TASK_USD=0.5`、`TRACEPROOF_EVIDENCE__RECORD_VIDEO=true`。
- 快捷别名：`TRACEPROOF_PORT` → `server.port`、`TRACEPROOF_HOST` → `server.host`（优先于 `TRACEPROOF_SERVER__*`）。
- 模型密钥不写配置：`[model] api_key_env` 只保存环境变量名（默认 `TRACEPROOF_MODEL_API_KEY`）；G3-2 起改存 OS keychain。
- 配置错误（坏 TOML / 未知键 / 类型或约束不满足）→ stderr 输出 JSON 错误日志与中文原因，退出码 2。

## 目录结构（执行计划 §6.5）

```text
TraceProof/
├─ docs/                 计划 / 基线 / 架构 / 原型 / 工作面板
├─ examples/
│  └─ contracts/          契约 v0 样例 JSON（13 个类型 + 5 个变体 = 18 个文件，双重校验）
├─ schemas/               契约 v0 JSON Schema（Draft 2020-12，`make contracts` 生成）
├─ config.toml           默认配置（可被环境变量覆盖）
├─ backend/              Python 3.12 · uv + pyproject + uv.lock
│  ├─ traceproof/
│  │  ├─ cli.py          Typer 入口：start / doctor / contracts + 骨架命令
│  │  ├─ config.py       config.toml 加载、环境变量覆盖、Pydantic 校验
│  │  ├─ logging.py      JSON 行日志 + trace_id（stderr）
│  │  ├─ doctor.py       7 项自检探针与修复建议
│  │  ├─ api/            FastAPI 路由 / SSE / 静态 SPA 托管（当前只有 /api/health）
│  │  ├─ core/           领域模型 / 状态机 / 事件 / 审计（MS1）
│  │  │  └─ contracts/   契约 v0：base / enums / case_spec / artifact / evidence / verdict / manifest / test_set / orchestration / schema_export
│  │  ├─ orchestrator/   阶段编排 / 内嵌 worker / 租约恢复（MS1）
│  │  ├─ runners/        Playwright Python Runner / browser-use Adapter / 沙箱（MS2+）
│  │  ├─ evidence/       network.capture / Evidence Pack / 断言 / Verdict / 报告（MS2）
│  │  ├─ generation/     PRD 锚点 / AI 拆解 / 确认点 / 编译器（MS3）
│  │  ├─ assets/         用例版本 / 断言库 / 定位器 / 测试集 / 清单 / 基线（MS4）
│  │  ├─ gateway/        进程内 ModelGateway（MS3）
│  │  └─ db/             SQLAlchemy 模型 / Alembic 迁移（MS1）
│  └─ tests/             unit（配置 / 日志 / doctor / CLI / Schema）/ contract（样例 + 不变量）/ integration / golden
├─ web/                  Vite + React + TS 静态 SPA（G0-3：7 页壳）
│  ├─ src/router/        hash 路由与 7 页元数据（ROUTES / parseHash / useRoute）
│  ├─ src/api/           client.ts（fetch + ApiError）/ sse.ts（EventSource hook）/ types.ts
│  ├─ src/hooks/         useAppearance（主题 / 密度持久化）/ useHealth（健康轮询 + 状态 toast）
│  ├─ src/components/    Sidebar / Topbar / Toast / PagePlaceholder / SseProbe / Icon
│  ├─ src/pages/         OverviewPage（真实健康检查 + 页面地图）+ 6 个业务页占位 + blueprints.ts
│  └─ src/styles/        tokens.css（原型 CSS 变量）/ shell.css / components.css
├─ docker/               control.Dockerfile / runner.Dockerfile（G0-1 骨架，G0-6 S1–S3 补全）
├─ scripts/dev.py        make dev 的跨平台启动器
├─ Makefile              install / dev / check / test / test-int / bench / e2e
└─ .gitignore            忽略 data/、.venv、node_modules、web/dist 等
```

## 默认约定（执行计划 §3.5）

| 项 | 默认 |
|---|---|
| 控制进程监听 | `127.0.0.1:8765`（`TRACEPROOF_HOST` / `TRACEPROOF_PORT` 或 `--port` 可覆盖；`make dev` 下若 8765 被占用会自动顺延到下一个空闲端口，Vite 代理同步指向实际端口） |
| Web dev server | `127.0.0.1:5173`，`/api` 代理到控制进程实际端口 |
| 模型预算 | `budget.task_usd = 1.0`、`budget.day_usd = 10.0`（触顶 `blocked/budget_exceeded` 不重试） |
| 证据 | `body_max_kb = 256`、全量 30 天 / 摘要 180 天、默认不录 video |
| Runner | `parallel = 2`、`case_timeout_s = 120`、`allow_real_env = false`（V8 通过后才可开） |
| 运行时数据目录 | `data/`（已 gitignore；`traceproof.db`、`evidence/`、`artifacts/` 自 MS1/MS2 起使用） |
| Python | 3.12（`uv run --directory backend …`） |

## 当前状态

- 已交付：G0-0 项目工作面板；G0-1 骨架 + `make dev` / `make check` + 锁文件；G0-2 Typer CLI `start` / `doctor` + 骨架命令、`config.toml` 与环境变量覆盖、JSON 日志带 `trace_id`、`doctor` 7 项；G0-3 Web 7 页壳（hash 路由、侧栏 / 顶栏布局、API client、SSE hook、错误 toast、浅 / 暗主题与紧凑密度、FastAPI 托管构建产物）；G0-4 契约 v0（13 个类型、18 个样例、13 份 JSON Schema、四道空断言守卫与 `contracts` CLI，`tests/contract` 覆盖）。
- 下一步：G0-5 demo SUT（8 个缺陷开关 + 示例 PRD）；G0-6 技术 spike S1–S4；6 个业务页的真实交互 / 数据按执行计划在 MS1–MS6 接入。
- `make bench` / `make e2e` 目前为占位输出（分别属 G5-3 / MS6）。
