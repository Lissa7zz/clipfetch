param(
    [string]$PythonExe = "",
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$DistDir = Join-Path $ProjectRoot "work\dist"
$BuildDir = Join-Path $ProjectRoot "work\build"
$ReleaseDir = Join-Path $ProjectRoot "outputs\ClipFetch-Windows"

if (-not $PythonExe) {
    $Candidates = @(
        (Join-Path $ProjectRoot ".venv\Scripts\python.exe"),
        (Join-Path $ProjectRoot "work\.venv\Scripts\python.exe")
    )
    $PythonExe = $Candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $PythonExe) {
    $PythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if (-not $PythonCommand) { throw "Python was not found. Create .venv and install requirements-dev.txt." }
    $PythonExe = $PythonCommand.Source
}

if (-not $SkipInstall) {
    & $PythonExe -m pip install --disable-pip-version-check -r (Join-Path $ProjectRoot "requirements-dev.txt")
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
}

& $PythonExe -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --name "ClipFetch" `
    --distpath $DistDir `
    --workpath $BuildDir `
    --specpath $ProjectRoot `
    --add-data "$ProjectRoot\app\templates;app\templates" `
    --add-data "$ProjectRoot\app\static;app\static" `
    --collect-all yt_dlp `
    --collect-all imageio_ffmpeg `
    --collect-all pystray `
    --hidden-import "app.server" `
    "$ProjectRoot\run.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

if (Test-Path -LiteralPath $ReleaseDir) {
    $ResolvedRelease = (Resolve-Path -LiteralPath $ReleaseDir).Path
    $ResolvedOutputs = (Resolve-Path -LiteralPath (Join-Path $ProjectRoot "outputs")).Path
    if (-not $ResolvedRelease.StartsWith($ResolvedOutputs, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to remove release directory outside outputs."
    }
    Remove-Item -LiteralPath $ResolvedRelease -Recurse -Force
}
New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null
Copy-Item -Path (Join-Path $DistDir "ClipFetch\*") -Destination $ReleaseDir -Recurse -Force
Move-Item -LiteralPath (Join-Path $ReleaseDir "ClipFetch.exe") -Destination (Join-Path $ReleaseDir "净取.exe") -Force
foreach ($Name in @("README.md", "README.zh-CN.md", "LICENSE", "THIRD_PARTY_NOTICES.md", "使用说明.txt")) {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot $Name) -Destination $ReleaseDir -Force
}

$HashLines = @()
Get-ChildItem -LiteralPath $ReleaseDir -Recurse -File | Sort-Object FullName | ForEach-Object {
    $Relative = $_.FullName.Substring($ReleaseDir.Length + 1).Replace("\", "/")
    $Hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    $HashLines += "$Hash  $Relative"
}
$HashLines | Set-Content -LiteralPath (Join-Path $ReleaseDir "SHA256SUMS.txt") -Encoding ascii

$ZipPath = Join-Path $ProjectRoot "outputs\ClipFetch-Windows-x64.zip"
Compress-Archive -LiteralPath $ReleaseDir -DestinationPath $ZipPath -CompressionLevel Optimal -Force
$ZipHash = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
"$ZipHash  ClipFetch-Windows-x64.zip" | Set-Content -LiteralPath (Join-Path $ProjectRoot "outputs\ClipFetch-Windows-x64.zip.sha256") -Encoding ascii

Write-Host "Built release: $ReleaseDir"
Write-Host "Built archive: $ZipPath"
