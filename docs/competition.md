# Competition evidence

Scope: the two vendors named in the specification, and only the month-end matching workflow LEDGER addresses.
Reviewed on **2026-12-21** (the specification's own review date was 2026-12-19). Everything below is vendor product
description, not independent performance evaluation. **No hands-on test of either product was done.**

How to read the status column

| Status | Meaning |
|---|---|
| Documented | Stated in the vendor's functional documentation (help centre) |
| Marketing only | Stated only on product pages, PDFs, blog posts or press releases |
| Snippet | Seen as a search-result excerpt of an official page whose full text did not load |
| Unverified | The page could not be loaded |
| Not found | Absent from the public material reviewed. **This is not evidence that the feature is absent** |

Vendor customer metrics, ROI figures and testimonials appear on some of these pages. They are deliberately not repeated here.

## 1. Access to the cited references

| Reference in the specification | Result on 2026-12-21 |
|---|---|
| `https://pages.blackline.com/rs/blacklinesystems/images/Transaction%20Matching.pdf#page=1` | The `#page=1` form was refused by the research tooling. The same URL without the fragment loaded: a two-page, undated product sheet. |
| `https://marketing.tipalti.com/en-eu/ap-automation/po-matching/` | **Not loaded: unverified at this exact URL.** The equivalent page `https://tipalti.com/en-eu/ap-automation/po-matching/` loaded and names itself as canonical. It was not confirmed that the two are identical. |

BlackLine's product documentation and release notes sit behind a customer login, so every BlackLine row is marketing-grade at best and
"not found" is especially weak for BlackLine. Tipalti publishes a public help centre.

## 2. Public vendor evidence

### BlackLine (Transaction Matching and adjacent modules)

| Capability | Observed (paraphrased) | Source | Limits | Status |
|---|---|---|---|---|
| Match shapes | One-to-one, many-to-one and many-to-many matches | https://pages.blackline.com/rs/blacklinesystems/images/Transaction%20Matching.pdf ; https://www.blackline.com/products/financial-close/transaction-matching/ | PDF undated | Marketing only |
| Rule order | User-defined pass rules run in sequence | https://www.blackline.com/products/financial-close/transaction-matching/ | Precedence semantics not public | Marketing only |
| Tolerances | Pass rules may include tolerances such as date ranges or rounding differences | same; https://www.blackline.com/resources/ondemand/best-practices-on-transaction-matching/ | No further public detail | Marketing only |
| Suggested matches | Matches can be automatic or suggested; suggested ones wait for a person | product sheet above | | Marketing only |
| Exceptions | Alerts, role-based workflow, reason codes; unmatched items flow to reconciliations | product sheet and product page above | Depends on other modules; licensing not stated | Marketing only |
| Approval of manual matches | Can be routed through an approval workflow | product sheet above | | Marketing only |
| Segregation of duties | Role-based controls; explicit preparer/approver separation is described for Account Reconciliations | https://www.blackline.com/blog/improve-automate-your-account-reconciliation-process/ | The explicit rule is for an adjacent module | Marketing only |
| Audit trail | Claimed immutable trail of human, automated and AI activity | product page above | | Marketing only |
| Duplicate detection | None described for Transaction Matching | n/a | | Not found |
| PO matching | Invoice-to-PO listed as a use case; three-way matching not stated | product page above | Use-case listing only | Marketing only / 3-way not found |
| Partial receipts | None described | n/a | | Not found |
| Unmatch or reverse a run | No public statement | n/a | Likely in customer-only documentation | Not found |
| Trying rules before use | A customer webinar suggests trying pass rules in a sandbox | https://www.blackline.com/resources/ondemand/best-practices-on-transaction-matching/ | No in-product preview described | Marketing only |
| AI matching (Verity Match) | Suggests complex matches after the deterministic rules, with a confidence score and visible reasoning for a person to confirm | product page above; https://investors.blackline.com/news-releases/news-release-details/blackline-advances-future-finance-groundbreaking-agentic | Results attributed to early adopters; no general-availability announcement found | Marketing only; GA unverified |

### Tipalti (AP automation, PO matching)

| Capability | Observed (paraphrased) | Source | Limits | Status |
|---|---|---|---|---|
| Two-way and three-way matching | Bills matched to POs, and to receipts; header only or header plus lines | https://help.tipalti.com/hc/en-us/articles/30607253017239-PO-matching-FAQs | Must be enabled per account and payee | Documented |
| Match shapes | One bill to several POs and receipts; the marketing page also says the reverse | FAQ above; https://tipalti.com/en-eu/ap-automation/po-matching/ | PO scope, not bank-to-ledger; many-to-many not stated | Documented / marketing only |
| Tolerances | Tolerance sets how far a bill may differ from the PO or PO plus receipt; marketing page says by amount or percentage, bill or line level | same | The detailed policies article did not load | Documented (FAQ) / marketing only (detail) |
| Exception queue | Unmatched bills go to a review tab; users fix them by linking bill lines to PO lines or return the bill with a reason | FAQ above | | Documented |
| Re-matching on change | Changing a bill, PO, receipt or a line link re-runs matching automatically | FAQ above | Whether prior approvals are invalidated: not found | Documented |
| Duplicate detection | Header checks flag a repeated invoice number for the same payee | https://help.tipalti.com/hc/en-us/articles/37515951448343-What-s-new-with-invoice-reviews | Seen at snippet level | Snippet |
| Partial receipts | "Partially billed" POs stay eligible; receipt statuses exist | https://help.tipalti.com/hc/en-us/articles/30607323076375-Bill-statuses | ERP-dependent; no public example of a pending amount | Snippet |
| Approval and segregation of duties | Role-based permissions and routed approvals | https://tipalti.com/product/platform/financial-controls/ | | Marketing only |
| Audit trail | Built-in audit trails | same | | Marketing only |
| AI | A PO-matching agent and other agents; reviewers see field-level reasoning | https://tipalti.com/en-eu/accounts-payable-software/finance-ai/ | Availability varies by product, region, configuration and rollout phase | Marketing only |

## 3. Observed overlap with LEDGER

Stated plainly: most of what LEDGER does is already described by one or both vendors.

| LEDGER feature | BlackLine | Tipalti |
|---|---|---|
| File import of bank lines, invoices, POs, receipts | Yes | Yes for invoices, POs, receipts (bank-to-ledger is not its PO scope) |
| Exact identifiers, then bounded many-to-many | Yes (sequential pass rules) | Partly |
| Duplicate invoice detection by supplier and number | Not found | Yes; whether a flagged duplicate is blocked from payment is unconfirmed |
| Partial receipts / three-way | Not found | Yes for three-way; partial receipts partly documented |
| Preparer/approver separation | Yes | Yes |
| Audit trail | Yes | Yes |
| AI explanation of exceptions | Yes | Yes |
| Preview of a tolerance change before posting | Partly (suggested matches, sandbox) | Not found |
| Two policies compared on the same data | Not found | Not found |
| Reverse a whole run and keep its history | Not found | Partly (single link/unlink) |
| Replay a reversed run with identical balances | Not found | Not found |
| Approval invalidated when inputs change | Not found | Partly (re-matching; approval effect not found) |

LEDGER therefore makes **no** claim on matching breadth, tolerances, exception queues, duplicate detection, three-way matching,
segregation of duties, audit trail or AI explanations.

## 4. Proposed differentiators (hypotheses, not validated)

Each is a positioning candidate that needs a hands-on comparison before it is said to anyone outside the team.

1. **Policy rehearsal diff.** Policy A and policy B on one frozen ledger; list every item B newly accepts; nothing posted.
2. **Whole-batch reversal with history kept.** One action reverses every match in a simulated batch; the original entries stay queryable.
3. **Deterministic replay.** Replaying a reversed batch gives the same balance hash.
4. **Hash-bound approvals.** An approval covers one exact set of inputs and expires.

The only wording the evidence supports is of the form: "not found in the BlackLine or Tipalti public material reviewed on
21 December 2026". Never "unique", never "only".

## 5. Reproducible comparison tests

Protocol: identical fixtures and tolerance settings in each tool, in a vendor sandbox or trial, recorded with timestamps and the product version shown.

| Test | Fixture | Pass condition | LEDGER result | Vendors |
|---|---|---|---|---|
| T1 one-to-many | Payment 1,000.00; invoices 600.00 and 400.00 | One 1:2 match | Pass (`test_ledger_01_*`) | Not run |
| T2 duplicate quarantine | Same supplier and number twice, one payment | Second invoice flagged and cannot absorb the payment | Pass (`test_ledger_01_*`, `test_quarantined_and_unquarantined_*`) | Not run |
| T3 partial receipt | PO 10 at 20.00, receipt 8 | 40.00 shown as unreceived | Pass (`test_ledger_01_*`) | Not run |
| T4 tolerance rehearsal | Near-misses in amount and date | Items B newly accepts are listed before posting | Pass on the month-end sample (`test_slider_previews_without_posting_*`) | Not run |
| T5 batch reversal and replay | After posting | History kept; equal balances after replay | Pass (`test_ledger_02_*`) | Not run |
| T6 approval invalidation | Approve, then change an input | Approval withdrawn automatically | Pass (`test_approval_goes_stale_*`) | Not run |

## 6. Benchmark results against competitors

**None.** No hands-on competitor test has been performed. The only measurements in this repository compare LEDGER with its own
exact-reference baseline on synthetic data (`docs/BENCHMARK.md`); they say nothing about either vendor.

## 7. Could not be accessed or verified

- The Tipalti `marketing.tipalti.com` URL cited in the specification.
- BlackLine Transaction Matching documentation, release notes and community (customer login).
- BlackLine behaviour for unmatching, run reversal and history retention.
- BlackLine in-product rule preview or simulation (only a sandbox mention was found).
- BlackLine Verity Match general-availability status.
- Tipalti "Matching policies" and related help articles (did not load).
- Whether Tipalti invalidates approvals when a bill, PO or receipt changes.
- Tipalti partial-receipt pending-amount behaviour beyond status snippets.

Third-party articles were read for context only and are not used to establish any capability above.
