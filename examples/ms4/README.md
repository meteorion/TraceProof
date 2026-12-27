# MS4（Slice C 管得住）测试夹具

T4-P0 冻结的 MS4 样例数据，供 T4-1 ~ T4-8 的实现与集成测试复用。契约定义见
`docs/contracts/ms4-api-contract.md`，字段形状以 `backend/traceproof/core/contracts/` 的 Pydantic
模型为准。

| 文件 | 内容 | 对应契约 / 不变量 |
| --- | --- | --- |
| `fixtures/set-static.json` | 静态测试集：只存 `case_id` 引用 | `TestSet` / I2 |
| `fixtures/set-dynamic-rule.json` | 动态测试集：`diff(union(filter, ref), filter)` 嵌套规则 | `TestSet` / `SetRule` / I2 |
| `fixtures/case-version.json` | 用例实体（含 `tags / owner / journey`）+ 不可变版本（`CaseSpec` v2） | `CaseSpec` / I1 |
| `fixtures/manifest-baseline.json` | 运行清单（`manifest_digest` 固化）+ 只指向清单的基线 | `RunManifest` / `Baseline` / I3 / I4 |

> 版本 0005：`backend/migrations/versions/0005_ms4_prep.py`（计划写 `0004_ms4`，
> 但 head 已到 `0004_ms3_case_source_task`，故顺延）。
