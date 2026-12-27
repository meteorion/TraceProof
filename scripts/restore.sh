#!/usr/bin/env bash
# TraceProof 恢复包装（Linux / macOS）。参数透传给 scripts/restore.py。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec uv run --no-project python "$REPO/scripts/restore.py" "$@"
