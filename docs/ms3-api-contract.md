# MS3 API 契约（冻结面，2026-12-26）

本文件是 MS3（生成工作台）各并行 lane 的唯一接口约定；可执行模型在
`backend/traceproof/core/contracts/ms3.py`，模型网关接口在
`backend/traceproof/gateway/contracts.py`。字段冲突时以代码模型为准，并同步回本文件。

## 0. 通用约定

- 所有端点挂在 `/api` 下，JSON 请求 / 响应（`Content-Type: application/json`），FastAPI 生成 OpenAPI：`GET /api/openapi.json`。
- 时间一律 UTC ISO 8601 带 `Z`（`UtcDatetime`）；ID：项目 / 应用 / 环境用 slug（`^[a-z][a-z0-9_-]{1,39}$`），其余资源用带前缀的资源 ID（`CND-…` / `RLV-…` 等，契约层为 `str`，由各 lane 生成且全局唯一、按创建时间递增）。
- **错误信封**（复用 `api/errors.py`，不要另建格式）：

```json
{
  "error": {
    "code": "empty_assertion",
    "message": "review 被阻断：用例 TC-SAMPLE-01@v1 没有任何断言（I1：空断言草稿不得评审 / 编译 / dry-run / 入库）",
    "details": {"stage": "review", "case_id": "TC-SAMPLE-01", "version": 1}
  },
  "trace_id": "tr_ab12cd34"
}
```

- 422 请求校验失败固定 `code="validation_error"`，`details.errors` 为 FastAPI 校验错误列表。
- 常见状态码：`400 invalid_input`、`404 not_found`、`409 invalid_state / conflict / budget_exceeded`、`422 validation_error`、`501 not_implemented`（仅 T3-P0 骨架，lane 实现后不得留 501）、`502 model_call_failed / model_output_invalid`、`503 model_not_configured`。
- **错误码表**（新增错误码先更新本表）：

| code | HTTP | 触发 |
|---|---|---|
| `not_found` | 404 | 路径 / body 引用的资源不存在 |
| `conflict` | 409 | 唯一键冲突（同项目同名应用 / 环境 / 密钥引用） |
| `invalid_state` | 409 | 状态机不允许（确认点已关闭、版本不是 draft、未评审就编译、未 dry-run 就 commit、已回滚再回滚） |
| `empty_assertion` | 422 | 空断言四道守卫：`details.stage` 为 `review` / `compile` / `dry_run` / `commit`，另带 `case_id`、`version`、`missing_assertions`、`has_assertions` |
| `budget_exceeded` | 409 | ModelGateway 单任务或单日预算触顶；`details.limit_type`、`spent_usd`、`limit_usd`（见 §5.2） |
| `model_not_configured` | 503 | 未配置真实 provider 且未显式选择 fake provider |
| `model_call_failed` | 502 | 上游模型调用失败（超时 / 网络 / 5xx，重试后） |
| `model_output_invalid` | 502 | 结构化输出校验失败（修复重试耗尽） |
| `secret_store_failed` | 500 | OS keychain 不可用或写入失败（不得回退明文落库） |

## 1. 数据模型速查（Pydantic 见 `ms3.py`）

### 1.1 项目 / 应用 / 环境 / 密钥引用

`Project(id, name, description?, created_at, updated_at)`。`id` 仅 slug 字符，创建后不可改。

`Application(id, project_id, name, description?, created_at, updated_at)`；`id` 在项目内唯一（全库亦唯一，便于路径引用）。

`Environment(id, application_id, name, base_url, kind, health_status, health_detail, health_checked_at?, created_at, updated_at)`：

- `kind`: `demo | test | staging | prod`（默认 `demo`）；Phase 0 仅允许把 `demo` 环境用于 Runner。
- `health_status`: `unknown | ok | unreachable | degraded`，由 `POST /environments/{id}/health-check` 探测 `base_url` 更新；失败不删除环境。

`CredentialRef(id, project_id, name, kind, provider, secret_ref, created_at, updated_at)`：只含引用元数据；`secret` 只在创建请求里出现一次，永不回显、不写日志、不落 SQLite。`provider="keyring"`，`secret_ref` 形如 `keyring:traceproof:<project_id>/<slug>`（由 T3-2 实现生成）。

### 1.2 来源与锚点

`Source(id, project_id, kind, title, content, content_hash, meta, anchors, created_at, updated_at)`：

- `kind`: `prd | dictation | upload | manual | url`；`content_hash` 为 UTF-8 正文 sha256。
- `SourceAnchor(id, anchor_key, section?, line_start?, line_end?, quote)`：每个章节标题 / 列表项 / 段落各生成一个锚点，行号 1 起、闭区间，`quote` 是原文可回点片段；`anchor_key` 在来源内唯一。
- `SourceSummary` 是不带 `content` / `anchors` 的列表视图；详情接口返回完整 `Source`。

### 1.3 候选卡与确认点

`Candidate(id, project_id, task_id?, source_id?, origin_anchor_id?, title, scenario_type, authority_level, preconditions, steps[], data, suggested_expected?, expected_basis?, citation?, source_type, status, dedupe_key, merged_into_id?, meta, created_at, updated_at)`：

- `authority_level`: `L1`（PRD/AC 原文）/ `L3`（推断）；探索发现的候选最高 `L3`。
- `suggested_expected` 无原文依据时必须为 `null` 且 `expected_basis=null`（不得编造 expected）；有依据时 `expected_basis="l1_source"` 且必须带 `citation`（原文锚点）。`suggested_expected` 仅建议，**不**进入 CaseSpec 断言，除非人工采用并确认。
- `status`: `proposed`（待确认）→ `adopted`（采用，入池）/ `merged`（并入 `merged_into_id`）/ `ignored`（忽略）。`merged` 的卡保留记录但不作为池成员；`ignored` 不可批量采用。
- `scenario_type` 默认 `normal`；生成阶段默认只产出 `normal`，不得宣称覆盖边界 / 异常场景。
- `dedupe_key` 为确定性去重键（由 T3-6 定义：规范化标题 + 步骤序列的哈希），同项目池内重复键合并，保留最高权威级（L1 > L2 > L3 > L4），同级保留最早创建。

`ConfirmationPoint(id, task_id?, project_id, candidate_id, kind="candidate_review", prompt, options, status, action?, actor?, comment?, merged_into_id?, resolved_at?, created_at, updated_at)`：

- `options` 默认 `["adopt","merge","ignore","edit"]`；`status`: `open | resolved`。
- 每个 `proposed` 候选卡在拆解后默认生成一个 `open` 确认点；批量采用不关闭仍 `open` 的确认点（需逐张或调用 resolve 留存决策）。

`ConfirmationResolveRequest(action, actor="local", comment?, merged_into_id?, edited?)`：

- `adopt`：候选 → `adopted`；`merge`：候选 → `merged`，`merged_into_id` 必须是同项目内非自身、非 ignored 的已采用候选，且保留更高权威级；`ignore`：候选 → `ignored`；`edit`：`edited` 非空，可改 `title / scenario_type / preconditions / steps / data / suggested_expected` 后置为 `adopted`（改过 expected 的卡不参与整批采用）。
- 每次动作追加 `CandidateDecision(id, candidate_id, confirmation_point_id?, task_id?, action, actor, comment?, merge_target_id?, edited?, created_at)`，不改历史。

`BatchAdoptRequest(candidate_ids, actor="local")` → `BatchAdoptResponse(adopted[], skipped[{candidate_id, reason}])`：

- 仅在 `skipped` 中跳过：非 `proposed`（`already_decided`）、有冲突（`conflict`：重复 `dedupe_key` 且均未确认）、多匹配（`multi_match`：同候选同时命中多条 AC / 多个池内重复源）、改过 expected（`expected_edited`）、已忽略（`ignored`）；其余成功置 `adopted`。部分失败仍返回 200，不整体回滚。

### 1.4 CaseSpec 草稿与版本

`SpecVersion(case_id, version, status, review_status, stale, stale_reason?, spec: CaseSpec, spec_hash, created_by, created_at, updated_at)`：

- `status`: `draft | reviewed | active | deprecated`；`review_status`: `pending | approved | rejected`。
- `spec_hash` = `spec` 规范化 JSON 的 sha256（`content_hash` 规则）；`status` 以 `spec.status` 为准同步。
- **不可变**：`review_status=approved` 或 `status != draft` 的版本禁止原地修改；修改必须走 `PUT .../draft` 产生新草稿版本（`version+1`）。
- 空断言草稿允许创建 / 更新；评审通过、编译、dry-run、入库四处均用 `ensure_assertions_ready` 校验，拒绝时 `code="empty_assertion"` 且 `details.stage` 区分四道守卫。
- 修改已评审 / 已编译版本后：旧版本（含曾 `reviewed/active`）标 `stale=true`（`stale_reason="spec_updated_to_v<N>"`）；仅该 case 关联的下游编译产物 / dry-run 记录标 stale，仅该 case 关联的 `compile/dry_run/commit` 阶段重置为 `pending`；关联任务（非 `running`、非终态）回 `waiting_human`。

### 1.5 其他模型

- `ModelMessage(role: system|user|assistant, content)`；`ModelUsageSummary(prompt_tokens, completion_tokens, total_tokens, cost_usd, latency_ms, model, model_version?)`。
- `SpecDraftCreate(spec, actor, task_id?)`：`task_id` 为可选的任务 ID（`TaskId`，长度 ≤ 40）；提供时校验任务存在（不存在 → 404 `not_found`）并记录为用例的 `source_task_id`，后续保存草稿的下游重置可按该任务/case 细粒度关联；未传时保持旧的文本/产物关联方式。`SpecDraftUpdate(spec, actor)`；`SpecReviewRequest(action, version?, comment?, actor)`（`reject` 必须带 `comment`）。
- `CompileRequest(version?, actor)`、`DryRunRequest(version?, attempts?)`、`CommitRequest(version?, actor)`、`RollbackRequest(commit_sha, reason?, actor)`。

## 2. 项目 / 应用 / 环境 / 密钥 / 来源（T3-2，`api/project_routes.py`）

| 方法 | 路径 | 请求 | 成功响应 | 说明 |
|---|---|---|---|---|
| POST | `/api/projects` | `ProjectCreate` | 201 `ProjectOut` | 重复 id → 409 `conflict` |
| GET | `/api/projects` | — | 200 `ProjectList` | 按 `created_at` 升序 |
| GET | `/api/projects/{project_id}` | — | 200 `ProjectOut` | |
| PATCH | `/api/projects/{project_id}` | `ProjectUpdate` | 200 `ProjectOut` | 未提供字段保持原值 |
| DELETE | `/api/projects/{project_id}` | — | 204 | 级联删除应用 / 环境 / 密钥引用 / 来源 / 候选 / spec 记录（审计与事件保留） |
| POST | `/api/projects/{project_id}/applications` | `ApplicationCreate` | 201 `ApplicationOut` | body 不含 project_id |
| GET | `/api/projects/{project_id}/applications` | — | 200 `ApplicationList` | |
| GET | `/api/applications/{application_id}` | — | 200 `ApplicationOut` | |
| PATCH | `/api/applications/{application_id}` | `ApplicationUpdate` | 200 `ApplicationOut` | |
| DELETE | `/api/applications/{application_id}` | — | 204 | 级联删除环境 |
| POST | `/api/applications/{application_id}/environments` | `EnvironmentCreate` | 201 `EnvironmentOut` | |
| GET | `/api/applications/{application_id}/environments` | — | 200 `EnvironmentList` | |
| GET | `/api/environments/{environment_id}` | — | 200 `EnvironmentOut` | |
| PATCH | `/api/environments/{environment_id}` | `EnvironmentUpdate` | 200 `EnvironmentOut` | |
| DELETE | `/api/environments/{environment_id}` | — | 204 | |
| POST | `/api/environments/{environment_id}/health-check` | — | 200 `HealthCheckOut` | 探测 `base_url`（超时 5s；空 `base_url` → `unknown`），更新 `health_status` / `health_detail` / `health_checked_at` |
| POST | `/api/projects/{project_id}/credentials` | `CredentialCreate` | 201 `CredentialRefOut` | secret 写入 keyring 后只回落引用；keyring 失败 → 500 `secret_store_failed` |
| GET | `/api/projects/{project_id}/credentials` | — | 200 `CredentialList` | 永不返回 secret |
| DELETE | `/api/credentials/{credential_id}` | — | 204 | 同时删除 keyring 条目（尽力而为） |
| POST | `/api/projects/{project_id}/sources` | `SourceCreate` | 201 `SourceOut` | 解析并持久化 anchors；`content_hash` 服务端计算 |
| GET | `/api/projects/{project_id}/sources` | — | 200 `SourceSummaryList` | 摘要，无正文 |
| GET | `/api/sources/{source_id}` | — | 200 `SourceOut` | 含正文与 anchors |
| DELETE | `/api/sources/{source_id}` | — | 204 | 候选的外键 `source_id` 置空 |

创建请求示例：

```json
POST /api/projects/demo/sources
{"kind":"prd","title":"需求 v1","content":"# 需求\n## R2 ...","meta":{"filename":"prd.md"}}
```

响应示例（片段）：

```json
{
  "id": "SRC-LX4K9A2C",
  "project_id": "demo",
  "kind": "prd",
  "title": "需求 v1",
  "content": "# 需求\n## R2 ...",
  "content_hash": "6f3c...",
  "meta": {"filename": "prd.md"},
  "anchors": [
    {"id":"ANC-…","anchor_key":"R2","section":"R2","line_start":2,"line_end":2,"quote":"## R2 ..."}
  ],
  "created_at": "2026-12-26T08:00:00Z",
  "updated_at": "2026-12-26T08:00:00Z"
}
```

## 3. 拆解 / 候选池 / 确认动作（T3-6，`api/decompose_routes.py`）

| 方法 | 路径 | 请求 | 成功响应 | 说明 |
|---|---|---|---|---|
| POST | `/api/generate/decompose` | `DecomposeRequest` | 200 `DecomposeResponse` | 按来源拆解出候选卡 + 确认点；`task_id` 非空时把候选/确认点挂到该任务，未传时只按来源生成；模型调用经 ModelGateway；触顶 → 409 `budget_exceeded` 且不重试；无模型配置 → 503 `model_not_configured`（单测用 fake） |
| GET | `/api/projects/{project_id}/candidates` | query：`task_id?`、`source_id?`、`status?` | 200 `CandidateList` | 按 `created_at` 升序 |
| GET | `/api/projects/{project_id}/candidate-pool` | query：`include_merged?`(默认 false) | 200 `CandidatePoolOut` | 池 = `adopted`（含合并后的代表卡）；同 `dedupe_key` 合并，保留最高权威级 |
| GET | `/api/candidates/{candidate_id}` | — | 200 `CandidateOut` | |
| GET | `/api/projects/{project_id}/confirmation-points` | query：`status?`、`task_id?` | 200 `ConfirmationPointList` | |
| GET | `/api/confirmation-points/{point_id}` | — | 200 `ConfirmationPointOut` | |
| POST | `/api/confirmation-points/{point_id}/resolve` | `ConfirmationResolveRequest` | 200 `ConfirmationResolveResponse` | 已 resolved 再调 → 409 `invalid_state` |
| POST | `/api/projects/{project_id}/candidate-pool/batch-adopt` | `BatchAdoptRequest` | 200 `BatchAdoptResponse` | 部分跳过仍 200；详见 §1.3 |

`GET /api/projects/{project_id}/candidates?task_id=TASK-...` 响应示例：

```json
{
  "items": [
    {
      "id": "CND-000001",
      "project_id": "demo",
      "task_id": "TASK-261226-001",
      "source_id": "SRC-LX4K9A2C",
      "origin_anchor_id": "ANC-000001",
      "title": "会员使用 CUT30 券后按 9 折结算",
      "scenario_type": "normal",
      "authority_level": "L1",
      "preconditions": ["买家已登录"],
      "steps": [{"action": "打开结算页", "target": "/checkout", "input": {}}],
      "data": {"coupon": "CUT30"},
      "suggested_expected": "¥169.20",
      "expected_basis": "l1_source",
      "citation": {"source_type":"prd","source_id":"SRC-LX4K9A2C","section":"R2","line_start":7,"line_end":8,"quote":"使用 CUT30 券后，实付金额为 ¥169.20。"},
      "source_type": "prd",
      "status": "proposed",
      "dedupe_key": "…",
      "merged_into_id": null,
      "meta": {},
      "created_at": "2026-12-26T08:05:00Z",
      "updated_at": "2026-12-26T08:05:00Z"
    }
  ]
}
```

`POST /api/generate/decompose` 响应：`{task_id?, project_id, source_id, candidates:[CandidateOut...], confirmation_points:[ConfirmationPointOut...]}`；来源不存在 → 404 `not_found`；来源正文为空 → 422 `invalid_input`。

`POST /api/confirmation-points/{id}/resolve` 示例：

```json
{"action":"edit","actor":"local","comment":"补充前置条件","edited":{"preconditions":["买家已登录","购物车有可结算商品"]}}
```

响应：`{"candidate": {...}, "decision": {"id":"CND-DEC-…","candidate_id":"CND-000001","confirmation_point_id":"CPT-…","task_id":"TASK-261226-001","action":"edit","actor":"local","comment":"补充前置条件","merge_target_id":null,"edited":{"preconditions":["买家已登录","购物车有可结算商品"]},"created_at":"…"}}`。

## 4. CaseSpec 草稿 / 评审 / Diff（T3-7，`api/spec_routes.py`）

| 方法 | 路径 | 请求 | 成功响应 | 说明 |
|---|---|---|---|---|
| POST | `/api/projects/{project_id}/specs` | `SpecDraftCreate` | 201 `SpecVersionOut` | 新建用例实体 + v1 草稿；`spec.version` 归一为 1、`status` 归一为 `draft`；`task_id?` 非空时校验任务存在（404 `not_found`）并记录 `source_task_id`；case_id 重复 → 409 `conflict`；空断言允许 |
| GET | `/api/projects/{project_id}/specs` | query：`status?`、`stale?` | 200 `SpecVersionList` | 每用例最新版本摘要 |
| GET | `/api/projects/{project_id}/specs/{case_id}/versions` | — | 200 `SpecVersionList` | 该用例全部版本摘要，`version` 升序 |
| GET | `/api/projects/{project_id}/specs/{case_id}/versions/{version}` | — | 200 `SpecVersionOut` | 含完整 `spec` |
| PUT | `/api/projects/{project_id}/specs/{case_id}/draft` | `SpecDraftUpdate` | 200 `SpecSaveResponse` | 最新版本若为 `draft` 则原地更新（version 不变）；若最新为 `reviewed/active/deprecated` 或不存在则新增 `version+1` 草稿；同时执行下游 stale 重置，返回值见 §4.1 |
| POST | `/api/projects/{project_id}/specs/{case_id}/versions/{version}/review` | `SpecReviewRequest` | 200 `SpecReviewResponse` | 仅 draft 且 `review_status=pending/rejected` 可评审；先跑空断言守卫（`empty_assertion`，details.stage=`review`）；`approve` → `review_status=approved`、`status=reviewed`；`reject` → `review_status=rejected`、保持 draft，`comment` 必填；每次追加 `CaseReview` 记录 |
| GET | `/api/projects/{project_id}/specs/{case_id}/diff` | query：`from_version`、`to_version` | 200 `SpecDiffResponse` | 两个版本 `spec` 的字段级 diff（JSON pointer 路径）；版本不存在 → 404 |

### 4.1 保存与下游重置（`SpecSaveResponse`）

```json
// 可选：POST /api/projects/demo/specs 请求体可带 task_id，把草稿关联到来源任务
{"spec": { "...": "CaseSpec" }, "actor": "local", "task_id": "TASK-261226-001"}
```

```json
{
  "spec_version": {
    "case_id": "TC-SAMPLE-01",
    "version": 2,
    "status": "draft",
    "review_status": "pending",
    "stale": false,
    "stale_reason": null,
    "spec": { "...": "CaseSpec" },
    "spec_hash": "9b1c...",
    "created_by": "local",
    "created_at": "2026-12-26T09:00:00Z",
    "updated_at": "2026-12-26T09:00:00Z"
  },
  "downstream": {
    "reset_stages": ["compile", "dry_run", "commit"],
    "artifacts_marked_stale": 1,
    "task_status": "waiting_human"
  }
}
```

规则：

1. 首次从 `reviewed/active` 进入新草稿或修改已评审内容时，`reset_stages` 列出被重置的下游阶段（已存在且已完成的 `compile/dry_run/commit`），`spec_version.stale=false`（新内容本身不 stale），旧版本 `stale=true`；`artifacts_marked_stale` 为被标 stale 的编译产物 / dry-run 记录数。按 case 粒度收敛：只标 stale 名称/元数据（或所属阶段输入/输出）指向该 case 的产物，只重置与该 case 有直接关联的下游阶段；同一任务里其它 case 独占的阶段与产物不受影响。仅当任务没有任何 case 级细粒度关联、只能靠任务 `goal/source` 文本命中时才回退到整任务下游重置，且仍排除显式属于其它 case 的阶段/产物。
2. 没有下游产物时 `reset_stages=[]`、`artifacts_marked_stale=0`、`task_status=null`。
3. 关联任务存在时：`waiting_human`/`queued`/`done` 等非终态、非运行态任务回 `waiting_human` 并清空 lease/error；`failed` 等保留原状态与 `error_json` 证据（例如 `budget_exceeded`）；`running` 任务由 worker 持有租约，跳过重置（阶段/产物与 lease 均不动）。下游阶段 `status=pending`、`attempt=0`、清空 error 与输出；审计记录变更前后状态；已产生证据保留。
4. 评审通过响应：`{"spec_version": {...}, "review": {"id":"CRV-…","case_id":"…","version":1,"action":"approve","comment":null,"actor":"local","created_at":"…"}}`；拒绝必须带 `comment`，不满足由 422 校验拒绝。

## 5. 编译 / dry-run / 入库 / 回滚（T3-8，`api/compile_routes.py`）

| 方法 | 路径 | 请求 | 成功响应 | 说明 |
|---|---|---|---|---|
| POST | `/api/projects/{project_id}/specs/{case_id}/versions/{version}/compile` | `CompileRequest`（body 可省略） | 200 `CompileResponse` | 只接受 `review_status=approved` 且非 stale 的版本；先跑空断言守卫（stage=`compile`）；编译产物写 `cases-repo` 工作区（不提交）；若用例有 `source_task_id`，写入 `artifact` 记录（`kind="compile"`，`task_id=source_task_id`，`meta_json` 含 `case_id`/`version`），供保存草稿时定位并标 stale；重复编译同 hash 返回 `status="already_compiled"` |
| POST | `/api/projects/{project_id}/specs/{case_id}/versions/{version}/dry-run` | `DryRunRequest`（body 可省略） | 200 `DryRunResponse` | 需已有编译产物；守卫 stage=`dry_run`；`attempts` 默认取 `config.dry_run.attempts`（1–2）；失败进入修订（不自动改 spec）；两次结果不一致标 `flaky=true`（仅标签）；若用例有 `source_task_id`，写入 `artifact` 记录（`kind="dry_run"`，`meta_json` 含 `case_id`/`version` 与 dry-run 结果摘要） |
| POST | `/api/projects/{project_id}/specs/{case_id}/versions/{version}/commit` | `CommitRequest`（body 可省略） | 200 `CommitResponse` | 需评审通过 + 编译完成 + dry-run 通过 + 工作区仅有本用例改动；守卫 stage=`commit`；**单写者**：由编译服务做唯一一次 Git 提交（`cases/<case_id>/v<version>/spec.json` + 生成测试），失败回滚工作区；成功后 `case.status=active`、版本 `status=active`；提交 / 产物记录写审计；无 dry-run 通过 → 409 `invalid_state` |
| POST | `/api/projects/{project_id}/specs/{case_id}/rollback` | `RollbackRequest` | 200 `RollbackResponse` | `commit_sha` 必须属于该用例的入库提交；生成一个新的 revert 提交（不改写历史），版本标 `deprecated`；不存在 / 不属于 → 404 或 409 `invalid_state` |

`CompileResponse` 示例：`{"case_id":"TC-SAMPLE-01","version":1,"status":"compiled","commit_sha":null,"spec_path":"cases/TC-SAMPLE-01/v1/spec.json","test_path":"cases/TC-SAMPLE-01/v1/test_case.py"}`。

`DryRunResponse` 示例：

```json
{"case_id":"TC-SAMPLE-01","version":1,"status":"passed","attempts":[{"attempt":1,"status":"passed","duration_ms":1340,"summary":{"run_id":"RUN-261226-001","verdict":"pass"}}],"flaky":false,"needs_revision":false}
```

`CommitResponse` 示例：`{"case_id":"TC-SAMPLE-01","version":1,"status":"active","commit_sha":"3f2a9c1...","spec_path":"...","test_path":"...","commit_message":"case: activate TC-SAMPLE-01@v1"}`。

`RollbackResponse` 示例：`{"case_id":"TC-SAMPLE-01","reverted_commit":"3f2a9c1...","new_commit_sha":"b7e1d04...","status":"rolled_back"}`。

## 6. 模型网关与内部端点（T3-1，`gateway/*`、`api/internal_routes.py`）

### 6.1 冻结接口（`traceproof/gateway/contracts.py`）

```python
class ModelGateway(Protocol):
    async def complete(
        self,
        task_id: str,
        schema: type[T],
        messages: Sequence[ModelMessage],
        budget: BudgetConfig | None = None,
    ) -> T: ...
```

- 返回已通过 Pydantic 校验的 `schema` 实例；结构化输出失败时最多 2 次修复重试（config `model.max_retries`），仍失败抛 `ModelOutputError`（`code=model_output_invalid`）。
- 每次调用（含重试）写 `model_usage`：provider、model、model_version、schema_name、request_id、attempt、prompt/completion/total tokens、cost_usd、latency_ms、status、error_code、prompt_hash、可选 prompt_json/response_json（`model.retain_prompts=false` 时仅存 hash）。密钥永不落日志 / DB / 响应。
- 预算：单任务上限取任务 `budget.limit_usd` 或 `config.budget.task_usd`，单日上限取 `config.budget.day_usd`；触顶抛 `BudgetExceeded`（`limit_type="task"|"day"`、`spent_usd`、`limit_usd`），**不重试、不继续调用**。
- 未配置真实 key / base_url / model 时，若未显式选择 `provider="fake"`（仅测试 / 演练）则抛 `GatewayNotConfiguredError`（503 `model_not_configured`）。
- 默认 fake provider 仅用于测试；生产默认 `openai_compatible`，base_url 空视为未配置。

### 6.2 预算触顶的任务语义

v0 `TaskStatus` 9 态没有 `blocked` 值；orchestrator 捕获 `BudgetExceeded` 后必须：

1. 不自动重试、不重新入队；
2. 当前阶段置 `failed`、`error.code="budget_exceeded"`、`error.retryable=false`；
3. 任务置终态 `failed`，`error.code="budget_exceeded"`，`error.details` 带 `{"blocked": true, "limit_type": ..., "spent_usd": ..., "limit_usd": ...}`；
4. 追加 `stage.failed` / `task.failed` 事件（审计同），报告 / UI 以 `error.code` 展示 `blocked/budget_exceeded`。

### 6.3 端点

| 方法 | 路径 | 请求 | 响应 | 说明 |
|---|---|---|---|---|
| POST | `/api/internal/model` | `InternalModelRequest` | 200 `InternalModelResponse` | 仅本机 / 进程内调用；要求请求头 `X-TraceProof-Internal-Token` 等于控制进程启动时生成的短期 token（环境变量 `TRACEPROOF_INTERNAL_TOKEN` 注入；缺失或不匹配 → 401 `invalid_input` / 403，错误仍用统一信封）；`schema_name` 必须在允许的白名单内（至少 `DecomposeOutput`、`SpecDraftOutput`），未知 → 422 `invalid_input`；`messages` 总计至少 1 条且每条 content 非空；最小 token 校验：不为空、content 总字符数 ≥ 8 |
| GET | `/api/internal/model/health` | — | 200 `GatewayHealthOut` | `provider`、`configured`、`model`、`base_url`、`key_source`（`keyring`/`env`/`missing`）；**不**返回密钥 |

`InternalModelRequest` 示例：`{"task_id":"TASK-261226-001","schema_name":"DecomposeOutput","messages":[{"role":"system","content":"你是测试分析师…"},{"role":"user","content":"PRD 正文…"}],"budget_usd":0.5}`。

`InternalModelResponse` 示例：`{"request_id":"req_...","model":"gpt-4.1-mini","model_version":"gpt-4.1-mini-2025-04-14","data":{"candidates":[...]},"usage":{"prompt_tokens":1200,"completion_tokens":350,"total_tokens":1550,"cost_usd":0.00039,"latency_ms":2100,"model":"gpt-4.1-mini","model_version":"gpt-4.1-mini-2025-04-14"}}`。

## 7. 测试夹具与前端 mock 约定（T3-P0 产出）

- `backend/tests/fixtures/fake_gateway.py`：`FakeModelGateway(responses=[...], by_schema={...}, error=BudgetExceeded(...))`，实现 §6.1 协议；`calls` 记录 `task_id / schema_name / messages / budget`。导入路径：`from tests.fixtures.fake_gateway import FakeModelGateway`（`tests.fixtures` 是常规包）。
- `backend/tests/fixtures/sample_prd.md`、`sample_candidates.json`、`sample_spec_draft.json`：样本 PRD（R1–R3，行号与 citation 对齐）、候选列表（3 条，全部带原文引用）、可解析为 `CaseSpec` 的草稿（`TC-SAMPLE-01`）。
- `backend/tests/conftest.py`：`temp_storage`（隔离 `TRACEPROOF_STORAGE__DB_PATH` / `TRACEPROOF_EVIDENCE__ROOT`）、`temp_db_path`、`temp_evidence_dir`、`api_client`（带 lifespan 的 `TestClient`）、`fixtures_dir`。测试不得写仓库共享 `data/`。
- 前端 mock（`web` 各 lane 的单元测试 / 开发 fixture）直接使用上述 JSON 形状；字段名、可空性、枚举值以 `ms3.py` 为准。前端 API 模块分工：`web/src/api/projects.ts`（项目 / 应用 / 环境 / 密钥 / 来源，T3-4）与 `web/src/api/generation.ts`（拆解 / 候选 / 确认 / spec / 编译 / dry-run / commit，T3-9）；二者都从 `web/src/api/client.ts` 的 `apiFetch` 发请求，错误信封按 `error.code / error.message / error.details` 读取。
- 页面级 CSS 由页面 TSX 直接 `import "./XxxPage.css"`，不得再改全局 `index.css`（避免并行冲突）。

## 8. Lane 独占范围（避免并行冲突）

| Lane | 独占可写文件（其余文件只读，接口问题先改本契约 / `ms3.py` 并在合并时说明） |
|---|---|
| T3-1 | `backend/traceproof/gateway/*`（保留 `contracts.py` 冻结接口）、`backend/traceproof/api/internal_routes.py`、`backend/tests/unit/test_gateway*.py`、`backend/tests/contract/test_model_gateway*.py` |
| T3-2 | `backend/traceproof/generation/sources.py`、`backend/traceproof/generation/vault.py`（如需要）、`backend/traceproof/api/project_routes.py`、`backend/tests/unit/test_project_routes*.py`、`backend/tests/unit/test_sources*.py`、相关集成测试 |
| T3-3 | `backend/traceproof/runners/explorer.py`、`backend/traceproof/generation/explore.py`、`backend/traceproof/gateway/explore_candidates.py`（探索 prompt / schema）、`backend/tests/unit/test_explorer*.py` |
| T3-4 | `web/src/pages/SourcesPage.tsx`、`web/src/pages/SourcesPage.css`、`web/src/api/projects.ts`、`web/src/pages/__tests__/SourcesPage*.tsx`（如有） |
| T3-5 | `eval/golden/*`、`eval/evaluator.py`（或 `eval/` 下新文件）、`backend/traceproof/eval/golden.py`、`backend/tests/unit/test_eval*.py`、`backend/tests/fixtures/golden/*`；`Makefile` 的 `eval-golden` 仅改此目标行 |
| T3-6 | `backend/traceproof/generation/decompose.py`、`backend/traceproof/generation/candidates.py`、`backend/traceproof/api/decompose_routes.py`、`backend/tests/unit/test_decompose*.py`、`backend/tests/unit/test_candidates*.py` |
| T3-7 | `backend/traceproof/generation/spec_service.py`、`backend/traceproof/api/spec_routes.py`、`backend/tests/unit/test_spec*.py`、`backend/tests/unit/test_case_spec*.py`（新增文件） |
| T3-8 | `backend/traceproof/generation/compiler.py`、`backend/traceproof/generation/compile_service.py`、`backend/traceproof/api/compile_routes.py`、`backend/tests/unit/test_compiler*.py`、`backend/tests/unit/test_compile*.py`、`backend/tests/fixtures/cases_repo/` |
| T3-9 | `web/src/pages/WorkbenchPage.tsx`、`web/src/pages/WorkbenchPage.css`、`web/src/api/generation.ts`、`web/src/pages/__tests__/WorkbenchPage*.tsx`（如有） |

共享只读：`backend/traceproof/core/contracts/ms3.py`、`backend/traceproof/db/models.py`、`backend/migrations/versions/0003_ms3_generation.py`、`backend/traceproof/config.py`、`config.toml`、`backend/pyproject.toml`、`backend/uv.lock`、`backend/traceproof/api/app.py`、`web/src/api/client.ts`、`web/src/router/routes.ts`、`web/src/index.css`。确需改共享文件时，在交付说明里列出最小 diff，由 Integrator 合并处理。
