# TraceProof v0.1 Phase 0 复盘（G6-5 / T6-5）

| 项目 | 内容 |
| --- | --- |
| 文档 | Phase 0 复盘与遗留清单（v0.1 草案，供 T6-6 最终核对） |
| 日期 | 2026-12-27（Asia/Shanghai） |
| 范围 | Phase 0 全部里程碑 MS0–MS6，门禁 G0–G6 |
| 证据基线 | `a6839ef`（写本文时 HEAD 为 `720de3c`，在 `a6839ef` 之上仅新增 Makefile 打包/运维目标；README、发布说明与 `v0.1.0` tag 尚未出现） |
| 复盘方式 | 仅阅读计划、日志、报告、契约与代码/测试现状，未在本 lane 重跑测试或基准；所有“通过”均附证据来源，未验证项与未达成项单独列出 |
| Owner | Quality/Reviewer/Integrator（T6-5） |

## 0. 证据来源与口径

1. 计划与门槛：`docs/project-execution-plan.md`（v2.0，2026-12-25；§2.3 DoD、§5 门禁、§7.1–§7.3 测试与验收指标、§8 风险、§10 Phase 1 路线图、§12 开工清单）；`docs/multi-agent-execution-plan.md`（§6 验证命令、§8 估算、§11 执行日志尾部、MS6 任务卡 T6-4/T6-5/T6-6）。
2. 门禁与试点证据：`docs/pilot-g6-1.md`、`docs/pilot-g6-2.md`、`docs/g5-3-benchmark-report.md`、`docs/known-limitations.md`、`docs/ms5-api-contract.md`、`docs/operations.md`。
3. 运行与缺陷记录：`git log --oneline -25`、`docs/multi-agent-execution-plan.md` §11 中 MS3–MS6 各任务提交（含 `85876e8`、`0e913ca`、`76da85f`、`2767976`、`8efaebc`、`bade257`、`a6839ef`、`720de3c`）。
4. 代码/测试现状核对：`Makefile`（`test-v8`、`bench`、`e2e` 目标）、`docker/runner.digest`、`backend/tests/integration/test_sandbox.py`、`backend/tests/integration/test_sandbox_production.py`、`backend/tests/contract/test_browser_use_adapter.py`、`README.md` 相关行。
5. 缺失记录：仓库内不存在 `docs/flaky-tests.md`，文档与日志中未发现独立的测试 flake 统计；未发现名为“UTM safeguard”的记录或代码（可查到的同类护栏是 browser-use prompt guardrails、域名白名单与 V8 沙箱隔离，详见 §4.2）。
6. 口径说明：本文引用数字均来自上述已提交证据，不补造未记录数字；不同提交的测试数字不可混用，T6-6 必须在最终 HEAD 上重跑并记录。

## 1. 结论摘要

- **工程主线已跑通并有证据**：demo SUT 上 J1/J2 两条旅程经 PRD 锚点 → 规格 → 评审 → 编译 → dry-run → commit → 回归集 → 运行 → 证据包 → 判定 → 人工确认 → 报告 → baseline 完整链路；3 轮 6 次运行全部通过且一致；V9 种子基准四项核心指标全部达标；试点审计链 `audit verify` 通过；G6-2 的 P0 已清零。
- **v0.1.0 的适用范围只能是“本地单用户 + demo SUT 试点”**：真实外部应用/账号/域名未接入，真实模型 decompose 候选未被采纳（质量不达标，归档 P1），Docker 控制面镜像/compose 栈未实际构建运行，Linux/macOS bash 脚本未实际执行，“新机 30 分钟”只是热缓存临时副本演练，`make e2e` 仍是占位输出。
- **发布结论（建议）**：条件性可发布。T6-6 完成全部最终门禁核对（§6）并补齐 G6 未勾选项后再打 `v0.1.0` tag；未验证项不得写成通过。不能对外宣称“真实环境已接入”“真实模型生成质量已达标”“容器化部署已验证”。
- **不得把未做/未验证写成通过**：draft 采纳率 ≥60%、人工单用例 ≤10 分钟、试点缺陷注入、`make e2e`、真实新机冷启动、Docker build/compose 运行、bash 脚本运行在当前证据下均不能判定为通过。

## 2. 指标 vs 原定门槛

### 2.1 G5-3 种子基准（`EVAL-261227-004`，`seed-demo`，repeat=2，2026-12-27）

| 指标 | 原定门槛/口径 | 实测 | 证据 | 判定 |
| --- | --- | --- | --- | --- |
| `detection_rate` | ≥ 0.70 | 1.00（16/16） | `docs/g5-3-benchmark-report.md` §1；`docs/pilot-g6-2.md` §4 | 达成 |
| `false_positive_rate` | ≤ 0.10 | 0.00（0/26） | 同上 | 达成 |
| `evidence_completeness` | = 1.00 | 1.00（42/42；transcript 结构有效、checks 有效、证据 sha256 校验通过） | 同上 | 达成 |
| `repeat_consistency` | = 1.00 | 1.00（repeat=2 同一签名，distinct=1） | 同上（V9 为 1.00） | 达成 |
| `cost_usd` | 展示项（原计划单用例成本 ≤ $0.2） | 0.0 USD | 同上；确定性 HTTP 基准，无模型调用 | 展示项达成；**不是模型生成成本证明** |
| `human_duration_s` | 展示项（原计划人工单用例 ≤ 10 分钟） | 0.0 s | 同上；全自动 | 展示项达成；**不是真实人工耗时证明** |

边界与证据细节：

- 基准以确定性 HTTP 直接驱动 demo SUT，不调用模型；成本与人工耗时显示 0 是真实口径，不能外推为真实模型/人工路径。
- 基准直接走 HTTP+Cookie，仅复用 `SandboxSpec` 策略校验，**尚未经由 `SandboxRunner` 容器执行路径**（`docs/g5-3-benchmark-report.md` §5）；该边界不得在发布说明中省略。
- 运行记录包含模型 provider/model、`runner_version`、配置快照；镜像摘要取自本机 `docker/runner.digest` 的真实 image_id（未依赖远端 registry 推送）。
- 模型调用成本另见 G3 golden 真实校准：用量成本 `$0.005091`（`docs/multi-agent-execution-plan.md` §11，`0e913ca`）；试点 decompose 调用的费用未在 `pilot-g6-2.md` 单独记录，属于证据缺口。

### 2.2 G6-2 试点（demo SUT，2026-12-27）

| 项目 | 实测/结果 | 证据 |
| --- | --- | --- |
| 试点项目/环境 | 项目 `traceproof`（TraceProof）→ 应用 `demo-sut` → 环境 `demo`（`http://127.0.0.1:8790`，`kind=demo`） | `docs/pilot-g6-1.md` §1–§4 |
| 真实外部应用/账号/域名 | **未提供**；按计划 R7 降级为 demo SUT 并记录延后 | `docs/pilot-g6-1.md` §1、§5 |
| PRD 来源 | `SRC-WE4EXZ9Y`，36 个锚点 | `docs/pilot-g6-1.md` §3 |
| J1 规格 | `TC-PILOT-J1-01@v3`，cases-repo commit `6c94cc5fbf54ef93b4cad201ed1e3fbc8c45a0fd`，3 条断言引用 `SRC-WE4EXZ9Y` AC-3/AC-4 | `docs/pilot-g6-2.md` §1 |
| J2 规格 | `TC-PILOT-J2-01@v1`，cases-repo commit `6698fc729c58bbc39d63478d1cbfc4402ee43e76`，3 条断言引用 AC-4 | 同上 |
| 规格生成路径 | J1/J2 规格由 `pilot_journeys.py` 从 PRD 锚点经公开 API（review/compile/dry-run/commit）生成；**不是**由真实模型候选采纳而来 | `docs/pilot-g6-2.md` §1 |
| 真实模型 `decompose` | `POST /api/generate/decompose`（`tokens.store/v1` + `deepseek-v4.1-flash-1214`）于 2026-12-27T05:35:30Z 返回 HTTP 200、26.09s、任务 `TASK-261227-001`、3 个候选 `CND-000001`–`CND-000003`；但候选标题为长段落摘要、`steps=[]`、`suggested_expected=null`、无有效引用锚点（`authority_level=L3`），**质量不足、未采纳**，归档 P1 | `docs/pilot-g6-2.md` §1–§3 |
| 回归轮次与运行 | 3 轮、6 次运行，全部通过：J1 `RUN-261227-002`（TASK-261227-004）、J2 `RUN-261227-003`（TASK-261227-005）；J1 `RUN-261227-004`（TASK-261227-006）、J2 `RUN-261227-005`（TASK-261227-007）；J1 `RUN-261227-006`（TASK-261227-008）、J2 `RUN-261227-007`（TASK-261227-009） | `docs/pilot-g6-2.md` §2 |
| 匹配与一致性 | 每次运行 3/3 matched；6 次运行重复一致（3 轮），`repeat_consistency=1.0` | 同上 |
| 证据完整度 | 1.0；每次运行证据包 5 项（screenshot、DOM snapshot、Network trace、Console log、Playwright trace），`missing_required=[]` | 同上 |
| 判定与人工确认 | 6 个 verdict 写入证据哈希并确认（`VRD-261227-002`–`007`，确认者本地试点 `pilot-integrator`）；对应人工任务 `HT-261227-002`–`007` 已解决；6 个任务成功；报告 `confirmations.verdict.confirm >= 1`、`human_tasks_pending=0` | 同上 |
| 审计链 | `traceproof audit verify` 退出 0：事件链 213 条 OK（head `27f9a075...`），审计链 96 条 OK（head `77a9b27c...`） | 同上 |
| 成本 | 6 次试点回归 + V9 共 0.0 USD（回归无模型调用；`cost_usd=0.0`） | `docs/pilot-g6-2.md` §4 |
| 人工时间 | 6 次人工确认由脚本/Integrator 审阅，约 3 分钟；T6-3 会话窗口约 21 分钟（含失败 dry-run 诊断与修复）；记录时间 2026-12-27 13:12–13:37 +08:00；**不是真实用户工作耗时统计** | 同上 |
| 质量告警/安全 | 演示账号无密码（`buyer@demo.local` 等）；`egress_allowlist` 仅 `demo-sut`；`allow_real_env=false` 默认关闭 | `docs/pilot-g6-1.md` §4 |

### 2.3 Phase 0 其他原定验收指标（§7.3）核对

| 原定指标 | 门槛 | 当前证据/实测 | 判定 |
| --- | --- | --- | --- |
| journey 测试点覆盖 | 100% | 未见本轮独立覆盖率统计；试点仅覆盖 J1/J2（demo SUT） | **未量化，待核对** |
| 断言 grounded | 100% | G3 golden 指纹引用准确率 16/16=1.0；试点 2 个规格各 3 条断言引用 PRD 锚点；真实模型候选 anchor 为 0 且未采纳 | 规格/金标路径达成；模型候选路径未达成 |
| 证据完整度 | 100% | V9 1.0（42/42）；试点 6 次运行 1.0、证据包 5/5 | 达成（demo 范围） |
| manifest 保留 | 100% | 计划 G4 门禁已勾选；本轮未复测 | 依计划已过；待 T6-6 复核证据 |
| 场景类型覆盖 | ≥ 7 类 | 计划 §7.3 指标；本轮来源未见独立计数或覆盖报告（G4 门禁未单列该指标） | 未见证据，待核对 |
| golden 引用准确率 | ≥ 95% | 16/16=1.0（G3 golden 真实校准，`0e913ca`） | 达成（golden 范围） |
| 草稿采纳率 | ≥ 60% | 真实校准 `adoption_rate=5/14=0.3571`（记录为信息项、未作门禁）；试点真实模型候选未采纳；试点规格来自脚本 | **未达成/未验证** |
| dry-run 通过率 | ≥ 90% | 未见独立量化记录；试点 dry-run 在修复 SUT 状态污染后通过（attempts=2） | 证据不足，待补测 |
| 种子缺陷检出率 | ≥ 70% | V9 1.00（16/16） | 达成（benchmark 范围） |
| 误报率 | ≤ 10% | V9 0.00（0/26） | 达成（benchmark 范围） |
| 单用例成本 | ≤ $0.2 | V9 为 0.0（无模型）；G3 golden 用量成本 $0.005091；试点 decompose 成本未单列 | 部分验证；模型生成路径成本不完整 |
| 人工单用例耗时 | ≤ 10 分钟 | 仅有脚本确认约 3 分钟/6 次与会话窗口约 21 分钟，非真实用户统计 | **未验证** |

### 2.4 DoD §2.3 与测试/门禁证据对照

| 项目 | 记录结果 | 状态/备注 |
| --- | --- | --- |
| DoD-1 单进程启动、web `127.0.0.1:8765`、doctor 可行动 | `traceproof start`/`make dev` 实现；`0e913ca` doctor 7/7 PASS；G6-3 热缓存副本 doctor 7/7 | 基本达成；真实冷启动见下 |
| DoD-2 1 应用 2 旅程全链路 | J1 `TC-PILOT-J1-01@v3`、J2 `TC-PILOT-J2-01@v1` 全链路通过 | demo SUT 达成；真实环境未接入 |
| DoD-3 关键规则自动验证 | G3 空断言 3/3、V2–V7 等测试；计划对应 G3/G4 门禁已勾选 | 依计划已过；最终 HEAD 需复核 |
| DoD-4 种子基准 V1–V9 | V9 `EVAL-261227-004`：detection 1.0、FP 0.0、evidence 1.0、consistency 1.0；G5 门禁已勾选 | 达成 |
| DoD-5 V8 沙箱与真实环境默认关闭 | `8efaebc` 日志：V8 接入生产执行并增加负向测试；集成测试 148 通过；`test_sandbox.py`/`test_sandbox_production.py` 为真实 Docker 集成测试且不可跳过（`Makefile` 的 `test-v8` 遇 skipped 即失败） | 当时环境有通过记录；最终环境需 `make test-v8` 复核（见 §6） |
| DoD-6 新机 README 30 分钟 doctor+demo、`v0.1.0` tag | 仅热缓存干净临时副本：install 11.7s、start→healthy 6.93s、eval 3.57s，非真实新机、无冷缓存下载；`v0.1.0` tag 尚未创建 | **未达成/未验证**；待 T6-4/T6-6 |
| DoD-7 文档一致、无 P0、P1/P2 归档并列入 Phase 1 | 试点 P0 清零；P1/P2 已记录于 `pilot-g6-2.md`、`known-limitations.md`；README/发布说明同步与计划勾选待完成 | 部分达成；文档漂移见 §3 |

其他已记录验证：

- 全套测试（`8efaebc` 时点）：unit+contract+golden **1259 passed**，integration **148 passed**；web typecheck/build 通过；`ruff` 224 文件、contracts export 13；MS5 目标测试 180 passed。**在 `a6839ef`/`720de3c` 之后未记录全套重跑**，T6-6 必须重跑。
- 真实浏览器 browser-use 演示（`8efaebc`）：ExploreDemoPage + `/api/explore-demo/*`，真实 `deepseek-v4.1-flash-1214`，9 步成功、8 张截图、52.5s、`CUT30+member` 支付 ¥169.20；期间修复 explore step 缺 URL 被误标 `domain_not_allowed` 的问题。
- G6-3 打包/运维（`a6839ef`，T6-2）：脚本 `ruff check`/`py_compile` 通过；打包两次同 SHA-256（397 文件）；备份/恢复演练与坏归档错误码通过；`python-multipart==0.0.37` 提升为直接依赖并刷新 `uv.lock`、移除临时补装；`docker compose config --quiet` 通过；`docker build -f docker/control.Dockerfile` 因 `registry-1.docker.io` 不可达失败（"Docker Desktop has no HTTPS proxy"）；bash 脚本未执行；"新机 30 分钟"为热缓存临时副本。
- `docker/runner.digest`：镜像 `traceproof-runner:local`，`image_id=sha256:c09f09a5ab2fddb4ec317f7672359952da54f9e58b328f85bf629673f47a018a`，记录时间 `2026-12-27T04:14:25Z`，来源为 T5-6 重建的 `docker/runner.Dockerfile`（含 sandbox job 入口）。
- 门禁勾选现状（写本文时）：`docs/project-execution-plan.md` 中 G3/G4/G5 全部勾选；**G0/G1/G2 仍全部未勾选**（与实际已执行 MS0–MS3 日志不一致）；G6 仅第 2 项勾选，其余 4 项未勾选；§12 开工清单仍未勾选。这些需要 Integrator 在 T6-6 同步或说明，否则违反“无未勾选门禁项”的验收口径。

## 3. 遗留 P1/P2 清单

### 3.1 发布阻塞项（T6-6 前关闭，或由 Integrator 明确接受并写入发布说明）

| ID | 项 | 现状/证据 | 阻塞理由 | Owner | T6-6 关闭动作与验收信号 |
| --- | --- | --- | --- | --- | --- |
| R-1 | 文档同步与发布说明（G6-4/T6-4） | 写本文时 `README.md` 仍称 `eval`/`bench`/`e2e` 为骨架或占位（第 82、250、298 行）；`TRACEPROOF_MODEL_API_KEY`（第 111 行）与 `config.toml` 的 `AI_DASHSCOPE_API_KEY` 不一致；`EvalPage` 只读与 CLI `eval` 已实现未说明；计划 G0/G1/G2/G6 勾选与 §12 未同步；`v0.1.0` tag 未创建（T6-4 正在改 README，最终以 T6-6 核对为准） | 发布要求“文档与实现一致”、tag 存在 | Docs + Integrator | 修正 README/known-limitations/operations/发布说明；无错误声明（尤其不要写真实环境/模型质量/容器已验证）；计划门禁勾选与证据链接同步；`git tag -l v0.1.0` 存在且指向最终发布 commit |
| R-2 | 最终 HEAD 全量验证（T6-6） | 最近一次全套记录是 `8efaebc`（1259/148）；`a6839ef`、`720de3c`、T6-4 文档提交之后无全套重跑记录 | 验收要求“最终 `make check` + 全套测试/基准证据” | Integrator | 在最终 HEAD 重跑并记录：`make check`、`make test-int`、`make test-v8`（0 skipped）、`make bench`（EVAL gate_passed）、`traceproof audit verify`、`pnpm typecheck/build`、`make contracts`；证据写入执行日志 |
| R-3 | “新机 30 分钟 doctor+demo”（DoD-6/G6） | 仅热缓存干净临时副本（11.7s/6.93s/3.57s），非真实新机、无冷缓存下载；已知限制 #13 | 计划 G6 第 3 项与 DoD-6 明确要求；未验证不得勾选 | Release/Integrator | 要么在真实新机/干净 VM 冷缓存实测并记录；要么明确记录为已接受偏差、不勾选该项并说明；验收信号是书面决定 + 证据 |
| R-4 | `make e2e` 仍为占位 | `Makefile:100-101` 输出 “e2e: not implemented yet (MS6 end-to-end acceptance)”；未发现 E2E 测试文件；但计划 §7.1 要求发版前 `make e2e`（E2E 冒烟），多 agent 计划 §6 也列出该命令 | 计划要求的发版前自动化冒烟未执行；UI 验证目前依赖脚本/截图 | Quality + Integrator | 补最小 E2E 冒烟（启动 + 主链路关键按钮，Playwright）并跑通；或由 Integrator 明确豁免并写入发布说明；不得记为“已通过” |

### 3.2 不阻塞 v0.1 demo 发布但须跟进的 P1/P2（来源：`pilot-g6-2.md`、`known-limitations.md`）

说明：`pilot-g6-2.md` 的 P1 中真实模型候选质量、Docker 构建，以及 P2 的 run summary、试点缺陷注入，均**不阻塞 demo v0.1**（分别依据计划风险回退 R1/R11 与 V9 基准已覆盖检出），但必须公开披露并在 Phase 1 跟进。`known-limitations.md` 中的边界有的是设计范围（不是缺陷），但凡是“未验证/未执行”的都不能当作通过。

| ID | 来源 | 遗留项/现状 | 优先级 | Owner | Phase 1 动作与验收信号 |
| --- | --- | --- | --- | --- | --- |
| P-1 | pilot-g6-2 | 真实模型 `decompose` 候选质量不足：`CND-000001`–`003` 无 `steps`、无 `suggested_expected`、无有效引用锚点，未采纳；草稿采纳率仅 5/14=0.3571 | P1 | Backend/生成质量 | 优化 prompt/schema/锚点抽取；补候选→采纳→草稿→评审门禁用例；验收：真实模型候选可用于规格且带 steps/expected/合法锚点；golden+试点样本采纳率 ≥60%；成本/人工耗时单列 |
| P-2 | pilot-g6-2 / known-limitations #14 | 控制面 Docker 镜像与 compose 栈未构建、未运行（registry 不可达；无本地基础镜像）；Dockerfile RUN/HEALTHCHECK/非 root 卷权限/启动顺序未验证 | P1 | Infra | 在有网络/镜像缓存环境完成 `docker build -f docker/control.Dockerfile` 与 `docker compose up` 冒烟；验收：healthcheck、卷权限、非 root、数据持久化、compose 重启；与 runner 镜像构建一并纳入 CI |
| P-3 | pilot-g6-2 | `GET /api/runs/{id}` 的 run 级 summary 缺 `verdict/verdicts`（脚本日志为空）；报告/verdict API 数据完整 | P2 | Backend | 统一 run summary 字段，或在契约中明确按 `case_executions[].verdict_id` 聚合；验收：API/契约测试与前端展示一致，脚本无需二次查询 |
| P-4 | pilot-g6-2 | G6-2 两旅程只验正向路径（预期通过），未做试点缺陷注入；detection/FP 仅来自 V9 种子基准 | P2 | Quality | 复用 8 个 demo 缺陷开关做试点缺陷注入，补充 ADR/PRD 场景；验收：注入缺陷被检出、误报不升、证据完整 |
| K-1 | known-limitations #1 | 单用户、仅监听 127.0.0.1、无鉴权/RBAC/多租户 | P2（任何非本机/多人使用前升为 P1） | Platform/Security | 保持本地默认；进入共享环境前增加鉴权、角色、审计责任人与绑定控制；验收：未认证远程访问被拒绝、审计记录操作者、威胁模型更新 |
| K-2 | known-limitations #2 | 真实环境默认关、仅允许 demo SUT、沙箱默认关 | P2（设计边界，保持默认） | Platform/Backend | 保持默认；启用路径需 V8 证据与显式配置；验收：默认配置测试拒绝非白名单目标，启用步骤文档化并测试 |
| K-3 | known-limitations #3 | 仅支持 OpenAI 兼容网关；真实模型需外部 Key 与网络 | P2 | Backend/Platform | 记录支持矩阵与预算的上限；验收：真实 Key 下 doctor 成功、成本入账、无 Key 时错误可行动；其他 provider 仅按需求扩展 |
| K-4 | known-limitations #4 | 密钥依赖 OS keychain（容器/无头不可用）；README 环境变量名与 config 不一致 | 文档项随 R-1；无头可用性 P1（容器部署前） | Docs + Platform/Backend | 统一文档/配置环境变量名；容器场景通过环境变量注入密钥且不回显；验收：文档一致、headless 测试通过、日志/配置无密钥 |
| K-5 | known-limitations #5 | 无内置守护进程、无日志文件轮转 | P2 | Ops/Platform | 运维文档给出外部进程管理器与日志轮转方案（或 compose restart 策略并验证）；验收：runbook + 演练记录 |
| K-6 | known-limitations #6 | generate 的 explore 阶段不独立；diagnose/reconcile 未实现 | P2（范围延后） | Backend | 列入 Phase 1/2 候选池并在文档标注；验收：实现后补任务状态与链路测试，不与“已实现”混写 |
| K-7 | known-limitations #7 | CLI `eval` 已实现但文档称骨架；`run` 仍为骨架；EvalPage 只读 | P2（文档修正随 R-1） | Docs/Backend/Web | 修正文档；重测 CLI `eval --start` 与退出码；验收：README/CLI 帮助/行为一致，EvalPage 只读说明清晰 |
| K-8 | known-limitations #8 | cases-repo 为本地 Git 目录，无远端同步/冲突处理，单写者 | P2 | Backend/Storage | 多人协作前定义远端同步与冲突策略；验收：并发写入测试与只读证据一致；备份包含 `.git` |
| K-9 | known-limitations #9 | SQLite 单机单写者，worker.concurrency=1，runner.parallel=2；无 PG/Redis/水平扩展 | P2 | Backend/Storage | Phase 1 做并发/负载测试；设定迁移触发条件；验收：N 并发无 `database is locked`，容量边界写入文档 |
| K-10 | known-limitations #10 | 前端仅在 Node v24.15.0/pnpm 9.14.4 构建，未复现 Node 22 基线；control.Dockerfile 固定 node:22-slim 但未构建 | P1（可复现构建） | Platform/Web/Infra | 在 Node 22 与容器内跑 typecheck/build；验收：记录版本并全部通过；CI 固定版本 |
| K-11 | known-limitations #11 | `python-multipart` 依赖缺口**已修复**（`a6839ef` 提升为直接依赖并刷新 `uv.lock`，移除临时补装） | 已关闭，需回归 | Backend/Integrator | 干净环境执行 `uv sync --frozen` 与全套测试，旧 venv/锁文件重新同步；验收：无临时安装步骤、干净环境通过 |
| K-12 | known-limitations #12 | Linux/macOS bash 包装脚本从未实际执行；WSL 无发行版 | P1（Linux/macOS 支持声明前） | Ops/Release | 在真实 bash 环境执行 install/start/backup/restore（或明确仅支持 Windows）；验收：真实执行记录、退出码与健康检查 |
| K-13 | known-limitations #13 | “新机 30 分钟”仅热缓存临时副本；平台仅 Windows；模型检查用本地 stub | P1（同 R-3） | Release/Integrator | 见 R-3；验收：真实冷缓存记录或接受偏差；不得勾选 DoD-6 |
| K-14 | known-limitations #14 | Docker 控制面镜像/compose 未构建运行（同 P-2） | P1 | Infra | 同 P-2；验收：镜像构建、compose 启动、健康检查、非 root 卷写入证据 |
| K-15 | known-limitations #15 | compose 的 cases-repo 命名卷为空，端口固定 127.0.0.1:8765/8790，无自动种子数据 | P2 | Infra/Ops | 与 P-2 一起加初始化/导入种子说明与端口覆盖；验收：compose 启动后可用，端口冲突文档/测试 |
| K-16 | known-limitations #16 | Windows/PowerShell 约束（ExecutionPolicy、PS 5.1 编码、Ctrl+C 清理未测）、含空格/非 ASCII 路径未测 | P2 | Ops/Platform | 补交互式中断清理与特殊路径测试或文档约束；验收：中断后无残留进程/临时文件，路径测试通过 |
| K-17 | known-limitations #17 | 备份未加密/未签名、跨组件非原子、无保留期；默认只备份根目录 config.toml | P2（真实业务数据前升为 P1） | Ops/Security | 设计一致性快照顺序/停写窗口、保留与清理策略、可选加密；验收：恢复演练 + 文档；禁止对运行中实例 restore |
| K-18 | known-limitations #18 | restore 只做完整性校验不做语义校验；`--force` 会清空目标目录 | P2 | Ops | 提供 dry-run/检查模式，强化强制确认，测试恢复到新目录与坏归档场景；验收：测试与文档一致；默认不覆盖非空目录 |

## 4. 做得好的方面、问题根因与经验教训

### 4.1 做得好的方面

1. **并行 lane + 独占文件 + Integrator 收口**：Wave 6.1（T6-1 G6-1 与 T6-2 G6-3 并行）、Wave 6.3（T6-4 文档发布与 T6-5 复盘并行）均按独占文件运营；`known-limitations.md` §5 明确 T6-2 子代理未改 `Makefile`/`README`/`backend/pyproject.toml`/`web`，由 Integrator 统一整合依赖与锁文件；T6-5 只写本文件。并行度高且冲突面小，主线不互相阻塞。
2. **门禁以证据为准**：G5 门禁是在 `EVAL-261227-004`、1259/148 测试等证据齐备后才勾选（`bade257`）；V9 基准给出四项指标表且包含成本/人工耗时口径；试点给出可复现命令与运行编号；`audit verify` 校验事件链与审计链。
3. **集中 review + 有限修复轮次有效**：MS3 T3-10 review 修复 `85876e8` 一次处理 P1-1/P1-2、P2-1/P2-2、P3-1 与 F1–F6；MS5 review 修复了 `docker/runner.digest` JSON 解析错误、`threading.Lock` 类型注解、指标顺序等；MS6 试点发现 5 个 P0 后当场修复并复验。
4. **真实浏览器与真实模型演练**：browser-use demo 真实模型 9 步/8 截图/52.5s，并借此发现“explore step 缺 URL 被标 `domain_not_allowed`”的真实缺陷；G3 golden 真实校准给出引用 16/16、空断言拦截 3/3、无泄漏、用量成本 $0.005091，且没有把 adoption 0.3571 偷偷算成达标，而是记录为信息项。
5. **护栏与诚实性**：browser-use prompt guardrails 契约测试（`test_browser_use_adapter.py::test_explore_messages_shape_and_prompt_guardrails`）、域名白名单 `demo-sut`、`allow_real_env=false` 默认、V8 沙箱“不可跳过（skipped 即失败）”的约束、镜像摘要不编造、已知限制逐条编号记录。
6. **可复现的交付验证**：打包两次 SHA-256 一致（397 文件）；备份/恢复演练含坏归档错误码；`settings`/配置幂等；试点脚本按 `decompose|prepare|regress --rounds 3` 可重放；`audit verify` 形成可旁证。

### 4.2 问题根因（只取有记录的事实）

1. **demo SUT 状态污染导致 dry-run 重放超时（P0）**：J1 第一次 dry-run 已下单并消耗优惠券，第二次 dry-run 前未重置 SUT，等待结算页 ¥169.20 文本 120s 超时（`GET /api/runs/{id}` 摘要空导致在脚本里更难定位）。根因是缺失可重复执行的状态隔离约定；修复为在 demo SUT 增加幂等 `GET /__demo/reset` 并在 `pilot_journeys.py` 起步重置（基准同样在每用例前 reset）。教训：任何可重试/多轮的自动化前必须先复位外部状态，并让摘要可观测。
2. **任务生命周期与契约漂移（P0）**：`POST /api/runs` 新建回归任务为 `pending_execution`，脚本却假设创建即执行，未调用 `POST /api/tasks/{task_id}/start`；另一次 `POST /api/runs` 写了不允许字段 `actor` 导致 422；J2 `scenario_type=failure` 不在枚举；规格重跑时脚本对 active/draft 状态处理不当导致无法重新提交。根因是端到端脚本与 API 契约/枚举缺少同一套 fixture/干跑验证；教训：脚本纳入契约级验证，错误信息给出可修正字段，状态机迁移在脚本里显式断言。
3. **容器与网络前提不满足**：控制面镜像构建访问 `registry-1.docker.io` 失败（Docker Desktop 无 HTTPS 代理），本地也没有 `node:22-slim`、`ghcr.io/astral-sh/uv:0.11.31`，导致 Dockerfile 构建层/健康检查/卷权限/启动顺序全部未验；bash 执行环境缺失（WSL 无发行版），`.sh` 只做静态检查。计划风险 R11 已预见 Docker 不可用，采取了 demo 回退，但没有提前准备可控镜像缓存/CI 构建环境。
4. **依赖缺口直到打包才暴露**：`python-multipart` 仅作为 dev/runner 组的传递依赖存在，用于生产启动路径时缺失；Integrator 将其提升为 `backend/pyproject.toml` 的直接依赖并刷新 `uv.lock`、移除脚本/Dockerfile 的临时补装（`a6839ef`）。根因是依赖组矩阵与干净环境安装未进 CI；教训：多依赖组项目必须做 `uv sync --frozen` 干净环境冒烟，旧 venv/锁必须重同步。
5. **真实模型结构化输出质量不足**：decompose 返回长段落标题、空步骤、无预期、无锚点的 JSON 结构，虽 HTTP 200 但不可采纳；模型候选路径的采纳率仅 5/14（golden 校准），低于 §7.3 的 60% 门槛且未设门禁。根因是提示词/结构约束/锚点抽取与“可采纳质量”之间的验收未闭环；教训：模型输出必须做结构校验与引用抽取，并以采纳率、成本、人工耗时作为真实指标，保留锚点手工生成回退路径。
6. **文档与门禁状态长期不同步**：README 仍写 `eval`/`bench`/`e2e` 为骨架或占位，环境变量名不一致，计划 G0/G1/G2、G6 多项与 §12 未勾选。根因是文档更新分散在各 lane 末尾、门禁勾选集中在发布时点，缺少逐波更新的单一清单；教训：每次门禁验收即同步勾选与证据链接，发布前做一次全文命令/参数一致性核对（可脚本化检查 README 命令是否存在）。
7. **指标测量口径不完整**：试点为脚本驱动人工确认与脚本生成规格，不能作为真实用户耗时/采纳率证明；试点无缺陷注入，检出率仅来自确定性基准； decomposed 模型调用费用未单列。教训：度量前先定义测量协议（谁在何时点、样本来源），没有测量样本的指标标“未验证”，不进入达标列。
8. **关于“UTM safeguard”**：本仓库证据中没有名为“UTM safeguard”的实现、测试或文档；可查到的浏览器自动化安全护栏是 browser-use prompt guardrails 契约测试、explore 域名白名单、`egress_allowlist` 与 V8 沙箱隔离，以及真实 demo 中发现并修复的“缺 URL 误标 `domain_not_allowed`”。如果“UTM safeguard”指外部运行环境或别的仓库中的机制，请补充出处，本文不虚构。

### 4.3 经验教训（可执行）

- 状态隔离先于自动化：可重放运行前必须 reset 外部系统；把 reset 纳入“运行前置步骤”并测试幂等。
- 生命周期 API 要有“创建≠执行”的显式契约；脚本化验收必须覆盖状态迁移与非法字段/枚举。
- 依赖完整性以干净环境安装 + 锁文件为准，不以开发者机器可运行为准；多依赖组逐组冒烟。
- 凡是“未实际执行”的环境路径（Docker、bash、冷缓存新机、E2E）单独列状态，不因设计完成或静态校验通过而勾选。
- 模型生成质量需要结构化 schema、引用锚点与采纳率/成本/人工时间的闭环度量；质量不足时明确降级而不影响主链。
- 并行 lane 的收益来自独占文件与 Integrator 收口；文档与门禁勾选要设单一更新责任人，在每个门禁点同步而非发布前集中补。
- 每轮评审修复后记录“哪些是确认的、哪些只是静态检查”，让后续复盘能区分。

## 5. Phase 1 排期建议（仅为建议，不承诺日期）

以下顺序按依赖与风险排列；`rough estimate` 为人日/相对周粗估，不代表承诺。若 `docs/project-execution-plan.md` §10 的三迭代计划不变，本建议可作为其落地顺序参考：M1/M2 先行解决可复现环境与真实接入，M3 质量、M4 收尾并行启动。

| 里程碑 | 优先级 | 建议依赖 | 范围内与退出条件 | Rough estimate |
| --- | --- | --- | --- | --- |
| M0（T6-6 内）发布收口 | 必须 | 本文、T6-4 | 关闭 R-1–R-4 或明确接受偏差；最终 HEAD 全量验证；tag v0.1.0；计划门禁与证据链接同步；发布说明如实标注限制 | 0.5–1 人日 |
| M1 可复现构建与容器/CI 基线 | P0/P1 | M0；I-6（Docker 可用/镜像缓存） | 控制面镜像 + compose 冒烟；Node 22 构建与容器内构建；bash 脚本实际执行；干净环境安装（含 `python-multipart` 已直接依赖、锁文件）；CI 跑 `make check`/`test-int`/`test-v8`/`bench`/web build；无头密钥环境变量注入；验收：CI 绿、compose 健康、Docker 测试 0 skipped | 1–2 周（约 5–10 人日） |
| M2 真实环境接入与安全护栏 | P1 | I-1/I-2 用户提供真实应用、账号、域名；M1 基础 | 真实应用 J1/J2 接入与三轮一致性试点；非 localhost 前的鉴权/RBAC/绑定控制；K-1、K-4 headless、K-12；验收：真实试点通过且密钥不泄漏、未授权访问被拒、限制与支持范围更新 | 2–3 周（约 10–15 人日） |
| M3 模型生成质量与候选采纳 | P1 | 模型配额/Key；M1（度量口径） | 修复 P-1：decompose prompt/schema/steps/expected/锚点；候选→采纳→草稿→评审门禁测试；验收：真实模型候选可用于规格，golden/试点采纳率 ≥60%（§7.3），引用 grounding 100%，单用例成本 ≤$0.2、人工耗时按真实用户协议 ≤10 分钟或明确调整门槛 | 1–2 周（约 5–10 人日） |
| M4 汇总字段、缺陷注入与运维韧性 | P1/P2 | M1、M3 部分 | P-3 run summary 统一；P-4 试点缺陷注入；V9 基准回归扩展；K-5/K-9/K-15–K-18（日志轮转 runbook、并发、备份/恢复增强、compose 种子与端口）；验收：API/报告一致、试点检出注入缺陷、恢复/并发演练通过 | 1–2 周（约 5–10 人日） |

资源不足时的先后：先 M1（否则 DoD 证据不可复现），M2 与 M3 可并行（依赖真实输入与模型 Key 独立），M4 随 M1/M3 后置。Phase 1 的失败闭环等 §10 条目（如 CI 失败诊断、缺陷归因、JUnit 输出、RTM、只读证据源）未在本表展开，由 Integrator 在 T6-6 的 Phase 1 排期确认中与上述里程碑合并，不擅自改计划。

## 6. 发布结论与 Integrator 在 T6-6 的最终核对清单

### 6.1 发布结论

1. **可发布的结论是有条件的**：Phase 0 的工程主链、demo SUT 试点、种子基准与审计/打包演练均已有可信证据，无已知 P0；但 G6 在计划中仍未全部勾选，`v0.1.0` tag、文档同步、最终 HEAD 全量测试与真实新机 30 分钟演练尚未完成。建议在 T6-6 关闭 §3.1 的 R-1–R-4 后发布。
2. **发布范围必须写明**：v0.1.0 为“本地单用户 + demo SUT 试点”版本；真实外部应用/账号/域名未接入；真实模型生成候选未达标且未被采纳；Docker 控制面镜像/compose、bash 脚本、E2E 冒烟、真实冷启动新机未验证。以上任何一项都不得在发布说明中写为通过或已支持。
3. **若 T6-6 选择带偏差发布**：需由 Integrator 明确记录接受哪些偏差（例如 R-3/R-4 暂缓）、对应 Phase 1 负责人与验收信号，并接受计划中相应门禁项保持未勾选或按决策规则处理，不能伪造勾选。

### 6.2 T6-6 核对清单

- [ ] 读取 `docs/project-execution-plan.md` §2.3 七条 DoD 与 §5 各门禁，补齐 G6 未勾选项及证据链接；核对/修正 G0/G1/G2 与 §12 未勾选状态（与实际执行记录一致）。
- [ ] 确认 T6-4 完成：`README.md` 的 `eval`/`bench`/`e2e`/CLI 注释、环境变量名（`TRACEPROOF_MODEL_API_KEY` vs `AI_DASHSCOPE_API_KEY`）与已知限制/操作文档一致；发布说明写明限制；`docs/known-limitations.md` 中 #11 保持“已修复”、其余未验证项不得写成已验证。
- [ ] 确认 `v0.1.0` tag 指向最终发布 commit（由 Integrator 执行，其他 lane 不自行打 tag），tag 内容与发布说明一致。
- [ ] 核对版本号一致性：写本文时 `backend/pyproject.toml`、`backend/traceproof/__init__.py`（`__version__`，`/api/health` 引用）仍为 `0.0.1`，而计划/tag 为 `v0.1.0`；T6-4 的 `docs/release-notes-v0.1.0.md` 已将此列为待 Integrator 决定项——在打 tag 前决定是否同步提升版本号并记录，避免 tag 与运行版本不一致。
- [ ] 在最终 HEAD 重跑并保存证据：`make check`（unit+contract+golden）、`make test-int`、`make test-v8`（0 skipped）、`make bench`（`EVAL-*` gate_passed）、`make contracts`、`pnpm typecheck/build`、`traceproof audit verify`；记录 commit、命令、结果；不要转引 `8efaebc` 时点的 1259/148 作为最终数字。
- [ ] 核对 Docker 现状冲突：`docker/runner.digest` 已记录 runner 镜像真实 image_id（`c09f...`，2026-12-27T04:14:25Z），而同时期控制面镜像 build 因 registry 不可达失败；确认 `make test-v8`/集成测试能否在最终环境运行，并在发布说明标注已验证/未验证的容器路径。
- [ ] 对 R-3（真实新机 30 分钟）与 R-4（`make e2e`）做出书面决定：补齐证据或记录为已接受偏差并保持相应门禁不勾选；`e2e` 目标若仍为占位，不得写“E2E 已通过”。
- [ ] 核对指标陈述：仅 V9 的 detection 1.0（16/16）、FP 0.0（0/26）、evidence 1.0（42/42）、consistency 1.0、cost 0.0 USD（基准无模型）与试点 6 次运行/3 轮一致/3/3 matched/证据包 5 项/审计链 213 与 96 可作为“已测”；草稿采纳率 ≥60%、人工 ≤10 分钟、dry-run 通过率、场景类型 ≥7、journey 测试点覆盖、试点缺陷注入、真实模型成本不得表述为已达门槛。
- [ ] 核对遗留清单归档：§3.1 R-1–R-4 与 §3.2 P-1–P-4、K-1–K-18 每项都有 owner、优先级、Phase 1 动作/验收信号；`known-limitations.md` 与 `pilot-g6-2.md` 的条目无遗漏；T6-6 同步 `project-execution-plan.md` / `multi-agent-execution-plan.md` 的相关记录（仅 Integrator/T6-6 执行）。
- [ ] 确认无“未做写通过”：包括试点真实模型候选、真实环境接入、Docker 控制面、bash 脚本、新机冷启动、E2E、Keychain/无头、Node 22 基线、备份语义校验等。
- [ ] 记录 T6-5 产物已提交（`docs/retrospective-v0.1.md`）并与最终发布 commit 一致。

## 7. 文件与分工记录

- 本文件为 T6-5（G6-5）唯一产物：`docs/retrospective-v0.1.md`。
- 本 lane 未修改代码、测试、配置、`README.md`、`docs/project-execution-plan.md`、`docs/multi-agent-execution-plan.md`，未执行测试或 benchmark，未 `git commit`、未 `git tag`。
- 并行 lane 变更（T6-4 等）由 Integrator 在最终门禁核对；本文证据基线为 `a6839ef` / `720de3c`，最终发布以 T6-6 的最终 HEAD 为准。

## 8. T6-6 最终核对与带偏差发布记录（2026-12-27）

- **执行结果**：Integrator 在最终 HEAD 复验 `ruff check`/`format --check`（224 files 通过）、unit+contract+golden **1259 passed**、integration **148 passed**、V8 定向 **84 passed**（0 skipped，runner 组）、`contracts export --check` 13 项通过、`pnpm --dir web typecheck`/`build` 通过、`traceproof audit verify` 事件链 213 条/审计链 96 条 OK、`scripts/e2e_smoke.py` PASS（`version=0.1.0`、`routes=8`、报告证据与人工确认面板）、打包清单 `version=0.1.0`/405 文件。`traceproof doctor` 在配置 `AI_DASHSCOPE_API_KEY` 时 7/7；最终独立校验 shell 未带该变量时 6 通过/1 失败（`model`），需用户设置环境变量后重跑。本机无 `make`，门禁以等价命令执行。
- **发布决定**：版本号统一 `0.1.0`，创建本地 **带偏差发布 tag `v0.1.0`**（demo SUT + 本地单用户 + 试点正路径）；更新 `docs/project-execution-plan.md` G0/G1/G2 证据勾选、G6 第 2/4/5 项勾选与 §12 前 5 项，并补 T6-4/T6-5/T6-6 执行记录。
- **保留未勾与接受偏差**：G6 第 1 项（§2.3 DoD 全部满足）与第 3 项（真实新机 30 分钟冷启动）保留未勾，DoD 第 6 条同理；DoD 第 4 条人工耗时无正式统计；Docker 控制面镜像/compose 未构建运行、bash 脚本未实跑、真实模型候选质量 P1（黄金集采纳率 5/14=35.7%）、试点缺陷注入未做、`GET /api/runs/{id}` summary 缺 run 级 verdict（P2）、独立 `explore` 任务未做/评测页只读等均如实保留。上述事项按本文 §5–§6 的 M1–M4 进入 Phase 1，不以 tag 声明完成。
- **历史清单说明**：§6.2 原核对清单保留为 T6-6 执行前状态记录；实际核对结论以本节为准。`make bench`/V9 指标沿用已记录的 `EVAL-261227-004`（repeat=2，detection 1.0/FP 0.0/evidence 1.0/consistency 1.0），本轮未追加真实模型标定。
