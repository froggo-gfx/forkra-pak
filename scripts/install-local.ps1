# shortcut: temporary, for testing on another machine while the repos are private.
# Delete this when requirements.txt can fetch the real Forkra from GitHub.
#
# Same install as requirements.txt, but Forkra comes from _external\glyphcad.
# Needs Python, Git and Node.js. The copied folder must keep both .git folders.
#
#   powershell -ExecutionPolicy Bypass -File scripts\install-local.ps1

param(
    [string]$Python = "3",
    [string]$Venv = ".venv"
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Run($exe) {
    & $exe @args
    if ($LASTEXITCODE -ne 0) { throw "Failed: $exe $args" }
}

if (-not (Test-Path "_external\glyphcad\.git")) { throw "_external\glyphcad is missing or has no .git" }
if (Test-Path $Venv) { throw "$Venv already exists. Remove it or pass -Venv <another folder>." }
foreach ($tool in "git", "npm") { Get-Command $tool | Out-Null }

Run py "-$Python" -m venv $Venv
$pyexe = Join-Path $Venv "Scripts\python.exe"
Run $pyexe -m pip install --upgrade pip

$requirements = Join-Path $Venv "requirements-local.txt"
Get-Content requirements.txt | Where-Object { $_ -notmatch "froggo-gfx/forkra" } | Set-Content $requirements
Run $pyexe -m pip install ".\_external\glyphcad" -r $requirements -r requirements-dev.txt

Run $pyexe scripts\fetch_webview2_sdk.py

Write-Host ""
Write-Host "Installed. To run the app:"
Write-Host "  $pyexe FontraPakMain.py"
Write-Host "To build it:"
Write-Host "  $pyexe -m PyInstaller FontraPak.spec -y"
