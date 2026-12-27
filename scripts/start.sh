#!/usr/bin/env bash
# TraceProof 本地一键启动（Linux / macOS）：demo SUT + 控制进程，前台运行，Ctrl+C 停止。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec uv run --directory "$REPO/backend" python "$REPO/scripts/start_local.py" "$@"
