# Runs the unit, integration and offscreen GUI tests (synthetic data only; no device needed).
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:QT_QPA_PLATFORM = "offscreen"
$env:QT_QPA_FONTDIR = "C:\Windows\Fonts"
& .\.venv\Scripts\python.exe -m pytest -v -p no:cacheprovider tests
