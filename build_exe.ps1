param(
    [string]$Version = "1.2"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$outDir = Join-Path $PSScriptRoot $Version
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

python -c "from pathlib import Path; from src.icons import export_app_ico; export_app_ico(Path('assets/micbridge.ico'))"
python -m PyInstaller --noconfirm --clean --distpath $outDir --workpath build MicBridge.spec

$builtExe = Join-Path $outDir "MicBridge.exe"
$versionedExe = Join-Path $outDir "$Version.exe"
if (Test-Path $builtExe) {
    Move-Item -Force $builtExe $versionedExe
}

if (Test-Path "build") {
    Remove-Item -Recurse -Force "build"
}
Write-Host "Build complete: $versionedExe"
