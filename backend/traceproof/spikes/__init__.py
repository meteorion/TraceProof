"""G0-6 技术 spike 原型（S1–S4）。

这些模块只用于验证执行计划 §8.3 的技术假设，结论见 `docs/reports/spike-g0-6-report.md`：
- `s1_env`：Runner 环境（Playwright Python + Chromium + browser-use 精确版本）与有界探索探针；
- `s2_thin_runner`：薄 Runner 分片 / 单用例超时 / 结果 JSON + 证据目录；
- `s3` 复用 `s4_lease.SpikeWorker` 作为内嵌 worker（`api/app.py` 在 `TRACEPROOF_SPIKE_WORKER=1` 时挂载）；
- `s4_lease`：SQLite WAL + 租约恢复 + 阶段幂等提交。

MS1 / MS2 会用正式实现替换或吸收这些原型，届时本包可整体删除。
"""
