# Run the development server with auto-reload on http://127.0.0.1:8000
# Extra arguments are passed through, e.g.:  .\scripts\dev.ps1 --port 8080
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
uv run python -m ldlp serve --reload @args
