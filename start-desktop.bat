@echo off
setlocal
cd /d "%~dp0"
if not exist "backend\.venv\Scripts\python.exe" (
    echo [ERROR] Python virtualenv not found at backend\.venv. See README.md for setup.
    pause
    exit /b 1
)
if not exist "frontend\dist\index.html" (
    echo Building desktop UI assets...
    pushd frontend
    call npm run build
    if errorlevel 1 (
        popd
        pause
        exit /b 1
    )
    popd
)
start "" "backend\.venv\Scripts\pythonw.exe" "desktop\launcher.py"
endlocal
