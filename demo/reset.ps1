# Reset the demo on Windows: fresh server DB, simulated class, Riya's broken laptop.
# Usage (from the repo root, venv activated):  .\demo\reset.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
Remove-Item -Recurse -Force .fmc-server, demo-ws -ErrorAction SilentlyContinue
Write-Host "Server must be running in another terminal:  `$env:FMC_LABS_DIR='examples'; uvicorn server.app:app --port 8000"
$delay = if ($env:DELAY) { $env:DELAY } else { "1" }
python demo/simulate_class.py --delay $delay
python demo/make_broken_laptop.py
