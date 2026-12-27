$ErrorActionPreference = "Continue"
# TraceProof local one-click start (Windows PowerShell): demo SUT + control process, Ctrl+C to stop.
$Repo = Split-Path -Parent $PSScriptRoot
& uv run --directory "$Repo/backend" python "$Repo/scripts/start_local.py" @args
exit $LASTEXITCODE
