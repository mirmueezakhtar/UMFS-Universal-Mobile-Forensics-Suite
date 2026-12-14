# Downloads Google's official Android SDK platform-tools (adb) into tools\platform-tools.
# libimobiledevice and ExifTool are installed manually; see README.md, section "External tools".
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$tools = Join-Path $root "tools"
New-Item -ItemType Directory -Force $tools | Out-Null

$zip = Join-Path $env:TEMP "platform-tools-latest-windows.zip"
$url = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
Write-Host "Downloading $url"
Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
$hash = (Get-FileHash $zip -Algorithm SHA256).Hash
Write-Host "Downloaded platform-tools SHA-256: $hash"
if (Test-Path (Join-Path $tools "platform-tools")) { Remove-Item -Recurse -Force (Join-Path $tools "platform-tools") }
Expand-Archive -Path $zip -DestinationPath $tools -Force
Remove-Item $zip
& (Join-Path $tools "platform-tools\adb.exe") version

$imd = Join-Path $tools "libimobiledevice"
New-Item -ItemType Directory -Force $imd | Out-Null
if (-not (Test-Path (Join-Path $imd "idevice_id.exe"))) {
    Write-Host "`niOS support: place the Windows libimobiledevice executables (idevice_id.exe, ideviceinfo.exe,"
    Write-Host "idevicepair.exe, idevicebackup2.exe and their DLLs) in:`n  $imd"
    Write-Host "and install Apple's device driver (Apple Devices app or iTunes) so Windows can talk to the iPhone."
}
