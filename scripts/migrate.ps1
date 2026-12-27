$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path '.venv\Scripts\python.exe')) { throw 'Run scripts/setup.ps1 to install the local environment.' }
& .\.venv\Scripts\python.exe scripts/operate.py migrate @args
if ($LASTEXITCODE) { exit $LASTEXITCODE }
