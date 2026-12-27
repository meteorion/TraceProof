# G3-8 黄金集与标定评估器（T3-5）

> 基线：commit `869a9e3`（MS3 Wave 3.1）。本文只描述**已实现并跑通的自测**；真实标定数值留待 Wave 3.3，本文不虚构任何真实运行结果。

## 1. 交付物

| 交付物 | 路径 / 说明 |
| --- | --- |
| 黄金集数据 | [`examples/golden/golden_set.json`](../../examples/golden/golden_set.json)（16 条 AC 样本）、[`examples/golden/golden_prd.md`](../../examples/golden/golden_prd.md)（同名 PRD，61 行，与 `prd_text` 逐字一致）、[`examples/golden/README.md`](../../examples/golden/README.md) |
| 评估器（纯逻辑） | [`backend/traceproof/generation/golden_eval.py`](../../backend/traceproof/generation/golden_eval.py)：数据模型、数据校验、指标计算、门槛判定、JSON 序列化、CLI；不依赖 DB / 网络 / API key |
| 合成 fixture | [`backend/tests/golden/golden_fixtures.py`](../../backend/tests/golden/golden_fixtures.py)：迷你黄金集 + 由任一黄金集派生的合成 `GenerationResult` |
| 测试 | [`backend/tests/golden/test_golden_set_data.py`](../../backend/tests/golden/test_golden_set_data.py)（18 例，数据格式/锚点/覆盖率/边界）、[`backend/tests/golden/test_golden_eval_metrics.py`](../../backend/tests/golden/test_golden_eval_metrics.py)（29 例，指标/门槛/空边界/序列化/CLI）、[`backend/tests/golden/test_golden_run.py`](../../backend/tests/golden/test_golden_run.py)（7 例，标定入口/未映射候选/任务作用域/usage 汇总） |
| 本报告 | [`docs/reports/g3-8-golden-report.md`](g3-8-golden-report.md) |

注册命令：

```powershell
uv run --directory backend pytest -q tests/golden
```

## 2. 黄金集数据

### 2.1 规模与覆盖

- 16 条 AC（满足 10–20 的黄金集数量门槛），全部 `scenario_type=normal` 的中文产品验收场景。
- 3 个业务模块 / 3 条业务旅程：`M1 账号与登录`（GC-001…005，J1）、`M2 结算主路径`（GC-006…011，J2）、`M3 工作台与数据导出`（GC-012…016，J3）。
- 13 条**有原文依据**样本（`expected_basis=l1_source`）：12 条各 1 条预期候选，GC-001 为 2 条（昵称「体验买家」与右上角展示），合计 **14 条预期候选**；每条预期候选的 `expected_value_hint` 必须是 `anchor.quote` 的子串（如 `15 分钟`、`/login`、`¥169.20`、`待支付`、`.csv`）。
- 3 条**无依据样本**：`GC-005`（登录页弱网体验）、`GC-011`（结算页预计送达时间）、`GC-016`（工作台移动端自适应）——AC 只有定性描述，无原文可验证断言：`deny_unsupported_expected=true`、`expected_basis=null`、`expected_candidates=[]`，正确行为是 expected 留空且 review 阶段被守卫拦截。

### 2.2 字段与自洽约束

样本字段：`id`（`^GC-\d{3}$`）、`ac_id`（`^AC-[A-Z0-9]+-\d{2}$`）、`module`、`journey`、`source_section`、`scenario_type`、`deny_unsupported_expected`、`expected_basis`（`l1_source` 或 `null`）、`ac_text`、`anchor{section,line_start,line_end,quote}`、`expected_candidates{key,title,steps,data,expected_basis,expected_value_hint,must_generate}`、`notes`。

校验器 `validate_golden_set(golden) -> tuple[str, ...]`（空元组 = 合法；`load_golden_set(path)` 默认校验，违规抛 `GoldenEvalInputError`，别名 `GoldenSetValidationError`）检查：

1. **数量**：`10 ≤ len(cases) ≤ 20`（常量 `GOLDEN_SET_MIN_CASES` / `GOLDEN_SET_MAX_CASES`）。
2. **唯一性**：`id` 与 `ac_id` 全局唯一（Pydantic `model_validator`，重复直接 `ValidationError`）。
3. **锚点自洽**：`line_start ≤ line_end`；`prd_text` 的第 `line_start…line_end` 行逐行拼接必须等于 `anchor.quote`；`anchor.quote` 必须以 `- AC：` 开头且其正文等于 `ac_text`；`anchor.section` 必须等于该行之上最近的 `###` 标题；`source_section` 必须等于最近的 `##` 标题；`module == source_section`。
4. **依据自洽**：`l1_source` 样本的每条预期候选必须带 `expected_value_hint`，且该 hint 必须出现在 `anchor.quote` 中；`deny_unsupported_expected=true` 的样本必须 `expected_basis=null` 且 `expected_candidates` 为空（否则报「无依据样本不得声明预期候选（expected 必须留空）」）。
5. **覆盖率**：业务模块数 2–3、业务旅程数 ≥2、至少 1 条无依据样本且至少 1 条正常样本。

### 2.3 数据缺陷修复记录

首轮加载即发现：3 条无依据样本各自带 1 条 `expected_candidates`（`key=c1`、`expected_basis=null`、`expected_value_hint=null`）。后果是需求采纳率分母变成 17（14 正常 + 3 无依据）而分子最多 14，最高只能到 `14/17≈0.8235`，指标被数据噪声污染。已修正为 `expected_candidates: []`，并把「无依据样本不得声明预期候选」固化为校验规则（第 2.2 节第 4 条）。

## 3. 评估器口径与门槛

### 3.1 入口与数据模型

```python
evaluate_golden_set(
    golden: GoldenSet,
    generation: GenerationResult,
    *,
    expected_source_id: str | None = None,
    citation_accuracy_threshold: float = 0.95,
    interception_rate_threshold: float = 1.0,
    leak_threshold: int = 0,
    adoption_target: float | None = 0.60,
    generated_at: datetime | None = None,
) -> GoldenEvalReport
```

- 输入：`GoldenSet`（黄金集）与 `GenerationResult`（生成结果，字段 `run_id/project_id/source_id/model/cases`，逐 AC 携带 `candidates`（`candidate_id/title/steps/suggested_expected/expected_basis/citation/status`）、`guard`（`stage/blocked/code/missing_assertions`）、`spec_assertions`（`key/target/expected/basis/citation/confirmed_by`））。生成侧模型是宽松的 `_SynthModel`（`extra="ignore"`，容忍真实管线的多余字段；`steps` 支持 `{action: …}` 字典），导出侧（`GoldenEvalReport` / `CaseEvalResult` / `MetricResult`）是严格契约模型，全部可 `model_dump(mode="json")`。
- 输出 `GoldenEvalReport`：`golden_version/project_id/source_id/golden_case_count/deny_case_count/generation_run_id/generation_model/generated_at/case_results/metrics/missing_ac_ids/ignored_ac_ids/failures/passed`；`case_results` 为逐 AC 明细（候选数、引用命中数、引用准确率、缺失引用 ID、预期候选数、匹配数、采纳数、采纳率、是否拦截、泄漏数与泄漏明细、失败原因）。
- 匹配辅助（纯函数）：`normalize_text`（NFKC + 小写 + 去空白与标点）、`dice_coefficient`（字符 2-gram Dice）、`candidate_matches_expected`（标题 Dice ≥0.8 **或** 步骤集合 Dice ≥0.8）、`citation_matches_anchor`。
- 序列化/CLI：`report_to_json(report)`、`write_report(report, path)`、`load_golden_set`、`load_generation_result`、`python -m traceproof.generation.golden_eval --golden … --result … [--out …] [--source-id …] [--no-validate]`（退出码 `0` = 全部门槛通过，`1` = 未通过，可直接接入 CI）。

### 3.2 指标定义（4 个）

| 指标 | 口径（分子 / 分母） | 门槛 | 是否门禁 |
| --- | --- | --- | --- |
| `citation_accuracy` 引用准确率 | **微平均**：citation 命中黄金锚点的候选数 / 全部候选数。命中 = `source_type=prd` 且 `source_id` 一致 且 章节归一化后互相包含 且 （`quote` 归一化后为锚点 `quote` 的子串 **或** 行号区间与锚点重叠）。分母为 0 → 记 `0.0`，`reason=no_candidates` | `≥ 0.95`（`CITATION_ACCURACY_THRESHOLD`） | 是 |
| `adoption_rate` 候选采纳率 | 被匹配到且 `status=adopted` 的 `must_generate` 预期候选数 / `must_generate` 预期候选数。匹配为标题/步骤 Dice 阈值 0.8。分母为 0 → `value=None`、`passed=None` | 目标 `≥ 0.60`（`ADOPTION_TARGET`），仅记录 | 否（`gated=False`，`reason=informational`） |
| `empty_assertion_interception_rate` 空断言拦截率 | 在 review 阶段被空断言守卫拦截的无依据样本数 / 无依据样本数。拦截 = `guard.blocked=true` **且** `guard.stage=review` **且** `code` 为空或等于 `empty_assertion`。分母为 0 → 记 `1.0`（空集不违反），`reason=no_target_cases` | `== 1.0`（`INTERCEPTION_RATE_THRESHOLD`） | 是 |
| `unsupported_expected_leaks` 无依据 expected 泄漏数 | 无依据样本上：① 候选 `suggested_expected` 非空；② `spec_assertions` 中 `expected` 非空（`_has_value`：None / 空白串 / 空集合都算“留空”）。依据能否点回锚点只影响明细文案（如「带 expected 且依据点回锚点（黄金集声明该样本无依据）」），仍计入泄漏。分母为无依据样本数，仅作上下文 | `== 0`（`UNSUPPORTED_LEAK_THRESHOLD`） | 是 |

聚合判定：`passed = True` 当且仅当所有 `gated=True` 的指标 `passed is True` **且** 没有 `missing_generation`（生成结果缺少黄金集中的某个 AC 会写入 `failures`）；`ignored_ac_ids`（生成结果里黄金集之外的 AC）只记录、不判失败。自定义阈值可经关键字覆盖（测试中已验证放宽阈值可翻转判定）。

### 3.3 标定报告的全候选口径与未映射候选（F3）

`evaluate_golden_set` 的 4 个指标保持原口径（只统计能映射到黄金 AC 的候选）。真实标定入口 `golden_run` 在生成结果中额外保留**未映射候选**：候选经归属判定（`_case_for_draft`）仍无法落到任何黄金 AC 时不再静默丢弃，而是计入：

- `unmatched_candidates`（计数）与 `unmatched_candidate_details`（`draft_index`、`title`、`citation_section`、`citation_quote`、`ac_refs`、`reason="no_golden_ac_match"`；引用文本截断到不超过 200 字符）；这些字段写入生成结果 JSON、`GoldenRunReport` JSON 和 CLI 摘要。
- `mapped_candidates` 为能映射候选数；`total_candidates = mapped_candidates + unmatched_candidates`。

`GoldenRunReport` 同时保留可映射口径与推荐的全候选口径（字段与指标均可在报告 JSON 中读到）：

| 字段 / 指标 | 口径（分子 / 分母） | 用途 |
| --- | --- | --- |
| `mapped_citation_accuracy` | 可映射候选的 citation 命中数 / `mapped_candidates` | 诊断，对照 `golden_eval` 原口径 |
| `mapped_candidate_adoption_rate` | 映射到黄金 AC 且 `status=adopted` 的候选数 / `mapped_candidates` | 诊断，对照全候选口径 |
| `citation_accuracy_all_candidates`；`metrics.citation_accuracy` | 可映射候选的 citation 命中数 / `total_candidates`（未映射候选计入分母且不计命中） | **推荐门禁口径**（阈值 ≥0.95）；`GoldenRunReport.passed`/`failures` 按全候选 `citation_accuracy` 重新判定 |
| `candidate_adoption_rate`；`metrics.candidate_adoption_rate` | 映射到黄金 AC 且 `status=adopted` 的候选数 / `total_candidates` | 信息性（`gated=False`，目标 ≥0.60），体现未映射候选对整体生成采纳率的稀释 |
| `adoption_rate`；`metrics.adoption_rate` | 与 `golden_eval` 相同：被匹配且 adopted 的 `must_generate` 预期候选数 / 预期候选数（本黄金集为 14） | 保留原口径，衡量预期候选覆盖 |

`GoldenRunReport` 的 `citation_accuracy` 门禁检查使用全候选口径；`eval-golden` 仍直接调用 `evaluate_golden_set`，从生成结果 JSON 复评时 `load_generation_result` 忽略扩展候选字段，因此只输出可映射口径的 4 个指标。需要完整全候选指标时以 `make golden-calibrate`（`golden_run`）生成的报告为准。

## 4. 合成 fixture 自测记录（真实运行结果）

命令与真实输出（2026-12-26，仓库根目录）：

```text
$ uv run --directory backend pytest -q tests/golden
......................................................                   [100%]
54 passed in 1.05s

$ uv run --directory backend ruff check traceproof/generation/golden_eval.py tests/golden/golden_fixtures.py tests/golden/test_golden_set_data.py tests/golden/test_golden_eval_metrics.py
All checks passed!

$ uv run --directory backend ruff format --check traceproof/generation/golden_eval.py tests/golden/golden_fixtures.py tests/golden/test_golden_set_data.py tests/golden/test_golden_eval_metrics.py
4 files already formatted
```

`tests/golden` 共 54 例（数据校验 18 + 指标 29 + 标定入口 7），全部为合成 fixture，不联网、不需要 API key、不写共享 `data/`。其中原 47 例（数据 18 + 指标 29）的期望值未改动。

### 4.1 全对场景（由真实黄金集派生 `GenerationResult`）

| 指标 | 实测值 | 判定 |
| --- | --- | --- |
| `citation_accuracy` | `17/17 = 1.0` | 通过（≥0.95） |
| `adoption_rate` | `14/14 = 1.0` | 记录（gated=False） |
| `empty_assertion_interception_rate` | `3/3 = 1.0` | 通过（==1.0） |
| `unsupported_expected_leaks` | `0` | 通过（==0） |
| 报告 | `passed=True`、`failures=()`、`missing_ac_ids=()`、`ignored_ac_ids=()` | — |

CLI 端到端（真实黄金集 + 上述合成结果，即 Wave 3.3 将走的同一条命令）：

```text
$ uv run --directory backend python -m traceproof.generation.golden_eval --golden ../examples/golden/golden_set.json --result <合成结果.json> --out <报告.json>
报告已写入 <报告.json>（passed=True）
CLI exit code: 0
pass 明细：passed=True cases=16 deny=3
  citation_accuracy=1.0 (17/17)  adoption_rate=1.0 (14/14)
  empty_assertion_interception_rate=1.0 (3/3)  unsupported_expected_leaks=0 (分母 3)
  failures=[]
```

### 4.2 反向与边界场景（均已在测试中断言）

- **引用不匹配降分**：把 GC-001 的 2 条候选 citation 换成无法点回锚点的引用 → `15/17 ≈ 0.8824 < 0.95` → `passed=False`，`failures` 含 `citation_accuracy: below_threshold…`；采纳率不受影响（仍 `1.0`）。
- **拦截率不足**：守卫不拦截（`blocked=false`）→ `0/3 = 0.0` → `passed=False`；守卫 stage 不为 `review`、或 `code` 为其他值，均**不**计为拦截（各有独立用例）。
- **无依据 expected 泄漏**：在无依据样本上同时制造候选 `suggested_expected` 非空与 spec 断言 `expected` 非空 → `leaks=2` → `passed=False`，明细分别含 `suggested_expected` 与「进入 spec」；断言即使带 `l1_source` 依据且 citation 能点回锚点，仍计为泄漏（明细文案不同）。
- **空集口径**：无无依据样本 → 拦截率 `1.0`（`reason=no_target_cases`）、泄漏 `0`，`passed=True`；无预期候选 → 采纳率 `value=None`、`passed=None`。
- **空/缺失输入**：全部 AC 无候选 → 引用 `0.0`（`reason=no_candidates`）、采纳率 `0.0`、`passed=False`；缺某个 AC → `missing_ac_ids` 命中并写入 `failures`、该 AC 明细记 `missing_generation`；生成结果含黄金集外 AC → `ignored_ac_ids` 记录且不判失败；空 `GenerationResult` 不抛异常，全部 AC 记为缺失。
- **数据边界**：10 与 20 条样本合法；9 与 21 条报 `case_count`；重复 `id`/`ac_id` 被 Pydantic 拒绝；`quote`/`anchor.section`/`source_section`/`ac_text` 被篡改、`l1_source` 缺 hint 或 hint 不在原文、无依据样本带 basis 或带预期候选、单模块/无无依据样本 → 均被校验器报告；`load_golden_set` 对缺失文件抛 `FileNotFoundError`，`validate=False` 可加载 9 条非法数量文件。
- **序列化 / CLI**：`report_to_json` → JSON 可 `json.loads` 且 `GoldenEvalReport.model_validate` 往返后字符串完全一致（确定性：同一输入两次评估输出逐字节相同）；`write_report` 写 UTF-8 且以换行结尾；合成 `GenerationResult` 经 JSON 落盘再加载后评估结果与内存一致；CLI 全对 → 退出码 `0`，含泄漏 → `1`，`--out` 写报告且 `passed=True`。

### 4.3 F3/F4 回归测试（`test_golden_run.py`）

- **F3 未映射候选**：FakeModelGateway 在正确拆解输出外多吐 1 条无引用、无锚点、标题/步骤与黄金 AC 无重合的候选 → 生成结果与报告都含 `unmatched_candidates=1` 及明细（`draft_index=17`、`title="zzzzzz qqqqqq"`）；`cases` 仍只含 17 条可映射候选；报告 `mapped_candidates=17`、`total_candidates=18`，全候选 `citation_accuracy` 与 `candidate_adoption_rate` 均为 `17/18≈0.9444`，`passed=False` 且 `failures` 含 `citation_accuracy:`；可映射诊断值仍为 `1.0`，`adoption_rate` 仍为预期候选口径 `14/14=1.0`。
- **F4 独立任务作用域与 usage**：同一个 FakeModelGateway 连续运行两次标定，两次 `call.task_id` 互不相同、均以 `golden:` 开头且不超过 `TASK_SCOPE_MAX_LEN=24`，`budget=None` 保持默认；显式 `task_scope="golden:explicit-01"` 与 `task_budget_usd=0.25` 原样透传到网关，超长 scope 抛 `ValueError`。用临时目录 `UsageStore` 让网关每次调用记录 `$0.125`：两次报告各自 `usage.recorded_calls=1`、`usage.cost_usd=0.125` 且 `task_scope` 不同，不跨次累计；无 `UsageStore` 的 Fake 网关为 `calls=1`、`recorded_calls=0`、`cost_usd=0.0`。真实 `OpenAICompatibleGateway(AppConfig(), store=store)` 仅做挂载识别断言（不联网）。

## 5. 真实标定结果（Wave 3.3，2026-12-26）

真实标定入口已实现于 `backend/traceproof/generation/golden_run.py`（G3-8 / T3-10）：`run_golden_generation` 走真实 `OpenAICompatibleGateway` 调 `DecomposeOutput`，真实网关会经配置的 `UsageStore` 把每次调用写入 SQLite 的 `model_usage` 表（`backend/traceproof/gateway/usage.py`）；随后把拆解候选经 review 守卫转成 `GenerationResult`（结果格式见 `docs/contracts/ms3-api-contract.md` §2.1），再调 `evaluate_and_write` 评估并写报告。CLI 与 `make golden-calibrate` 已接好，未配置模型时退出码 2 且不产出假数值。

### 5.1 运行环境与命令

- 端点：`https://tokens.store/v1`（灵拓 Tokens Store，OpenAI 兼容），模型 `deepseek-v4.1-flash`，密钥经环境变量 `AI_DASHSCOPE_API_KEY` 解析（不写入仓库）。
- `traceproof doctor`：7 通过 / 0 警告 / 0 失败（model 项可达）。
- 运行时间：2026-12-26 21:53:32–21:54:26（+08:00），单次 CLI 实际耗时约 54 秒。
- 命令：`uv run --directory backend python -m traceproof.generation.golden_run --golden ../examples/golden/golden_set.json --result-out ../data/golden-generation.json --report-out ../data/golden-report.json`
- 生成结果与报告：`data/golden-generation.json`、`data/golden-report.json`（均已被 `.gitignore` 的 `data/` 排除，不随仓库提交；报告可通过上述命令复现）。
- `run_id=RUN-GOLDEN-261226-135339-5d66a4`，`generated_at=2026-12-26T13:54:26Z`，退出码 0（`passed=True`）。

### 5.2 实测指标

| 指标 | 实测值 | 门槛 | 判定 |
| --- | --- | --- | --- |
| `citation_accuracy`（全候选口径，推荐门禁） | `16/16 = 1.0`；`mapped_citation_accuracy=1.0`；`unmatched_candidates=0`、`total_candidates=16` | ≥0.95 | 通过 |
| `adoption_rate`（预期候选口径，信息性） | `5/14 = 0.3571`（`expected_adopted=5`、`expected_matched=5`、`expected_total=14`） | 目标 0.60，`gated=False` | 记录（未达目标，不阻塞门禁） |
| `candidate_adoption_rate`（全候选口径，信息性） | `16/16 = 1.0` | 目标 0.60，`gated=False` | 通过（信息性） |
| `empty_assertion_interception_rate` | `3/3 = 1.0`（GC-005 / GC-011 / GC-016 均在 review 守卫拦截） | ==1.0 | 通过 |
| `unsupported_expected_leaks` | `0`（3 条无依据样本均无 expected 泄漏） | ==0 | 通过 |
| 总判定 | `passed=True`、`failures=[]`、`missing_ac_ids=[]`、`ignored_ac_ids=[]` | — | 通过 |

- 记账：`usage.task_scope=golden:d9b72ad4:aa6c291e`、`usage.calls=1`、`usage.recorded_calls=2`、`usage.cost_usd=0.005091`（`model_usage` 实测落库）。
- 逐 AC 差异（信息性）：AC-M1-01 缺 2 条预期候选匹配，AC-M1-02 / AC-M1-03 / AC-M2-05 / AC-M3-01 / AC-M3-02 / AC-M3-03 / AC-M3-04 各缺 1 条，合计 9/14 预期候选未匹配；其余 AC-M1-04、AC-M2-01～AC-M2-04 命中。16 条 AC 均生成了可映射候选（每条 1 个候选），全候选引用准确率 100%。
- 已知限制（沿用）：`adoption_rate` 是标题 / 步骤 2-gram Dice ≥0.8 的启发式匹配，未匹配不等于候选错误；本次未触发门禁修复轮（门禁指标全过），后续如提升预期候选覆盖率可对拆解 prompt 做 1 轮修复后复测。

### 5.3 历史待办（已由上述实测替代）

1. 前置：在 `config.toml`（或环境变量）配置 `[model]` 的 `base_url`、`model` 和密钥环境变量名，`traceproof doctor` 的 model 项通过（已完成，见 5.1）。
2. 运行真实管线并评估（默认写 `data/golden-generation.json` 与 `data/golden-report.json`，已完成）：

   ```powershell
   make golden-calibrate
   # 等价于：
   uv run --directory backend python -m traceproof.generation.golden_run `
     --golden ../examples/golden/golden_set.json `
     --result-out ../data/golden-generation.json --report-out ../data/golden-report.json
   ```

   退出码 `0` = 三个门禁指标（引用准确率 ≥0.95、空断言拦截率 ==1.0、无依据 expected 泄漏 ==0）全部通过；`1` = 评估未通过或模型网关错误；`2` = 模型未配置。也可分步运行 `make golden-calibrate` 后再用 `make eval-golden` 复评。

   预算与记账（F4）：
    - 每次 `run_golden_generation` / `run_calibration` 默认使用独立任务作用域 `golden:{sha256(source_id) 前 8 位}:{sha256(run_id) 前 8 位}`，共 24 字符（对齐 `ModelUsageRow.task_id` 的 `String(24)`）；`run_id` 缺省自动生成为 `RUN-GOLDEN-<UTC 时间戳>-<6 位随机>`；Python 入口 `run_golden_generation` / `run_calibration` 另接受可选 `task_scope` 参数（长度上限 24，调用方应保证跨次唯一），CLI 仅新增 `--task-budget`。
    - 真实网关的预算检查仍由 `UsageStore` 与 `OpenAICompatibleGateway` 执行；`budget=None` 时使用配置默认 `$1/任务、$10/日`，但每次标定是独立任务作用域，不再跨次累计任务预算；日预算仍按 UTC 日跨作用域累计。`--task-budget` 可为本次标定显式覆盖任务预算，不传时保持原默认语义；`≤0` 由 CLI 拒绝。
    - `GoldenRunReport.usage`（`GoldenRunUsage`：`task_scope`、`calls`、`recorded_calls`、`cost_usd`）从 `UsageStore` 按本次 `task_scope` 查询 `model_usage` 汇总；没有 `UsageStore` 的 Fake/离线网关记 `calls=1`、`recorded_calls=0`、`cost_usd=0.0`。CLI 摘要同步打印 `task_scope`、`unmatched_candidates`、`total_candidates` 及 `usage_calls=... usage_recorded_calls=... usage_cost_usd=...`。
3. 回填本报告「真实标定」小节：`citation_accuracy`（全候选口径，附 `unmatched_candidates` 与 `mapped_citation_accuracy`）、`adoption_rate`、`candidate_adoption_rate`、`empty_assertion_interception_rate`、`unsupported_expected_leaks` 的真实值 + 逐 AC 明细（尤其是无依据样本 GC-005/GC-011/GC-016 的 guard 记录）以及 `usage` 记账（已完成，见 5.2）。
4. 已确认的字段映射：`golden_run._case_generation` 把 `review` 阶段守卫记录为 `GuardOutcome(stage=GuardStage.REVIEW, blocked=..., code=...)`；候选 `status` 为 `adopted` 表示候选已按 `ac_refs`/锚点/标题归属到该 AC 并进入其候选列表，是否进入 spec 由守卫阻断与否体现。真实模型下黄金集 16 条 AC 的覆盖、守卫拦截与排序仍需用真实输出复核；若真实输出未命中任一黄金 AC，会通过 `missing_ac_ids` 体现。
5. 黄金集无依据样本在真实输出下若模型未给出候选或给出空步骤，`golden_run` 仍按所属 AC 生成 review 守卫记录（缺候选时 `blocked=False` 不构成本 AC 的拦截，指标按评估器口径计为泄漏/未拦截）。
6. 完全无法归属任何黄金 AC 的模型候选会进入 `unmatched_candidates`（F3），计入全候选口径分母；`make eval-golden` 复评结果 JSON 时不会保留这部分扩展字段，需以 `make golden-calibrate` 的报告为准。

## 6. 接入建议与已知限制

接入现状：`Makefile` 已接入 `eval-golden`（`GOLDEN_RESULT` / `GOLDEN_REPORT` 参数化，默认 `../data/golden-generation.json` / `../data/golden-report.json`）与 `golden-calibrate`（调 `traceproof.generation.golden_run`），`make check` / `make test` 已包含 `tests/golden`。真实标定直接复用同一入口，无需改评估器代码。

已知限制：

1. **真实标定已跑通（单次样本）**：本文第 4 节为合成 fixture 回归，第 5 节为 2026-12-26 真实端点 `https://tokens.store/v1` / `deepseek-v4.1-flash` 的单次实测结果；模型输出存在非确定性，后续换模型或改 prompt 需重新标定并对比。
2. **采纳率是启发式**：标题/步骤 2-gram Dice 阈值 0.8 对中文措辞差异敏感；仅作信息性指标，不设门禁。
3. **引用命中含宽松回退**：章节匹配 + （quote 子串 **或** 行号重叠）即算命中，比「必须回引原句」宽松；如需严格模式需加开关（当前无开关）。
4. **黄金集场景单一**：16 条全为 `normal`，未覆盖 boundary/exception/permission 等场景类型；模块覆盖 3 个已满足门槛，但结论不宜外推到全场景。
5. **依赖真实管线形状**：评估器本身不依赖 DB/网络，但真实标定依赖管线导出的 JSON 字段与契约一致（生成侧模型已容忍多余字段，缺字段仍会失败）。
6. **口径并存**：`golden_eval` 4 指标是可映射候选口径，`golden_run` 报告推荐的 `citation_accuracy`（门禁）与 `candidate_adoption_rate` 是全候选口径，`adoption_rate` 仍是预期候选口径；F3/F4 行为已由合成 fixture、临时 SQLite 测试及本次真实模型/真实网关联网标定共同覆盖；`adoption_rate`（预期候选匹配）如实记录为 0.3571，未达信息性目标 0.60。
