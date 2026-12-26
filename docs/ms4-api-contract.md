# MS4 API 契约（Slice C 管得住）

> 状态：T4-P0 冻结（v1.0，2026-12-26）。适用于 G4-1 ~ G4-6 / V5 ~ V7。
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

T4-P0 只登记以下路由并返回 `501 ms4_not_implemented`（带 `details.work_package`）。后续工作包
原地替换为真实实现，**不得更改路径 / 方法 / 请求字段名**：

| 文件 | 端点 | 工作包 |
| --- | --- | --- |
| `api/case_routes.py` | `GET /api/cases`、`GET /api/cases/{case_id}`、`GET /api/cases/{case_id}/sets` | T4-1 / T4-6 |
| `api/assertion_routes.py` | `GET/POST /api/assertions`、`GET/POST /api/locators` | T4-2 |
| `api/set_routes.py` | `GET/POST /api/sets`、`PATCH /api/sets/{set_id}`、`GET /api/sets/{set_id}/resolve` | T4-6 |
| `api/manifest_routes.py` | `POST /api/baselines`、`GET /api/baselines/{baseline_id}`、`GET /api/runs/{run_id}/baseline-diff` | T4-7 |
| `api/run_routes.py` | `POST /api/runs`、`GET /api/runs/{run_id}` | T4-8 |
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

`GET /api/cases/{case_id}` → `{case, versions[], current_version}`（版本只读，不可回写）。
`GET /api/cases/{case_id}/sets` → `{case_id, sets: [{id, name, kind, status}]}`（引用反查）。

### 3.2 断言模板与定位器（G4-2 / T4-2）

- `POST /api/assertions` 请求：`{project_id, name, kind, description?, template, basis, origin_ref}`；
  响应 `201` 返回 `assertion_def` 全量（含 `id`）。
- `GET /api/assertions?project_id=&kind=` → `{items, total}`。
- `POST /api/locators` 请求：`{project_id?, case_id?, name, strategy: "role"|"testid"|"css", value, rank?}`；
  响应 `201` 返回 `locator`（`status: "active"`）。
- `GET /api/locators?case_id=&status=` → `{items, total}`；失效检查与候选替换建议由 T4-2 补充
  到 `locator.candidate_replacement / stale_reason`。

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
- 响应 `202`：`{run_id, manifest_id, task_id?, status: "queued", created_at}`；`env` 不在
  `allow_real_env=false` 允许范围时返回 `422` / `409`（T4-8 定稿，Phase 0 只允许 demo SUT）。
- `GET /api/runs/{run_id}`：

```json
{
  "run_id": "RUN-261226-001",
  "task_id": "TASK-261226-001",
  "manifest_id": "MAN-261226-001",
  "env": "demo",
  "status": "queued",
  "summary": {"total": 3, "passed": 0, "failed": 0, "error": 0, "blocked": 0, "cannot_verify": 0},
  "cost_usd": 0.0,
  "case_executions": [
    {
      "id": "CEX-261226-001",
      "case_id": "TC-0142",
      "case_version": 2,
      "status": "pending",
      "flaky": false,
      "attempts": [],
      "verdict_id": null
    }
  ]
}
```

执行语义（G4-5）：按清单并行分片（默认 `runner.parallel=2`）；单用例超时
`runner.case_timeout_s`；仅瞬时错误自动重试（`runner.max_retries`），断言失败不重试；flaky
独立重跑并打标签（`verdict` 的 `labels: ["flaky"]`，不得新增 `outcome=flaky` / I5）；
每个 attempt 产 1 个 `evidence_pack` → `verdict`，写回 `case_execution / attempt / verdict`
并推进任务状态机。

报告端点保持 MS2 定义：`GET /api/runs/{run_id}/report`、`GET /api/tasks/{task_id}/report?run_id=`
（报告只引用清单，不复制清单内容 / I3）。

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
