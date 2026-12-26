# Native setup for Windows 11 (PowerShell). Creates backend\.venv, installs locked dependencies, builds the web app.
# NOTE: written for Windows but not executed during the build of this repository (no Windows machine was available).
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
python -m venv backend\.venv
& backend\.venv\Scripts\python.exe -m pip install --quiet --upgrade pip
& backend\.venv\Scripts\python.exe -m pip install --quiet -r backend\requirements.lock
& backend\.venv\Scripts\python.exe -m pip install --quiet -e backend --no-deps
Push-Location frontend
npm ci --no-audit --no-fund
npm run build
Pop-Location
Write-Host "Setup complete. Start with: .\scripts\demo.ps1"
