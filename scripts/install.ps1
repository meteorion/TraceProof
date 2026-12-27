$ErrorActionPreference = "Continue"
# TraceProof one-click install (Windows PowerShell). Requires uv; Node 22 + pnpm 9.14.4 for web build.
$Repo = Split-Path -Parent $PSScriptRoot
& uv run --directory "$Repo/backend" python "$Repo/scripts/setup.py" @args
exit $LASTEXITCODE
