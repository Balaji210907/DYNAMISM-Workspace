$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:PYTHONUTF8 = '1'
$env:HF_HUB_OFFLINE = '1'
$env:OMP_NUM_THREADS = '4'
$env:MKL_NUM_THREADS = '4'
$env:Path = "$PWD\.run\tools;$env:Path"
$env:DYNAMISM_DATA_DIR = "$PWD\.run\test-data"
$env:DYNAMISM_REQUIRE_AUTH = 'false'
$env:DYNAMISM_ASSISTANT_PROVIDER = 'mock' # existing unit-test fixtures only
if (Test-Path '.run/services.json') { throw 'Stop the managed checkout before rebuilding and testing.' }
$env:PYTHONPATH = "$PWD\apps\api;$PWD"
& .\.venv\Scripts\python.exe -m ruff check apps services tests benchmarks scripts
$failed = ($LASTEXITCODE -ne 0)
& .\.venv\Scripts\python.exe -m pytest --cov=dynamism --cov-report=term --cov-fail-under=60 -ra -q
if ($LASTEXITCODE) { $failed = $true }
$apiPort = if ($env:DYNAMISM_API_PORT) { $env:DYNAMISM_API_PORT } else {
    & .\.venv\Scripts\python.exe -c "from dotenv import dotenv_values; print(int(dotenv_values('.env').get('DYNAMISM_API_PORT', '8000')))"
}
if (-not $apiPort) { throw 'Check DYNAMISM_API_PORT in .env' }
$env:NEXT_PUBLIC_API_BASE_URL = "http://127.0.0.1:$apiPort/api/v1"
Push-Location apps\web
try {
    foreach ($step in 'typecheck','test','build') {
        & npm.cmd run $step
        if ($LASTEXITCODE) { $failed = $true }
    }
} finally { Pop-Location }
if ($failed) { throw 'One or more checks failed.' }
