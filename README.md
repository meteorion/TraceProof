# TraceProof

自用、本地优先的 UI 测试用例生成与管控工具（Playwright Python + browser-use）。当前进度：**Phase 0 / MS1 编排内核（G1-1 SQLite + Alembic / G1-2 状态机 + 事件审计哈希链 / G1-3 内嵌 worker + 租约恢复 / G1-4 task API + CLI / G1-5 并发 / 取消 / 真进程恢复测试）**；MS0（G0-1~G0-6）已完成，结论见 [spike 报告](./docs/spike-g0-6-report.md)。

- 计划与验收：[docs/project-execution-plan.md](./docs/project-execution-plan.md)（v2.0）
- 执行看板：[docs/project-workbench.html](./docs/project-workbench.html)
- Spike 结论：[docs/spike-g0-6-report.md](./docs/spike-g0-6-report.md)（S1–S4）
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
make demo-sut  # demo SUT 结算应用 127.0.0.1:8790（8 个缺陷开关，G0-5）
make check     # 后端 ruff + 单元 / 契约测试 + 契约 Schema 校验；前端 tsc --noEmit + vite build
make test-int  # 集成测试（含 runner 组：S1–S4 spike、demo SUT 全流程、CLI start / doctor、MS1 编排 / API / 真进程恢复；需装好 Chromium）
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
uv run --directory backend traceproof start [--port 8765]     # 启动单控制进程（仅绑定 127.0.0.1；含内嵌编排 worker）
uv run --directory backend traceproof doctor [--json]         # 7 项环境自检；有 FAIL 时退出码 1

# MS1 编排（直接操作 SQLite，外部 CI 无需常驻 HTTP 服务）
uv run --directory backend traceproof db upgrade [--db PATH]                 # 迁移到 Alembic head
uv run --directory backend traceproof task create --type generate --env demo --project demo --file ../examples/prd/settlement.md
uv run --directory backend traceproof task create --type regression --env demo --project demo [--start] [--idempotency-key K]
uv run --directory backend traceproof task get <TASK_ID> [--json]            # 阶段 / 人工待办 / Run 聚合 / 产物 / 事件数
uv run --directory backend traceproof task start <TASK_ID>                   # 仅 pending_execution 可启动
uv run --directory backend traceproof task cancel <TASK_ID> [--reason TEXT]  # 保留已产出产物、事件与审计
uv run --directory backend traceproof audit verify [--db PATH] [--json]      # 校验事件链与审计链；FAIL 退出码 1
```

全局选项（写在子命令前）：`--config PATH`（或 `TRACEPROOF_CONFIG`）、`--trace-id ID`（或 `TRACEPROOF_TRACE_ID`）、`--log-level LEVEL`。`task ...` / `audit verify` / `db upgrade` 均支持 `--db PATH`（默认取配置 `storage.db_path`）。

- **业务结果走 stdout，结构化 JSON 日志走 stderr**，每条日志带 `trace_id`、`ts`、`level`、`logger`、`event`（可附 `task_id` / `run_id`）。
- 骨架命令（退出码 2，提示归属里程碑）：`run --set <set> --env <env> --start`（MS4 / G4-5）、`eval --benchmark <name> --start`（MS5 / G5-3）。

## 编排内核（MS1 / G1）

| 工作包 | 落地 | 说明 |
|---|---|---|
| G1-1 | `db/models.py` + `migrations/versions/0001_ms1_schema.py` | 10 张表：`task / task_stage / stage_run / run_manifest / manifest_entry / run / human_task / artifact / event / audit_log`；`(task_id, stage_key, attempt)` 唯一 + 外键；WAL + `busy_timeout=15000` + `BEGIN IMMEDIATE` 写事务 |
| G1-2 | `core/state_machine.py` + `core/events.py` | `task_transition()` 唯一迁移入口；Task 9 态 / Stage 7 态 / HumanTask 4 态表驱动；事件 / 审计 append-only 带 `prev_hash` 哈希链，`traceproof audit verify` 逐条复算 |
| G1-3 | `orchestrator/worker.py` + `store.py` | 单进程 asyncio worker（并发上限默认 1，优先级 + FIFO）；认领 / 提交在事务内 fencing（owner + 租约 + attempt）；阶段执行期间心跳续租；过期 `running` 阶段由新 attempt 恢复；`waiting_human` 不被认领；取消经心跳信号通知执行器并保留产物 |
| G1-4 | `api/task_routes.py` + `api/errors.py` + `cli.py` | `POST /api/tasks`（`Idempotency-Key`，201 新建 / 200 幂等重放）、`GET /api/tasks`、`GET /api/tasks/{id}`、`GET /api/tasks/{id}/events`、`POST /api/tasks/{id}/start`、`POST /api/tasks/{id}/cancel`、`GET /api/human-tasks`、`POST /api/human-tasks/{id}/resolve`；统一错误信封 `{error:{code,message,details?}, trace_id?}` |
| G1-5 | `tests/integration/test_ms1_{store,api,cli,process_recovery}.py` | 杀进程重启恢复、`waiting_human` 跨重启不丢、相同幂等键只建 1 个任务、10 并发创建无 `database is locked`、取消保留产物与审计、多 Run 聚合 |

- **创建不自动执行**：`generate` 创建并确认后为 `waiting_human`；`regression` / `eval` 为 `pending_execution`。显式 `start` 才进入 `queued → running`；CLI 的 `task create --start` 是唯一立即执行入口（等价 API `auto_start: true`）。
- **确认去向**：`generate → waiting_human`、`regression / eval → pending_execution`。阶段模板：`generate`（intake / explore / pre_review / review[人工 review_spec] / compile / dry_run / commit）；`regression`（intake / queue_run / execute / verify / report / human_confirm[人工 confirm_verdict] / baseline）；`eval`（intake / eval_run / metrics / review[人工 eval_review]）。
- **存储位置**：默认 `data/traceproof.db`（`config.toml` 的 `[storage] db_path`，相对路径按 cwd 解析，`TRACEPROOF_STORAGE__DB_PATH` 或 `--db` 覆盖）。
- **测试 / 演练用环境变量**（控制进程内嵌 worker）：`TRACEPROOF_FAKE_STAGE_DELAY_MS`（假执行器每阶段耗时毫秒，默认 0）、`TRACEPROOF_WORKER_LEASE_TTL_S`（租约时长秒，默认 30）。MS1 的内置执行器为 `FakeExecutor`，真实 Playwright / AI 执行器在 MS2–MS4 替换。
- **阶段执行器协议**：`orchestrator/executor.py` 的 `StageExecutor.execute(ctx) -> StageResult` —— 只产出 output / artifacts / runs / error，不直接写库；落库、状态推进、事件与审计由存储层在同一事务提交。
- **G1 门禁核对**：`generate` / `regression` / `eval` 创建去向 ✓；`start` → `queued` → `running` → 终态 ✓；`--start` 唯一立即执行入口 ✓；杀进程重启恢复 + `waiting_human` 不丢 + 不重复提交已完成阶段（`test_kill_and_restart_recovers_running_stage_and_keeps_waiting_human`）✓；相同 `Idempotency-Key` 只建 1 个任务（store 并发 + API 重放 + CLI 幂等测试）✓；取消保留产物与审计、`audit verify` 通过 ✓；10 并发创建无 `database is locked` ✓。

### `doctor` 检查项

| 检查 | 内容 | 不通过时的修复方向 |
|---|---|---|
| `python` | 3.12 基线 | `uv python install 3.12` 并用 `uv run` / `make` 启动 |
| `uv` | 存在且可执行 | 安装 uv 并重开终端 |
| `sqlite` | ≥ 3.35 且 WAL 可用（临时文件实测） | 升级 Python / uv |
| `build_chain` | node / pnpm 可用、`web/dist` 已构建（缺 dist 为 WARN） | `corepack enable`；`pnpm --dir web build` |
| `playwright` | Playwright Python 包 + Chromium 浏览器 | `uv run --directory backend playwright install chromium`（版本已锁 1.56.0，G0-6 S1） |
| `docker` | Docker Engine 可达 | 启动 Docker Desktop；未装 Docker 时只允许 demo SUT，`runner.allow_real_env` 保持 false |
| `model` | `[model]` 已配置、非本地需 API Key、`GET {base_url}/models` 可达 | 配置 `config.toml` 的 `[model]` 与 `TRACEPROOF_MODEL_API_KEY`；密钥不进配置文件 |

> Playwright 版本已在 G0-6 S1 锁定（`1.56.0`）并通过 `doctor`；Docker 引擎未启动、`[model]` 未配置时 `doctor` 会如实报 FAIL 并给出修复步骤（退出码 1）。G0 门禁的环境前提（I-6）要求 Docker / 模型就绪后全绿。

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

## demo SUT 与示例 PRD（G0-5）

Phase 0 的被测物随仓库携带：`examples/demo-sut/` 是一个零第三方依赖的结算应用（购物车 → 优惠券 → 余额支付），
`examples/prd/settlement.md` 是 PRD-142（AC-1 ~ AC-4，含章节 / 行号锚点，契约样例里的引用可逐行回查）。

```bash
make demo-sut          # 等价：uv run --directory backend python ../examples/demo-sut/server.py --port 8790
# 打开 http://127.0.0.1:8790 → 登录（buyer@demo.local / guest@demo.local / empty@demo.local）
```

**演示账号**（进程内状态，`POST /__demo/reset` 重置）：

| 账号 | 身份 | 余额 | 说明 |
|---|---|---|---|
| `buyer@demo.local` | 会员 | ¥500.00 | 默认购物车 SKU-001 × 2 = ¥218.00，持 CUT30（有效）与 EXPIRED10（已过期） |
| `guest@demo.local` | 非会员 | ¥500.00 | 验证会员折扣不生效 / 不可见 |
| `empty@demo.local` | 会员 | ¥1.00 | 自然触发支付失败（余额不足） |

**8 个缺陷注入开关**（默认全关；`--defects a,b` / `DEMO_SUT_DEFECTS` 启动时开启，或运行时 `PUT /__demo/defects {"enabled": [...]}`）：

| id | 模拟缺陷 | 对应需求 | 正常 → 注入缺陷 |
|---|---|---|---|
| `coupon_stack` | 券 + 会员折扣同用时忽略优惠券 | AC-3 | ¥169.20 → **¥196.20** |
| `threshold_gt` | 券门槛误用严格大于 | AC-1 | 小计 ¥200.00 可用 → 提示「未达到使用门槛」 |
| `expired_coupon` | 过期券仍可抵扣 | AC-2 | EXPIRED10 提示已过期 → 可抵扣（会员实付 ¥187.20） |
| `nonmember_discount` | 非会员也享 9 折 | AC-2 | 非会员 ¥188.00 → ¥169.20（并显示会员折扣勾选） |
| `pay_fail_state` | 支付失败仍记已支付并耗券 | AC-4 | 订单留待支付 / 券可用 → 订单已支付 / 券已用（余额未扣） |
| `double_submit` | 重复提交不去重 | §3.4 | 同一 `Idempotency-Key` 只建 1 单 → 建 2 单 |
| `amount_format` | 金额不保留两位小数 | §3.3 | ¥169.20 → ¥169.2 |
| `invalid_hint` | 无效优惠码无提示文案 | §3.3 | 提示「优惠码无效」→ 提示为空 |

**demo 控制面**（仅本地演示，真实 Runner 不依赖）：
`GET/PUT /__demo/defects`、`GET/POST /__demo/faults`（`{"pay_fail": true}` 模拟支付渠道失败）、`POST /__demo/reset`（可带 `{"defects": [...]}`）、`GET /__demo/state`（账号 / 券 / 订单调试快照）。

**页面与关键 `data-testid`**（供后续 Playwright 编译产物定位器使用）：
`/login`（`login-email` / `quick-buyer`）、`/cart`（`cart-subtotal` / `qty-plus-SKU-001` / `go-checkout`）、
`/checkout`（`coupon-code` / `apply-coupon` / `member-discount` / `payable-amount` / `submit-order`）、
`/orders/{id}`（`order-status` / `order-payable` / `pay-button` / `pay-success` / `pay-error`）。

**PRD-142 锚点**：`examples/prd/settlement.md` 第 41 行 `**AC-3 优惠叠加计算（J1 结算主路径）**`，第 42–44 行三句原文与
`examples/contracts/case-spec.json` 的 `Citation.line_start/line_end/quote` 逐字对应，`tests/contract/test_prd_anchors.py` 会校验；
改 PRD 时需同步契约样例的行号与引文。

测试：`tests/unit/test_demo_pricing.py`（纯函数：8 开关 + 边界 + 四舍五入）、`tests/integration/test_demo_sut.py`（真实子进程 HTTP 全流程，含 8 个开关正反例、幂等、隔离、控制面）。

## 技术 spike（G0-6 S1–S4）

结论与实测数据见 [`docs/spike-g0-6-report.md`](./docs/spike-g0-6-report.md)。原型代码集中在 `backend/traceproof/spikes/`（标注为 G0-6，MS1 / MS2 用正式模块替换或吸收）。

| Spike | 结论 | 原型 / 入口 |
|---|---|---|
| S1 单 Runner 镜像依赖（Py3.12 + Playwright + Chromium + browser-use） | 本地等价通过；`docker build` 待 Docker 引擎可用补验 | `docker/runner.Dockerfile`（runner 组：`playwright==1.56.0`、`browser-use==0.11.1`、`pydantic-settings`）；`python -m traceproof.spikes.s1_env --base-url … --out …` |
| S2 薄 Runner：分片 / 单用例超时 / 结果 JSON + 证据目录 | 通过（3 条用例 2 进程，2 pass + 1 timeout） | `examples/spikes/s2_manifest.json`；`python -m traceproof.spikes.s2_thin_runner --manifest … --shard 0/2 --out … --base-url …` |
| S3 单进程托管 SPA + 内嵌 worker | 通过 | `TRACEPROOF_SPIKE_WORKER=1 TRACEPROOF_SPIKE_DB=… traceproof start`；`POST/GET /api/spike/tasks`（仅该 env 开启时挂载） |
| S4 SQLite WAL + 租约恢复 + 阶段幂等提交 | 通过（原型级；MS1 需补租约心跳） | `python -m traceproof.spikes.s4_lease --db … --owner … --enqueue s1 s2 s3 --once` |

```bash
# 集成测试（S1–S4 + demo SUT + CLI）；需要 runner 组与 Chromium
make test-int
# 首次准备 runner 依赖与浏览器
uv sync --directory backend --group runner
uv run --directory backend --group runner playwright install chromium
# 手工跑 S2 分片（先 make demo-sut）
uv run --directory backend python -m traceproof.spikes.s2_thin_runner \
  --manifest ../examples/spikes/s2_manifest.json --shard 0/2 --out /tmp/tp-s2 --base-url http://127.0.0.1:8790
```

- 本机（Windows + 代理）注意：`playwright install chromium` 若下载器报代理 400，可手动下载 build 1194 解压到 `%LOCALAPPDATA%\ms-playwright\`；`browser_env.py` 会按 `default → channel=chromium → channel=msedge` 兜底启动。
- S3 的 env 开关与 `/api/spike/*` 是临时脚手架，MS1 落地正式 worker / `/api/tasks` 后删除。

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
│  ├─ contracts/          契约 v0 样例 JSON（13 个类型 + 5 个变体 = 18 个文件，双重校验）
│  ├─ demo-sut/           demo SUT（结算应用，8 个缺陷注入开关，零第三方依赖）
│  ├─ prd/settlement.md   PRD-142 示例 PRD（AC-1 ~ AC-4，第 42–44 行为契约引用锚点）
│  └─ spikes/s2_manifest.json  S2 薄 Runner 的 3 条演示用例（pass / pass / timeout）
├─ schemas/               契约 v0 JSON Schema（Draft 2020-12，`make contracts` 生成）
├─ config.toml           默认配置（可被环境变量覆盖）
├─ backend/              Python 3.12 · uv + pyproject + uv.lock
│  ├─ alembic.ini        Alembic 配置（纯 ASCII；路径与 URL 由程序内调用覆盖）
│  ├─ migrations/        0001_ms1_schema（MS1 全部业务表 + 索引 + 约束）
│  ├─ traceproof/
│  │  ├─ cli.py          Typer 入口：start / doctor / db upgrade / task ... / audit verify / contracts（run / eval 为骨架）
│  │  ├─ config.py       config.toml 加载、环境变量覆盖、Pydantic 校验
│  │  ├─ logging.py      JSON 行日志 + trace_id（stderr）
│  │  ├─ doctor.py       7 项自检探针与修复建议
│  │  ├─ api/            FastAPI：app / task_routes（/api/tasks、/api/human-tasks）/ errors 统一信封 / spike_routes（仅 env 开启）
│  │  ├─ core/           领域模型 / 状态机 / 事件 / 审计（MS1）
│  │  │  └─ contracts/   契约 v0：base / enums / case_spec / artifact / evidence / verdict / manifest / test_set / orchestration / schema_export
│  │  ├─ orchestrator/   阶段模板（planner）/ 执行器协议 + FakeExecutor / 存储（store）/ 内嵌 worker（worker）/ 错误
│  │  ├─ runners/        Playwright Python Runner / browser-use Adapter / 沙箱（MS2+）
│  │  ├─ evidence/       network.capture / Evidence Pack / 断言 / Verdict / 报告（MS2）
│  │  ├─ generation/     PRD 锚点 / AI 拆解 / 确认点 / 编译器（MS3）
│  │  ├─ assets/         用例版本 / 断言库 / 定位器 / 测试集 / 清单 / 基线（MS4）
│  │  ├─ gateway/        进程内 ModelGateway（MS3）
│  │  ├─ spikes/         G0-6 原型：browser_env / s1_env / s2_thin_runner / s4_lease（S3 复用 SpikeWorker）
│  │  └─ db/             SQLite 引擎（WAL / BEGIN IMMEDIATE）/ ORM 模型 / Alembic 调用入口（MS1）
│  └─ tests/             unit / contract / integration（CLI、demo SUT、G0-6 spike S1–S4、MS1 编排）/ golden
├─ web/                  Vite + React + TS 静态 SPA（G0-3：7 页壳）
│  ├─ src/router/        hash 路由与 7 页元数据（ROUTES / parseHash / useRoute）
│  ├─ src/api/           client.ts（fetch + ApiError）/ sse.ts（EventSource hook）/ types.ts
│  ├─ src/hooks/         useAppearance（主题 / 密度持久化）/ useHealth（健康轮询 + 状态 toast）
│  ├─ src/components/    Sidebar / Topbar / Toast / PagePlaceholder / SseProbe / Icon
│  ├─ src/pages/         OverviewPage（真实健康检查 + 页面地图）+ 6 个业务页占位 + blueprints.ts
│  └─ src/styles/        tokens.css（原型 CSS 变量）/ shell.css / components.css
├─ docker/               control.Dockerfile / runner.Dockerfile（runner 已在 G0-6 S1 锁定依赖与 Chromium）
├─ scripts/dev.py        make dev 的跨平台启动器
├─ Makefile              install / dev / demo-sut / check / test / test-int / contracts / bench / e2e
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
| 运行时数据目录 | `data/`（已 gitignore；SQLite 状态库默认 `data/traceproof.db`，`[storage] db_path` / `TRACEPROOF_STORAGE__DB_PATH` 覆盖；`evidence/`、`artifacts/` 自 MS2 起使用） |
| 编排 worker | 内嵌控制进程；`worker.concurrency` 默认 1；租约默认 30s（`TRACEPROOF_WORKER_LEASE_TTL_S` 可覆盖，仅测试 / 演练调短）；阶段最大尝试 3 次 |
| Python | 3.12（`uv run --directory backend …`） |

## 当前状态

- 已交付：MS0（G0-0 工作面板；G0-1 骨架 + `make dev` / `make check`；G0-2 CLI `start` / `doctor` + 配置 + JSON 日志；G0-3 Web 7 页壳；G0-4 契约 v0；G0-5 demo SUT + PRD-142；G0-6 spike S1–S4）；**MS1 编排内核**（G1-1 SQLite schema v1 + Alembic + WAL；G1-2 状态机 + 事件 / 审计哈希链 + `audit verify`；G1-3 内嵌 worker + 租约心跳 + 过期恢复 + 取消；G1-4 task / human-task API + CLI；G1-5 并发 / 幂等 / 取消 / 真进程杀进程重启测试）。
- 测试：unit + contract 330 passed；integration 46 passed（`make test-int`，含 MS1 store / API / CLI / 真进程恢复 19 个）。
- 下一步：MS2 Slice A 可信判定（G2-1 薄 Runner 库 + 执行骨架 → G2-5 手写用例标定 V1）；6 个业务页的真实交互 / 数据按执行计划在 MS2–MS6 接入。
- 环境待补：`[model]` 配置（`doctor` model 项 FAIL）；Docker 引擎已可用（`docker info` 正常），runner 镜像构建待补验。
- `make bench` / `make e2e` 目前为占位输出（分别属 G5-3 / MS6）。
