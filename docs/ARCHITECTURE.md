# Scope, architecture and data contracts

## Scope
In: file import (bank CSV, invoice PDF/CSV, PO lines, receipts, FX rates), duplicate quarantine, exact then bounded matching, three-way receipt check,
two-policy rehearsal with a diff, simulated batches with approval, reversal and replay, an evidence-bound Ask panel, exports, six themes.

Out: writing to any bank, ERP or payment system; OCR; bank or ERP connectors; single sign-on; multi-entity consolidation.

## Diagram

```mermaid
flowchart LR
  subgraph Browser
    UI[React workbench<br/>theme tokens, Ask panel]
  end
  subgraph API[FastAPI process]
    SEC[security<br/>session, role, workspace]
    ING[ingest<br/>extractor role]
    ENG[engine<br/>matcher role, pure]
    RUN[runs<br/>steps, events, checkpoints]
    BAT[batches<br/>reviewer role, approval, journal]
    AGT[agents<br/>investigator + verifier]
    EXP[exports]
  end
  DB[(SQLite or PostgreSQL)]
  FS[(originals on disk)]
  LLM{{optional model provider<br/>off by default}}
  UI -- HTTPS + bearer token --> SEC --> ING & RUN & BAT & AGT & EXP
  ING --> FS
  ING --> DB
  RUN --> ENG
  BAT --> ENG
  RUN & BAT & AGT & EXP --> DB
  AGT -. only in assisted/bounded mode, with workspace consent .-> LLM
  RUN -- server-sent events --> UI
```

The engine is a pure function of a snapshot and a policy. Runs, batches and the Ask tools all call the same function, which is why the demo,
a rehearsal, a posting and a replay cannot disagree about arithmetic.

## Request flow for the central workflow
1. `POST /api/imports` parses a file into preview rows. Nothing touches the ledger tables.
2. `POST /api/imports/{id}/commit` creates observed rows and quarantines duplicates.
3. `POST /api/runs` runs six checkpointed steps (snapshot, duplicates, match A, match B, three-way, diff) and streams one event per step.
4. `POST /api/batches` freezes one policy's plan as a draft; `submit`, `approve` (different person), `post` (simulated journal), `reverse`, `replay`.

## Data contracts

Conventions: ids are 32-character hex; money is a signed integer in minor units next to an ISO 4217 code; quantities are decimal strings;
timestamps are UTC ISO 8601; dates are ISO dates. Observed rows have `valid_from` / `valid_to`; a reverted import closes the interval and deletes nothing.

| Table | Key | Required fields | Units | Kind of fact | Source of derived values |
|---|---|---|---|---|---|
| `documents` | id | sha256, size, path | bytes | observed | sha256 of the uploaded bytes |
| `import_rows` | id | raw, parsed, confidence, flags, status | confidence 0 to 1 | model/extractor suggestion; human decision when `corrected_by` is set | `ingest.normalize` |
| `bank_lines` | id | line_ref, currency, amount_minor, fingerprint | minor units | observed | fingerprint = hash of id, date, currency, amount, party key, reference |
| `invoices` | id | supplier, number, currency, total_minor, status | minor units; credits negative | observed; `status` is calculated | quarantine from `engine.duplicate_candidates` |
| `po_lines` | id | po_number, line_no, qty, unit_price_minor | qty decimal; price minor units | observed | |
| `receipts` | id | po_number, line_no, qty | qty decimal | observed | |
| `fx_rates` | id | base, quote, rate, rate_date | 1 base = rate quote | observed | used only when `rate_date` equals the posting date |
| `runs` | id | status, params, checkpoint, input_hash, result | | calculated | `engine.evaluate`, `engine.diff` |
| `run_events` | (run_id, seq) | type, payload | seq strictly increasing | system event | |
| `batches` | id | plan, input_hash, status, prepared_by | | calculated plan frozen at draft time | input_hash = hash(snapshot hash, policy) |
| `approvals` | id | reviewer_id, action, input_hash, expires_at, status | | human decision | |
| `journal` | id | batch_id, bank_line_id, amount_minor, sign | minor units, sign +1 or -1 | calculated, simulated | allocation = invoice amount settled; residual rows have no invoice |
| `batch_events`, `audit_log` | id | type or action, actor, ts | | system event, append-only | |
| `traces` | id | role, step, decision, tool, params, result, source | ms; tokens | deterministic or model step | |
| `decisions` | id | subject, action, note, actor | | human decision | |

Derived quantities

| Quantity | Formula | Where |
|---|---|---|
| Tolerance for a payment | max(absolute minor units, basis points of the payment) | `Policy.tol` |
| Residual of a group | payment amount minus allocations | `engine.add_group` |
| Pending receipt | max(ordered minus received, 0) times unit price, rounded half-even to minor units | `engine.three_way` |
| Open invoice amount | total minus the sum of signed journal amounts | `state.build_snapshot` |
| Unallocated | payments minus allocations | `engine.evaluate` |
| Balance hash | hash of active allocations by fingerprint, quarantined fingerprints, pending amounts and per-currency totals | `state.balances` |

Rounding happens in two documented places only: line extension (quantity times price) and currency conversion, both half-even to minor units.
Display formatting is the only other place a decimal point appears.

## API contract
`docs/openapi.json` is exported from the running app (`/docs` serves it interactively). Requests are validated with unknown fields rejected.
Errors have one shape: `{"error": {"code", "message", ...}}`.

| Concern | Endpoints |
|---|---|
| Intake and validation | `POST /api/imports`, `PATCH /api/imports/{id}/rows/{row}`, `POST /api/imports/{id}/commit|revert|reprocess` |
| Execution and progress | `POST /api/runs` (202 + durable id), `GET /api/runs/{id}`, `GET /api/runs/{id}/events?after=` |
| Cancellation and recovery | `POST /api/runs/{id}/cancel|advance|resume` |
| Review | `POST /api/batches`, `POST /api/batches/{id}/submit|approve|reject|post|reverse|replay` |
| Explanation | `POST /api/ask`, `GET /api/ask/suggestions`, `POST /api/actions/preview|apply` |
| Export | `GET /api/exports/batch/{id}.json|csv|html`, `GET /api/exports/run/{id}.json` |

## Modes
| Mode | What runs | External requests |
|---|---|---|
| Offline (default) | Rules and exact arithmetic | None |
| Assisted | A model may choose read-only tools and draft an explanation; a verifier recomputes every claim; changes are previewed and need a person | Only with a configured provider and workspace consent |
| Bounded automation | After a data change, the allowlisted `run_rehearsal` step runs on its own. It never drafts, approves or posts | As assisted |
