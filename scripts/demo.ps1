# One-command demo for Windows 11 (PowerShell). Not executed during the build of this repository.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
if (-not (Test-Path backend\.venv\Scripts\python.exe) -or -not (Test-Path frontend\dist\index.html)) { & .\scripts\setup.ps1 }
Set-Location backend
$port = if ($env:PORT) { $env:PORT } else { "8000" }
Write-Host "LEDGER is starting at http://127.0.0.1:$port  (choose 'Open the demo')"
& .venv\Scripts\python.exe -m uvicorn ledger.main:app --host 127.0.0.1 --port $port
