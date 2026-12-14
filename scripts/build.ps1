# Builds dist\UMFS\UMFS.exe with PyInstaller and, when Inno Setup 6 is installed, the Windows installer.
# Usage: powershell -ExecutionPolicy Bypass -File scripts\build.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

& .\.venv\Scripts\python.exe -m pip install --quiet "pyinstaller>=6.10"
# PyInstaller --clean cannot delete read-only files (e.g. bundled ExifTool); clear them first.
if (Test-Path "dist\UMFS") { attrib -r "dist\UMFS\*" /s /d 2>$null; Remove-Item -Recurse -Force "dist\UMFS" }
& .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --distpath dist --workpath build installer\umfs.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

# Ship external tools next to the executable when they are present in the source tree.
if (Test-Path "tools") {
    Copy-Item -Recurse -Force "tools" "dist\UMFS\tools"
}
Write-Host "Built dist\UMFS\UMFS.exe"

$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
          "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) {
    & $iscc installer\umfs.iss
    Write-Host "Installer written to dist\installer"
} else {
    Write-Host "Inno Setup 6 not found; skipped the installer. Install it from https://jrsoftware.org/isinfo.php and re-run."
}
