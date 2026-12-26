# Buyer pilot plan

A short plan for one finance team. The thresholds below are **targets to agree before the pilot starts**. None of them is an observed result.

## Question
Does rehearsing the close with two tolerance policies let a controller clear the exception queue with fewer reviewer touches, without a single
wrong match reaching the approved batch?

## Setup (one week)
- One closed month, exported as files: bank statement CSV, invoices (PDF or CSV), PO lines, receipts. Data stays on the buyer's machine.
- Offline mode only. No model provider.
- Two people: one preparer, one approver.
- Ground truth: the matches the team actually booked that month.

## Measures, each with numerator, denominator and unit
| Measure | Definition | Compared with |
|---|---|---|
| False match rate in the approved batch | wrong allocations / allocations in the approved batch | the team's booked matches |
| Reviewer touches | records a person had to open | the count for the team's current process, logged the same week |
| Amount left unexplained | unmatched payment value / total payment value | exact-reference matching on the same files |
| Duplicate recall | duplicates quarantined / duplicates the team knows about | |
| Time to a signed-off batch | minutes from import to approval | current process |

## Success threshold (to be agreed and written down before day 1)
Proposed starting point for discussion: zero wrong allocations in the approved batch, and at least a 20 percent reduction in reviewer touches.
If the buyer prefers different numbers, use theirs. Record them here before looking at any pilot data.

## Known risk going in
On synthetic data, matches made on supplier and amount alone were wrong about one time in five (`docs/BENCHMARK.md`). For the pilot, treat every
group marked "Amount only" as needing a person's confirmation.

## Stop conditions
Any allocation to a quarantined invoice; any posted balance that differs after replay; any cross-workspace read. Each ends the pilot until fixed.

## Decision at the end
Report all five measures with counts, including the ones that went the wrong way. Decide go, change, or stop.
