$ErrorActionPreference = "Stop"
$AppRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $AppRoot

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  WareTwin Desktop Studio — Automatic First-Time Setup" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 1. Python Virtual Environment
$VenvPython = Join-Path $AppRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[1/4] Creating local Python virtual environment (.venv)..." -ForegroundColor Yellow
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        uv venv --python 3.12 ".venv"
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        py -3.12 -m venv ".venv"
    } else {
        python -m venv ".venv"
    }
}

Write-Host "[2/4] Installing Python simulation engine dependencies..." -ForegroundColor Yellow
if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv pip install --python $VenvPython -r "backend\requirements.txt"
} else {
    & $VenvPython -m pip install --upgrade pip
    & $VenvPython -m pip install -r "backend\requirements.txt"
}

# Optional NVIDIA GPU accelerators (OpenUSD + NVIDIA Warp) — skipped gracefully if unavailable
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    Write-Host "      NVIDIA GPU detected — installing optional OpenUSD & Warp..." -ForegroundColor Green
    try {
        if (Get-Command uv -ErrorAction SilentlyContinue) {
            uv pip install --python $VenvPython usd-core warp-lang numpy
        } else {
            & $VenvPython -m pip install usd-core warp-lang numpy
        }
    } catch {
        Write-Host "      Optional OpenUSD/Warp skipped (app runs fully without them)." -ForegroundColor DarkGray
    }
}

# 2. Frontend & Electron dependencies
Write-Host "[3/4] Installing Electron & 3D Renderer dependencies..." -ForegroundColor Yellow
Remove-Item Env:ELECTRON_RUN_AS_NODE, Env:ELECTRON_SKIP_BINARY_DOWNLOAD -ErrorAction SilentlyContinue
npm --prefix "frontend" install

# Guard for Node.js v24 extract-zip quirk on Windows Electron binary
$ElectronExe = Join-Path $AppRoot "frontend\node_modules\electron\dist\electron.exe"
if (-not (Test-Path $ElectronExe)) {
    Write-Host "      Ensuring Electron runtime binary is extracted..." -ForegroundColor Yellow
    $cachedZip = Get-ChildItem "$env:LOCALAPPDATA\electron\Cache" -Recurse -Filter "electron-v33*.zip" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cachedZip) {
        $distDir = Join-Path $AppRoot "frontend\node_modules\electron\dist"
        New-Item -ItemType Directory -Force -Path $distDir | Out-Null
        tar -xf $cachedZip.FullName -C $distDir
        Set-Content -NoNewline -Path (Join-Path $AppRoot "frontend\node_modules\electron\path.txt") -Value "electron.exe"
    } else {
        node "frontend\node_modules\electron\install.js"
    }
}

# 3. Build Production 3D Desktop Bundle
Write-Host "[4/4] Building 3D Warehouse Desktop Studio..." -ForegroundColor Yellow
npm --prefix "frontend" run build

Write-Host ""
Write-Host "Setup complete! Launching WareTwin Desktop Studio..." -ForegroundColor Green
