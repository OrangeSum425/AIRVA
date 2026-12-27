<#
.SYNOPSIS
    Launch MIRA (Multi-agent Inspection for Research Artifacts, M0) as a native Windows Desktop application.
    Runs the local-first FastAPI + SQLite backend in-process on a loopback port
    and opens the native Windows Edge WebView2 desktop window.
#>
param(
    [switch]$RebuildFrontend
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
$DistIndex = Join-Path $RepoRoot "frontend\dist\index.html"

if (-not (Test-Path $PythonExe)) {
    Write-Host "未检测到 backend\.venv，请先按 README.md 初始化 Python 环境。" -ForegroundColor Red
    exit 1
}

if ($RebuildFrontend -or -not (Test-Path $DistIndex)) {
    Write-Host "正在构建前端桌面资源 (frontend/dist)..."
    Push-Location (Join-Path $RepoRoot "frontend")
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } finally {
        Pop-Location
    }
}

Write-Host "正在启动 MIRA 科研审图桌面工作台 (M0 离线回放模式)..."
& $PythonExe (Join-Path $RepoRoot "desktop\launcher.py")
exit $LASTEXITCODE
