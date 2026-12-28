param(
    [string]$Version = "MicBridge",
    [switch]$OneFile
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$outDir = Join-Path $PSScriptRoot $Version
$env:MICBRIDGE_EXE_NAME = $Version

python -c "from pathlib import Path; from src.icons import export_app_ico; export_app_ico(Path('assets/micbridge.ico'))"

if ($OneFile) {
    $env:MICBRIDGE_ONEDIR = "0"
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
    python -m PyInstaller --noconfirm --clean --distpath $outDir --workpath build MicBridge.spec
} else {
    $env:MICBRIDGE_ONEDIR = "1"
    python -m PyInstaller --noconfirm --clean --distpath $PSScriptRoot --workpath build MicBridge.spec
}

if (Test-Path "build") {
    Remove-Item -Recurse -Force "build"
}

$exePath = Join-Path $outDir "$Version.exe"
$hash = (Get-FileHash -Path $exePath -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -Path (Join-Path $outDir "SHA256SUMS.txt") -Value "$hash  $Version.exe" -Encoding UTF8

Write-Host "Build complete: $exePath (SHA256: $hash)"
