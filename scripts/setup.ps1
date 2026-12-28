param([switch]$Cuda128, [switch]$CpuOnly, [switch]$SkipModels, [switch]$SkipOllama)
# Native installation. All dependency and build errors are fatal.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
foreach ($name in 'git','python','node','npm.cmd','ollama') {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) { throw "Missing $name. See docs/DEVELOPMENT_SETUP.md." }
}
function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed (exit $LASTEXITCODE). See docs/TROUBLESHOOTING.md." }
}
Invoke-Checked python @('scripts/operate.py','preflight')
if ($CpuOnly -and $Cuda128) { throw 'Select one Torch build.' }
$cuda = $Cuda128 -or ((Test-Path '.run/cuda128') -and -not $CpuOnly)
if ($cuda -and -not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) { throw 'NVIDIA driver required for -Cuda128.' }
foreach ($item in @(@('.venv','windows'),@('.venv-paddle','paddle'))) {
    $folder = $item[0]
    $lock = "apps/api/requirements-$($item[1]).lock"
    $exe = "$folder\Scripts\python.exe"
    if (-not (Test-Path $exe)) { Invoke-Checked python @('-m','venv',$folder) }
    Invoke-Checked $exe @('-c','import sys; sys.exit(sys.version_info[:2] != (3,12))')
    Invoke-Checked $exe @('-m','pip','install','--disable-pip-version-check','-r',$lock)
    if ($folder -eq '.venv') {
        if ($cuda) {
            Invoke-Checked $exe @('-m','pip','install','--disable-pip-version-check','--index-url','https://download.pytorch.org/whl/cu128','torch==2.11.0+cu128')
            Invoke-Checked $exe @('-c','import sys, torch; sys.exit(not torch.cuda.is_available())')
            Set-Content -Path '.run/cuda128' -Value '2.11.0'
        } else {
            Invoke-Checked $exe @('-m','pip','install','--disable-pip-version-check','torch==2.16.0')
            if (Test-Path '.run/cuda128') { Remove-Item -LiteralPath '.run/cuda128' }
        }
    }
    Invoke-Checked $exe @('-m','pip','check')
}
$setupArgs = @('scripts/operate.py','setup')
if ($SkipModels) { $setupArgs += '-SkipModels' }
if ($SkipOllama) { $setupArgs += '-SkipOllama' }
Invoke-Checked '.venv\Scripts\python.exe' $setupArgs
