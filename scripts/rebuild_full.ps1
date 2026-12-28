# Legacy full-install entry point.
param([switch]$CpuOnly,[switch]$SkipModels,[switch]$SkipOllama)
& "$PSScriptRoot\setup.ps1" -CpuOnly:$CpuOnly -Cuda128:(-not $CpuOnly) -SkipModels:$SkipModels -SkipOllama:$SkipOllama
