#!/usr/bin/env bash
# Clean-install check: clone the repository into an empty directory, install from the lockfiles with no credentials,
# start the server and walk the acceptance case through the public API.
#   clean_install.sh <repo root> <empty work dir>
set -euo pipefail
ROOT="$1"; T="$2"
git clone -q "$ROOT" "$T/LEDGER"
cd "$T/LEDGER"
echo "provider credentials in environment: $(env | grep -c -E 'LEDGER_LLM|HF_TOKEN|GROQ_API_KEY|OPENAI_API_KEY' || true)"
./scripts/setup.sh
cd backend
LEDGER_DATA_DIR="$T/data" LEDGER_DATABASE_URL="sqlite:///$T/data/clean.db" .venv/bin/python -m uvicorn ledger.main:app --port 8799 --log-level warning &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
for _ in $(seq 1 60); do curl -sf http://127.0.0.1:8799/api/health >/dev/null && break; sleep 0.5; done
curl -sf http://127.0.0.1:8799/api/health; echo
curl -sf -o /dev/null -w 'index.html %{http_code}\n' http://127.0.0.1:8799/
.venv/bin/python ../scripts/smoke.py http://127.0.0.1:8799
