# MS5 API 契约（护栏与评测）

> 状态：T5-P0 冻结（v1.0，2026-12-27），T5-5 已按本文实现；适用于 G5-0 ~ G5-4 / V8、V9。
> 路由与契约字段以本文件 + `backend/traceproof/core/contracts/eval.py` 模型为准；
> 若实现与本文冲突，先修正本文再合并代码。

## 0. 通用约定

- Base URL：`/api`；请求 / 响应体均为 UTF-8 JSON（`application/json`）；时间一律 UTC ISO-8601
  （`...Z`）。
- 统一错误信封（`ErrorEnvelope`）沿用 v0：

```json
{
  "error": {
    "code": "benchmark_target_not_allowed",
    "message": "allow_real_env=false 时只允许 demo SUT 目标（demo-sut），拒绝：http://example.com",
    "details": {"allow_real_env": false}
  },
  "trace_id": "tr_ab12cd34"
}
```

- 状态码：`200` 查询成功；`202` 评测已受理并返回最终（同步完成）运行详情；`400`
  目标策略拒绝（`benchmark_target_not_allowed`）；`404 not_found`；`422 validation_error`
  （`details.errors[] = {loc, msg, type}`）。`501 ms5_not_implemented` 仅 T5-P0 占位，
  T5-4 / T5-5 合入后已移除；评测相关端点不返回 `201`。
- 契约模型均为 `ContractModel`（`extra="forbid"`、`frozen=True`），不进入
  `schema_export.SCHEMA_MODELS`（v0 公共契约保持 13 项）。

### T5-P0 路由状态

T5-P0 在 `api/eval_routes.py` 登记以下路由并返回 `501 ms5_not_implemented`；
T5-5 已在 `traceproof/evaluation/` 原地替换为真实实现，**路径 / 方法 / 请求字段名保持不变**：

| 方法与路径 | 请求模型 | 响应模型 | 说明 | 工作包 |
| --- | --- | --- | --- | --- |
| `POST /api/evals` | `EvalRunCreate` | `EvalRunDetail`（202） | 启动一次 `seed-demo` 基准评测 | T5-5 |
| `GET /api/evals` | query `limit`（默认 20） | `EvalRunList` | 最近评测运行（创建时间倒序） | T5-5 |
| `GET /api/evals/model-info` | — | `EvalModelInfo` | 模型 / 版本 / 镜像 digest / 环境开关只读信息 | T5-5 |
| `GET /api/evals/{eval_id}` | — | `EvalRunDetail` | 单次评测运行详情（含指标明细与配置快照） | T5-5 |

`eval_routes.py` 中 `model-info` 必须注册在 `{eval_id}` 之前。CLI 入口
`traceproof eval --benchmark seed-demo --start` 已接入；`--start` 在运行
`status=failed` 或 `status=completed` 但门禁未通过（`config.gate.passed=false`）时以非零退出码
（1）拦截指标回归，参数非法退出码为 2，目标被策略拒绝同样非零退出；
`traceproof evidence cleanup` 为 `evidence gc` 的等价别名；`make bench` 调用
`traceproof eval --benchmark $(BENCHMARK) --start`。

`POST /api/evals` 的 `202` 为兼容既有契约保留，但当前实现**同步执行**基准：响应体已是最终
`EvalRunDetail`（成功为 `completed` 并带指标，基础设施/服务失败为 `failed` 并带 `error`），
不是“已排队后台运行”语义。调用方必须检查 `status`；目标策略不合法时不创建运行、直接返回
`400 benchmark_target_not_allowed`，且不发起任何网络请求。ID 分配与插入在数据库事务中原子完成，
唯一约束冲突时重试，多 worker 并发不依赖进程内锁。

## 1. 数据模型速查（迁移 `0006_ms5_prep`）

> 执行计划 T5-P0 文本写作 `0005_ms5`；实际当时迁移 head 已是 `0005_ms4_prep`
> （MS4 前置），因此本迁移顺延为 `0006_ms5_prep`（`down_revision = "0005_ms4_prep"`），
> 表结构与执行计划一致。

| 表 | 关键字段 | 约束 / 不变量 |
| --- | --- | --- |
| `seed_defect` | `id` PK、`switch`、`benchmark`、`label`、`requirement`、`expected_error`、`detect_assertion`、`severity`、`status`、`created_at` | `switch` 唯一，与 `examples/demo-sut/demo_sut/defects.py` 的 8 个开关一一对应；`benchmark` 建索引 |
| `eval_run` | `id` PK（`EVAL-\d{6}-\d{3}`）、`benchmark`、`status`、`model_provider`、`model`、`model_version`、`image_digest`、`runner_version`、`metrics_json`、`config_json`、`error_json`、`started_at`、`ended_at`、`created_at`、`updated_at` | `status ∈ pending/running/completed/failed/blocked`；`benchmark` 建索引；`metrics_json` / `config_json` 默认 `{}` |
| `eval_metric` | `id` PK、`eval_run_id` FK→`eval_run.id`、`name`、`value`、`unit`、`details_json`、`created_at` | `(eval_run_id, name)` 唯一；FK `ON DELETE CASCADE` |

迁移验证方式：`upgrade_db` → `current_revision == "0006_ms5_prep" == head_revision()`
→ 校验表/列/约束 → `downgrade_db(db, "0005_ms4_prep")` 后三表消失 → 再升级回 head。

## 2. DTO 定义（`core/contracts/eval.py`）

- `EvalBenchmark = "seed-demo"`；`EvalRunStatus = pending | running | completed | failed | blocked`；
  `MetricUnit = ratio | usd | seconds | count | bool`。
- `EvalMetric`：`name`（≤80）、`value: float`、`unit`（默认 `ratio`）、`details: dict`。
- `EvalRunSummary`：`id`、`benchmark`、`status`、`created_at`（UTC 必填）、`started_at?`、
  `ended_at?`、`model_provider?`、`model?`、`model_version?`、`image_digest?`、
  `runner_version?`、`metrics: dict[str, float]`、`error: dict | None`。
- `EvalRunDetail(EvalRunSummary)`：追加 `metric_items: tuple[EvalMetric, ...]`、
  `config: dict`。`config` 为运行配置快照，包含 `benchmark`、`repeat`、`base_url`、
  `timeout_s`、`allow_real_env`、`egress_allowlist`、`image` 等，以及持久化的门禁结论
  `gate: {passed, failed_metrics, thresholds}` 与 `gate_thresholds`；不新增 DTO 字段，保持
  `EvalRunDetail` 合约兼容。
- `EvalRunList`：`items: tuple[EvalRunSummary, ...]`。
- `EvalRunCreate`：`benchmark`（默认 `seed-demo`）、`repeat`（1–5，默认 1，同条件重复次数，
  用于 V9 重复一致性）。
- `EvalModelInfo`：`provider`、`model`、`model_version?`、`image`、`image_digest?`、
  `runner_version?`、`allow_real_env`（默认 `false`）、`egress_allowlist: tuple[str, ...]`；
  **绝不包含任何密钥 / token**。
- `EvalRunSummary.error`：失败运行的结构化、脱敏错误对象。基础设施/传输/服务错误为
  `{code:"benchmark_infrastructure_error", message, kind, exception}`（`kind` 如
  `connection_refused` / `timeout` / `connection_reset` / `server_error` / `reset_failed`）；
  目标策略拒绝为 `benchmark_target_not_allowed`；其他执行失败/中断为 `benchmark_failed`。
  错误信息不写入原始敏感响应体。

样例：`examples/benchmark/sample-result.json`（`EvalRunDetail`，契约测试校验）。

## 3. 种子缺陷基准（G5-3 / V9）

- 基准定义：`examples/benchmark/catalog.json`，8 个种子缺陷对应
  `examples/demo-sut/demo_sut/defects.py` 的 8 个开关
  （`coupon_stack`、`threshold_gt`、`expired_coupon`、`nonmember_discount`、
  `pay_fail_state`、`double_submit`、`amount_format`、`invalid_hint`）。
- 指标名（`eval_metric.name` / `EvalRunSummary.metrics` 键固定）：`detection_rate`、
  `false_positive_rate`、`evidence_completeness`、`cost_usd`、`human_duration_s`、
  `repeat_consistency`。
- T5-5 验收（V9）：检出率 ≥ 0.70、误报率 ≤ 0.10、证据完整率 = 1.0，重复运行结论一致；
  `eval_run` 记录模型 / 版本 / 镜像 digest，评测模型与开发模型隔离。
- **失败分类**：只有断言不匹配才计为检出/误报；SUT 不可达、超时、连接重置、5xx 服务端错误
  与重置失败等会中止运行并落 `failed` + `benchmark_infrastructure_error`，不计 detected。
  评测中断/内部异常也会兜底落 `failed`，不残留 `pending`/`running`。
- **证据完整率**：按每条判定逐项校验必需证据——transcript 非空且 request/response 结构合法、
  checks 非空且为有效 Check、证据 sha256 实际 `verify_blob` 通过且大小 > 0；缺失任一项不计完整。
  transcript 对明显敏感字段与 query 参数（password/token/secret/authorization/cookie/api_key 等）
  做保守脱敏，不保留原值。
- **目标策略**：创建/执行前只读复用 `SandboxSpec` 校验目标；`allow_real_env=false` 时只允许
  配置的 demo SUT（默认 `http://127.0.0.1:8790` / `demo-sut`），`allow_real_env=true` 时须在
  有效出网白名单内；不合法时拒绝且不发请求。当前基准仍由 `benchmark.py` 直接 HTTP 驱动
  demo SUT，尚未改走 `SandboxRunner` 容器执行（是否在 T5-6 纳入沙箱由后续任务决定）。
- 评测页为只读视图，运行通过 API/CLI 发起；仅显式 `?mock=1` 或网络/超时/服务端 5xx（不含
  501）时显示明确标注的本地 mock 数据，404/405/501 错误不静默降级。

## 4. 沙箱与证据保留配置（T5-1 / T5-3 使用，T5-P0 登记）

`config.toml` 新增 `[sandbox]` 段（默认值见 `traceproof/config.py: SandboxConfig`）：
`image = "traceproof-runner:local"`、`read_only_root = true`、
`tmpfs = "/tmp:rw,noexec,nosuid,size=64m"`、`cpus = 1.0`、`memory_mb = 512`、
`timeout_s = 300`、`egress_allowlist = "demo-sut"`。真实环境总开关仍是
`[runner].allow_real_env = false`（V8 通过前不得开启）。证据保留：
`[evidence].full_retention_days = 30`、`summary_retention_days = 180`、
`hash_retention_days = 0`（0 = 长期保留，不清理）。
