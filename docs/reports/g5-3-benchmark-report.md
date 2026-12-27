# G5-3 种子缺陷基准报告（T5-5）

> 日期：2026-12-27；范围：MS5 / G5-3、V9；实现：`backend/traceproof/evaluation/`、`api/eval_routes.py`、`cli.py eval`。
> 契约：`docs/contracts/ms5-api-contract.md` v1.0。基准名：`seed-demo`。

## 1. 目标与结论

用仓库自带 `examples/demo-sut` 的 8 个缺陷注入开关验证 TraceProof 评测链：种子缺陷可被检出、无误报、每条判定有可校验证据、同条件重复一致，并产出六项指标与评测运行记录。

| 验收点（V9） | 阈值 | 实测（repeat=2，真实 demo SUT） | 结论 |
| --- | --- | --- | --- |
| 缺陷检出率 `detection_rate` | ≥ 0.70 | **1.00**（16/16） | 通过 |
| 误报率 `false_positive_rate` | ≤ 0.10 | **0.00**（0/26） | 通过 |
| 证据完整率 `evidence_completeness` | = 1.00 | **1.00**（42/42 判定满足必需证据：transcript 非空且结构有效、checks 非空有效、证据 sha256 校验通过） | 通过 |
| 重复一致性 `repeat_consistency` | = 1.00 | **1.00**（2 次签名一致，distinct=1） | 通过 |
| 单用例成本 `cost_usd` | 展示项 | 0.0（确定性 HTTP 基准，不调用模型） | 如实记录 |
| 人工耗时 `human_duration_s` | 展示项 | 0.0（全自动、无人工确认步骤） | 如实记录 |

V9 四条硬阈值全部达标。评测运行同时记录模型 provider/model、镜像 `image_digest`（读取 `docker/runner.digest` 的真实 `image_id`，不伪造）、`runner_version` 与配置快照。

## 2. 基准设计（确定性 HTTP，不依赖模型）

`traceproof/evaluation/benchmark.py` 直接以 HTTP + Cookie 会话驱动 demo SUT，每用例开始先 `POST /__demo/reset` 重置状态与缺陷开关：

- **8 条检测用例**（每条对应 1 个缺陷开关）：
  1. `coupon_stack`：会员折扣 + CUT30 叠加，应付 169.20 元；
  2. `threshold_gt`：小计恰为 200.00 元时满 200 减 30 可用；
  3. `expired_coupon`：EXPIRED10 被拒绝；
  4. `nonmember_discount`：非会员不享 9 折；
  5. `pay_fail_state`：支付失败（余额不足/故障）后订单仍待支付且券可用；
  6. `double_submit`：相同 `Idempotency-Key` 重复提交只生成 1 单；
  7. `amount_format`：金额显示保留两位小数；
  8. `invalid_hint`：无效优惠码提示「优惠码无效」。
- **5 条回归用例**（正常业务路径，作为误报基线）：会员登录会话、会员 9 折报价 196.20、CUT30 报价 188.00、正常下单支付成功（余额/券状态更新）、幂等键重复下单返回同一订单。
- **两次采样**：`baseline`（缺陷全关，13 条用例全部应通过，失败即误报）；`detection`（逐缺陷单独开启，仅运行该缺陷对应用例；用例**失败**代表缺陷被检出）。
- **失败分类**：只有用例断言不匹配（`Check.passed=false`）才计入 detected / 误报。SUT 不可达、超时、连接重置、5xx 服务端错误以及 `POST /__demo/reset` 失败等基础设施/传输/服务错误会抛出 `BenchmarkInfrastructureError` 并中止本次基准，**不**计为缺陷检出；运行落 `status=failed`，`error.code=benchmark_infrastructure_error`，并记录脱敏后的 `kind`/异常类型（不写入原始响应体或敏感输出）。
- **指标公式**：
  - `detection_rate = detected / 8`（仅断言不匹配计入；每 repeat 8 条，repeat 次累计）；
  - `false_positive_rate = 基线失败数 / 基线执行数`；
  - `evidence_completeness = 证据完整判定数 / 判定总数`；单条判定完整需同时满足：transcript 非空且每项有合法 request/response 结构、checks 非空且为有效 Check、证据 sha256 实际 `verify_blob` 通过且大小 > 0；
  - `repeat_consistency = 出现次数最多的重复签名次数 / repeat`；签名是当次 `baseline` 与 `detection` 全部结论布尔集合的 SHA-256；
  - `cost_usd=0.0`、`human_duration_s=0.0`。
- **证据**：每条判定（含失败）将 `{benchmark, case_id, kind, defect, enabled_defects, passed, checks, transcript}` 以 canonical JSON 写入 `EvidenceStore`；`transcript` 记录 method/path/body/请求头与 status/body，对明显敏感字段（如 password/token/secret/authorization/cookie/api_key、敏感 query 参数）递归替换为 `[REDACTED]`，不保留原值；Cookie 会话由客户端内部维护，不进 transcript。写入后实际执行 `verify_blob`，再结合 transcript、checks 与 sha 校验综合判定证据完整率。
- **配置快照**：`benchmark/repeat/base_url/timeout_s/allow_real_env/egress_allowlist/image/gate_thresholds/started_at/ended_at/duration_s` 及模型/镜像字段，并持久化 `gate: {passed, failed_metrics, thresholds}`；`allow_real_env` 来自配置，默认 `false`。

## 3. API / CLI / 数据

- `POST /api/evals`（`{"benchmark":"seed-demo","repeat":1..5}`）→ `202` + `EvalRunDetail`（含 `metrics`、`metric_items`、`config`）。当前为兼容既有契约仍返回 `202 Accepted`，但**在请求内同步执行完成**并落盘 `eval_run` / `eval_metric`，响应已包含最终 `status`（`completed` 或 `failed`），不是后台排队语义；调用方必须检查 `status` / `error`，不能仅凭 202 判定成功。ID 分配与插入在 DB 事务中原子完成，唯一约束冲突时重试；多 worker 并发不依赖进程内锁。执行被中断或内部异常时兜底把运行标为 `failed`，避免残留 `pending`/`running`。
- 目标策略校验在创建/执行前进行：`allow_real_env=false` 时只允许配置的 demo SUT（默认 `http://127.0.0.1:8790` / `demo-sut`）；`allow_real_env=true` 时目标必须在有效出网白名单内。不合法时拒绝且不发起任何 HTTP 请求：API 返回 `400 benchmark_target_not_allowed`（不创建运行），CLI 非零退出。
- `GET /api/evals?limit=1..100` → `EvalRunList`（`created_at desc, id desc`）；`GET /api/evals/{eval_id}` → 详情或 `404 not_found`；`GET /api/evals/model-info` → `EvalModelInfo`（只读、不含任何密钥值）。
- `traceproof eval --benchmark seed-demo [--repeat N] [--start] [--db PATH] [--json]`：不带 `--start` 仅创建 `pending` 记录；带 `--start` 执行并输出运行 ID 与指标；`status=failed` 或 `status=completed` 但 `config.gate.passed=false` 均以退出码 1 结束（门禁提示 `benchmark_gate_failed`，仍先输出运行 ID/指标），参数非法退出码 2，目标被策略拒绝同样非零退出。`make bench` 调用该命令，因此可通过退出码拦截指标回归。
- 运行 ID 形如 `EVAL-261227-001`，按日递增且在并发创建下由事务 + 重试保证唯一；`eval_metric` 每指标一行；`eval_run.error_json` 为脱敏错误对象：基础设施/传输/服务错误 `{code:"benchmark_infrastructure_error", message, kind, exception}`，目标策略拒绝 `{code:"benchmark_target_not_allowed", message, exception}`，其他执行失败/中断 `{code:"benchmark_failed", message, exception}`；错误运行 `status=failed`。

## 4. 验证记录（2026-12-27）

- 真实基准（repeat=2，demo SUT 手动起于 8797）直调 `run_benchmark`：`detection_rate=1.0, false_positive_rate=0.0, evidence_completeness=1.0, repeat_consistency=1.0, gate_passed=True`；42 条判定证据全部通过校验。
- 新增集成测试 `backend/tests/integration/test_eval_benchmark.py`（真实 demo SUT + TestClient lifespan + 临时 DB/证据目录）覆盖：模型信息（不泄露密钥、真实 digest）、POST 202→completed→六指标/明细/配置、证据 blob SHA-256 与脱敏（无 Cookie）、GET 列表/详情、未知 ID 404、非法 benchmark/repeat 422、CLI 创建 pending + `--start --json` 达标。
- 更新 `backend/tests/contract/test_eval_contract.py` 与 `backend/tests/integration/test_ms5_prep.py`：由 501 桩断言改为真实接线断言；契约测试不再期待 `ms5_not_implemented`。
- 曾修复的问题：`docker/runner.digest` 实际为 JSON，初版解析误按 `key=value` 读出 `image_digest=None`，已兼容 JSON；`threading.Lock` 在 Python 3.12 不是类型，锁获取改用 `None` 判断；`metric_items`/`metrics` 输出按契约固定顺序。
- 审查修复后验证（2026-12-27）：`pytest -q tests/unit/test_eval_benchmark.py tests/contract/test_eval_contract.py tests/integration/test_eval_benchmark.py tests/integration/test_eval_safety.py tests/unit/test_cli.py` → **29 passed**；`pytest -q tests/integration/test_ms5_prep.py tests/unit/test_cli.py` → **16 passed**；`ruff check` / `ruff format --check`（本轮改动文件）通过；`pnpm --dir web typecheck` 与 `pnpm --dir web build` 通过。新增单元测试覆盖：不可达/超时/重置/5xx/reset 失败不计检出、断言失败计检出、证据完整性逐项校验、低指标门禁失败、目标策略拒绝零请求、并发 ID 唯一与异常落 failed、脱敏、CLI 门禁非零退出；新增 API 集成测试覆盖策略拒绝 400。

## 5. 已知边界与后续

1. 本基准为确定性 HTTP 流程，不调用模型，因此 `cost_usd=0`、`human_duration_s=0` 如实反映；G3/G4 的真实模型链路与评测不在此基准内（评测隔离）。
2. 基准要求 demo SUT 可访问（`TRACEPROOF_RUNNER__DEMO_BASE_URL`，默认 `http://127.0.0.1:8790`）；不可达/超时/连接重置/5xx 时中止评测，`POST /api/evals` 返回 `202` + `status=failed` 运行详情（`error.code=benchmark_infrastructure_error`），不计为缺陷检出，CLI 退出码 1（`benchmark_gate_failed` 仅指已完成但门禁未通过）。
3. `docker/runner.digest` 的 `repo_digest` 为 null（本地构建未 push），`image_digest` 使用本机真实 `image_id`。
4. 本基准当前仍由 `benchmark.py` 直接 HTTP 驱动 demo SUT，但创建/执行前会只读复用 `SandboxSpec` 的目标策略（demo/allowlist）校验；尚未改走 `SandboxRunner` 容器执行。T5-6 / v8-wire 是否将评测纳入沙箱执行由后续任务决定，本轮不改 `runners/sandbox.py` 等并行文件。
5. V8 沙箱负向与 T5-6 MS5 门禁验收在后续门禁任务中合并执行；`SandboxRunner` 生产接线见 T5-6。
6. 评测页 (`web/src/pages/EvalPage.tsx`) 仍为只读视图，不提供运行按钮；仅在显式 `?mock=1` 或网络/超时/服务端 5xx（不含 501）时展示明确标注的本地演示数据，404/405/501 等错误直接暴露给页面错误态。真实执行通过 API / CLI 发起。
