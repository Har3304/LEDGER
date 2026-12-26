# Agent roles and boundaries

Four logical roles share one run id per piece of work. Three are deterministic code. Only the investigator can use a model, and only in
assisted or bounded mode.

| Role | Code | Input (typed) | May call | Output | Stops when |
|---|---|---|---|---|---|
| Extractor | `ingest.py` | file bytes, import kind | parsers only | preview rows: proposal, confidence, flags, rejection reason | file parsed or rejected |
| Matcher | `engine.py` via `runs.py` | `Snapshot`, `Policy` | nothing (pure) | groups, exceptions, per-currency summary, plan hash | all passes done |
| Reviewer | `batches.reviewer_findings` | batch, reviewer id | database reads | findings with severity and evidence | all checks done; any blocker refuses approval |
| Investigator | `agents.investigate` | question, selected record | seven read-only tools with pydantic arguments | claims, each with evidence keys and values | answer produced, 6 tool calls, 2 model failures, a ceiling, or cancellation |
| Verifier | `agents.verify` | claims, evidence, question | nothing | supported claims, challenges | all claims checked |

## Investigator tools (the whole allowlist)
`position`, `po_pending`, `receipt_history(po_number)`, `allocations`, `duplicates`, `exceptions`, `record(type, id)`. All read-only and
scoped to the caller's workspace. A model that asks for anything else, or adds an argument, is refused and the step is traced as a failure.

## Two planners, labelled in every trace
- **Rule planner** (`source: deterministic`). A fixed decision table. Its branches read evidence already gathered: a positive pending amount
  leads to purchase-order lines, a zero amount leads to open exceptions, and a receipt recorded after the previous answer leads to receipt history.
  This is a fixed workflow with data-dependent branches. It is not a model and is never presented as one.
- **Model planner** (`source: model_live`, `model_mock` or `replay`). A bounded loop in which the model returns one JSON object per step: a tool call or a final list of claims.

## What the verifier does
1. Every claim must cite evidence keys, and each cited value must equal what the tools returned. Otherwise the claim is challenged; a model gets one revision round, then unsupported claims are removed.
2. Amounts stated in the question are compared with evidence. Asking "why is ₹40 pending" when the records show ₹20 produces a premise challenge.
3. Any allocation touching a quarantined invoice raises a control breach.

Model output is a suggestion (`fact_kind: suggestion`). Calculated answers are `calculated`. A change only happens when a person confirms a preview, and it is recorded under that person's name as a human decision.

## No hidden reasoning
The system prompt asks for a tool choice or claims only. Traces store the decision label, tool, sanitised parameters, result, evidence references,
duration and cost. Nothing else is requested, stored or shown.

## Sample trace
`docs/verification/sample_trace.json` is produced by `scripts/sample_trace.py` from two real offline runs of the same question, before and after
one more unit is received. Abridged shape of one step:

```json
{"role": "investigator", "step": 3, "decision": "a receipt was recorded after the previous answer, so read the receipt history",
 "tool": "receipt_history", "params": {"po_number": "77"}, "result": {"facts": {"receipts.77.count": 2, "...": "..."}},
 "evidence": ["receipt:..."], "duration_ms": 1.9, "cost": {"tokens": 0, "amount": 0, "note": "deterministic, no model call"}, "source": "deterministic"}
```

## What has and has not been exercised
| Path | Status |
|---|---|
| Rule planner, offline, both runs of the acceptance question | Run and tested |
| Model planner against a local scripted HTTP double (tool choice, forbidden tool, bad arguments, unsupported claims, revision, failures, ceilings) | Run and tested; labelled `model_mock` |
| Replay provider reading recorded responses | Run and tested; labelled `replay` |
| Any real model (Hugging Face, Groq, Ollama) | **Never run. Untested.** |
