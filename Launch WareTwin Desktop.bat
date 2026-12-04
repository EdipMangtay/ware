@echo off
set ELECTRON_RUN_AS_NODE=
cd /d "%~dp0"

if not exist "%~dp0.venv\Scripts\python.exe" goto :setup
if not exist "%~dp0frontend\dist\index.html" goto :setup
if not exist "%~dp0frontend\node_modules\electron\dist\electron.exe" goto :setup
goto :launch

:setup
echo First-time launch detected — installing WareTwin Desktop Studio dependencies...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
if errorlevel 1 (
    echo.
    echo Setup failed. Please ensure Python 3.11+ and Node.js 18+ are installed.
    pause
    exit /b 1
)

:launch
start /MAX "" "%~dp0frontend\node_modules\electron\dist\electron.exe" "%~dp0electron\main.cjs"
exit /b 0
