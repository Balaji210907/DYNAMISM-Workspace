param([switch]$Cuda128,[switch]$CpuOnly,[switch]$SkipModels,[switch]$SkipOllama,[switch]$Preflight,[switch]$DependenciesOnly)
$ErrorActionPreference = 'Stop'
$opts = @()
if ($Cuda128) { $opts += '--cuda128' }
if ($CpuOnly) { $opts += '--cpu-only' }
if ($SkipModels) { $opts += '--skip-models' }
if ($SkipOllama) { $opts += '--skip-ollama' }
if ($Preflight) { $opts += '--preflight' }
if ($DependenciesOnly) { $opts += '--dependencies-only' }
if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw 'Install 64-bit Python 3.12 on PATH.' }
& python (Join-Path $PSScriptRoot 'native.py') @opts
exit $LASTEXITCODE
