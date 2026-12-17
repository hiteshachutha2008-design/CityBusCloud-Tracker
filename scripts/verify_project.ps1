<#
.SYNOPSIS
    Automated verification script for City Bus Route Tracking & Alert System.
.DESCRIPTION
    1. Resolves Python interpreter (.venv first, then installed Python)
    2. Compiles all Python modules
    3. Runs the unittest suite
    4. Runs the live Flask server smoke test
#>

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $UserPython = "C:\Users\hites_k9dutuf\AppData\Local\Python\bin\python.exe"
    if (Test-Path $UserPython) {
        $PythonExe = $UserPython
    } else {
        $PythonExe = "python"
    }
}

Write-Host "=== Using Python: $PythonExe ===" -ForegroundColor Cyan

Write-Host "`n[1/3] Checking Python syntax across all modules..." -ForegroundColor Yellow
& $PythonExe -m compileall -q app.py config.py services scripts tests
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "[OK] Syntax check passed." -ForegroundColor Green

Write-Host "`n[2/3] Running automated unittest suite..." -ForegroundColor Yellow
& $PythonExe -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "`n[3/3] Running live Flask server & API smoke test..." -ForegroundColor Yellow
& $PythonExe scripts\smoke_test.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "`n=== ALL PROJECT CHECKS PASSED ===" -ForegroundColor Green
