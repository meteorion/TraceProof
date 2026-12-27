# TraceProof 运维手册（安装 / 启动 / 升级 / 备份恢复 / 打包）

适用版本：`v0.1.0`（本地带偏差发布 tag，发布版本号 `0.1.0`；基于 `720de3c` + 发布收口提交；G6-3 / T6-2 交付，T6-4 文档同步，T6-6 收口，2026-12-27）。
范围：本机单用户部署（控制面 + demo SUT），Windows PowerShell 与 Linux/macOS bash 双路径。
文档归属：本手册、已知限制与安装/运维脚本由 T6-2（G6-3）交付并已合入；`README.md` 的最终合并与发布文档索引由 T6-4（G6-4）负责；`Makefile` 共享目标由 Integrator 维护。两份文档中所有 `make` 入口均已按当前 `Makefile` 核对。

## 1. 前置条件与端口

| 项 | 要求 / 默认值 |
|---|---|
| Python / uv | Python 3.12（uv 管理，`backend/.python-version`）；uv ≥ 0.11（本次验证 0.11.31） |
| Node / pnpm | 仅构建前端需要：Node 22 + pnpm 9（本次验证环境是 Node v24.15.0 / pnpm 9.14.4，构建通过；Dockerfile 构建阶段固定 `node:22-slim`） |
| Docker | 可选；仅用于 `docker compose` 栈与 runner 沙箱。未装 Docker 时 `doctor` 的 `docker` 会报告，demo/eval 不依赖 Docker |
| 控制面 | `http://127.0.0.1:8765`（`config.toml` `[server]`，`TRACEPROOF_HOST` / `TRACEPROOF_PORT` 可覆盖） |
| demo SUT | `http://127.0.0.1:8790`（`scripts/start_local.py` 默认同时拉起 `examples/demo-sut/server.py`） |
| 浏览器 | Playwright Python Chromium（用于浏览器回归 / 探索；`doctor` 检查） |
| 模型 | `[model].provider = "openai_compatible"`；默认 `base_url = https://tokens.store/v1`；真实调用需要密钥 |

可写路径与数据默认位置（相对路径按**后端进程 cwd** 解析；`uv run --directory backend ...` 与 `scripts/start_local.py` 下 cwd 为 `backend/`）：

| 数据 | 默认位置 | 备份脚本默认 |
|---|---|---|
| SQLite 状态库 | `backend/data/traceproof.db` | 同左 |
| 证据根 | `backend/data/evidence/` | 同左 |
| cases-repo | `examples/cases-repo/` | 同左 |
| 配置 | `config.toml`（仓库根） | 同左（`--no-config` 可跳过） |
| 前端产物 | `web/dist/`（后端单进程静态托管） | 不在备份内（可由安装/构建重建） |
| Docker 卷 | 命名卷 `traceproof-data` 的 `/var/lib/traceproof/` | 需在容器内/卷上另行执行 |

## 2. 一键安装

从仓库根执行。脚本不依赖 `make`：

```bash
# 等价 Makefile 入口（make 会调用同一组脚本）
make setup          # 等价于下文的 install.ps1 / install.sh（scripts/setup.py）
make install        # 仅同步后端依赖 + 安装前端依赖（不构建 web/dist、不跑 doctor）
```

PowerShell（Windows）：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
# 或已允许执行策略时： .\scripts\install.ps1
```

Linux / macOS：

```bash
chmod +x scripts/*.sh            # 从 zip 解压后补执行位
./scripts/install.sh
```

`scripts/setup.py` 顺序执行并分段计时：

1. `uv sync --frozen --directory backend`（默认 dev 组，含测试/契约工具）。
2. `pnpm --dir web install --frozen-lockfile` + `pnpm --dir web build` → `web/dist`。
3. `uv run --directory backend playwright install chromium`（失败只告警，不中断；doctor 会报告）。
4. `uv run --directory backend traceproof doctor`，退出码即 doctor 退出码（有 FAIL = 1）。

可选参数（传给 `setup.py`）：`--skip-backend`、`--skip-web`、`--skip-browser`、`--skip-doctor`、`--doctor-best-effort`、`--repo PATH`。
`--doctor-best-effort` 仅用于尚未配好模型/Docker 的环境先完成安装，此时 doctor 失败仍返回 0，后续须补到全绿。

> 也可直接执行 `uv run --directory backend python ../scripts/setup.py`（跨平台，不经过 shell 包装脚本）。

### 安装实测（非全新机器，干净临时副本）

2026-12-27 把仓库复制到临时目录（`%TEMP%\tp-g63\clean`），按上述脚本执行：

- 完整耗时 **11.7s**；`doctor` **7/7 PASS**（模型检查指向本地 stub `http://127.0.0.1:18999/v1`，`AI_DASHSCOPE_API_KEY=stub-key` 仅用于体检；未使用真实密钥）。
- 分段（脚本内计时）：`uv sync` 0.1s、`pnpm install` 1.1s、`pnpm build` 1.2s、Chromium 安装 0.9s、`doctor` 6.3s。（`python-multipart` 已为直接依赖，后续同步不再需额外补装。）
- **边界**：uv / pnpm / Playwright 缓存是热的，不是裸机冷启动；未换真机；本次环境 Python 3.12.13 / uv 0.11.31 / SQLite 3.53.1 / Node v24.15.0 / pnpm 9.14.4 / Docker Engine 29.6.2。冷缓存首次下载工具链、Playwright Chromium 与 npm 依赖会显著更久（具体时长未测）。

## 3. 首次启动与 demo 流程

默认单命令拉起 demo SUT（背景子进程）与控制面（前台）：

```powershell
# Windows，仓库根
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

```bash
# Linux / macOS
./scripts/start.sh
```

`start_local.py` 默认：demo SUT `127.0.0.1:8790` → 控制面 `127.0.0.1:8765`；等待 `/api/health` 就绪后打印
`控制面已就绪：http://127.0.0.1:8765/api/health；按 Ctrl+C 停止`。前台保持运行并转发日志到终端；Ctrl+C 停止控制面并清理 demo SUT。退出时对子进程树执行 Windows `taskkill /T /F`、POSIX `killpg`。

常用选项（均可与包装脚本连用）：

```text
--port 8765           控制面端口          --host 127.0.0.1    监听地址（默认仅回环）
--demo-port 8790      demo SUT 端口       --no-demo           不拉起 demo SUT
--config PATH         显式配置            --demo-base-url URL 覆盖 runner.demo_base_url
--db PATH             TRACEPROOF_STORAGE__DB_PATH
--evidence-root PATH  TRACEPROOF_EVIDENCE__ROOT
--cases-repo PATH     TRACEPROOF_CASES_REPO
--docker              改走 docker compose（见 §9）
```

```bash
# 等价 Makefile 入口（仓库根）
make start                      # 默认同时拉起 demo SUT 与控制面
make start ARGS=--no-demo       # 不拉起 demo SUT；ARGS 透传给 scripts/start_local.py
make dev                        # 开发模式：控制面 8765 + Vite dev server 5173
```

验证与 demo（另开终端）：

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/health
# {"status":"ok","service":"traceproof","version":"0.1.0"}
$eval = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/evals `
  -ContentType application/json -Body '{"benchmark":"seed-demo","repeat":1}'
$eval
Invoke-RestMethod http://127.0.0.1:8765/api/evals
```

```bash
curl -s http://127.0.0.1:8765/api/health
curl -s -X POST http://127.0.0.1:8765/api/evals \
  -H 'Content-Type: application/json' -d '{"benchmark":"seed-demo","repeat":1}'
curl -s http://127.0.0.1:8765/api/evals
```

- 浏览器打开 `http://127.0.0.1:8765/`（单进程托管 `web/dist`，按 `#/overview` 等 hash 路由）。`#/eval` 页按设计只读，评测通过 API 触发（`POST /api/evals`）并轮询 `/api/evals`。
- 2026-12-27 干净临时副本实测（端口 `18765` / `18790`，临时 DB）：从启动到 `/api/health` 就绪 **6.93s**；demo SUT `18790` HTTP 200；`POST /api/evals` 的 `EVAL-261227-001` 在 **3.57s** 内完成，`detection_rate=1.0`、`false_positive_rate=0.0`、`evidence_completeness=1.0`、`cost_usd=0.0`、`repeat_consistency=1.0`；从启动到评测完成共 **10.59s**。端到端远低于 30 分钟，但不含冷缓存下载。
- 退出后确认端口释放：`Get-NetTCPConnection -LocalPort 18765,18790 -State Listen -ErrorAction SilentlyContinue`（Linux：`ss -ltn | grep -E ':(8765|8790)'`）。

独立验证时不要占用正在运行的共享实例端口（8765 / 5173 / 8790）；用 `--port` / `--demo-port` 与 `--db` 隔离（见 §7 演练）。

## 4. 停止、日志与健康检查

- **停止**：前台 `start.*` 中按 `Ctrl+C`。后台/异常残留按 §10 检查端口并清理进程树。
- **日志**：
  - 控制进程：应用结构化 JSON 日志写 **stderr**（`traceproof/logging.py` 的 `StreamHandler`），uvicorn 访问日志随进程输出；无内置文件落盘与轮转。
  - 本地重定向示例：`./scripts/start.sh > run.log 2>&1` 或 `.\scripts\start.ps1 *> run.log`；长期运行请自配 logrotate / Windows 计划任务。
  - 操作记录：`GET /api/tasks`、任务详情、事件/审计；`uv run --directory backend traceproof audit verify` 校验事件/审计哈希链。
- **健康检查**：`GET http://127.0.0.1:8765/api/health` 返回 200 与 `{"status":"ok","service":"traceproof","version":"0.1.0"}`；Web 顶栏每 15s 轮询同一端点。Docker 镜像内置 `HEALTHCHECK`（同端点，30s 间隔、20s start-period、3 次重试）。
- **doctor**：`uv run --directory backend traceproof doctor [--json]`。7 项：`python / uv / sqlite / build_chain / playwright / docker / model`；有 FAIL 退出码 1。`model` 对非本地 `base_url` 需要环境变量（默认名见 `config.toml` `[model].api_key_env`，当前为 `AI_DASHSCOPE_API_KEY`）并探测 `GET {base_url}/models`。
- **停止 Docker 栈**：`docker compose -f docker/compose.yaml down`（保留卷）；`down -v` 会删除 `traceproof-data` 卷（DB / 证据 / cases-repo 全丢，先备份）。

## 5. 配置、数据与密钥位置

- 配置：`config.toml`（仓库根）；`TRACEPROOF_CONFIG` 可指向其他文件。环境变量覆盖规则：`TRACEPROOF_<SECTION>__<FIELD>`；快捷别名 `TRACEPROOF_HOST`、`TRACEPROOF_PORT`（别名优先）；未知键/错误键名直接报错。示例：`TRACEPROOF_STORAGE__DB_PATH`、`TRACEPROOF_EVIDENCE__ROOT`、`TRACEPROOF_CASES_REPO`、`TRACEPROOF_RUNNER__DEMO_BASE_URL`。
- 数据：见 §1 表。SQLite 为 WAL，单机单写；同一 DB 不要并行跑两个控制进程。
- 模型密钥（不写 `config.toml`）：按优先级解析
  1. 环境变量 `config.model.api_key_env`（当前默认 `AI_DASHSCOPE_API_KEY`）；
  2. OS keychain：service = `config.secrets.service_name`（默认 `traceproof`），username = `config.secrets.model_key_name`（默认 `model.default.api_key`）。
  容器（无 OS keyring）只能用环境变量。向 keyring 写入示例（在 `backend/` 环境执行，避免进入 shell 历史/日志）：
  `uv run --directory backend python -c "import keyring; keyring.set_password('traceproof','model.default.api_key', input('API key: '))"`（交互输入，不要把密钥写在命令行参数或配置文件里）。
- 项目 / 凭据：经 Web「数据源」页面或 API 写入 SQLite；密钥本体进 `KeyringVault`（OS keychain），DB 仅存 `secret_ref`（`keyring:<service>:<key>`）；keyring 失败返回 `secret_store_failed` / HTTP 500。
- 备份文件：默认 `backups/traceproof-backup-<UTC时间>.tar.gz`；其中**含明文 config 与 SQLite/证据**，请限制目录权限并单独加密/保管。

## 6. 升级

1. **先备份**（§7）：`scripts/backup.*` 产出 tar.gz；确认退出码 0 与归档可读。
2. 停止服务（§4），确保没有控制进程写 DB。
3. 更新代码到目标版本（git pull / 解压新发布包），保留 `config.toml` 与数据目录。
4. 运行 `scripts/install.ps1` / `scripts/install.sh` 重新同步依赖、构建前端并体检。
5. 需要时显式迁移：`uv run --directory backend traceproof db upgrade`（Alembic 到 head；先备份）。
6. 启动（§3），检查 `/api/health`、`doctor`、`GET /api/evals` 历史可见、再跑一次 demo 评测。
7. 回滚：停止服务 → 旧版本代码 + 恢复升级前备份到新目录（§7）→ 用恢复目录的数据启动。迁移不提供自动降级，回滚依赖备份。

无内置的 Windows 服务 / systemd unit / 开机自启安装；长期运行请用宿主进程管理器（systemd、NSSM、Task Scheduler）或 Docker compose 的 `restart: unless-stopped`。

## 7. 备份与恢复

脚本只依赖 Python 标准库；SQLite 用在线 `backup()` API（不直接拷贝 WAL 文件，可在控制进程运行时备份）。证据与 cases-repo 按目录复制（**不是**跨组件事务快照：在备份过程中新增/修改的证据文件不保证与 SQLite 同一时点；严格一致性请先停写/停服务）。`web/dist` 不进备份。

### 备份

```bash
# Makefile 入口（仓库根；BACKUP_OUT 省略时使用脚本默认输出）
make backup BACKUP_OUT=/backup/traceproof-20261227.tar.gz
```

```powershell
# Windows（仓库根；参数相对当前目录解析，建议用绝对路径）
.\scripts\backup.ps1 --out D:\backup\traceproof-20261227.tar.gz
```

```bash
# Linux / macOS
./scripts/backup.sh --out /backup/traceproof-20261227.tar.gz
```

等价的显式路径（演练/自定义部署）：

```bash
uv run --directory backend python ../scripts/backup.py \
  --db <db> --evidence <evidence-dir> --cases-repo <cases-repo-dir> \
  --config <config.toml> --out <backup.tar.gz>
```

选项：`--repo`、`--db`、`--evidence`、`--cases-repo`、`--config`、`--no-config`、`--out`。省略时使用 §1 默认位置（并尊重 `TRACEPROOF_STORAGE__DB_PATH` / `TRACEPROOF_EVIDENCE__ROOT` / `TRACEPROOF_CASES_REPO` / `TRACEPROOF_CONFIG` 环境变量）。退出码非 0 即失败；缺少 DB 或无显式要求的 config 不存在时返回 2。

归档内容：`data/traceproof.db`（SQLite 在线快照，`integrity_check=ok`）、`data/evidence/**`（若存在）、`cases-repo/**`（若存在，含 `.git`）、`config.toml`（除非 `--no-config`）、`manifest.json`（创建时间、组件、文件清单与 SHA-256、SQLite 完整性信息）。当前**不加密**、不签名。

### 恢复

恢复总是解包到目标目录（不直接覆盖运行中的 DB），先校验再落盘：

```bash
# Makefile 入口（仓库根；ARCHIVE 必填，DEST 可选，FORCE=1 追加 --force）
make restore ARCHIVE=/backup/traceproof-20261227.tar.gz DEST=/restore/traceproof-20261227
make restore ARCHIVE=/backup/traceproof-20261227.tar.gz DEST=/restore/traceproof-20261227 FORCE=1
```

```powershell
# Windows：恢复到新的空目录（推荐）
.\scripts\restore.ps1 --archive D:\backup\traceproof-20261227.tar.gz --dest D:\restore\traceproof-20261227
```

```bash
# Linux / macOS
./scripts/restore.sh --archive /backup/traceproof-20261227.tar.gz --dest /restore/traceproof-20261227
```

行为与安全约束：

- 只接受白名单成员（`data/traceproof.db`、`data/evidence/**`、`cases-repo/**`、`config.toml`、`manifest.json`）；拒绝绝对路径、`..`、链接、设备文件。
- 逐文件校验 `manifest.json` 的大小与 SHA-256，并复算恢复出的 SQLite `integrity_check`。
- 目标为非空目录且未加 `--force` → 退出码 3，不动目标；归档/清单/完整性校验失败 → 退出码 4。
- `--force` 仅在归档**通过全部校验后**才清空目标目录再恢复（不会先删数据）；仍建议先恢复到一个新目录验证。
- 成功时打印一组隔离端口启动命令（`--config <dest>/config.toml --db <dest>/data/traceproof.db --evidence-root <dest>/data/evidence --cases-repo <dest>/cases-repo --port 18765 --demo-port 18790`）。原配置中的 DB 路径是相对路径，启动时务必像示例一样显式覆盖 DB / 证据 / cases-repo，避免仍指向生产数据。
- 不要对正在运行的共享实例数据目录执行恢复或 `--force`。

恢复后的验证步骤：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1 `
  --config "<dest>\config.toml" --db "<dest>\data\traceproof.db" `
  --evidence-root "<dest>\data\evidence" --cases-repo "<dest>\cases-repo" `
  --port 18765 --demo-port 18790
Invoke-RestMethod http://127.0.0.1:18765/api/health
Invoke-RestMethod http://127.0.0.1:18765/api/evals
```

### 演练记录（2026-12-27，全部使用临时目录与临时 DB，未触碰共享实例 8765/5173/8790）

1. **首次备份/恢复演练**（临时 DB + 42 个证据文件 + 临时 cases-repo；仓库根 `config.toml` 一并备份）：
   - 备份：46 个文件，归档 26,566 字节，工具计时 0.22s（墙钟约 0.49s），SQLite `integrity_check=ok`；归档 SHA-256 `c462bba...`。
   - 恢复到全新目录：工具计时 0.31s（墙钟约 0.61s）；恢复后启动控制进程 → `/api/health` 200，历史评测 `EVAL-261227-001` 可查询。
   - 对非空目录不带 `--force`：退出码 3、原文件保留。
2. **`--force` 安全性复测（本次脚本最终版）**：
   - 非空目录不带 `--force`：退出 3，`keep.txt` 保留。
   - 伪造缺少 `manifest.json` 的 `bad.tar.gz` + `--force`：退出 4，`keep.txt` **仍保留**（修复了此前“先清空后校验”的隐患）。
   - 合法归档 + `--force`：退出 0，恢复 46 个文件（0.32s），DB 573,440 字节，`manifest.json` 存在，旧文件被替换。
   - 用最终脚本恢复出的目录启动隔离实例（`18766/18791`）：**3.95s** 健康就绪，`GET /api/evals` 返回 1 条（演练产生的评测），`GET /api/tasks` 返回 0 条。
3. 质量门：`uv run --directory backend python -m py_compile ../scripts/{setup,start_local,backup,restore,package}.py` 通过；`ruff check ../scripts` 全绿。

## 8. 打包与分发

```bash
# Makefile 入口（仓库根；OUT 可选）
make package OUT=release/traceproof.zip

# 仓库根；默认先构建 web/dist，再生成确定性 zip
uv run --no-project python scripts/package.py
# 指定输出 / 跳过构建
uv run --no-project python scripts/package.py --out release/traceproof.zip --skip-build
```

- 收集 `git ls-files` 加未忽略的新增文件，排除 `.git`、虚拟环境、`node_modules`、缓存、数据、备份、旧发布物；然后重新加入本次构建的 `web/dist`。因此**首次打包前须保证 `.venv`/依赖可运行（脚本会调用 `pnpm build`）**，`--skip-build` 要求已有 `web/dist`。
- zip 内所有条目时间戳固定为 2020-01-01 00:00:00、权限 0644、按路径排序，附带 `PACKAGE-MANIFEST.json`（提交号、dirty 状态、文件清单与 SHA-256）与 `<zip>.sha256`。同一源树与 `web/dist` 重复打包字节一致。
- 实测（2026-12-27，397 个文件的快照，含本文件与 `docs/known-limitations.md`、`scripts/*`、`docker/control.Dockerfile`）：带构建与 `--skip-build` 两次打包得到相同字节数与相同 SHA-256，压缩包内同时含 `PACKAGE-MANIFEST.json` 与 `.sha256` 旁文件。此后任何改动都会改变哈希，以仓库实际重新执行输出为准（本文件不内嵌最终归档哈希，避免自引用）。
- 解压后按 §2、§3 安装/启动；发布包不是 wheel/安装器，也不含密钥与数据。

## 9. Docker 控制面

资产：`docker/control.Dockerfile`（多阶段：`node:22-slim` 构建 `web/dist` → `python:3.12-slim` + uv 0.11.31 运行后端）、`docker/compose.yaml`（control + demo-sut，**只发布到 `127.0.0.1`**）、`docker/control.Dockerfile.dockerignore`。控制面镜像以非 root `traceproof`（uid 10001）运行，默认 `TRACEPROOF_CONFIG=/app/config.toml`，数据卷 `/var/lib/traceproof`（`traceproof.db`、`evidence/`、`cases-repo/`），`EXPOSE 8765`，内置 `HEALTHCHECK` 调 `/api/health`，入口 `python -m traceproof start`。镜像**不含** Chromium / Playwright / browser-use / runner 依赖，也不装 Docker CLI；浏览器任务由 `docker/runner.Dockerfile` 的 runner 镜像承担。

```bash
# 仅构建控制面镜像（仓库根）
docker build -f docker/control.Dockerfile -t traceproof-control:local .
# 一键栈（control + demo-sut；需构建成功且 8765/8790 空闲）
docker compose -f docker/compose.yaml up --build
docker compose -f docker/compose.yaml logs -f control
docker compose -f docker/compose.yaml ps
# 停止（保留数据卷）
docker compose -f docker/compose.yaml down
```

- 密钥通过宿主机环境变量 `TRACEPROOF_MODEL_API_KEY` / `AI_DASHSCOPE_API_KEY` 传入 compose（容器内无 OS keyring）；未设置时控制面可启动，但需要模型的检查/调用会报缺密钥。
- 首次启动时命名卷里的 `/var/lib/traceproof/cases-repo` 为空（compose 把 `TRACEPROOF_CASES_REPO` 指向卷内路径），不会自动灌入仓库 `examples/cases-repo`；需要种子用例时先复制（镜像内 `/app/examples/cases-repo` 可作来源），或改用默认路径/自行初始化。此路径未做 compose 运行验证。
- 备份：在运行中的容器内执行 `/app/scripts/backup.py` 并输出到卷内（需自行挂载/拷出），或停止栈后用一次性容器对卷执行；等待 Docker 验证后再作为正式流程。
- **本次验证状态**：`docker compose -f docker/compose.yaml config --quiet` 通过（exit 0）；`docker info` 显示 Engine 29.6.2 可达；但 `docker build -f docker/control.Dockerfile -t traceproof-control:g6-3-test .` 在解析前端基础镜像时失败（约 30.9s）：
  `failed to resolve source metadata for docker.io/docker/dockerfile:1: ... dial tcp ... registry-1.docker.io:443 ... Docker Desktop has no HTTPS proxy`
  本地不存在 `node:22-slim`、`ghcr.io/astral-sh/uv:0.11.31`，加之网络/登录代理不可用，**控制面镜像未完成构建与运行验证**；compose 栈同样未拉起。恢复网络/代理并缓存基础镜像后需重新构建验证，勿把静态校验当作已运行证据。
- 已知设计边界：控制面容器内没有 Docker daemon / runner 镜像，默认 `runner.sandbox.enabled=false` 下生产回归会尝试在宿主进程执行 Docker 沙箱而非容器内，因此浏览器/真实执行需在宿主机或单独 runner 环境部署；`TRACEPROOF_RUNNER__DEMO_BASE_URL=http://demo-sut:8790` 只在沙箱网络白名单中有效（未验证）。

## 10. 故障排查

| 现象 | 处理 |
|---|---|
| `traceproof start` 导入即报 `RuntimeError: Form data requires "python-multipart" to be installed...` | 确认使用更新后的 `backend/pyproject.toml`（已将 `python-multipart==0.0.37` 列为直接依赖）并重新执行 `uv sync --frozen --directory backend`。旧锁文件/旧虚拟环境需重新同步。 |
| 启动报端口被占用 / 页面 8765 打不开 | 8765 或 8790 已被本机其他 TraceProof 实例占用。不要重启共享实例；用 `--port 18765 --demo-port 18790 --db <临时DB>` 隔离，或先按业务需要正常停止旧实例（§4）。 |
| 进程退出后端口仍被 Python 占用 | 旧版本/异常终止可能遗留 demo SUT 子进程。查监听：`Get-NetTCPConnection -LocalPort 8790 -State Listen`（Linux `ss -ltnp \| grep 8790`）；确认是 TraceProof 临时实例 PID 后 `taskkill /PID <pid> /T /F`（POSIX `kill <pid>`，必要时 `-9`）。当前 `start_local.py` 已在退出时用进程树终止，首次失败场景的残留已修复并验证清理；但交互式 Ctrl+C 路径未单独自动化测试。 |
| `doctor` 的 `model` FAIL：缺模型 API Key | 按 `config.toml` 的 `[model].api_key_env`（当前默认 `AI_DASHSCOPE_API_KEY`）设置环境变量并重启终端/进程；或写入 OS keychain（§5）。`base_url` 是 `127.0.0.1` / `localhost` 时本地 stub 可不带 key。README 已同步为读取 `api_key_env`，`TRACEPROOF_MODEL_API_KEY` 仅在代码默认值/显式改配置时生效。 |
| `doctor` 的 `playwright` FAIL | `uv run --directory backend playwright install chromium`；确认版本为锁定的 1.56.0。 |
| `doctor` 的 `docker` FAIL / `build` 无网络 | 启动 Docker Desktop；若在受限网络，配置代理或预拉取镜像后重试 `docker compose build`。registry 不可达时镜像无法构建（见 §9）。 |
| `doctor` 的 `build_chain` WARN / 页面无前端 | 执行 `pnpm --dir web install --frozen-lockfile && pnpm --dir web build`（或 `scripts/install.*` 除 `--skip-web`）。`web/dist` 不存在时根路径提示未构建。 |
| `doctor` 的 `sqlite` / `storage` / 启动报 DB 锁 | 确认只运行一个控制进程使用同一 DB；停止进程并备份；执行 `uv run --directory backend traceproof db upgrade`；SQLite WAL 文件（`-wal`/`-shm`）随 DB 同目录存在，备份请用脚本而非拷贝单文件。 |
| OS keyring / 凭据保存报 `secret_store_failed` | 当前会话无可用 keyring（如无桌面会话、容器）。改用环境变量提供模型密钥；项目凭据需在有 keyring 的宿主会话中配置。不要把明文密钥写入 `config.toml`。 |
| 恢复报“目标目录非空” | 退出码 3：换新目标目录，或确认归档可用后加 `--force`（会清空目标）；不要对生产数据目录用 `--force`。归档损坏/缺 manifest 时退出码 4，现有数据不会被清空。 |
| 启动后 API 报配置错误 | 检查 `config.toml` 键名/层级与 `TRACEPROOF_*` 环境变量；未知键会被拒绝。`start_local` 的 `--port`/`--host` 通过 `TRACEPROOF_PORT`/`TRACEPROOF_HOST` 传入，一般无需手改配置。 |
| PowerShell 执行脚本被策略拦截 | 用 `powershell -ExecutionPolicy Bypass -File .\scripts\<name>.ps1`。包装脚本为 ASCII，Python 输出设置 UTF-8；如终端仍乱码，先 `chcp 65001` 或使用 Windows Terminal / pwsh 7。 |
| Docker `down` 后数据消失 | `down -v` 删除命名卷。日常停止只用 `down`；升级/重建前先备份。 |

## 11. 验证环境与未验证边界（G6-3）

- 已验证：干净临时副本的完整安装（热缓存 11.7s）与 7/7 doctor（本地模型 stub，无真实密钥）；干净临时 DB 启动（6.93s 健康）+ demo/eval 完成（3.57s，总 10.59s）；备份 + 恢复 + 恢复后启动/API 查询；恢复脚本拒绝/强制/坏归档安全路径；打包脚本成功且两次产物哈希一致；`py_compile` + `ruff check scripts` 全绿；`docker compose config --quiet` 通过。
- 未验证 / 明确边界：真实新机器或冷缓存安装耗时；Linux/macOS bash 脚本的实际执行（本机只有 WSL stub、无发行版，`bash -n` 无法运行；`.sh` 仅按与 `.py` 相同的逻辑做了静态核对）；控制面 Docker 镜像构建与 compose 运行（registry 无网络，见 §9）；真实模型调用与真实环境开关（默认关闭，按项目门禁未开启）；交互式 Ctrl+C 全套自动化测试；非默认配置/路径含空格或非 ASCII 的兼容性。
- 共享开发实例（8765 / 5173 / 8790）在本次验证中未被停止或重启；所有演练控制在临时目录、临时 DB、临时端口。
