# TraceProof 已知限制清单（G6-3 / T6-2 汇总，T6-4 文档同步）

2026-12-27 从代码、`config.toml`、README 与执行计划核对汇总（T6-4 同步后复查）。每条给出**依据 / 影响 / 缓解**；标注“未验证”的项不得当成已运行能力。安装与运维步骤见 `docs/operations.md`，发布边界见 `docs/release-notes-v0.1.0.md`，偏差登记见 `docs/architecture-deviations.md`。

## 1. 部署与安全边界

1. **单用户、仅本机回环、无认证/RBAC/多租户**
   - 依据：`config.toml:9` `host = "127.0.0.1"`（Phase 0 仅绑定本机回环）；`README.md:3` 定位“自用、本地优先”；`docs/architecture-optimization-v0.3.md` 明确不暴露公网、不做多租户鉴权；`backend/traceproof/api/app.py` 未发现认证/CORS 中间件；`docker/compose.yaml:22,49` 只发布 `127.0.0.1`。
   - 影响：任何能访问该端口/宿主机账号者可读取项目、证据、触发评测/任务；不能直接给团队或公网使用。
   - 缓解：只监听 `127.0.0.1`，远程访问走 SSH 隧道/VPN，不外露 8765/8790；共享主机上靠 OS 账号/文件权限隔离。公网化需要另行设计认证、授权与审计，超出当前版本。

2. **真实环境默认关闭，默认只允许 demo SUT；沙箱默认关闭**
   - 依据：`config.toml:19` `runner.allow_real_env = false`；`:21` `demo_base_url = "http://127.0.0.1:8790"`（Phase 0 唯一允许目标）；`:24` `sandbox.enabled = false`；V8 门禁通过前不得开启（配置注释与门禁记录）。
   - 影响：开箱即用只能对 demo/受控目标做演示；不能直接验证真实业务系统。
   - 缓解：按计划先过 V8 沙箱门禁；开启真实环境需同时启用并配置 runner 沙箱镜像（`docker/runner.Dockerfile`，本次未改），并走审批/白名单。

3. **仅支持 OpenAI 兼容模型网关；真实模型调用需外部密钥与网络**
   - 依据：`config.toml:49-59` `provider = "openai_compatible"`、`base_url = "https://tokens.store/v1"`、默认模型 `deepseek-v4.1-flash-1214`、`api_key_env = "AI_DASHSCOPE_API_KEY"`；`backend/traceproof/gateway/secrets.py:3-4` 先环境变量后 keyring；`config.toml:34-36` 预算上限 `task_usd=1.0`、`day_usd=10.0`。
   - 影响：无密钥时 `doctor` 的 `model` 与真实生成/探索/评测会失败（本地 stub 除外）；不同网关兼容性与实际费用未在本任务验证。
   - 缓解：在运行环境设置 `AI_DASHSCOPE_API_KEY`（或改 `[model].api_key_env` 后设置新变量名），不要把密钥写进配置文件；成本敏感场景调整并关注 `[budget]`；离线演示使用本地 stub/demo 评测。

4. **密钥依赖 OS keychain，容器/无桌面会话不可用；模型密钥变量名以配置字段为准**
   - 依据：`config.toml:61-64` `secrets.provider = "keyring"`、`service_name = "traceproof"`、`model_key_name = "model.default.api_key"`；`backend/traceproof/core/secrets.py`（keyring 失败抛 `SecretStoreError`，API 返回 HTTP 500）；`config.toml` 的 `[model].api_key_env = "AI_DASHSCOPE_API_KEY"`（`backend/traceproof/config.py:124` 代码默认是 `TRACEPROOF_MODEL_API_KEY`，但默认配置显式设置了 `AI_DASHSCOPE_API_KEY`，实际以配置字段为准；README 已在 T6-4 同步，不再写成固定变量名）。
   - 影响：无 keyring 的服务器/容器保存项目凭据失败；设置非 `api_key_env` 指向的变量名会导致 `doctor` 仍报缺 key。
   - 缓解：模型密钥优先用 `config.model.api_key_env` 指向的环境变量；`docs/operations.md` §5 给出 keyring 写入方法；Docker compose 同时透传 `TRACEPROOF_MODEL_API_KEY` 与 `AI_DASHSCOPE_API_KEY`。

5. **控制进程无内置服务守护、日志无文件落盘/轮转**
   - 依据：`scripts/start_local.py` 前台运行并等待子进程；`backend/traceproof/logging.py:63` 使用 `StreamHandler` 输出到 stderr；仓库没有 systemd unit / Windows 服务安装脚本；`docs/operations.md` §4。
   - 影响：关终端即停；长期运行需自行重定向日志、处理磁盘占用与重启策略。
   - 缓解：本地开发用 `run.log` 重定向 + 手工轮转；生产试点用宿主进程管理器（systemd/NSSM/Task Scheduler）或 Docker compose `restart: unless-stopped`（compose 路径未运行验证）。

## 2. 功能边界与文档偏差

6. **生成阶段探索任务不独立；diagnose / reconcile 等未实现**
   - 依据：`docs/project-execution-plan.md:85-88`、`:648`：生成阶段只以 `entry=prd` 为当前唯一入口；诊断/对账/独立 explore 属后续阶段。MS5 落地的真实 browser-use 链路仅用于 `ExploreDemoPage` / `/api/explore-demo/*` 演示页及生成验收中的可选探索入口，没有独立 `explore` 任务编排/路由。
   - 影响：不能把当前版本当作完整的“独立探索任务”编排器；演示页跑通不等同于探索任务闭环/回流候选。
   - 缓解：按现有 `generate`（PRD 入口）→ `regression` → `report` 流程使用；README 与 `docs/browser-use-upgrade.md` 已标明能力边界。

7. **评测 Web 页只读，评测需由 API/CLI 触发**
   - 依据：`web/src/pages/EvalPage.tsx:1-4` 注明评测页只读，通过 API 触发；`traceproof eval --help` 与 `make bench` 已指向真实评测实现（`EVAL-261227-004` 记录）：`eval [--benchmark seed-demo] [--repeat N] [--start]` 创建并启动评测，报告/列表由 API/页面只读展示；CLI `run`/`report get`/`evidence` 在 T6-4 帮助核对时均已实现。
   - 影响：不能在评测页点击发起评测；初次使用者可能误以为页面无功能而漏掉 CLI/API 入口。
   - 缓解：按 `README.md` 或 `docs/operations.md` §3 用 `traceproof eval` / `make bench` / `POST /api/evals` 触发，页面仅作只读查看；T6-4 已同步文档消除旧“骨架”描述。

8. **cases-repo 是本地 Git 目录，无远端同步/合并冲突处理；单写者**
   - 依据：`docs/architecture-optimization-v0.3.md`（cases-repo 本地 Git 单写者约定）；`config.toml` 无远端配置；`scripts/backup.py` 直接打包该目录（含 `.git`）。
   - 影响：多机/多人并行编辑不会自动合并；仓库误删会影响用例血缘，需靠备份恢复。
   - 缓解：备份包含 `cases-repo/.git`；只允许单控制进程写入；多机协作需自行建远端、人工合并并遵守单写者。

9. **SQLite 单机单写、Worker/并行度有限；无 PostgreSQL/Redis/横向扩展**
   - 依据：`config.toml:12-19` 默认 `worker.concurrency = 1`、`runner.parallel = 2`；`backend/traceproof/orchestrator/` 为单控制进程内嵌 worker；`docs/architecture-optimization-v0.3.md` ADR-20 为单机/单写者设计。
   - 影响：吞吐受单机/单写者限制；不能多实例共享同一 DB 扩缩容；同一 DB 多控制进程会争锁/写冲突（未做该场景压测）。
   - 缓解：保持单控制进程；长任务/高并发试点前评估队列与分片；备份用 `backup.py` 的在线 SQLite API 而非拷贝 WAL 文件。

10. **前端单进程托管、Vite dev 仅开发用；Node 22 基线在本机未复现**
    - 依据：`README.md:38` 要求 Node 22 + pnpm 9（仅构建期）；`web/dist` 由 `app.py:181-183` 静态托管；本次在 Node v24.15.0 / pnpm 9.14.4 上构建通过，`docker/control.Dockerfile` 固定 `node:22-slim` 但镜像未能构建（registry 不可达）。
    - 影响：在非 Node 22 环境构建通过不能完全代表 Node 22；Docker 构建阶段的实际兼容性未验证。
    - 缓解：宿主构建使用 Node 22 LTS；CI/发布前在可访问 registry 的环境实际构建控制面镜像并在 Node 22 复跑 `pnpm build`。

## 3. 打包、依赖与平台缺口

11. **（已解决）`python-multipart` 直接依赖缺口**
    - 依据：G6-3 干净环境演练曾发现 `backend/pyproject.toml` 未直接声明该依赖，仅经 dev/runner 组间接带入；Integrator 已将其加入 `backend/pyproject.toml` 并刷新 `backend/uv.lock`，`scripts/setup.py` 与 `docker/control.Dockerfile` 的临时补装已移除。
    - 影响：无（保留本条以便追溯旧锁文件/旧虚拟环境升级时需重新 sync）。

12. **Linux/macOS bash 安装/启动脚本未实际执行**
    - 依据：本机为 Windows PowerShell，只有 WSL stub 且无发行版（`bash`/`wsl` 不可用）；`scripts/install.sh`、`start.sh`、`backup.sh`、`restore.sh` 只做了与 `.py`/PowerShell 同逻辑的静态核对；跨平台核心逻辑在 `.py` 脚本中刚在 Windows 实测。
    - 影响：Linux/macOS 首次运行可能暴露 shell 语法、执行位、编码或换行问题。
    - 缓解：脚本仅做薄 `exec uv run ...`；发布前在真实 Linux/macOS 跑一遍 `scripts/install.sh` + `start.sh` + backup/restore 冒烟；或直接调用等价 `.py` 命令（`uv run --directory backend python ../scripts/setup.py` 等）。

13. **“新机器 30 分钟内 doctor + demo”只做了热缓存干净临时副本验证**
    - 依据：本次在 `%TEMP%` 干净副本测得安装 11.7s、启动→健康 6.93s、评测完成 3.57s；但 uv / pnpm / Playwright 缓存来自本机既有环境，未换物理新机，未测冷缓存下载耗时；安装/启动均在 Windows 进行；模型检查使用本地 stub 而非真实模型。
    - 影响：真实新机（尤其网络慢、需下载 Node/uv/Chromium、无 key/Docker 时）30 分钟目标无直接实测证据；doctor 的 model/docker 项在真实新环境可能需额外排障。
    - 缓解：把工具链与 Playwright 浏览器预缓存/离线镜像纳入交付；按 `docs/operations.md` §2-§3 先在真实干净机复测并记录耗时；无 Docker 时用 `--doctor-best-effort` 先完成安装但须补到全绿再验收。

14. **Docker 控制面镜像与 compose 栈未实际构建/运行**
    - 依据：`docker compose -f docker/compose.yaml config --quiet` 通过；`docker build -f docker/control.Dockerfile` 因 `registry-1.docker.io` 不可达失败（`Docker Desktop has no HTTPS proxy`），本地也没有 `node:22-slim` 与 `ghcr.io/astral-sh/uv:0.11.31` 镜像；因此 Dockerfile 各 `RUN`、healthcheck、非 root 写卷权限、compose 启动顺序均未执行验证。
    - 影响：引用 `docker/control.Dockerfile` / `docker/compose.yaml` 时存在首次构建失败风险（网络、包安装、Playwright/none 字体、uv sync 选项等）。
    - 缓解：在可访问 registry 的机器执行 `docker compose -f docker/compose.yaml up --build`，确认 `/api/health` 与卷内数据；`docs/operations.md` §9 已给出命令和占位限制。另：控制面镜像不含 Chromium/Playwright/browser-use/runner 依赖与 Docker CLI，真实浏览器回归仍需 `docker/runner.Dockerfile` 的 runner 镜像/宿主机环境（compose 的 control 不能单独完成）。

15. **Docker compose 栈的 cases-repo 卷初始为空、固定端口**
    - 依据：`docker/compose.yaml:23-36` 将 `TRACEPROOF_CASES_REPO` 指向 `/var/lib/traceproof/cases-repo`（命名卷初始为空），未自动复制镜像内 `/app/examples/cases-repo`；端口写死 `127.0.0.1:8765:8765` 与 `127.0.0.1:8790:8790`。
    - 影响：首次 compose 启动后若直接跑依赖种子用例的流程可能无 cases；8765/8790 被占用时栈起不来（与本地开发实例冲突）。
    - 缓解：启动前把种子 cases 复制进卷（或按 `docs/operations.md` §9 手工初始化）；换端口用 compose override 文件（未验证）；本地验证时用独立端口/DB（本次演练即如此）。

16. **Windows 环境与交互路径的验证边界**
    - 依据：`scripts/*.ps1` 使用 `-ExecutionPolicy Bypass`；执行策略限制需显式绕过；PowerShell 5.1 默认编码为系统代码页，脚本已按 ASCII wrapper + Python 端 UTF-8 reconfigure 处理并验证中文输出正常；`start_local.py` 终止进程树用 `taskkill /T /F`，POSIX 用 `killpg` 仅静态核对；交互式 Ctrl+C 的完整清理未做自动化测试。
    - 影响：受限执行策略、非 UTF-8 控制台、路径含空格/非 ASCII 字符或 PowerShell 旧版可能出现脚本/输出问题；进程异常退出时仍可能需要手工清端口。
    - 缓解：使用 `powershell -ExecutionPolicy Bypass -File` 或 `pwsh`；终端 `chcp 65001`/Windows Terminal；异常残留按 `docs/operations.md` §10 查端口并清理；目录尽量使用简单路径（含空格/中文的路径本次未专门验证）。

## 4. 备份恢复限制

17. **备份不是加密的、不可跨组件事务一致、无自动保留策略**
    - 依据：`scripts/backup.py` 仅打包 tar.gz 与 SHA-256 manifest，无加密/签名；SQLite 用在线 `backup()` API 在某一时刻一致，但 evidence 与 cases-repo 是随后逐目录复制（未与 DB 锁同步）；脚本不清理旧归档；默认只备份仓库根 `config.toml`（自定义配置需 `--config` 或 `TRACEPROOF_CONFIG`）。
    - 影响：归档泄露即等于 DB/证据/配置泄露；备份期间并发新增/删除证据可能与 DB 快照不完全对应；磁盘可能被旧备份写满；自定义部署可能漏备份配置。
    - 缓解：归档存入受限目录或额外加密；严格一致性场景先停止写入/控制进程再备份（或不要求证据原子性）；自定义路径显式传 `--db/--evidence/--cases-repo/--config`；用外部 cron/计划任务定期备份并清理旧归档；定期做恢复演练（`docs/operations.md` §7）。

18. **恢复只校验归档完整性，不验证业务语义；`--force` 会清空目标**
    - 依据：`scripts/restore.py` 校验白名单路径、manifest 大小/SHA-256 与 SQLite `integrity_check`，并拒绝符号链接/设备文件；不校验证据内容语义/来源真实性，归档无签名；`--force` 在校验通过后会删除目标目录内现有内容。
    - 影响：受损/被篡改的归档若无签名可能难辨真伪（SHA-256 仅防偶然损坏）；误用 `--force` 指向错误目录会清空数据。
    - 缓解：恢复始终到新目录并保留原始归档；对运行中实例不执行恢复；`--force` 仅用于确认可丢弃的已校验目标目录；妥善保管归档并比对已知 SHA-256。

## 5. G6-3 交付物边界与后续收口

- G6-3 子代理 lane 未修改 `Makefile`、`README.md`、`backend/pyproject.toml`、`web/`；Integrator 已在合入 `python-multipart==0.0.37` 直接依赖后刷新 `uv.lock`，移除 `scripts/setup.py`/Dockerfile 的临时补装，并在 `720de3c` 增加 `setup`/`start`/`backup`/`restore`/`package` 运维目标。`README.md` 的最终合并、发布文档索引与 `make` 入口对齐已由 T6-4（G6-4）完成；本清单与 `docs/operations.md` 同步复查。
- 两条试点旅程（J1/J2）的生成→回归→报告与连续 3 次一致性验证已完成（`docs/pilot-g6-2.md`：6 Run、3 轮 3/3 matched、证据完整度 1.0、audit 213/96）；检出/误报证据来自 `seed-demo` 基准 `EVAL-261227-004`，真实应用缺陷注入与真实环境试点未做，属 Phase 1。
- 真实模型拆解实测 HTTP 200（约 26.09s）产出 3 个候选，但缺 `steps`、`suggested_expected`、有效锚点（P1，未用于入库）；试点 J1/J2 的 Spec 由脚本按 PRD 锚点构造后走完整评审/编译/dry-run/入库链路，不得表述为“真实模型自动生成通过”。G3-8 黄金集采纳率 5/14 = 35.7%，低于 PRD 建议的 60%，为 P1 改进项。
- 本清单中仍标为未验证/边界的事项（Docker 控制面构建、真实新机冷启动、bash 脚本实跑、浏览器 trace/video、人工耗时统计、真实环境与沙箱默认关等）保持如实标注；`v0.1.0` 已由 Integrator 创建为本地带偏差发布 tag（demo/本地单用户范围，见 `docs/release-notes-v0.1.0.md` 与 `docs/retrospective-v0.1.md`），不表示上述事项已验证。
