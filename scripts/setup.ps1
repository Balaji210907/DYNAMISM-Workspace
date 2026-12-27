# Native installation. All dependency and build errors are fatal.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
foreach ($name in 'git','python','node','npm.cmd','ollama') {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) { throw "Missing $name. See docs/SETUP.md." }
}
function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed (exit $LASTEXITCODE). See docs/TROUBLESHOOTING.md." }
}
Invoke-Checked python @('scripts/operate.py','preflight')
foreach ($item in @(@('.venv','windows'),@('.venv-paddle','paddle'))) {
    $folder = $item[0]
    $lock = "apps/api/requirements-$($item[1]).lock"
    $exe = "$folder\Scripts\python.exe"
    if (-not (Test-Path $exe)) { Invoke-Checked python @('-m','venv',$folder) }
    Invoke-Checked $exe @('-c','import sys; sys.exit(sys.version_info[:2] != (3,12))')
    Invoke-Checked $exe @('-m','pip','install','--disable-pip-version-check','-r',$lock)
    Invoke-Checked $exe @('-m','pip','check')
}
Invoke-Checked '.venv\Scripts\python.exe' @('scripts/operate.py','setup')
