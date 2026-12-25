"""Typer CLI 入口。

G0-2 提供：`start`（启动单控制进程）、`doctor`（环境自检）与 `task` / `run` / `eval` /
`audit` 骨架命令（MS1 起按执行计划 §6.3 接入真实实现）。
"""

from traceproof.cli import main

if __name__ == "__main__":
    main()
