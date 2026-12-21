$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$venvPath = Join-Path $repoRoot ".venv"
$pythonPath = Join-Path $venvPath "Scripts\python.exe"
$distPath = Join-Path $repoRoot "dist"
$workPath = Join-Path $repoRoot ".build\work"
$specPath = Join-Path $repoRoot ".build\spec"

if (-not (Test-Path -LiteralPath $pythonPath)) {
    & py -3.11 -m venv $venvPath
    if ($LASTEXITCODE -ne 0) { throw "Failed to create Python 3.11 virtual environment." }
}

& $pythonPath -m pip install --disable-pip-version-check --retries 5 --timeout 120 -r (Join-Path $repoRoot "requirements-build.txt")
if ($LASTEXITCODE -ne 0) { throw "Failed to install build requirements." }

& $pythonPath -m PyInstaller --noconfirm --clean --onedir --windowed `
    --name "PDF水印清理" `
    --icon (Join-Path $repoRoot "src\app.ico") `
    --distpath $distPath `
    --workpath $workPath `
    --specpath $specPath `
    --exclude-module PyInstaller `
    --exclude-module tkinter.test `
    --exclude-module numpy `
    --exclude-module pandas `
    --exclude-module PIL.tests `
    --exclude-module matplotlib `
    --exclude-module scipy `
    (Join-Path $repoRoot "src\pdf_watermark_cleaner.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }

$appPath = Join-Path $distPath "PDF水印清理"
Copy-Item -LiteralPath (Join-Path $repoRoot "docs\使用说明.md") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "docs\MCP接入.md") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "src\pdf_watermark_mcp.py") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "src\wm_core.py") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "requirements.txt") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "requirements-mcp.txt") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "LICENSE") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "THIRD_PARTY_NOTICES.md") -Destination $appPath -Force
$licenseOutput = Join-Path $appPath "licenses"
New-Item -ItemType Directory -Force -Path $licenseOutput | Out-Null
Copy-Item -Path (Join-Path $repoRoot "licenses\third-party\*") -Destination $licenseOutput -Force

$archivePath = Join-Path $distPath "PDF水印清理-v1.1.0-win-x64.zip"
Compress-Archive -Path $appPath -DestinationPath $archivePath -CompressionLevel Optimal -Force
$hash = Get-FileHash -LiteralPath $archivePath -Algorithm SHA256
$checksumPath = "$archivePath.sha256"
"$($hash.Hash) *$(Split-Path -Leaf $archivePath)" | Set-Content -LiteralPath $checksumPath -Encoding ascii
Write-Output "Release archive: $archivePath"
Write-Output "SHA256: $($hash.Hash)"
