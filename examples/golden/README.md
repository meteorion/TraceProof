# G3-8 黄金集（examples/golden）

MS3 Wave 3.1 T3-5 交付的黄金集数据，只读使用；评估器逻辑在 `backend/traceproof/generation/golden_eval.py`。

## 文件

| 文件 | 说明 |
| --- | --- |
| `golden_set.json` | 16 条 AC 黄金样本（`version=g3-8-v1`，`source_id=SRC-GOLDEN-01`），3 个业务模块 / 3 条业务旅程：M1 账号与登录（5）、M2 结算主路径（6）、M3 工作台与数据导出（5） |
| `golden_prd.md` | 与 `golden_set.json` 的 `prd_text` 逐字一致的 PRD 正文（61 行），锚点行号即指向该文件 |

## 样本构成

- 13 条**有原文依据**样本：`expected_basis=l1_source`，每条 1 条预期候选（GC-001 为 2 条），`expected_value_hint` 必须能在 `anchor.quote` 中找到；合计 14 条预期候选。
- 3 条**无依据样本**：`GC-005` / `GC-011` / `GC-016`，`deny_unsupported_expected=true`、`expected_basis=null`、`expected_candidates=[]`——这类 AC 的正确行为是 expected 留空并在 review 阶段被空断言守卫拦截。

## 样本字段

`id`、`ac_id`、`module`、`journey`、`source_section`、`scenario_type`、`deny_unsupported_expected`、`expected_basis`（`l1_source` 或 `null`）、`ac_text`（AC 原文）、`anchor`（`section` / `line_start` / `line_end` / `quote`）、`expected_candidates`（`key` / `title` / `steps` / `data` / `expected_basis` / `expected_value_hint` / `must_generate`）、`notes`。

自洽约束：`line_start`–`line_end` 为 1 起闭区间，`anchor.quote` 必须与行区间逐行一致且以 `- AC：` 开头，其正文等于 `ac_text`；`anchor.section` 等于该行之上最近的 `###` 标题，`source_section` 等于最近的 `##` 标题且与 `module` 一致；`id` 与 `ac_id` 全局唯一；样本数必须落在 10–20。

## 用法

```powershell
# 回归测试（数据校验 + 指标计算，不联网、不依赖 DB）
uv run --directory backend pytest -q tests/golden

# 数据校验：违规项返回字符串列表，空列表即合法
@'
from traceproof.generation.golden_eval import load_golden_set, validate_golden_set
print(validate_golden_set(load_golden_set("../examples/golden/golden_set.json")))
'@ | uv run --directory backend python -
```

指标口径、门槛与合成 fixture 自测记录见 `docs/reports/g3-8-golden-report.md`。
