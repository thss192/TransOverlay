param(
    [switch]$NoClean,
    [string]$DistPath = "dist",
    [string]$WorkPath = "build"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}

$pyInstallerArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--onedir",
    "--windowed",
    "--name", "TransOverlay",
    "--distpath", $DistPath,
    "--workpath", $WorkPath,
    "--icon", "transoverlay\assets\icon.ico",
    "--add-data", "transoverlay\assets;transoverlay\assets",
    "--collect-all", "rapidocr_onnxruntime",
    "--collect-all", "onnxruntime",
    "--paths", ".",
    ".\app_entry.py"
)
if (-not $NoClean) {
    $pyInstallerArgs += "--clean"
}

& $python @pyInstallerArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

$exe = Join-Path (Join-Path $root $DistPath) "TransOverlay\TransOverlay.exe"
if (-not (Test-Path $exe)) {
    throw "Build finished but $exe was not found."
}

Write-Host ""
Write-Host "Built: $exe"
Write-Host "Zip or copy the whole '$DistPath\TransOverlay' folder; the exe needs its _internal folder."
