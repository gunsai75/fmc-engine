# Reset the demo on Windows: fresh server DB, simulated class, Riya's broken laptop.
# Usage (from the repo root, venv activated):  .\demo\reset.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
Remove-Item -Recurse -Force .fmc-server, demo-ws -ErrorAction SilentlyContinue
Write-Host "Server must be running in another terminal:  `$env:FMC_LABS_DIR='examples'; uvicorn server.app:app --port 8000"
$delay = if ($env:DELAY) { $env:DELAY } else { "1" }
# Native tools (pip, uv) write notices to stderr; don't let Windows PowerShell treat that as fatal.
$ErrorActionPreference = "Continue"
$env:PIP_DISABLE_PIP_VERSION_CHECK = "1"
python demo/simulate_class.py --delay $delay
if ($LASTEXITCODE -ne 0) { throw "simulate_class.py failed (is the server running?)" }
python demo/make_broken_laptop.py
if ($LASTEXITCODE -ne 0) { throw "make_broken_laptop.py failed" }
