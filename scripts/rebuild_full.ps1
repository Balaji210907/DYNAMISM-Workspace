# Legacy full-install entry point.
param([switch]$CpuOnly,[switch]$SkipModels,[switch]$SkipOllama)
if ($SkipModels -or $SkipOllama) { throw "Use the dependency-only CI procedure in docs/SETUP.md for partial installs." }
& "$PSScriptRoot\setup.ps1" -CpuOnly:$CpuOnly -Cuda128:(-not $CpuOnly)
