# Runs the full local verification suite for the Python backend and web dashboard.
param([switch]$SkipWeb)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}

Push-Location $root
try {
    Write-Host "== Python compile =="
    & $python -m compileall codetrail
    if ($LASTEXITCODE -ne 0) { throw "compileall failed" }

    Write-Host "== Python tests =="
    & $python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "pytest failed" }

    Write-Host "== Python lint =="
    & $python -m ruff check codetrail tests
    if ($LASTEXITCODE -ne 0) { throw "ruff failed" }

    Write-Host "== CLI smoke =="
    & $python -m codetrail analyze . --format json
    if ($LASTEXITCODE -ne 0) { throw "analyze failed" }
    & $python -m codetrail impact analyze_repository . --format json | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "impact failed" }
    & $python -m codetrail explain analyze_repository . --evidence-only | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "explain evidence failed" }

    if (-not $SkipWeb) {
        Write-Host "== Web build =="
        Push-Location (Join-Path $root "web")
        try {
            npm run build --silent
            if ($LASTEXITCODE -ne 0) { throw "web build failed" }
        }
        finally {
            Pop-Location
        }
    }

    Write-Host "All CodeTrail checks passed."
}
finally {
    Pop-Location
}
