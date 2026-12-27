#!/usr/bin/env bash
# TraceProof 一键安装（Linux / macOS）。需先有 uv；Node 22 + pnpm 9.14.4 用于前端构建。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec uv run --directory "$REPO/backend" python "$REPO/scripts/setup.py" "$@"
