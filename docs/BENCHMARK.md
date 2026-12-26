# Benchmark: LEDGER matching against an exact-reference baseline

**Kind of evidence: synthetic.** Generated ledgers with known truth, produced by `backend/ledger/bench.py`. No customer data, no live model,
no other vendor's product. The generator and the matcher have the same author, so treat this as a regression harness, not as proof of benefit.

Reproduce: `cd backend && python -m ledger.bench --seeds 101 102 103 104 105 --payments 200 --out ../docs/benchmarks`
Raw results: `docs/benchmarks/results.json` (per seed and per method, with numerators and denominators). Run on 2026-12-22T12:13:28Z, engine 1.0, Python 3.13.18.

## Setup
- Seeds [101, 102, 103, 104, 105] (200 payment scenarios each). These seeds were not used while writing the matcher. Sample size: 1033 bank lines in total.
- Every method sees the identical ledgers.
- Scenario mix (probabilities): {"exact_ref": 0.38, "multi_ref": 0.1, "no_ref_one_to_many": 0.14, "near_amount": 0.08, "early_payment": 0.05, "ambiguous_twins": 0.05, "no_invoice": 0.07, "disputed_amount": 0.05, "coincidence": 0.04, "double_payment": 0.04}. Ten percent of invoices are re-sent as duplicates: exact, reformatted, or with a mistyped number.
- Baseline: exact invoice reference and exact amount only. Policy A: adds bounded amount matching, zero tolerance. Policy B: ±5.00 and 3 days. Full configuration is in the results file.

## Results

| Measure | Unit | Baseline: exact reference | LEDGER policy A | LEDGER policy B |
|---|---|---|---|---|
| False auto-match rate | wrong auto-matched bank lines / auto-matched bank lines | 0/522 = 0.00% | 39/698 = 5.59% | 42/828 = 5.07% |
| Amount left unexplained | unmatched payment value / total payment value | ₹3,114,957.73 / ₹6,203,797.12 = 50.21% | ₹1,557,922.38 = 25.11% | ₹983,061.49 = 15.85% |
| Correct auto-matches | correct / bank lines that have a true match | 522/846 = 61.70% | 659/846 = 77.90% | 786/846 = 92.91% |
| Duplicate recall | injected duplicates quarantined / injected duplicates | 93/128 = 72.66% | same | same |
| False quarantines | invoices quarantined that were not duplicates | 0 | same | same |
| Reviewer effort | bank lines left unmatched + tolerance-accepted groups to check | 511 + 0 = 511 | 335 + 0 = 335 | 205 + 131 = 336 |
| Payments allocated to a quarantined invoice | count | 0 | 0 | 0 |

Duplicate quarantine happens at import and is the same code for every method, so the duplicate rows are one measurement, not a comparison.

## Regression: false auto-matches
The baseline made no wrong match. LEDGER's bounded matching did. Split by the evidence behind each match:

| Evidence tier | Policy A wrong / auto-matched | Policy B wrong / auto-matched |
|---|---|---|
| Identifier (invoice number in the bank reference) | 0/522 = 0.00% | 0/650 = 0.00% |
| Amount only (supplier and amount, no reference) | 39/176 = 22.16% | 42/178 = 23.60% |

Wrong matches by scenario: policy A {"coincidence": 38, "double_payment": 1}; policy B {"coincidence": 38, "disputed_amount": 1, "double_payment": 1, "no_invoice": 2}.
Almost all come from the "coincidence" scenario: an unrelated payment whose amount equals the one open invoice of that supplier.

## What these results do and do not support
- Supported on this synthetic data: bounded matching explains more payment value and leaves fewer lines for a person; no payment ever reached a quarantined invoice.
- **Not supported: that bounded matching is safe to accept without review.** About one amount-only match in five was wrong here. The workbench marks these groups "Amount only · check", and the rehearsal posts nothing by itself, but the engine still counts them as matches.
- Duplicate recall is limited by mistyped numbers, which the supplier-plus-number rule cannot catch.
- Inconclusive: reviewer effort. It counts items, not minutes, and wrong amount-only matches would add rework that this count does not include.
- Nothing here is evidence about real ledgers, about time saved, or about any other product.

## Next step
Change amount-only groups from "matched" to "suggested, needs confirmation", then rerun this benchmark and report the new false auto-match rate and reviewer effort side by side with the figures above.
