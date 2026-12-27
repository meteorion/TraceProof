# browser-use 升级演练与镜像 digest 记录（G5-2）

本文件是 MS5 Wave 5.1 / G5-2 的操作口径：锁定 browser-use 版本、验证 Adapter 契约、记录 runner 镜像 digest，并给出一条可回滚的升级路径。契约测试在 `backend/tests/contract/test_browser_use_contract.py`，镜像 digest 记录在 `docker/runner.digest`，镜像定义在 `docker/runner.Dockerfile`（由 T5-1 维护，本 lane 不编辑）。

## 当前锁定口径

| 组件 | 锁定值 | 声明 / 来源 | 校验 |
| --- | --- | --- | --- |
| browser-use | `browser-use==0.11.1` | `backend/pyproject.toml` 的 `[dependency-groups].runner`；`backend/uv.lock` | 契约测试分别断言 pyproject、uv.lock 与实际安装版本 |
| Playwright | `playwright==1.56.0` | 同上 runner 组；`dev` 组同步精确锁定；`backend/uv.lock` | 契约测试断言 pyproject / uv.lock / metadata |
| Chromium | Chromium 141 / build 1194（`chromium-1194`） | 本机缓存 `%LOCALAPPDATA%\ms-playwright\chromium-1194`；runner 镜像内由 `playwright install --with-deps chromium` 安装 | 镜像构建日志 + smoke；升级 Playwright 后同步更新 |
| pydantic-settings | `>=2,<3`（当前锁 2.16.4） | runner 组显式声明（browser-use 0.11.1 未声明） | metadata 断言 + smoke |
| runner 镜像 | `traceproof-runner:local` | `docker/runner.Dockerfile` | `docker/runner.digest`（image / tag / repo_digest / image_id / recorded_at / source） |

- 精确 pin 只允许 `==` 写法，不要退回 `>=`、`~=` 或范围约束。最新值以 `backend/pyproject.toml`、`backend/uv.lock` 与 `backend/tests/contract/test_browser_use_contract.py` 顶部的 `EXPECTED_PINS` 为准，三处必须一起变更。
- `uv.lock` 必须与 `pyproject.toml` 一起变更、一起提交；不要手改 lock 文件。
- 镜像 digest 不写进文档正文，唯一记录点是 `docker/runner.digest`（JSON）。
  - `status=pending`：镜像尚未在本机留档；`repo_digest` / `image_id` / `recorded_at` 为 `null`，`source` 说明待办，`collect_commands` 给出采集命令。
  - `status=recorded`：已填入真实采集值；`recorded_at` 为 UTC ISO-8601，`source` 说明来源。
- 本机普通 `docker build` 产物通常没有 `RepoDigests`（除非经 registry 拉取/推送）；此时 `repo_digest` 记 `null`，用 `image_id`（`sha256:...`）作为 digest 证据。**绝不编造 digest。**

基线验收命令（默认组环境未装 runner 依赖时，必须带 `--group runner`）：

```powershell
uv run --directory backend --group runner pytest -q tests/contract/test_browser_use_contract.py
uv run --directory backend --group runner pytest -q tests/contract/test_browser_use_adapter.py tests/unit/test_explorer.py
uv run --directory backend ruff check .
uv run --directory backend ruff format --check .
```

> 为什么带 `--group runner`：契约测试要用 `importlib.metadata` 断言实际安装的 browser-use / playwright 版本，而它们只声明在 runner 组。默认组环境如果恰好已安装 runner 依赖，`uv run --directory backend pytest ...` 也能通过；干净环境必须带 `--group runner`。

## 升级演练步骤

### 1. 预检与留档

1. 确认工作树只包含本次升级相关改动（不要混入其它 lane 文件）；确认没有其它 lane 正在构建 / 重打 `traceproof-runner:local` 标签，镜像构建与 tag 只允许单点执行。
2. 记录旧状态：`docker image inspect traceproof-runner:local --format '{{.Id}}'`（若旧镜像存在），并保存当前 `docker/runner.digest`。
3. 若旧镜像可用，先留一个回滚 tag：`docker tag traceproof-runner:local traceproof-runner:rollback`。

### 2. 修改 pin

编辑 `backend/pyproject.toml`：

- `[dependency-groups].runner` 中 `browser-use` 改为新版本的精确 pin（`browser-use==<new>`），`playwright` 若需联动升级也改为精确 pin（`playwright==<new>`）。
- `[dependency-groups].dev` 中的 `playwright` 保持与 runner 组同一精确版本，避免测试环境与镜像环境不一致。
- 保留显式 `pydantic-settings>=2,<3`：即使新版本 browser-use 开始自行声明，也不依赖其传递声明（见“已知坑”）。
- 不要在同一次变更里顺手放宽 pin，或修改 `runners/*.py` 来绕过失败；Adapter 适配必须单独评审并同步更新契约测试。

### 3. 重新锁依赖

```powershell
uv lock --directory backend
uv lock --check --directory backend
git diff -- backend/pyproject.toml backend/uv.lock
```

检查 `git diff`：只应出现目标包及其传递依赖的预期变化。`uv lock --check` 退出码必须为 0。

### 4. 同步环境并跑无镜像验证

```powershell
uv sync --directory backend --group runner
uv run --directory backend --group runner pytest -q tests/contract/test_browser_use_contract.py
uv run --directory backend --group runner pytest -q tests/contract/test_browser_use_adapter.py tests/unit/test_explorer.py
```

契约测试必须先通过（当前版本断言、lock 一致性、已安装版本、Adapter 接口与 DomainGuard / 不写库边界、升级失败提示、文档与 digest 结构）。此阶段不联网、不启动真实 Chromium。

### 5. 重建 runner 镜像

由 T5-1 / Integrator 在单点执行（本 lane 不并发改 tag）：

```powershell
docker build -f docker/runner.Dockerfile -t traceproof-runner:local .
docker run --rm --entrypoint python traceproof-runner:local -c "import importlib.metadata as m; print(m.version('browser-use'), m.version('playwright'))"
```

输出必须与第 2 步 pin 一致；构建日志中确认 Chromium 仍为 `chromium-1194`（升级 Playwright 时随其版本更新并同步本文件）。

镜像同时包含 `backend/traceproof_runner`，用于每任务沙箱内的 job 入口
`python -m traceproof_runner.sandbox_job`；容器内 Playwright 经 `TRACEPROOF_PROXY_SERVER`
（或 `HTTP_PROXY` / `HTTPS_PROXY`）走白名单出网代理访问目标。生产执行由
`runner.allow_real_env=true` 强制启用沙箱，`sandbox.enabled=true` 可单独开启；默认仍为 `false`。

### 6. 记录镜像 digest

```powershell
docker image inspect traceproof-runner:local --format '{{.Id}}'
docker image inspect traceproof-runner:local --format '{{json .RepoDigests}}'
```

把真实输出回填到 `docker/runner.digest`：

- `status`: `"recorded"`
- `repo_digest`: `RepoDigests` 非空时取第一条（`...@sha256:...`）；本机 build 为空时保持 `null`
- `image_id`: `.Id` 的完整 `sha256:...`
- `recorded_at`: 记录时刻的 UTC ISO-8601（例如 `2026-12-27T03:00:00Z`，按实际填写）
- `source`: 说明采集来源，例如 `T5-1 docker/runner.Dockerfile build; docker image inspect traceproof-runner:local`
- 校验：再跑一次契约测试，`test_upgrade_doc_and_digest_record_current_pins` 必须通过。

### 7. 回归验证（含 smoke）

```powershell
uv run --directory backend --group runner pytest -q tests/contract/test_browser_use_contract.py
uv run --directory backend --group runner pytest -q tests/contract/test_browser_use_adapter.py tests/unit/test_explorer.py
uv run --directory backend ruff check .
uv run --directory backend ruff format --check .

# 真实 Chromium / runner 依赖的 smoke（按环境需要执行；不属于 G5-2 无浏览器契约测试）
uv run --directory backend --group runner pytest -q tests/integration/test_spike_s1_env.py
uv run --directory backend --group runner pytest -q tests/integration/test_spike_s2_shards.py
```

`tests/integration/test_spike_s1_env.py` 覆盖真实浏览器环境与版本；`test_spike_s2_shards.py` 覆盖 runner 薄入口。若镜像已重建，再用该镜像跑一次目标 smoke / 任务，确认容器内 Playwright 浏览器可启动、`/tmp` 与下载目录可写。完整回归可另跑 `make check`（同时覆盖 schema 导出与 Web 构建）。

### 8. 失败回滚

满足任一条件即回滚：契约测试失败；`uv lock` 后版本不一致；镜像内版本与 pin 不符；smoke 中浏览器无法启动或 Adapter 报 `browser_use_unavailable` / `driver_unavailable` / `TypeError`。

回滚步骤：

1. 恢复 `backend/pyproject.toml` 与 `backend/uv.lock` 到升级前版本（两者必须成对恢复，不能只回退一个）。
2. 恢复 `docker/runner.digest` 到升级前的真实记录（若升级前为 pending，则回到 pending 与对应采集命令，不要补假值）。
3. 镜像回滚：`docker tag traceproof-runner:rollback traceproof-runner:local`（若旧镜像未留 tag，则从升级前 Dockerfile 重新构建并同步 digest）。
4. 重新同步并验证：`uv sync --directory backend --group runner --frozen`，再跑第 4 步契约测试与 Adapter / explorer 单测；确认回到升级前绿态后再分析失败原因，不要通过放宽 pin、跳过测试或删除断言来“修复”。

## 已知坑

1. **pydantic-settings 漏声明**：browser-use 0.11.1 的运行期依赖包含 `pydantic-settings`，但包元数据没有声明。runner 组必须显式保留 `pydantic-settings>=2,<3`，uv.lock 中也必须有它；否则直到 `Agent` / `BrowserSession` 真正启动时才抛 `ImportError: No module named 'pydantic_settings'`，在 Adapter 中表现为 `driver_unavailable`。升级 browser-use 后仍要验证该声明是否仍必要。
2. **默认扩展禁用**：`browser-use` 默认会在启动时下载扩展，在受限网络下会拖慢或阻塞启动。Adapter 固定传 `enable_default_extensions=False`；升级时确认新版本 `BrowserProfile` 仍接受该字段（当前实现按 `model_fields` 过滤，字段被改名会被静默丢弃！），否则需要单独适配。
3. **downloads_path**：browser-use 默认下载目录硬编码在 `/tmp/browser-use-downloads-*` 一类位置。Adapter 会显式传 `downloads_path`（显式参数 → evidence 目录下 `downloads` → 系统临时目录下 `traceproof-browser-use-downloads`），避免越界写入。升级后要确认 `BrowserProfile` 仍支持 `downloads_path`。
4. **`/tmp` 可写与运行用户**：runner 镜像以非 root 用户（uid 10002）运行。若容器使用只读根文件系统或收紧 `/tmp`，Chromium 与代码生成的 profile / 下载 / 证据目录都必须可写：至少保证 `/tmp`（或 `TMPDIR`）可写。**沙箱任务**的证据写入容器内 `/tmp`（tmpfs），任务结束后由控制面导出；沙箱任务禁止 `-v/--mount` 挂载宿主目录。旧口径仅适用于非沙箱 spike 运行方式：将 evidence 目录挂载为可写卷，`user_data_dir` 指向 evidence 目录下的 `browser-profile`。不要假设容器内 `/tmp` 永远可写。
5. **profile 字段兼容**：`_build_profile` 通过 `BrowserProfile.model_fields` 过滤 kwargs，未知字段会被静默忽略而不是报错。升级后如果版本改名了 `headless` / `enable_default_extensions` / `downloads_path` / `allowed_domains` / `user_data_dir`，Adapter 不会自动提示；必须靠升级 smoke 发现。契约测试只验证无浏览器路径，不能替代真实启动验证。
6. **Playwright ↔ Chromium 联动**：`playwright==1.56.0` 对应 Chromium build 1194（`chromium-1194`）。升级 Playwright 会改变所需浏览器 build，必须重建镜像并同步本文件的 Chromium 行与 digest；不要把宿主机缓存与镜像内浏览器混用。
7. **`browser-use` API 漂移**：`Agent` / `BrowserSession` / 历史记录字段（`history`、`url`、`screenshots` 等）在 0.11.x 间可能变化。升级后先跑契约测试中的“升级失败提示”用例，再跑真实 smoke；不要只因为导入成功就认为兼容。
8. **并发构建与 tag 冲突**：高风险操作是并发 `docker build -t traceproof-runner:local` 与旧镜像回滚 tag。镜像 tag 必须单点维护。

## 升级失败提示对照

| 现象 / 测试断言 | 含义 | 处理 |
| --- | --- | --- |
| `browser_use_unavailable: No module named 'browser_use'` | runner 依赖未同步或镜像只装了默认组 | 执行 `uv sync --directory backend --group runner`；镜像构建确认 `--only-group runner` |
| `browser_use_unavailable: cannot import name 'Agent' ...` | 新版本 browser-use 改了公开 API（升级失败） | 查 release notes；在单独变更中适配 Adapter 并更新契约测试，再重建 smoke |
| `driver_unavailable: ImportError: No module named 'pydantic_settings'` | 已知的 pydantic-settings 漏声明 | runner 组保留 `pydantic-settings>=2,<3`，重新 `uv lock` / 同步 |
| `llm_not_configured: 需要注入 browser-use BaseChatModel...` | smoke 或调用方没有注入 LLM | 通过 `build_browser_use_driver(llm=...)` 传真实模型；契约测试用假模块不会触发真实模型 |
| `TypeError: ... unexpected keyword argument ...` 出现在探索结果 `reason` | browser-use 构造器签名漂移（如 `Agent` / `BrowserSession`） | 对照新版本签名调整 Adapter；先让契约测试的假模块用例通过，再做真实 smoke |
| `skipped` + `domain_not_allowed:<host>` / `invalid_url:unknown` | DomainGuard 正常拒绝入口；不是依赖故障 | 检查 `ExplorePlan.domain_allowlist` / `target_url`；不要把白名单删空来绕过 |
| 契约测试报 pyproject / uv.lock 版本不一致 | pin 改了但 lock 没跟上，或安装环境陈旧 | `uv lock --directory backend`，再 `uv run --group runner` 同步并重跑 |
| 契约测试报 `docker/runner.digest` 字段错误 | digest 记录不完整或状态与字段矛盾 | 按第 6 步真实采集；pending 时保持 `null`，recorded 时至少填 `repo_digest` 或 `image_id` |

## 与 G5-2 验收的对应关系

- **精确版本锁定**：`backend/pyproject.toml` 的 runner / dev 精确 pin + `backend/uv.lock` 一致性 + 实际安装版本断言，见 `test_pyproject_runner_group_pins_exact_versions`、`test_uv_lock_versions_match_pins`、`test_installed_distribution_version_matches_pin`。
- **Adapter 契约测试**：公开签名与导出、延迟导入 browser-use、DomainGuard 默认拒绝非白名单（入口与出口均过滤）、Explorer 不导入持久化 / 编排层且不写任务状态、候选仅 proposed 且纯函数，见 `backend/tests/contract/test_browser_use_contract.py` 对应测试。
- **升级失败提示**：missing dependency、API 漂移、构造器 TypeError、缺 LLM、driver factory 失败（pydantic-settings）均有断言与上表定位。
- **镜像 digest 记录**：`docker/runner.digest` 为唯一记录点；`status=pending` 期间提供采集命令，镜像可用后回填真实 `repo_digest` / `image_id`。
- **升级演练**：本文件的“升级演练步骤”给出改 pin → `uv lock` → 重建 runner 镜像 → 记录 digest → 契约 / explorer 单测与 smokes → 失败回滚的完整路径。
