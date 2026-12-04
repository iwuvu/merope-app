# Merope bootstrap (Windows): toolchains, lockfile sync, .env. Safe to re-run.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
function Need($cmd, $wingetId) {
  if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
    Write-Host "installing $wingetId"
    winget install --id $wingetId -e --silent --accept-package-agreements --accept-source-agreements | Out-Null
  }
}
Need uv astral-sh.uv
Need rustup Rustlang.Rustup
Need node OpenJS.NodeJS.LTS
$env:Path = "$env:USERPROFILE\.cargo\bin;$env:Path"
rustup default stable | Out-Null
corepack enable pnpm 2>$null
if (-not (Test-Path .venv)) { uv venv .venv --python 3.10 }
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
uv lock
corepack pnpm install
cargo fetch
npx -y playwright@latest install chromium
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if (-not (Get-Command claude -ErrorAction SilentlyContinue)) { Write-Host "Install Claude Code: npm i -g @anthropic-ai/claude-code" }
& .venv\Scripts\python.exe -m merope.preflight
