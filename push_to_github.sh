#!/usr/bin/env bash
# Push this folder to a new, empty, private GitHub repository.
# Usage: ./push_to_github.sh https://github.com/<you>/<repository>.git
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "Usage: ./push_to_github.sh https://github.com/<you>/<repository>.git" >&2
  exit 1
fi
command -v git >/dev/null 2>&1 || { echo "Git is not installed. Install it (for example: sudo apt install git) and run this again." >&2; exit 1; }
cd "$(dirname "$0")"

if [ -f .env ] && ! git check-ignore -q .env 2>/dev/null; then
  echo ".env exists and is not ignored. Refusing to continue so that no secret is pushed." >&2
  exit 1
fi
[ -d .git ] || git init -q -b main
if ! git config user.name >/dev/null 2>&1; then
  echo "Git does not know your name yet. Run these two commands once, then run this script again:" >&2
  echo '  git config --global user.name "Your Name"' >&2
  echo '  git config --global user.email "you@example.com"' >&2
  exit 1
fi
git add -A
git diff --cached --quiet || git commit -q -m "LEDGER: reversible close rehearsal"
git branch -M main
git remote remove origin 2>/dev/null || true
git remote add origin "$1"

echo
echo "Pushing to $1"
echo "When GitHub asks for a password, paste a personal access token, not your account password."
echo
if ! git push -u origin main; then
  echo
  echo 'Push failed. Check that the repository exists, is empty, and that the token has the "repo" scope.' >&2
  exit 1
fi
echo
echo "Done. The repository is at $1"
