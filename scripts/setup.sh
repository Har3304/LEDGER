#!/usr/bin/env bash
# Native setup for Linux/macOS. Creates backend/.venv, installs locked dependencies, builds the web app.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install --quiet --upgrade pip
backend/.venv/bin/python -m pip install --quiet -r backend/requirements.lock
backend/.venv/bin/python -m pip install --quiet -e backend --no-deps
( cd frontend && npm ci --no-audit --no-fund && npm run build )
echo "Setup complete. Start with: ./scripts/demo.sh"
