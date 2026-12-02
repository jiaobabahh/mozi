#requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [ValidateRange(1024, 65535)][int]$FrontendPort = 5174,
    [switch]$OpenBrowser
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot 'backend\.venv\Scripts\python.exe'
$vitePath = Join-Path $projectRoot 'frontend\node_modules\vite\bin\vite.js'
$statePath = Join-Path $projectRoot 'logs\skymind-launch.json'
$backendUrl = 'http://127.0.0.1:8001'
$frontendUrl = "http://127.0.0.1:$FrontendPort"

function Get-Response([string]$Url) {
    try { return Invoke-RestMethod -Uri $Url -TimeoutSec 3 } catch { return $null }
}
function Get-Listener([int]$Port) {
    return @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}
function Get-BackendStatus($LocalBuild) {
    if (-not (Get-Listener 8001)) { return 'stopped' }
    $remote = Get-Response "$backendUrl/api/build"
    if (-not $remote -or $remote.format -ne 'skymind-runtime-source-v1') { return 'unrecognized' }
    if ($remote.runtime_source_sha256 -ne $LocalBuild.runtime_source_sha256) { return 'stale_source' }
    $health = Get-Response "$backendUrl/api/health"
    if (-not $health -or $health.status -ne 'online') { return 'unhealthy' }
    return 'ready'
}
function Get-FrontendStatus {
    if (-not (Get-Listener $FrontendPort)) { return 'stopped' }
    try {
        $page = Invoke-WebRequest -Uri "$frontendUrl/" -UseBasicParsing -TimeoutSec 3
        $module = Invoke-WebRequest -Uri "$frontendUrl/src/services/scenarioWorkbench.ts" -UseBasicParsing -TimeoutSec 3
        if ($page.Content -match 'SkyMind' -and $module.Content -match 'distance_eta') { return 'ready' }
    } catch { }
    return 'unrecognized'
}
function Process-Record($Process, [string]$Role, [int]$Port) {
    $Process.Refresh()
    return @{ id = $Process.Id; role = $Role; port = $Port; managed = $true;
              started_at = $Process.StartTime.ToUniversalTime().ToString('o'); executable = $Process.Path }
}

if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Missing backend virtual environment. See docs/graduation-startup.md.' }
if (-not (Test-Path -LiteralPath $vitePath)) { throw 'Missing frontend dependencies. Run npm ci in frontend first.' }
$node = Get-Command node.exe -ErrorAction Stop
$nodeVersion = (& $node.Source --version).Trim().TrimStart('v')
if ([version]$nodeVersion -lt [version]'22.18.0') { throw 'Node.js 22.18 or newer is required for the frontend checks.' }
Push-Location $projectRoot
try {
    & $pythonPath -c "import fastapi,uvicorn,pydantic; assert hasattr(pydantic.BaseModel, 'model_validate')"
    if ($LASTEXITCODE -ne 0) { throw 'Backend dependencies are incomplete. Install backend/requirements.txt.' }
    $localBuild = (& $pythonPath -m backend.build_info | ConvertFrom-Json)
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect the local source snapshot.' }
} finally { Pop-Location }
$backendStatus = Get-BackendStatus $localBuild
$frontendStatus = Get-FrontendStatus
$report = [ordered]@{ format = 'skymind-launch-check-v1'; project = $projectRoot; node = $nodeVersion;
    backend = $backendStatus; frontend = $frontendStatus; backend_url = $backendUrl; frontend_url = $frontendUrl;
    local_source_sha256 = $localBuild.runtime_source_sha256 }
if ($CheckOnly) { $report | ConvertTo-Json -Depth 5; return }
if ($backendStatus -notin @('ready', 'stopped')) {
    throw "Backend port 8001 is $backendStatus. No process was stopped. Review the existing service, then restart it explicitly."
}
if ($frontendStatus -notin @('ready', 'stopped')) {
    throw "Frontend port $FrontendPort belongs to an unrecognized service. No process was stopped. Choose another -FrontendPort."
}
$started = @()
$managed = @()
if (Test-Path -LiteralPath $statePath) {
    try {
        $previous = Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
        foreach ($entry in $previous.processes) {
            $live = Get-Process -Id $entry.id -ErrorAction SilentlyContinue
            if ($live -and $entry.managed -and $live.StartTime.ToUniversalTime().ToString('o') -eq $entry.started_at -and $live.Path -eq $entry.executable) {
                $managed += $entry
            }
        }
    } catch { }
}
$logRoot = Join-Path $projectRoot 'logs'
New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
try {
    if ($backendStatus -eq 'stopped') {
        $oldPx4 = $env:MOZI_PX4_ENABLED
        $oldEncoding = $env:PYTHONIOENCODING
        try {
            $env:MOZI_PX4_ENABLED = '0'
            $env:PYTHONIOENCODING = 'utf-8'
            $process = Start-Process -FilePath $pythonPath -ArgumentList @('-m','uvicorn','backend.main:app','--host','127.0.0.1','--port','8001') -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logRoot "backend-$stamp.out.log") -RedirectStandardError (Join-Path $logRoot "backend-$stamp.err.log")
            $started += $process
            $managed += Process-Record $process 'backend' 8001
        } finally { $env:MOZI_PX4_ENABLED = $oldPx4; $env:PYTHONIOENCODING = $oldEncoding }
    }
    if ($frontendStatus -eq 'stopped') {
        # A detached host avoids Windows PowerShell waiting on a Node descendant's redirected handles.
        $serviceHost = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $runner = '"' + (Join-Path $PSScriptRoot 'Run-SkyMindFrontend.ps1') + '"'
        $logPrefix = '"' + (Join-Path $logRoot "frontend-$stamp") + '"'
        $process = Start-Process -FilePath $serviceHost -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',$runner,'-Port',"$FrontendPort",'-LogPrefix',$logPrefix) -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru
        $started += $process
        $managed += Process-Record $process 'frontend' $FrontendPort
    }
    $deadline = (Get-Date).AddSeconds(40)
    do {
        $backendStatus = Get-BackendStatus $localBuild
        $frontendStatus = Get-FrontendStatus
        $proxy = Get-Response "$frontendUrl/api/build"
        if ($backendStatus -eq 'ready' -and $frontendStatus -eq 'ready' -and $proxy.runtime_source_sha256 -eq $localBuild.runtime_source_sha256) { break }
        if (@($started | Where-Object { $_.HasExited }).Count) { throw 'A launched service exited. Inspect logs/.' }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    if ($backendStatus -ne 'ready' -or $frontendStatus -ne 'ready' -or $proxy.runtime_source_sha256 -ne $localBuild.runtime_source_sha256) { throw 'Service readiness timed out. Inspect logs/.' }
    $state = @{ format = 'skymind-managed-processes-v1'; checked_at = (Get-Date).ToUniversalTime().ToString('o');
        frontend_url = $frontendUrl; runtime_source_sha256 = $localBuild.runtime_source_sha256; processes = @($managed) }
    $state | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $statePath -Encoding UTF8
    $report.backend = 'ready'; $report.frontend = 'ready'
    $report['new_processes'] = @($started | ForEach-Object { $_.Id })
    $report | ConvertTo-Json -Depth 5
    if ($OpenBrowser) { Start-Process $frontendUrl }
} catch {
    foreach ($process in $started) {
        if (-not $process.HasExited) { & "$env:SystemRoot\System32\taskkill.exe" /PID $process.Id /T /F *> $null }
    }
    throw
}
