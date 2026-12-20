# Runs the CodeTrail API dev server. Start the web app separately from web/ with `npm run dev`.
param(
    [string]$Host = "127.0.0.1",
    [int]$Port = 8000,
    [switch]$Reload
)

$ErrorActionPreference = "Stop"
$python = Join-Path (Split-Path -Parent $PSScriptRoot) ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}

& $python -m uvicorn codetrail.api.main:app --host $Host --port $Port $(if ($Reload) { "--reload" })
