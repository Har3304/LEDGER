#!/usr/bin/env bash
# One-command demo: installs on first use, then serves the app and API on http://127.0.0.1:8000 (offline, no keys).
set -euo pipefail
cd "$(dirname "$0")/.."
[ -x backend/.venv/bin/python ] && [ -f frontend/dist/index.html ] || ./scripts/setup.sh
cd backend
echo "LEDGER is starting at http://127.0.0.1:${PORT:-8000}  (choose 'Open the demo')"
exec .venv/bin/python -m uvicorn ledger.main:app --host 127.0.0.1 --port "${PORT:-8000}"
