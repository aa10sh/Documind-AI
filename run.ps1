# Single-command launcher for DocuMind AI v2 (Windows PowerShell)
# Usage: .\run.ps1            (or .\run.ps1 -Rebuild)
param(
    [switch]$Rebuild,
    [int]$Port = 8000,
    [switch]$NoReload
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment not found at $PythonExe. Create it with Python 3.11 and install backend/requirements-dev.txt."
}

$RunnerArgs = @((Join-Path $RepoRoot "scripts\run_local.py"), "--port", "$Port")
if ($Rebuild)  { $RunnerArgs += "--rebuild" }
if ($NoReload) { $RunnerArgs += "--no-reload" }

& $PythonExe @RunnerArgs
exit $LASTEXITCODE
