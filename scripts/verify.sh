#!/usr/bin/env bash
# Runs every check and keeps the raw output in docs/verification/. Nothing here needs credentials. The clean-install
# step needs the public package registries.
#   ./scripts/verify.sh                full run
#   SKIP_CLEAN=1 ./scripts/verify.sh   skip the clean install and clean clone steps
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
V="$ROOT/docs/verification"
mkdir -p "$V"
# Keep the previous run's raw output instead of overwriting it: earlier failures stay on record.
if [ -f "$V/commands.tsv" ]; then
  H="$V/history/$(date -u -r "$V/commands.tsv" +%Y%m%dT%H%M%SZ)"
  mkdir -p "$H"
  find "${V:?}" -maxdepth 1 -type f \( -name '*.log' -o -name '*.xml' -o -name 'commands.tsv' -o -name 'environment.txt' \) -exec mv {} "$H"/ \;
fi
printf 'step\ttimestamp_utc\tcwd\tcommand\texit_code\tlog\n' > "$V/commands.tsv"
for k in $(env | grep -E '^LEDGER_' | cut -d= -f1); do unset "$k"; done

run() { # run <step> <cwd> <command...>
  local step="$1" cwd="$2"; shift 2
  local ts; ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  ( cd "$cwd" && "$@" ) > "$V/$step.log" 2>&1
  local code=$?
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$step" "$ts" "${cwd#"$ROOT"/}" "$*" "$code" "docs/verification/$step.log" >> "$V/commands.tsv"
  printf '%-28s exit %s\n' "$step" "$code"
  return 0
}

{
  echo "date_utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"; echo "uname: $(uname -srm)"; echo "os: $(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME")"
  echo "python: $(python3 --version 2>&1)"; echo "node: $(node --version)"; echo "npm: $(npm --version)"
  echo "chrome: $( (google-chrome --version || chromium --version) 2>/dev/null | head -1)"
  echo "git_commit: $(git -C "$ROOT" rev-parse HEAD 2>/dev/null || echo none)"; echo "git_status_lines: $(git -C "$ROOT" status --porcelain 2>/dev/null | wc -l)"
  echo "cpus: $(nproc)"; echo "provider_credentials_in_env: $(env | grep -c -E 'LEDGER_LLM|HF_TOKEN|GROQ_API_KEY|OPENAI_API_KEY' || true)"
  echo "windows: not available in this environment"; echo "docker_daemon: $(timeout 8 docker info >/dev/null 2>&1 && echo available || echo unavailable)"
} > "$V/environment.txt"

run ruff "$ROOT/backend" python3 -m ruff check ledger tests alembic
run mypy "$ROOT/backend" python3 -m mypy ledger
run tsc "$ROOT/frontend" npx tsc --noEmit
run vitest "$ROOT/frontend" npx vitest run --reporter=default --reporter=junit --outputFile.junit="$V/vitest.junit.xml"
run vite_build "$ROOT/frontend" npm run build
run pytest "$ROOT/backend" python3 -m pytest -m "not browser" -q -rA --junitxml="$V/pytest.junit.xml"
run pytest_failure_paths_x3 "$ROOT/backend" bash -c 'for i in 1 2 3; do python3 -m pytest -q -k "unauthorised or role_permissions or stale or idempotency or provider_failure or provider_timeout or interrupted or forbidden_tool or adversarial" -p no:cacheprovider || exit 1; done'
run pytest_browser "$ROOT/backend" python3 -m pytest -m browser -q -rA --junitxml="$V/pytest-browser.junit.xml"
run benchmark "$ROOT/backend" python3 -m ledger.bench --seeds 101 102 103 104 105 --payments 200 --out ../docs/benchmarks
run openapi "$ROOT/backend" python3 -c "import json; from ledger.main import app; from pathlib import Path; s=app.openapi(); Path('../docs/openapi.json').write_text(json.dumps(s, indent=1)); print(len(s['paths']), 'paths')"
run sample_trace "$ROOT/backend" python3 ../scripts/sample_trace.py

if [ -z "${SKIP_CLEAN:-}" ]; then
  T="$(mktemp -d /tmp/ledger-clean-XXXXXX)"
  run clean_install "$ROOT" bash "$ROOT/scripts/clean_install.sh" "$ROOT" "$T"
  run clean_clone_tests "$T/LEDGER/backend" bash -c ".venv/bin/python -m pip install -q pytest pytest-timeout && .venv/bin/python -m pytest -m 'not browser' -q"
  echo "clean install directory left at $T (delete it when you are done)"
fi

( cd "$ROOT" && git ls-files -z | xargs -0 sha256sum ) > "$V/MANIFEST.sha256" 2>/dev/null
python3 "$ROOT/scripts/build_matrix.py" | tee "$V/build_matrix.log"
python3 "$ROOT/scripts/build_report.py" | tee -a "$V/build_matrix.log"
echo "---"; cut -f1,5 "$V/commands.tsv"
