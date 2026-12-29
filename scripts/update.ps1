[CmdletBinding()]
param(
    [switch]$Sync, [switch]$Check, [switch]$IntegrateMain, [switch]$Watch,
    [switch]$AutoIntegrate, [switch]$Pause, [switch]$Resume,
    [switch]$Status, [switch]$Stop, [switch]$Offline, [switch]$Verify,
    [ValidateRange(5,2147483647)][int]$IntervalSeconds = 60,
    [string]$BaseRef
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { $python = 'python' }
$options = @('--interval', "$IntervalSeconds")
foreach ($mode in 'Sync','Check','Watch','Pause','Resume','Status','Stop','Offline','Verify') {
    if ($PSBoundParameters[$mode]) { $options += '--' + $mode.ToLowerInvariant() }
}
if ($IntegrateMain) { $options += '--integrate-main' }
if ($AutoIntegrate) { $options += '--auto-integrate' }
if ($BaseRef) { $options += "--base-ref=$BaseRef" }
& $python -I (Join-Path $PSScriptRoot 'git_sync.py') @options
exit $LASTEXITCODE
