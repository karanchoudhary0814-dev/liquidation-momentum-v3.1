# Windows PowerShell Quick-Start for Liquidation Momentum v3.1
$ErrorActionPreference = "Stop"

if (-not (Test-Path ".venv")) {
    Write-Host "Creating Python virtual environment..." -ForegroundColor Cyan
    python -m venv .venv
}

Write-Host "Installing dependencies..." -ForegroundColor Cyan
.\.venv\Scripts\python.exe -m pip install -q -r requirements.txt

if (-not (Test-Path ".env")) {
    Copy-Item .env.example .env
    Write-Host "Created .env from .env.example. Edit .env with your Delta India sub-account keys first!" -ForegroundColor Yellow
    notepad .env
    exit 0
}

Write-Host "Running immediate --once smoke test against live Delta India candles..." -ForegroundColor Green
.\.venv\Scripts\python.exe bot.py --once --force

$go = Read-Host "Smoke test complete. Start 24/7 loop in this terminal? (y/n)"
if ($go -eq "y") {
    .\.venv\Scripts\python.exe bot.py
}
