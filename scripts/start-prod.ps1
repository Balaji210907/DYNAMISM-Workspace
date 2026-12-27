param([switch]$Build,[switch]$SkipBuild)
if ($Build -and $SkipBuild) { throw "Choose one build option." }
if ($Build) { & "$PSScriptRoot\start.ps1" --build }
else { & "$PSScriptRoot\start.ps1" }
