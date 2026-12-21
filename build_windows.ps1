$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$appName = "PDF" + [string][char]0x6C34 + [string][char]0x5370 + [string][char]0x6E05 + [string][char]0x7406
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
    --name $appName `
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

$appPath = Join-Path $distPath $appName
Copy-Item -LiteralPath (Join-Path $repoRoot "docs\user-guide-zh.md") -Destination (Join-Path $appPath "USER_GUIDE_ZH.md") -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "docs\mcp-setup-zh.md") -Destination (Join-Path $appPath "MCP_SETUP_ZH.md") -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "src\pdf_watermark_mcp.py") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "src\wm_core.py") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "requirements.txt") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "requirements-mcp.txt") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "LICENSE") -Destination $appPath -Force
Copy-Item -LiteralPath (Join-Path $repoRoot "THIRD_PARTY_NOTICES.md") -Destination $appPath -Force
$licenseOutput = Join-Path $appPath "licenses"
New-Item -ItemType Directory -Force -Path $licenseOutput | Out-Null
Copy-Item -Path (Join-Path $repoRoot "licenses\third-party\*") -Destination $licenseOutput -Force

$archivePath = Join-Path $distPath "pdf-watermark-cleaner-v1.1.1-windows-x64.zip"
Compress-Archive -Path $appPath -DestinationPath $archivePath -CompressionLevel Optimal -Force
$hash = Get-FileHash -LiteralPath $archivePath -Algorithm SHA256
$checksumPath = "$archivePath.sha256"
"$($hash.Hash) *$(Split-Path -Leaf $archivePath)" | Set-Content -LiteralPath $checksumPath -Encoding ascii
Write-Output "Release archive: $archivePath"
Write-Output "SHA256: $($hash.Hash)"
