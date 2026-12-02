#requires -Version 5.1
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$statePath = Join-Path $projectRoot 'logs\skymind-launch.json'
if (-not (Test-Path -LiteralPath $statePath)) { Write-Output 'No script-managed services recorded.'; return }
$state = Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
if ($state.format -ne 'skymind-managed-processes-v1') { throw 'Unrecognized process record.' }
function Test-Descendant([int]$ChildId, [int]$ParentId) {
    for ($depth = 0; $depth -lt 20 -and $ChildId -gt 0; $depth++) {
        if ($ChildId -eq $ParentId) { return $true }
        $child = Get-CimInstance Win32_Process -Filter "ProcessId=$ChildId" -ErrorAction SilentlyContinue
        if (-not $child -or $child.ParentProcessId -eq $ChildId) { return $false }
        $ChildId = [int]$child.ParentProcessId
    }
    return $false
}
$stopped = @()
$verified = @()
foreach ($entry in $state.processes) {
    $process = Get-Process -Id $entry.id -ErrorAction SilentlyContinue
    if (-not $process) { continue }
    if (-not $entry.managed -or $process.StartTime.ToUniversalTime().ToString('o') -ne $entry.started_at -or $process.Path -ne $entry.executable) {
        throw "Process identity changed for PID $($entry.id). It was not stopped."
    }
    $listener = @(Get-NetTCPConnection -LocalPort $entry.port -State Listen -ErrorAction SilentlyContinue)
    foreach ($socket in $listener) {
        if (-not (Test-Descendant $socket.OwningProcess $entry.id)) { throw 'Port ownership changed. No recorded processes were stopped.' }
    }
    $verified += $entry
}
foreach ($entry in $verified) {
    # Windows virtualenv launchers can own a separate Python worker. Stop only the verified owned tree.
    & "$env:SystemRoot\System32\taskkill.exe" /PID $entry.id /T /F | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not stop owned process tree $($entry.id)." }
    $stopped += $entry.id
}
@{ stopped = $stopped; scope = 'Only processes created and recorded by Start-SkyMind.ps1' } | ConvertTo-Json
