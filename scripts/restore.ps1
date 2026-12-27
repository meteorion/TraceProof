$ErrorActionPreference = "Continue"
# TraceProof restore wrapper (Windows PowerShell); arguments are passed to scripts/restore.py.
$Repo = Split-Path -Parent $PSScriptRoot
& uv run --no-project python "$Repo/scripts/restore.py" @args
exit $LASTEXITCODE
