#!/usr/bin/env bash
# Merope bootstrap (macOS/Linux): toolchains, lockfile sync, .env. Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")/.."
need() { command -v "$1" >/dev/null 2>&1; }
need uv || curl -LsSf https://astral.sh/uv/install.sh | sh
need rustup || curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
need node || { need brew && brew install node@22; }
export PATH="$HOME/.cargo/bin:$HOME/.local/bin:$PATH"
rustup default stable >/dev/null
corepack enable pnpm || true
[ -d .venv ] || uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt
uv lock
corepack pnpm install
cargo fetch
npx -y playwright@latest install chromium
[ -f .env ] || cp .env.example .env
need claude || echo "Install Claude Code: npm i -g @anthropic-ai/claude-code"
.venv/bin/python -m merope.preflight || true
