$ErrorActionPreference = "Continue"
# TraceProof backup wrapper (Windows PowerShell); arguments are passed to scripts/backup.py.
$Repo = Split-Path -Parent $PSScriptRoot
& uv run --no-project python "$Repo/scripts/backup.py" @args
exit $LASTEXITCODE
