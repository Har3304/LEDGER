# LEDGER

**Should you loosen the matching tolerance to clear this month's exception queue, and what exactly would you be accepting if you did?**

LEDGER lets a controller rehearse that decision. It runs two tolerance policies on the same ledger, lists every discrepancy the looser one would
newly accept, and lets reviewers post a simulated batch, undo the whole batch and replay it, with the history kept. Nothing is ever written to a
bank or an ERP: LEDGER has no connection that could do it.

![Payment matching: month-end sample under policy B](docs/screenshots/01-payment-matching-month-end-policy-b-1440.png)

*A real screenshot of this repository's build, taken by the browser tests. The data is synthetic.*

## One-command demo

```bash
./scripts/demo.sh        # Linux or macOS. First run installs into backend/.venv and builds the web app.
```
```powershell
.\scripts\demo.ps1       # Windows 11. Written but not yet run on Windows; see Limitations.
```

Open http://127.0.0.1:8000 and choose **Open the demo**. No account, key or network connection is needed. A 90-second walkthrough is in
`docs/DEMO_SCRIPT.md`. Requirements: Python 3.11 or newer, Node 20 or newer.

## What was measured

All of this is on **synthetic** ledgers with known truth (1,033 bank lines, five seeds, `docs/BENCHMARK.md`). It is not evidence about real ledgers
or about any other product.

| Measure | Exact-reference baseline | LEDGER policy A (exact amounts) | LEDGER policy B (±5.00, 3 days) |
|---|---|---|---|
| Payment value left unexplained | 50.21% | 25.11% | 15.85% |
| Wrong auto-matches / auto-matched lines | 0 / 522 | 39 / 698 | 42 / 828 |
| Items left for a reviewer | 511 | 335 | 336 |
| Injected duplicate invoices quarantined | 93 / 128 | same | same |
| Payments allocated to a quarantined duplicate | 0 | 0 | 0 |

Read the second row before the first. LEDGER explains more of the payment value, **and it makes wrong matches the baseline does not**. Every one of them
was a match made on supplier and amount alone, with no invoice number in the bank reference; about one in five of those was wrong. The workbench marks such
groups "Amount only · check". Treat them as suggestions.

The acceptance case from the specification passes through the API, the browser and the exports: a 1,000 payment matches invoices of 600 and 400, the
duplicate 400 invoice is quarantined, an order of ten at 20 with eight received shows 40 pending, and reversing then replaying the batch gives identical balances.

## Limitations

- **Not for production.** No TLS, single sign-on, MFA, login throttling or encryption at rest. See `docs/THREAT_MODEL.md`.
- **No real model has been called.** Assisted mode is tested with rules and with a scripted test double only. Offline mode is the verified path.
- **Linux only so far.** Windows scripts, the Docker image, PostgreSQL and the GitHub Actions workflow are written and unverified.
- **Invoice PDFs need a text layer** in a simple layout. There is no OCR.
- **File import only.** No bank or ERP connectors.
- **Self-audited.** The same author wrote the code, the tests and the report.
- **No competitor was tested hands-on.** `docs/competition.md` records what two vendors publicly describe and where LEDGER overlaps with them, which is most places.

The full, itemised assessment is in [`COMPLETION_REPORT.md`](COMPLETION_REPORT.md).

## Layout

| Path | What |
|---|---|
| `backend/ledger/` | FastAPI service: ingestion, matching engine, runs, batches, investigator, providers, exports |
| `backend/tests/` | API, engine, security, workflow, provider and browser tests |
| `backend/alembic/` | Database migrations |
| `frontend/src/` | React and TypeScript workbench, appearance studio |
| `docs/` | Architecture, agents, competition, threat model, benchmark, pilot plan, demo script, requirements matrix, screenshots, verification logs |
| `scripts/` | Setup, demo, verification, data generator, report builders |
| `spec/` | The original specification kit, unchanged |

## Working on it

```bash
./scripts/setup.sh
cd backend && .venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -m "not browser" -q        # API and engine tests
cd ../frontend && npm test                             # theme token contrast
cd .. && ./scripts/verify.sh                           # everything, logs in docs/verification/
```

Configuration is by environment variable; copy `.env.example` to `.env`. Leave the model key empty to stay offline.
API reference: run the server and open `/docs`, or read `docs/openapi.json`.

## Push to GitHub

1. On github.com create a new repository: empty (no README, no licence) and private.
2. In this folder run one command:
   - Windows: `push_to_github.bat https://github.com/<you>/<repository>.git`
   - Linux: `./push_to_github.sh https://github.com/<you>/<repository>.git`
3. When GitHub asks for a password, give a personal access token, not your account password.
