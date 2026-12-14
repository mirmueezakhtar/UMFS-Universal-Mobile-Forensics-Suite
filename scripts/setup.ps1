# Creates the Python 3.12 virtual environment and installs UMFS dependencies.
# Usage (from the UMFS folder):  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = $null
try { $py = (& py -3.12 -c "import sys; print(sys.executable)") } catch { }
if (-not $py) { throw "Python 3.12 not found. Install it from https://www.python.org/downloads/ and re-run." }
Write-Host "Using Python: $py"

if (-not (Test-Path ".venv")) { & $py -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
Write-Host "`nSetup complete. Next: scripts\install_tools.ps1 (Android platform-tools), then scripts\run.ps1"
