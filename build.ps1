$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $ProjectRoot "work\.venv\Scripts\python.exe"
$DistDir = Join-Path $ProjectRoot "work\dist"
$BuildDir = Join-Path $ProjectRoot "work\build"
$ReleaseDir = Join-Path $ProjectRoot "outputs\JingQu-Windows"

if (-not (Test-Path -LiteralPath $VenvPython)) {
    throw "Missing work\.venv. Create the environment and install dependencies first."
}

& $VenvPython -m pip install --disable-pip-version-check pyinstaller
if ($LASTEXITCODE -ne 0) { throw "PyInstaller installation failed." }

& $VenvPython -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --name "JingQu" `
    --distpath $DistDir `
    --workpath $BuildDir `
    --specpath $ProjectRoot `
    --add-data "$ProjectRoot\app\templates;app\templates" `
    --add-data "$ProjectRoot\app\static;app\static" `
    --collect-all yt_dlp `
    --collect-all imageio_ffmpeg `
    --hidden-import "app.server" `
    "$ProjectRoot\run.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

if (Test-Path -LiteralPath $ReleaseDir) {
    Remove-Item -LiteralPath $ReleaseDir -Recurse -Force
}
New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null
Copy-Item -Path (Join-Path $DistDir "JingQu\*") -Destination $ReleaseDir -Recurse -Force
Copy-Item -LiteralPath (Join-Path $ProjectRoot "README.md") -Destination $ReleaseDir
Copy-Item -LiteralPath (Join-Path $ProjectRoot "使用说明.txt") -Destination $ReleaseDir
Move-Item -LiteralPath (Join-Path $ReleaseDir "JingQu.exe") -Destination (Join-Path $ReleaseDir "净取.exe") -Force

Write-Host "Built release: $ReleaseDir"
