# G0-6 技术 spike 报告（S1–S4）

- 日期：2026-12-26 · 工作包：G0-6（执行计划 v2.0 §8.3，MS0 收口项）
- 结论：**S2 / S3 / S4 通过；S1 本地等价验证通过，镜像构建因本机无可用 Docker 引擎待补验**（不影响方案，不触发失败分支）
- 可执行验证：`uv run --directory backend --group runner pytest -q tests/integration`（26 passed，含 S1–S4 共 6 个新用例）与人工 CLI 实跑（数据见各节）

## 结论总表

| Spike | 成功标准（§8.3） | 结论 | 关键证据 | 待补 / 后续 |
|---|---|---|---|---|
| S1 | 单镜像内 Python 3.12 + Playwright Python + Chromium + browser-use 精确版；跑通 1 条 Playwright 用例（trace / network）与 1 次 browser-use 有界探索 | **本地等价通过**（镜像构建待 Docker 可用补验） | `runner` 组锁定 `playwright==1.56.0` + `browser-use==0.11.1`（105 包可一次解出，独立 venv 348 MB）；Chromium 141.0.7390.37；Playwright 用例 pass（trace 202 KB、13 条 network）；browser-use `Agent.run(max_steps=3)` done=true | 有 Docker 引擎的机器执行 `docker build -f docker/runner.Dockerfile` + 容器内 `python -m traceproof.spikes.s1_env`，记录镜像版本 / digest；真实模型语义探索属 MS3 G3-5 |
| S2 | 薄 Runner 按清单分片、单用例超时、结果 JSON + 证据目录；3 条用例 2 个进程执行，结果与证据完整 | **通过** | 两进程 `--shard 0/2`、`1/2`：2 pass + 1 timeout，退出码 1 / 0；`merge_shard_results` 合计 3 条无重复；每条用例 `trace.zip / final.png / dom.html / network.json / console.json / result.json` 齐全 | G2-1 在 `traceproof/spikes/s2_thin_runner.py` 基础上长出正式用例模型与证据契约 |
| S3 | `traceproof start` 单进程托管 Vite 构建产物 + 内嵌 worker；单进程启动、浏览器可访问、任务状态可推进 | **通过** | 单进程同端口：`/` 返回 SPA HTML、`/assets/*.js` 200；`POST /api/spike/tasks` → 3 阶段由内嵌 worker 推进到 `done`（attempts=1、effects 3 条）；非法 stage 422、未知任务 404 | MS1 G1-2 用正式 worker / 状态机替换，并去掉 `TRACEPROOF_SPIKE_WORKER` 开关 |
| S4 | SQLite WAL + 租约恢复；杀掉控制进程重启后任务恢复且不重复提交已完成阶段 | **通过（原型级）** | 硬杀 w1（s1 已提交、s2 执行中）→ 重启 w2 等旧租约过期后接管（attempt=2）：s1 跳过且仅执行过 1 次，s2/s3 各提交 1 次；`spike_effects` 各 1 行；`journal_mode=wal` | MS1 必须加租约心跳续租（见偏差 7）；唯一键幂等与 fencing 语义可直接沿用 |

## 验证环境

- Windows 11，Python 3.12（uv 0.11.31），Node 22 / pnpm 9.14；无管理员权限。
- **Docker**：`docker info` 报 `failed to connect to ... dockerDesktopLinuxEngine`，启动 Docker Desktop 后报 `Docker Desktop is unable to start` → 本机无法 build / run 镜像。
- **Playwright / Chromium**：`uv add --group runner` + 开发依赖 `playwright==1.56.0` 可安装；官方下载器经本机代理失败（`server returned code 400 ... 缺少端口`），改为 `curl` 下载 build 1194 压缩包并解压到 `%LOCALAPPDATA%/ms-playwright/`（`chromium-1194`、`ffmpeg-1011`、`winldd-1007`）。这是本机代理环境问题；Docker 内 `playwright install --with-deps chromium` 不经此代理。`traceproof doctor` 的 `playwright` 项现已 PASS。
- **模型**：`[model]` 未配置；browser-use 探索探针用脚本化 LLM（`ScriptedChatModel`）驱动完整 Agent 循环，不依赖真实 API Key。

## S1 · 单 Runner 镜像依赖（Python 3.12 + Playwright + Chromium + browser-use）

**产物**

- `backend/pyproject.toml` 新增 `[dependency-groups] runner = ["playwright==1.56.0", "browser-use==0.11.1", "pydantic-settings>=2,<3"]`，版本写入 `backend/uv.lock`；`dev` 组加 `playwright==1.56.0` 供本地测试。
- `docker/runner.Dockerfile`：`uv sync --frozen --no-install-project --only-group runner`（不装 fastapi / typer 等控制面依赖，实测 105 包）→ `playwright install --with-deps chromium` → 复制 `traceproof/` 源码并以 `PYTHONPATH` 暴露 → 非 root 用户 `runner`；单镜像双入口（Playwright 执行 / browser-use 探索）。
- `backend/traceproof/spikes/browser_env.py`：Chromium 启动兜底（显式 channel → bundled headless shell → `channel=chromium` → `channel=msedge`）。
- `backend/traceproof/spikes/s1_env.py`：版本核对 + Playwright 探针（复用 S2 Runner 跑 `TC-SPIKE-001`）+ browser-use 有界探索探针（`ScriptedChatModel` + 动态 `ActionModel` 构造）。
- 测试：`backend/tests/integration/test_spike_s1_env.py`（版本 pin、Playwright 证据、browser-use done）。

**实测**

```text
# 独立环境仅装 runner 组（等价 Dockerfile 的 uv sync）
UV_PROJECT_ENVIRONMENT=/tmp/tp_runner_venv uv sync --directory backend --frozen --no-install-project --only-group runner
→ 105 个包（含 browser-use 0.11.1、playwright 1.56.0、pydantic；无 fastapi / typer / pytest），348 MB

# 本地等价探针（demo SUT 跑在 8791；正式用容器内同命令）
uv run --directory backend python -m traceproof.spikes.s1_env --base-url http://127.0.0.1:8791 --out <dir>
→ RC=0
   pins: playwright 1.56.0 / browser-use 0.11.1
   playwright_probe: status=pass, trace_bytes=202421, network_requests=13
   browser_use_probe: max_steps=3, llm_calls=3, steps=3, done=true,
                      final_result="已打开登录页 http://127.0.0.1:8791/login"
```

**偏差与发现（写给后续工作包）**

1. **browser-use 0.11.1 漏声明 `pydantic-settings`**：`import browser_use` 报 `No module named 'pydantic_settings'`；已在 `runner` 组显式锁定 `pydantic-settings>=2,<3`（2.16.4）。升级 browser-use 时需回归 import。
2. **默认扩展下载会阻塞启动**：browser-use 默认下载 uBlock / ClearURLs 等 4 个扩展，受限网络每个约 10s 超时，超过 `BrowserStartEvent` 30s 上限导致启动失败。`BrowserProfile(enable_default_extensions=False)` 后启动约 2s。**G3-5 Adapter 必须显式关闭默认扩展**。
3. **动态 `ActionModel` 形态**：0.11.1 的组合模型是 `RootModel[Union[单个动作模型]]`（只剩一个动作时退化为普通模型），脚本化 LLM / schema 提取需兼容两种形态（见 `s1_env._build_action_instance`）。
3.1 **下载目录硬编码 `/tmp`**：`BrowserProfile` 默认把 `downloads_path` 设为 `/tmp/browser-use-downloads-*`（Windows 解析为当前盘根 `E:\tmp\`，会污染盘根；容器只读根 + tmpfs 环境下也可能不可写）。探针显式传 `downloads_path=<证据目录>/downloads`；但 0.11.1 的 Agent 内部仍会额外实例化 profile，本机实测每次探索仍在盘根留下 2 个空的 `browser-use-downloads-*` 目录。**G3-5 Adapter 必须同样显式设置 `downloads_path`**，并在 runner 容器里确保 `/tmp` 可写（tmpfs）或启动前清理。
4. **镜像构建未在本机执行**：`docker/runner.Dockerfile` 已按上述锁文件改写并静态核对，但本机 Docker Desktop 无法启动。**补验步骤**（任一有 Docker 的机器 / 后续 CI）：
   ```bash
   docker build -f docker/runner.Dockerfile -t traceproof-runner:0.0.1 .
   docker run --rm traceproof-runner:0.0.1 \
     python -c "import importlib.metadata as m; print(m.version('playwright'), m.version('browser-use'))"
   # 容器内跑探针（--network host 访问 demo SUT 时）
   docker run --rm --network host traceproof-runner:0.0.1 \
     python -m traceproof.spikes.s1_env --base-url http://127.0.0.1:8790 --out /tmp/s1
   ```
   镜像 tag → digest 的固化按 ADR-23 在 G5-2 入库。

## S2 · 薄 Runner：分片、单用例超时、结果 JSON + 证据目录

**产物**

- `examples/spikes/s2_manifest.json`：3 条用例（`TC-SPIKE-001` 会员券叠加 ¥169.20；`TC-SPIKE-002` 非会员提示与 ¥218.00；`TC-SPIKE-003` 等待不存在元素 + `timeout_s=1.5` 验证超时）。
- `backend/traceproof/spikes/s2_thin_runner.py`：`--shard i/n` 轮询分片；每个用例独立 `BrowserContext`；`trace.start(screenshots, snapshots)`；采集 `network.json`（response + requestfailed，含 method/url/status/resource_type）、`console.json`、`dom.html`、`final.png`；输出 `shard-<i>-of-<n>/raw_result.json` 与 `cases/<case_id>/result.json`；`merge_shard_results()` 合并并校验用例不重复。
- 超时设计：**用例墙钟 deadline + 每步 Playwright timeout 按剩余预算裁剪**（`goto/click/wait_*` 传 `min(step_timeout, remaining)`），不使用 `asyncio.wait_for` 整段取消——后者会让等待中的 Playwright future 在 context 关闭时抛 `TargetClosedError` 并打 `Future exception was never retrieved` 噪声。墙钟耗尽记 `timeout`；步骤自身超时（未到墙钟）记 `error`。
- 测试：`backend/tests/unit/test_spike_s2_runner.py`（分片、清单校验、合并）、`backend/tests/integration/test_spike_s2_shards.py`（两进程并发执行 + 证据完整性）。

**实测（demo SUT 8791，输出 `/tmp/tp_spike_s2`）**

```text
shard 0/2 → RC=1  counts {"pass":1,"fail":0,"timeout":1,"error":0}
  TC-SPIKE-001 pass     1253.6 ms  trace 202058 B · final.png 44250 B · network 13 条 · 断言 a1=¥169.20 a2=-¥30.00
  TC-SPIKE-003 timeout  1825.8 ms  error「单用例超时（1.5s）」· trace 41234 B
shard 1/2 → RC=0  counts {"pass":1,"fail":0,"timeout":0,"error":0}
  TC-SPIKE-002 pass     1108.1 ms  trace 120045 B · 断言 a1=「非会员不享会员折扣（9 折仅限会员）」 a2=¥218.00
merge_shard_results → totals {"total":3,"pass":2,"fail":0,"timeout":1,"error":0}
```

**结论**：通过，无需回退单进程（风险 R2 的失败分支不触发）。G2-1 起点：保留分片 / deadline / 证据目录结构，替换迷你 DSL 为编译产物执行，证据目录路径与 `result.json` 字段对齐 Evidence Pack 契约。

## S3 · 单进程托管 SPA + 内嵌 worker

**产物**

- `backend/traceproof/api/app.py`：FastAPI `lifespan`；设置 `TRACEPROOF_SPIKE_WORKER=1` 时在控制进程事件循环里启动 `SpikeWorker`（SQLite WAL + 租约），并挂载 `/api/spike/*`；默认不启用，不影响既有行为。
- `backend/traceproof/api/spike_routes.py`：`POST /api/spike/tasks`（stages 1–8 个，`[a-z0-9_]{1,24}`，唯一）、`GET /api/spike/tasks/{id}`（返回 snapshot：status / committed / effects / stage_runs / lease）。
- `s4_lease.SpikeWorker`：`asyncio.to_thread` 调 SQLite；空轮询 50ms；单轮异常不让循环退出。
- 测试：`tests/integration/test_spike_s3_host_worker.py`（真实 `traceproof start` 子进程 + `TRACEPROOF_SPIKE_DB` 临时库，断言 SPA、静态资源、任务推进、422/404、无 worker 异常日志）；`tests/unit/test_spike_routes.py`（默认不挂载 + 请求模型校验 + 启用后推进）。

**实测**

```text
TRACEPROOF_SPIKE_WORKER=1 TRACEPROOF_SPIKE_DB=<tmp>/spike.db TRACEPROOF_SPIKE_STAGE_DELAY_MS=120 \
  uv run --directory backend python -m traceproof start --port 8793
GET /                → 200 <!doctype html>…<div id="root"></div>（web/dist）
POST /api/spike/tasks {"stages":["s1","s2","s3"]} → 201 {"task_id":"ST-df88d9fe","status":"pending",…}
GET  /api/spike/tasks/ST-df88d9fe → status=done, attempts=1, stage_cursor=3,
                                     committed=[s1,s2,s3], effects=["s1:embedded:1","s2:embedded:1","s3:embedded:1"]
POST 非法 stage → 422
```

**结论**：通过。**偏差**：`/api/spike/*` 与 env 开关是 G0-6 临时脚手架；MS1（G1-2 / G1-4）落地正式 worker 与 `/api/tasks` 后删除 `traceproof/spikes/s4_lease.py` 中的 `SpikeWorker` 与 `api/spike_routes.py`，届时默认启用内嵌 worker，不需 env 开关。

## S4 · SQLite WAL + 租约恢复

**产物** `backend/traceproof/spikes/s4_lease.py`

- 表：`spike_tasks`（status / stages_json / stage_cursor / attempts / lease_owner / lease_until）、`spike_stage_runs`（每次执行尝试：`started → committed | duplicate | abandoned`）、`spike_stage_commits`（主键 `(task_id, stage_key)` 幂等提交）、`spike_effects`（按同主键只写一次，证明不重复生效）。
- 连接：`journal_mode=WAL`、`synchronous=NORMAL`、`busy_timeout=5000`、`foreign_keys=ON`、`isolation_level=None`；所有写操作用 `BEGIN IMMEDIATE` 事务；进程内用 `RLock` 串行化（API 线程池与 worker 线程共享连接）。
- 认领：`pending` 或 `running 且 lease_until < now` 的任务，写入 `attempts = attempts + 1`，并把该任务遗留的 `started` 运行记录标 `abandoned`。
- 提交（fencing）：事务内校验 `status=running AND lease_owner=owner AND lease_until >= now`；否则 `LeaseLostError` 且不写任何提交 / 副作用；`INSERT OR IGNORE` 命中已存在阶段时返回 `False`（`stage_duplicate_ignored`）；全部阶段提交后置 `done` 并清空租约；每次提交续期 `lease_until = now + lease_ttl`。
- CLI：`python -m traceproof.spikes.s4_lease --db … --owner … --lease-ttl … --stage-delay … --enqueue s1 s2 s3 --once`（`--once` 会等到没有 pending / running 任务才退出，含等待旧租约过期）；事件以 JSON 行写 stdout。
- 测试：`tests/unit/test_spike_s4_lease.py`（WAL、参数校验、幂等提交、过期接管 + fencing、worker 等待租约过期、跳过已提交阶段）、`tests/integration/test_spike_s4_recovery.py`（真实子进程 `kill()`）。

**实测（手工复现，`tempfile.mkdtemp` 下独立库）**

```text
w1（owner=w1, lease_ttl=2.0, stage_delay=0.6, --once --enqueue s1 s2 s3 --task-id ST-CRASH-1）
  task_created → task_claimed(attempt=1) → s1 started → s1 committed → s2 started
  ← 此时 kill() w1
崩溃后快照：status=running, attempts=1, committed=[s1@w1], runs=[s1 committed, s2 started]

w2（owner=w2, lease_ttl=2.0, --stage-delay=0.1, --poll-interval=0.05, --once；耗时 2.24s，等旧租约过期）
  task_claimed(attempt=2) → stage_skipped(s1, already_committed) → s2 started/committed → s3 started/committed
恢复后快照：status=done, attempts=2, stage_cursor=3
  committed=[(s1,w1,1),(s2,w2,2),(s3,w2,2)]
  effects  =[(s1,"s1:w1:1"),(s2,"s2:w2:2"),(s3,"s3:w2:2")]
  runs     =[(s1,w1,committed),(s2,w1,abandoned),(s2,w2,committed),(s3,w2,committed)]   ← s1 仅执行 1 次
  journal_mode=wal
```

**关键约束（写进 MS1 设计）**

- **租约 TTL 必须大于单阶段执行耗时**：手工首测用 `lease_ttl = stage_delay = 0.6`，worker 自身提交阶段时租约恰好过期，被 fencing 拒绝（`LeaseLostError`）直接崩溃。spike 通过「TTL 1.5–2.0s > 阶段 0.35–0.6s」规避；**MS1 必须实现租约心跳续租**（长阶段/编译阶段超过 TTL 时周期性 `lease_until = now + ttl`），并把租约丢失映射为任务回到可接管状态而非进程崩溃。
- 幂等提交用唯一主键 + `INSERT OR IGNORE`，与事件/审计「append-only + 阶段提交唯一键」可以先照此落地；正式表用 Alembic 迁移，字段命名对齐契约 `Stage / Task / Event`。
- 生产上「杀控制进程」重启后的接管直接沿用：启动时无需清理租约，等 `lease_until` 过期后新 worker 自然认领；若希望立即恢复，可在启动时把 `lease_owner = 自己` 的租约清零（仅限单实例）。

## 变更清单

| 文件 | 说明 |
|---|---|
| `docker/runner.Dockerfile` | 真实锁定 Runner 镜像（runner 组 + Chromium，非 root，双入口说明） |
| `backend/pyproject.toml` / `backend/uv.lock` | `dev` 加 `playwright==1.56.0`；新增 `runner` 组（`playwright==1.56.0`、`browser-use==0.11.1`、`pydantic-settings>=2,<3`） |
| `backend/traceproof/spikes/__init__.py` `browser_env.py` `s1_env.py` `s2_thin_runner.py` `s4_lease.py` | S1–S4 原型与 CLI |
| `backend/traceproof/api/app.py` / `api/spike_routes.py` | S3：`lifespan` 内嵌 worker（env 门控）+ `/api/spike/tasks` |
| `examples/spikes/s2_manifest.json` | S2 3 条演示用例清单 |
| `backend/tests/unit/test_spike_s2_runner.py` `test_spike_s4_lease.py` `test_spike_routes.py` | 新增 3 个单元测试文件（+33 用例，unit+contract 合计 172） |
| `backend/tests/integration/conftest.py` `test_spike_s1_env.py` `test_spike_s2_shards.py` `test_spike_s3_host_worker.py` `test_spike_s4_recovery.py` | 共享 demo SUT 夹具 + S1–S4 集成测试（+6 用例，integration 合计 26） |
| `Makefile` | `test-int` 改为 `uv run --directory backend --group runner pytest -q tests/integration`（S1 校验需要 runner 组） |
| `README.md` / `docs/reports/spike-g0-6-report.md` | 状态与 G0-6 章节；本报告 |

## 对后续里程碑的输入

- **MS1（G1-1 ~ G1-5）**：SQLite WAL + 租约 + 唯一键阶段提交按 `s4_lease.py` 语义正式化（Alembic 迁移、租约心跳、状态机 `task_transition()`）；S3 的 lifespan + 内嵌 worker 模式转为正式（去掉 env 开关）；`audit verify` 的哈希链沿用事件 append-only 思路。
- **MS2（G2-1）**：`s2_thin_runner.py` 的 deadline / 分片 / 证据目录结构直接演进；证据写入改为内容寻址 + Evidence Pack 契约。
- **MS3（G3-5）**：browser-use Adapter 锁 `0.11.1`；`BrowserProfile(enable_default_extensions=False)`；探索预算用 `agent.run(max_steps=…)` + 外层时间上限；`ScriptedChatModel` 作为适配层单测替身（不依赖模型 Key）。
- **风险登记回写**：R2 失败分支（回退单进程）不触发；R3 版本冲突不触发（0.11.1 可用，锁文件已固化），但记录 2 个 API 适配点（动态 ActionModel、默认扩展开关）。

## 本机环境备注（不进仓库）

- 本机 Chromium 为手动解压到 `%LOCALAPPDATA%\ms-playwright\`（`chromium-1194` / `ffmpeg-1011` / `winldd-1007`），用 `channel="chromium"` 启动（缺 bundled headless shell）。其他机器直接执行：
  ```bash
  uv run --directory backend playwright install chromium   # 或 --group runner
  ```
- 未提交改动：`docs/design/prototype/index.html`（他人既存改动，与本工作包无关，未纳入本次提交）。
