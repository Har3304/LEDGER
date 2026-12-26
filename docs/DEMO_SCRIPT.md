# 90-second demo script

Start: `./scripts/demo.sh`, open http://127.0.0.1:8000. Everything shown is computed live from the synthetic sample files.

| Time | Do | Say |
|---|---|---|
| 0:00 | Click **Demo with a month-end sample** | "This is a synthetic month end: six payments, ten invoices, one purchase order." |
| 0:10 | Point at the three figures | "₹6,248 paid. Under exact matching, ₹4,048 of it is still unexplained." |
| 0:20 | Click **Policy B · tolerant** | "Policy B allows five rupees and three days. It accepts two more payments, and here they are: one is ₹2 short, one was paid two days before its invoice date." |
| 0:35 | Drag the amount slider to zero | "This is a preview. Nothing is posted. At zero tolerance the ₹2 item drops out again." |
| 0:45 | Click an allocation link | "Each line from payment to invoice is selectable. The invoice evidence is on the right. The copy of invoice 102 is quarantined and can never absorb a payment." |
| 0:55 | **Policy A** under "Draft a simulated batch", then **Submit for approval** | "I prepared it, so I cannot approve it." |
| 1:05 | **Acting as: Ravi · approver**, **Approve**, **Post simulated batch** | "The approval is tied to this exact data and expires in an hour." |
| 1:15 | **Reverse whole batch**, then **Replay batch** | "One click undoes the whole batch. The history stays. Replay gives the same balance hash." |
| 1:25 | **Printable brief** | "And this is what you take into the meeting." |

If asked "why is ₹40 pending when the payment balances?": open **Ask LEDGER** on Exception review. The answer is computed by rules from the
records, each sentence shows the evidence it was checked against, and no model is called in offline mode.

Do not say: that LEDGER posts to a bank (it cannot), that it beats any named product (never tested), or any percentage that is not in `docs/BENCHMARK.md`.
