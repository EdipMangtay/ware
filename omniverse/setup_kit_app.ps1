param(
    [string]$KitDir = "C:\_waretwin_ov",
    [string]$KitBranch = "109.0.8",
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path "$PSScriptRoot\..\..").Path

Write-Host "=== WareTwin NVIDIA Omniverse Kit Setup (Windows RTX Workstation) ===" -ForegroundColor Cyan
if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    throw "nvidia-smi not found. NVIDIA RTX GPU + R580/R595+ driver required."
}
nvidia-smi --query-gpu=name,driver_version,memory.total,compute_cap --format=csv

if (-not (Test-Path $KitDir)) {
    Write-Host "Cloning official NVIDIA-Omniverse/kit-app-template ($KitBranch) into $KitDir (short path avoids Windows MAX_PATH)..."
    git clone --depth 1 --branch $KitBranch https://github.com/NVIDIA-Omniverse/kit-app-template.git $KitDir
} else {
    Write-Host "Using existing kit-app-template checkout at $KitDir"
}

$PipToml = Join-Path $KitDir "tools\deps\pip.toml"
if (Test-Path $PipToml) {
    $content = Get-Content $PipToml -Raw
    if ($content -notmatch "websockets") {
        Add-Content -Path $PipToml -Value "`n[packages]`nwebsockets = `">=12,<18`"`n"
    }
}

if (-not $SkipBuild) {
    Push-Location $KitDir
    try {
        Write-Host "Building Omniverse Kit base runtime via repo.bat..."
        & .\repo.bat build
    } finally {
        Pop-Location
    }
}

Write-Host "`nSetup ready. Launch WareTwin RTX streaming via:" -ForegroundColor Green
Write-Host "  .\deployment\rtx\start_rtx_workstation.ps1 -KitDir $KitDir -SessionId <session_id>"
