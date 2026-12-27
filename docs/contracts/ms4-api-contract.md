# MS4 API 契约（Slice C 管得住）

> 状态：T4-P0 冻结（v1.0，2026-12-26）；Wave 4.1 回写（v1.1，2026-12-26）；Wave 4.3 报告指标扩展与 JUnit 导出 / 门禁修复（v1.2，2026-12-27）；阶段 A 运行列表与任务项目过滤（v1.3，2026-12-27）；阶段 B1 运行 API 判定摘要与执行字段（v1.4，2026-12-27）；运行/报告用例执行状态 API 规范化（v1.5，2026-12-27）。适用于
> G4-1 ~ G4-6 / V5 ~ V7。
> 路由与契约字段以本文件 + `backend/traceproof/core/contracts/` 模型为准；若实现与本文冲突，
> 先修正本文再合并代码。

## 0. 通用约定

- Base URL：`/api`；请求 / 响应体均为 UTF-8 JSON（`application/json`）；时间一律 UTC ISO-8601
  （`...Z`）。
- ID 格式：`CaseId=^TC-[A-Z0-9][A-Z0-9-]{2,}$`、`SetId=^[a-z][a-z0-9_-]{1,39}$`、
  `ManifestId=^MAN-\d{6}-\d{3}$`、`BaselineId=^BASE-\d{6}-\d{3}$`、`RunId=^RUN-\d{6}-\d{3}$`。
- 统一错误信封（`ErrorEnvelope`）：

```json
{
  "error": {
    "code": "ms4_not_implemented",
    "message": "运行创建（集合求值 / 生成清单 / 入队） 属于 T4-8，路由已登记、实现尚未接入",
    "details": {"work_package": "T4-8", "feature": "创建运行（集合求值 / 生成清单 / 入队）"}
  },
  "trace_id": "tr_ab12cd34"
}
```

- 状态码：`200` 查询/更新成功；`201` 创建成功；`202` 运行已入队；`404 not_found`；
  `409 invalid_state` / `conflict`；`422 validation_error` / 领域 `4xx`；`501 ms4_not_implemented`
  （仅 T4-P0 占位，随 T4-1 ~ T4-8 合入移除）。
- `422 validation_error` 的 `details.errors[] = {loc, msg, type}`。
- 布尔字段与枚举值小写下划线（如 `cannot_verify`、`l1_source`、`human_confirmed`）。

### T4-P0 路由状态

T4-P0 登记以下路由并返回 `501 ms4_not_implemented`（带 `details.work_package`）；后续工作包
原地替换为真实实现，**不得更改路径 / 方法 / 请求字段名**。Wave 4.1 完成后，T4-1（用例库）与
T4-2（断言 / 定位器）路由已接入真实实现，剩余 `T4-6 / T4-7 / T4-8` 仍为 501 桩：

| 文件 | 端点 | 工作包 |
| --- | --- | --- |
| `api/case_routes.py` | `GET /api/cases`、`GET /api/cases/{case_id}`、`GET /api/cases/{case_id}/sets` | T4-1 已实现；动态规则反查待 T4-6 |
| `api/assertion_routes.py` | `GET/POST /api/assertions`、`GET/POST /api/locators` | T4-2 已实现 |
| `api/set_routes.py` | `GET/POST /api/sets`、`PATCH /api/sets/{set_id}`、`GET /api/sets/{set_id}/resolve` | T4-6 |
| `api/manifest_routes.py` | `POST /api/baselines`、`GET /api/baselines/{baseline_id}`、`GET /api/runs/{run_id}/baseline-diff` | T4-7 |
| `api/run_routes.py` | `POST /api/runs`、`GET /api/runs`、`GET /api/runs/{run_id}` | T4-8 |
| `api/report_routes.py`（MS2 已有） | `GET /api/manifests/{manifest_id}`、`GET /api/runs/{run_id}/report`、`/api/verdicts/*` | 保持 |

## 1. 数据模型速查（迁移 `0005_ms4_prep`）

| 表 | 关键字段 | 约束 / 不变量 |
| --- | --- | --- |
| `case_entity`（扩列） | `tags_json`、`owner`、`journey` | 搜索筛选字段；`status: draft/reviewed/active/deprecated` |
| `case_version`（已有） | `case_id + version` 唯一、`spec_json`、`spec_hash` | 不可变（I1）；修订 = 追新版 |
| `assertion_def` | `id`、`project_id`、`name`、`kind`、`template_json`、`basis`、`origin_ref`、`status` | 入库断言必须有据（`l1_source` / `human_confirmed`） |
| `locator` | `id`、`case_id`、`name`、`strategy(role/testid/css)`、`value`、`rank`、`status`、`candidate_replacement` | 优先级 role → testid → css；失效标 `stale` + 候选替换 |
| `test_set` | `id`、`project_id`、`name`、`description`、`kind(static/dynamic)`、`status(draft/enabled/archived)` | `kind` 与成员 / 规则互斥 |
| `test_set_ref` | `set_id + case_id` 复合主键 | 只存引用，不复制用例（I2） |
| `test_set_rule` | `set_id`、`rule_json`、`rule_depth` | 动态集规则树；运行时求值（I2） |
| `baseline` | `id`、`project_id`、`name`、`manifest_id`、`note` | 只指向 `run_manifest`（I4） |
| `case_execution` | `id`、`run_id`、`manifest_id`、`task_id`、`case_id`、`case_version`、`case_version_id`、`status`、`verdict_id`、`flaky`、`cost_usd`、`duration_ms` | `(run_id, case_id)` 唯一；版本来自清单 |
| `attempt` | `id`、`case_execution_id`、`attempt_no`、`trigger(initial/retry/flaky_rerun)`、`status`、`transient_error`、`error_code`、`evidence_pack_id`、`duration_ms`、`started_at/ended_at` | `(case_execution_id, attempt_no)` 唯一；断言失败不重试 |
| `human_confirmation` | `id`、`verdict_id`、`task_id`、`action`、`actor`、`comment`、`evidence_hash`、`new_verdict_id` | append-only（I6） |

`run_manifest` / `manifest_entry` 沿用 MS1 结构：清单钉 `case_id + case_version`，`hash` 由
`manifest_digest(set_id, env, entries)` 计算，`entries` 按 `case_id` 升序且不重复。

## 2. 集合求值契约（`GET /api/sets/{set_id}/resolve`）

- 求值是纯函数：读取集合引用 / 规则 + 用例实体当前状态，**按当前最新版本**求值；不写库。
- 静态集返回 `refs` 中仍存在且非归档的用例；`deprecated` 用例保留在结果中但
  `executable=false`（由清单生成阶段跳过或标不可执行）。
- 动态集规则树：`filter`（`field ∈ priority/status/tag/journey/scenario_type`）、`ref`（嵌套集合）、
  `union`（≥2 对象）、`diff`（include − exclude）；最大深度 8（`rule_depth`）。
- 去重按 `case_id` 字典序稳定输出；引用循环 / 超过深度 → `422 rule_invalid`。

响应示例：

```json
{
  "set_id": "release-acceptance",
  "kind": "dynamic",
  "resolved_at": "2026-12-26T14:00:00Z",
  "members": [
    {
      "case_id": "TC-0142",
      "current_version": 2,
      "priority": "P0",
      "status": "active",
      "executable": true,
      "source_sets": ["smoke", "settlement-special"]
    }
  ],
  "warnings": []
}
```

## 3. 端点

### 3.1 用例库（G4-1 / T4-1）

`GET /api/cases?project_id=&status=&priority=&tag=&owner=&journey=&q=&limit=&offset=`

```json
{
  "items": [
    {
      "id": "TC-0142",
      "project_id": "demo",
      "title": "结算主路径：优惠券叠加 + 余额支付",
      "priority": "P0",
      "scenario_type": "combination",
      "status": "active",
      "tags": ["结算", "优惠券"],
      "owner": "qa@demo.local",
      "journey": "J1 结算主路径",
      "current_version": 2,
      "created_at": "2026-12-26T08:30:00Z",
      "updated_at": "2026-12-26T08:30:00Z"
    }
  ],
  "total": 1
}
```

`GET /api/cases/{case_id}` → `{case, versions[], current_version}`（`versions` 为摘要列表，
`current_version` 为最新版全量；版本只读，不可回写）。
`GET /api/cases/{case_id}/sets` → `{case_id, sets: [{id, name, kind, status}]}`（反查
`test_set_ref` 显式引用；动态集合规则引用由 T4-6 补充）。

补充端点（T4-1 已实现，供 UI / 后续工作包调用）：

- `POST /api/cases` 请求 `{project_id, spec, actor?, owner?, source_task_id?}` → `201
  {case, version, downstream}`；`case_id` 重复 409，未知 project / source_task 404，空断言或
  占位断言 422 `empty_assertion`。
- `POST /api/cases/{case_id}/versions` 请求 `{spec, actor?, owner?, expected_version?}` →
  `201 {case, version, downstream}`；版本号 `max+1` 连续递增，旧版本标 `stale=true` 并重置下游；
  用例已弃用 409，`expected_version` 冲突 409，`spec.case_id` 与路径不一致 422。
- `POST /api/cases/{case_id}/transitions` 请求 `{to_status, actor?, comment?}` → `{case,
  version, review}`；合法迁移 `draft→reviewed`、`reviewed→active|deprecated`、
  `active→deprecated`（deprecated 终态），非法迁移 409 `invalid_state`；每次迁移写
  `case_review` 审计记录（`review` 字段返回该记录）。
- `GET /api/cases/{case_id}/diff?from_version=&to_version=` → `{case_id, from_version,
  to_version, from_hash, to_hash, changes: SpecChange[], structured}`；`structured` 含字段级
  `{changed, before, after}`、标签 `{before, after, added, removed}`、步骤/断言按 key 的
  `{added, removed, changed}`；未知用例/版本 404。

### 3.2 断言模板与定位器（G4-2 / T4-2）

- `POST /api/assertions` 请求：`{project_id, name, kind, description?, template, basis, origin_ref}`；
  响应 `201` 返回 `assertion_def` 全量（含 `id`）。
- `GET /api/assertions?project_id=&kind=` → `{items, total}`。
- `POST /api/locators` 请求：`{project_id?, case_id?, name, strategy: "role"|"testid"|"css", value, rank?}`；
  响应 `201` 返回 `locator`（`status: "active"`）。
- `GET /api/locators?case_id=&status=` → `{items, total}`；失效检查与候选替换建议由 T4-2 补充
  到 `locator.candidate_replacement / stale_reason`。
- 补充端点（T4-2 已实现）：`GET /api/assertions/templates?category=ui|network|api_json` 返回内置
  模板目录；`GET /api/assertions/{assertion_id}`、`GET /api/locators/{locator_id}` 读取单条；
  `POST /api/locators/{locator_id}/check` 请求 `{elements: [...], hint?}`，按候选页面元素快照
  执行静态失效检查并落库，返回最新 `locator`（失效时写 `candidate_replacement /
  stale_reason` 且标 `stale`，有效时清空候选并更新 `last_seen_at`）。
- 定位器策略优先级 `role(10) → testid(20) → css(100)`；同范围重复登记相同
  `strategy+value` 复用原记录，同范围同名但定义不同 409；无据断言（`basis` / `origin_ref`
  不合法）422。

### 3.3 测试集（G4-3 / T4-6）

`GET /api/sets?project_id=&kind=&status=` → `{items: TestSet[], total}`（`TestSet` 形状见
`core/contracts/test_set.py` 与 `examples/ms4/fixtures/set-*.json`）。

`POST /api/sets` 请求（示例）：

```json
{
  "id": "release-acceptance",
  "name": "发布验收",
  "description": "并 / 差 / 嵌套示例",
  "project_id": "demo",
  "kind": "dynamic",
  "status": "enabled",
  "rule": {"op": "filter", "field": "priority", "operator": "in", "values": ["P0", "P1"]}
}
```

静态集用 `"refs": [{"case_id": "TC-0142"}]`，不得携带 `rule`；动态集用 `rule`，不得携带 `refs`。
`PATCH /api/sets/{set_id}` 支持改 `name / description / status / refs / rule`；修改成员只改引用 /
规则，不改用例本体，也不升用例版本。`status=archived` 的集合不出现在运行选择列表，仍可查询。
`GET /api/sets/{set_id}/resolve` 见 §2。

### 3.4 运行清单与基线（G4-4 / T4-7）

- `GET /api/manifests/{manifest_id}`（已有，`RunManifest` JSON；见 `examples/contracts/run-manifest.json`）。
- `POST /api/baselines` 请求：`{project_id?, name, manifest_id, note?}`；`201` 返回
  `{id, project_id, name, manifest_id, note, created_by, created_at}`。`manifest_id` 不存在 →
  `404 not_found`。
- `GET /api/baselines/{baseline_id}` → 基线对象。
- `GET /api/runs/{run_id}/baseline-diff` → 本次运行对应清单 vs 最新基线的差异：

```json
{
  "run_id": "RUN-261226-001",
  "manifest_id": "MAN-261226-002",
  "baseline_id": "BASE-261226-001",
  "baseline_manifest_id": "MAN-261226-001",
  "diff": {
    "added": [{"case_id": "TC-0150", "case_version": 1}],
    "removed": [{"case_id": "TC-0148", "case_version": 2}],
    "changed": [{"case_id": "TC-0142", "baseline_version": 1, "current_version": 2}],
    "unchanged": [{"case_id": "TC-0144", "case_version": 3}]
  }
}
```

无基线时 `baseline_id=null` 且 `diff.added` 为全部成员（不报错）。

### 3.5 运行（G4-5 / T4-8）

`POST /api/runs` 请求（`set_id` / `manifest_id` / `case_ids` 三选一，`env` 必填）：

```json
{
  "set_id": "release-acceptance",
  "env": "demo"
}
```

或

```json
{
  "manifest_id": "MAN-261226-001",
  "env": "demo"
}
```

或

```json
{
  "case_ids": ["TC-0142", "TC-0144"],
  "env": "demo"
}
```

- `set_id`：先求值集合（§2）并生成新清单（钉当前版本），再入队执行；
- `manifest_id`：按历史清单重放，钉住版本不变（I3）；
- `case_ids`：按给定用例当前版本生成清单后执行。
- `task_id`（可选，V7 多 Run 聚合）：不传时新建 1 个回归任务并加入 1 条 Run；传入时校验该任务存在、
  为回归类型且处于 `pending_execution`，在同一任务下追加新清单与 `queued` Run（不新建任务）。
  未知任务 404；任务类型非 `regression` 返回 422 `validation_error`（`details.task_type`）；
  任务非 `pending_execution` 返回 409 `invalid_state`。与 G1-4 一致，`POST /api/runs`
  只入队不自动开始，`POST /api/tasks/{task_id}/start`（CLI `--start`）启动该任务下全部待执行 Run。
- 响应 `202`：`{run_id, manifest_id, task_id, status: "queued", created_at}`（`task_id` 为传入的
  任务或新创建的回归任务）；`env` 不在 `allow_real_env=false` 允许范围时返回
  `422 validation_error`（`details={field:"env", value, allowed:["demo"], allow_real_env}`）；
  `allow_real_env=true` 时接受任意非空 `env`。
- `GET /api/runs`（运行列表，阶段 A 修复「该接未接」）：
  - 查询参数：`project_id`（可选，≤40 字符）经 `run.task_id -> task.project_id` 过滤，
    无 task 的运行在指定项目时不返回；未知项目返回 `{"items": [], "total": 0}`，不 404；
    `status`（可选：`queued` / `running` / `completed` / `failed` / `cancelled`），非法值返回
    `422 invalid_input`（`details={field:"status", value, allowed:[...]}`）；`limit`（默认 50，
    范围 1..200；不提供 offset 分页）。
  - 排序：`created_at desc, id desc`（稳定）。
  - 响应 `200`：`{"items": [RunDetail, ...], "total": N}`；`total` 是应用过滤后、`limit`
    之前的匹配总数；`items` 每项与 `GET /api/runs/{run_id}` 返回对象同形（含 `summary`、
    `case_executions` 与 `attempts`）。
- `GET /api/runs/{run_id}`：

```json
{
  "run_id": "RUN-261226-001",
  "task_id": "TASK-261226-001",
  "manifest_id": "MAN-261226-001",
  "env": "demo",
  "status": "queued",
  "summary": {
    "total": 3,
    "passed": 0,
    "failed": 0,
    "error": 0,
    "blocked": 0,
    "cannot_verify": 0,
    "verdicts": {"pass": 0, "fail": 0, "error": 0, "blocked": 0, "cannot_verify": 0},
    "verdict": null
  },
  "cost_usd": 0.0,
  "case_executions": [
    {
      "id": "CEX-261226-001",
      "case_id": "TC-0142",
      "case_version": 2,
      "case_version_id": "CV-261226-001",
      "status": "queued",
      "flaky": false,
      "cost_usd": 0.0,
      "duration_ms": 0,
      "attempts": [],
      "verdict_id": null
    }
  ]
}
```

- 运行 `summary`（v1.4 追加，保持在既有 6 个键 `total/passed/failed/error/blocked/cannot_verify`
  之上，不改名、不删除）：
  - `verdicts`：五态判定计数，键固定为 `pass`、`fail`、`error`、`blocked`、`cannot_verify`
    （`flaky` 是标签，不单独计为 outcome）。按每个 `case_execution` 的当前判定计数：优先取
    `case_execution.verdict_id`，缺省回退该用例最新追加的 Verdict；同一用例的旧 verdict / override
    历史不重复计数。即使 queued / 空 Run 也返回完整五个键（值为 0）。
  - `verdict`：仅当 Run 恰好只有一个 `case_execution` 且其存在当前判定时，返回该当前判定的
    `outcome` 字符串；多用例 Run、无当前判定或空 Run 返回 `null`，不制造整体判定。
- `case_executions[]`（v1.4 追加）：`case_version_id`（清单钉住的版本行 ID，可为 `null`）、
  `cost_usd`（number，缺省 `0.0`）、`duration_ms`（int，缺省 `0`）。
- `case_executions[].status`（v1.5 统一 API 输出）：API 状态枚举为 `queued`、`running`、
  `passed`、`failed`、`error`、`blocked`、`cannot_verify`。内部 `pending` 输出为 `queued`，
  内部 `pass` 输出为 `passed`，内部 `fail` 输出为 `failed`；其余值原样输出（未知历史值
  不报错）。`GET /api/runs` 列表项、`GET /api/runs/{run_id}` 详情与任务报告
  `case_results[].status` 使用同一套 API 状态枚举与映射。
- 无 `case_execution` 行的历史 Run 沿用已存 `summary_json` 字段作为兜底，并将 `verdicts`
  归一为上述五个键（缺失补 0）、`verdict` 缺失补 `null`；`GET /api/runs` 列表项与
  `GET /api/runs/{run_id}` 详情继续同形。
- 改判一致性（v1.4）：`POST /api/verdicts/{verdict_id}/override` 追加新 Verdict 与审计/事件
  （原判定仍不可修改）的同时，若被改判的判定是该用例当前判定，则同步更新对应
  `case_execution.verdict_id` 为新判定、`status` 为新 outcome 对应的用例执行状态；API 输出
  按 v1.5 统一规范化（`pass`→`passed`、`fail`→`failed`，`error` / `blocked` / `cannot_verify`
  原样输出），
  并刷新该 Run 已存摘要的 6 个状态计数与 `verdicts`；`confirm` / `reject` 仍只追加确认审计，
  不改变当前判定指针或状态。

执行语义（G4-5）：按清单并行分片（默认 `runner.parallel=2`）；单用例超时
`runner.case_timeout_s`；仅瞬时错误自动重试（`runner.max_retries`），断言失败不重试；flaky
独立重跑并打标签（`verdict` 的 `labels: ["flaky"]`，不得新增 `outcome=flaky` / I5）；
每个 attempt 产 1 个 `evidence_pack` → `verdict`，写回 `case_execution / attempt / verdict`
并推进任务状态机（当前 planner 下回归任务完成后停在 `waiting_human`，待人确认）。

报告端点保持 MS2 定义：`GET /api/runs/{run_id}/report`、`GET /api/tasks/{task_id}/report?run_id=`
（报告只引用清单，不复制清单内容 / I3）。`GET /api/tasks/{task_id}/report`（不带 `run_id`）按
`task_id` 聚合该回归任务下全部 Run 的 Verdict / 报告 / 成本（V7：`runs` 数组逐条列出 Run，任务
汇总为各 Run 之和；带 `run_id` 时仅返回该 Run）。聚合口径与扩展字段（向后兼容 MS2）：

- 每个 `runs[]` 新增 `case_results[]`（每个 `case_execution` 一项）：`case_execution_id`、
  `case_id`、`case_version`、`status`（API 状态枚举与映射同 v1.5 `case_executions[].status`）、
  `flaky`、`priority`、`cost_usd`、`duration_ms`、
  `verdict`、`verdict_history`、`evaluations`、`evidence_pack`、`raw_result`、`confirmations`；
  当前判定优先取 `case_execution.verdict_id`，缺省取该用例最新追加的 Verdict。
- 单用例 Run 的顶层 `verdict` / `verdict_history` / `evaluations` / `evidence_pack` /
  `raw_result` / `confirmations` 保持与 `case_results[0]` 相同（兼容 MS2）；多用例 Run 顶层
  `verdict` 为 `null`，`verdict_history` / `evaluations` / `confirmations` 按 `case_results`
  顺序拼接，`evidence_pack` / `raw_result` 为 `null`。
- `summary.by_outcome`、`summary.total_verdicts`、`summary.flaky` 按每个
  `case_execution` 的当前 Verdict 计数（同一用例的旧 verdict / override 历史不重复计数）；
  `issues[]` 每个非 `pass` 当前判定一项，并带 `case_execution_id`。
- 成本聚合：`summary.total_cost_usd` 与顶层 `total_cost_usd` 均为各 `runs[].cost_usd` 之和；
  `summary.total_runs` 为 `runs` 条数。
- 任务列表过滤（阶段 A 修复）：`GET /api/tasks` 新增可选查询参数 `project_id`（≤40 字符）
  与 `type`（任务类型，≤32 字符），在 `limit` 之前按 `TaskRow.project_id` / `TaskRow.type`
  精确过滤（可组合）；响应仍为 `{"tasks": [...], "total": N}`，`total` 为本次返回条数；
  未知项目或未知类型返回空列表（不返回 422）。此前 `docs/contracts` 下无
  `GET /api/tasks` 列表的契约条目，此处为阶段 A 的最小补充说明。

#### 报告指标扩展与 JUnit 导出（MS4 原型 v0.7）

以下内容仅追加字段与端点，不删除、不改名、不改写既有报告字段语义；实现由纯函数模块
`traceproof/reporting.py` 提供。

**断言级证据映射与满足规则**：

| 断言 `kind`（`AssertionKind`） | 所需证据（按顺序） |
| --- | --- |
| `ui_text` / `ui_state` | `screenshot`（标签 `截图`）、`dom_snapshot`（标签 `DOM`） |
| `network` / `api_json` | `network`（标签 `Network 抓包`） |
| `db` | `db_snapshot`（标签 `DB 快照`） |
| `log` | `log`（标签 `日志`） |
| `visual` | `screenshot`（标签 `截图`） |
| 其他 / 未知 `kind` | 无所需证据（要求 0） |

单条所需证据 `kind` 的满足判定：当前判定对应的 `evidence_pack` 必须存在；证据包
`missing_required` 中不得包含该 `kind` 或标签（包含任一即不满足）；证据包 `items` 中至少存在
一条 `kind` 相同且 `truncated=false` 的条目即满足（不要求该条目的 `required` 为真）；证据包缺失时
全部不满足。未知断言 `kind` 的 `required_evidence=[]`、`evidence_required=0`、
`evidence_satisfied=0`。

**报告扩展字段**：

- `case_results[].evaluations[]` 以及 run 顶层 `evaluations[]`（单用例 Run 即该用例当前判定评估，
  多用例 Run 按 `case_results` 顺序拼接的当前判定评估）每条追加：
  `required_evidence: [{"kind": str, "label": str, "satisfied": bool}]`、
  `evidence_required: int`、`evidence_satisfied: int`。`verdict_history[].evaluations[]` 保持原样，
  不追加这些字段；同一用例的历史 verdict / override 不重复计入指标。
- 每个 `runs[]` 的 `summary` 保留 Run 原有字段（如 `total` 等）并追加：
  `effective_pass_rate: float | null` 与
  `assertion_evidence: {"required": int, "satisfied": int, "rate": float | null}`。
  `effective_pass_rate = pass / (pass + fail + error + cannot_verify + blocked)`；
  `assertion_evidence.required/satisfied` 为该 Run 当前判定中带 `evaluations` 的用例所需证据总数 /
  满足数，`rate = satisfied / required`。分母为 0 时对应值为 `null`。
- 任务顶层 `summary` 追加 `effective_pass_rate` 与 `assertion_evidence`：按该任务当前全部
  `case_results` 的当前判定计算（计数口径同既有 `summary.by_outcome`，不重复计历史判定；只有
  evaluations 的判定计入断言证据指标）。
- `structured_summary` 保持既有结构（`stages` / `artifacts` / `events`）不变，不新增
  `by_outcome` / `effective_pass_rate`；通过率在 `summary` 中提供。

**JUnit 端点**：

- `GET /api/tasks/{task_id}/report/junit`（可选 `?run_id=`）：导出该任务（或指定 Run）的 JUnit XML；
  响应 `Content-Type: application/xml; charset=utf-8`，
  `Content-Disposition: attachment; filename="traceproof-{task_id}.xml"`（`task_id` 中
  `[A-Za-z0-9._-]` 以外字符替换为 `_`）。
- `GET /api/runs/{run_id}/report/junit`：导出指定 Run 的 JUnit XML；
  `Content-Disposition: attachment; filename="traceproof-{run_id}.xml"`（文件名清洗同上）。
- task / run 不存在或 `run_id` 不存在时走统一错误信封 404（`code="not_found"`）。

**JUnit XML 结构**：`build_junit_xml(report, run_id=None)` 从报告聚合结果生成。

- 根元素 `<testsuites name="TraceProof" tests failures errors skipped time>` 汇总所选 Run；
  `run_id` 过滤时只输出匹配的 Run，每个 Run 一个
  `<testsuite name="{run_id} · {env}" tests failures errors skipped time>`（`env` 缺失时为
  `unknown`），无匹配时 `tests=0`。
- 每个 `case_results[]` 生成一个
  `<testcase classname="traceproof.{env}" name="{case_id}" time="{duration_s}">`；`time` 由
  `duration_ms / 1000` 生成（缺省为 `0`）。
- 五态映射：`pass` → 空 testcase（仅 flaky 时含属性）；`fail` →
  `<failure type="AssertionFailed" message="...">原因文本</failure>`；`error` →
  `<error type="ExecutionError" message="...">原因文本</error>`；`cannot_verify` →
  `<skipped message="cannot_verify · {reason}"/>`；`blocked` →
  `<skipped message="blocked · {reason}"/>`。无当前判定的用例（如未执行）写入
  `<skipped message="no_verdict · 尚未产生判定"/>`。`reason` 优先取 verdict 的 `summary`，
  依次回退到 `reason_codes` 拼接、outcome 的中文兜底，不输出空 message。
- 每个 testsuite 的 `<properties>` 至少包含：`traceproof.run`、`traceproof.pass`、
  `traceproof.fail`、`traceproof.error`、`traceproof.cannot_verify`、`traceproof.blocked`、
  `traceproof.flaky_tag`（flaky 用例数）、`traceproof.effective_pass_rate`、
  `traceproof.assertion_evidence_rate`；比率为原始比例，分母为 0 时写 `null`。
- flaky 用例（`case_result.flaky` 为真或当前 verdict `labels` 含 `flaky`）在 testcase 内写入
  `<properties><property name="traceproof.flaky" value="true"/></properties>`。
- 所有文本与属性均做 XML 转义，并剔除 XML 1.0 非法控制字符。

Runner 库（T4-4，内部 Python 接口，非 HTTP）：`traceproof_runner.batch.execute_manifest(...)`
按清单钉住 `case_id + case_version` 并行执行（默认 `parallel=2`）；返回
`RunExecutionResult {status, env, parallel, case_timeout_s, max_retries, duration_ms, cost_usd,
manifest_id, run_id, case_executions[], summary}`，其中 `CaseExecutionResult` 对齐
`case_execution` 字段（`case_id, case_version, status, flaky, labels, verdict_id,
evidence_pack_id, duration_ms, cost_usd, final_attempt_no, error_code, attempts`），
`AttemptResult` 对齐 `attempt` 字段（`attempt_no, trigger(initial/retry/flaky_rerun),
status, transient_error, error_code, duration_ms, started_at/ended_at, evidence_pack_id`）。
仅瞬时错误按 `max_retries` 重试；仅最终 `fail`（可配置）触发独立 `flaky_rerun`，重跑通过时
`flaky=true, labels=["flaky"]`；不新增 `outcome`。缺钉住版本默认拒绝执行
（`PinnedCaseNotFoundError`），`missing_case_policy="record"` 时记录
`error_code=case_version_missing`。T4-8 负责写回 `case_execution / attempt / verdict`。

## 4. 错误码

| HTTP | code | 含义 |
| --- | --- | --- |
| 404 | `not_found` | 集合 / 用例 / 清单 / 基线 / 运行不存在 |
| 409 | `invalid_state` | 状态不允许（如归档集合执行、基线引用缺失） |
| 409 | `conflict` | 唯一键冲突（重复集合 ID、重复引用） |
| 409 | `empty_assertion` | 空断言用例进入运行清单（I1 守卫） |
| 422 | `validation_error` | 请求体 / 查询参数校验失败 |
| 422 | `rule_invalid` | 规则树形状 / 深度 / 循环非法 |
| 422 | `set_kind_mismatch` | 静态集带 `rule` 或动态集带 `refs` |
| 501 | `ms4_not_implemented` | T4-P0 占位；由对应工作包实现后移除 |

## 5. T4-P0 验收边界

- `make check` 通过；`0005_ms4_prep` upgrade / downgrade / upgrade 往返成功；
- `api/case_routes.py`、`assertion_routes.py`、`set_routes.py`、`manifest_routes.py`、
  `run_routes.py` 已注册到 `create_app()`，未实现端点返回统一 `501` 信封；
- `examples/ms4/fixtures/*.json` 全部通过对应 Pydantic 契约校验；
- `runner.parallel=2`、`runner.case_timeout_s=120`、`runner.max_retries=1` 可从 `config.toml`
  与环境变量覆盖；
- `traceproof run --set ... --env ... [--start]` 命令骨架保留（实现由 T4-8 接入）。
