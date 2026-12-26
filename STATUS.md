# Status

Last updated: 2026-12-22. Detailed assessment: `COMPLETION_REPORT.md`. Requirement by requirement: `docs/REQUIREMENTS_MATRIX.md`.

## Done
- Milestone 1: engine, ingestion, simulated batches, API, acceptance tests (LEDGER-01, LEDGER-02).
- Milestone 2: permissions and isolation, run events and recovery, approvals, idempotency, investigator, verifier, provider adapters.
- Milestone 3: React workbench, exception review, batch approval, import, runs, history, settings, Ask panel, appearance studio with six presets.
- Milestone 4: browser tests at three widths, synthetic benchmark, clean-install check, documents, GitHub push scripts.

## Open risks (highest first)
1. Amount-only matches are counted as matches; about one in five was wrong on synthetic data.
2. Assisted mode has never run with a real model.
3. Windows, Docker, PostgreSQL and CI are unverified.
4. No independent audit; no security hardening.
5. mypy reports findings that were not fixed.

## Not started
Suggestion gating for amount-only matches; OCR; connectors; fuzzy duplicate candidates; retention jobs.

## Resume
```bash
./scripts/setup.sh && ./scripts/verify.sh
```
Then open `COMPLETION_REPORT.md` section 9 and start with the first critical gap. The continuation prompt for it is in section 10.
