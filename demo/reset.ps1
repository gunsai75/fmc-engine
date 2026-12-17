# Reset the demo on Windows: fresh server DB, simulated class, Riya's broken laptop.
# Usage (from the repo root, venv activated):  .\demo\reset.ps1
# Native tools (pip/uv) write notices to stderr, so don't treat stderr as fatal; check exit codes instead.
$ErrorActionPreference = "Continue"
Set-Location (Join-Path $PSScriptRoot "..")
Remove-Item -Recurse -Force .fmc-server, demo-ws -ErrorAction SilentlyContinue
Write-Host "Server must be running in another terminal:  `$env:FMC_LABS_DIR='examples'; uvicorn server.app:app --port 8000"
$delay = if ($env:DELAY) { $env:DELAY } else { "1" }
python demo/simulate_class.py --delay $delay 2>&1 | ForEach-Object { "$_" }
if ($LASTEXITCODE -ne 0) { Write-Error "simulate_class.py failed ($LASTEXITCODE)"; exit 1 }
python demo/make_broken_laptop.py 2>&1 | ForEach-Object { "$_" }
if ($LASTEXITCODE -ne 0) { Write-Error "make_broken_laptop.py failed ($LASTEXITCODE)"; exit 1 }
Write-Host "Demo ready."
