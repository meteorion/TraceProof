#!/usr/bin/env bash
# TraceProof 备份包装（Linux / macOS）。参数透传给 scripts/backup.py。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec uv run --no-project python "$REPO/scripts/backup.py" "$@"
