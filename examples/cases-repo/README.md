# cases-repo（编译产物工作区示例）

`cases-repo` 是 T3-8 编译服务的输出仓库：编译服务是它的**唯一 Git 写者**，
`spec.json` + `test_case.py` 的每次激活/回滚都通过一次独立 `git commit` 落库。

> 该目录仅作约定说明；运行时路径由 `TRACEPROOF_CASES_REPO` 或调用配置决定，
> 测试必须使用临时目录/临时 Git 仓库，不要写入仓库内共享的 `data/`。

## 目录布局

```
cases/<case_id>/v<version>/spec.json        # CaseSpec 快照（未提交前工作区可写）
cases/<case_id>/v<version>/test_case.py     # 可执行 pytest 用例（内嵌 Runner 用例 JSON）
.traceproof/state/<case_id>@v<version>.json # 编译状态机（compiled → committed → deprecated）
.gitignore                                  # 忽略 .traceproof/、__pycache__/、*.pyc
```

## Git 约定

- 编译（compile）：写入 `spec.json` + `test_case.py`，**不提交**；操作前后校验工作区仅有本用例的
  两个产物文件，否则 409 `invalid_state`。
- 提交（commit）：单次 `git commit` 包含 `spec.json` + 测试文件，提交信息
  `case: activate <case_id>@v<version>`；失败时回滚工作区（`reset --hard`）。
- 回滚（rollback）：对已入库提交生成**新的 revert 提交**（`git revert --no-commit` 后提交），
  不改写历史；提交信息 `case: rollback <case_id>@v<version>`，并将版本标记 `deprecated`。
- 作者通过 `-c user.name=... -c user.email=...` 注入（`TraceProof Compiler <compiler@traceproof.local>`），
  并关闭 `commit.gpgsign`、`core.autocrlf`，不依赖也不修改全局 git 配置。

## 运行编译产物

```bash
TRACEPROOF_DEMO_BASE_URL=http://127.0.0.1:8790 \
TRACEPROOF_CASE_TIMEOUT_S=90 \
pytest cases/<case_id>/v<version>/test_case.py
```

`test_case.py` 内嵌与 `cases/<case_id>/v<version>/spec.json` 同一 `spec_hash` 的 Runner 用例 JSON，
直接复用 MS2 `traceproof_runner` 与证据/判决引擎；`dry-run` 执行的正是这份定义。
