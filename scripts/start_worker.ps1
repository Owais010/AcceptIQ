# Start AcceptIQ Background Worker
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir

$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    $VenvPython = "python"
}

Write-Host "Starting AcceptIQ Durable Background Worker..." -ForegroundColor Cyan
Set-Location -Path (Join-Path $ProjectRoot "backend")
& $VenvPython -m app.worker
