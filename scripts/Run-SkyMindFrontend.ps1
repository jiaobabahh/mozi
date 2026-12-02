#requires -Version 5.1
# Detached service host: stdout/stderr stay in this process, not in the launcher console.
[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)][int]$Port,
    [Parameter(Mandatory = $true)][string]$LogPrefix
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$vitePath = Join-Path $projectRoot 'frontend\node_modules\vite\bin\vite.js'
$nodePath = (Get-Command node.exe -ErrorAction Stop).Source
Set-Location (Join-Path $projectRoot 'frontend')
& $nodePath $vitePath --host 127.0.0.1 --port $Port --strictPort 1> "$LogPrefix.out.log" 2> "$LogPrefix.err.log"
exit $LASTEXITCODE
