"""Role-appropriate exports of a batch: JSON evidence pack, CSV (formula-safe) and a printable HTML brief."""
from __future__ import annotations

import csv
import html
import io

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .money import fmt
from .security import Ctx
from .util import csv_safe, now


def batch_pack(db: Session, ctx: Ctx, b: m.Batch) -> dict:
    bank_ids = {x for g in b.plan["groups"] for x in g["bank_ids"]}
    inv_ids = {x for g in b.plan["groups"] for x in g["invoice_ids"]}
    bank = {x.id: x for x in db.scalars(select(m.BankLine).where(m.BankLine.workspace_id == ctx.ws.id, m.BankLine.id.in_(bank_ids)))}
    inv = {x.id: x for x in db.scalars(select(m.Invoice).where(m.Invoice.workspace_id == ctx.ws.id, m.Invoice.id.in_(inv_ids)))}
    users = {u.id: u.name for u in db.scalars(select(m.User).join(m.Membership, m.Membership.user_id == m.User.id).where(m.Membership.workspace_id == ctx.ws.id))}
    rows = []
    for g in b.plan["groups"]:
        for a in g["allocations"]:
            bl, iv = bank[a["bank_id"]], inv[a["invoice_id"]]
            rows.append({"group": g["key"], "rule": g["rule"], "bank_line": bl.line_ref, "posting_date": bl.posting_date,
                         "counterparty": ctx.party(bl.counterparty), "bank_reference": ctx.text(bl.reference),
                         "invoice_number": iv.number, "invoice_date": iv.issue_date, "currency": g["currency"],
                         "allocated_minor": a["amount_minor"], "allocated": fmt(a["amount_minor"], g["currency"]),
                         "group_residual_minor": g["residual_minor"], "days_early": g["days_early"],
                         "evidence": [f"bank_line:{bl.id}", f"invoice:{iv.id}"] + ([f"document:{iv.document_id}"] if iv.document_id else [])})
    events = [{"type": e.type, "actor": users.get(e.actor, e.actor), "ts": e.ts, "payload": e.payload}
              for e in db.scalars(select(m.BatchEvent).where(m.BatchEvent.batch_id == b.id).order_by(m.BatchEvent.id))]
    pack = {
        "export": {"generated_at": now(), "workspace": ctx.ws.name, "workspace_kind": ctx.ws.kind, "role": ctx.role,
                   "redacted": ctx.presenter, "simulated": True, "note": "Simulated batch. No bank, ERP or payment system was written to."},
        "batch": {"id": b.id, "status": b.status, "policy": b.policy, "input_hash": b.input_hash, "balance_hash": b.balance_hash,
                  "prepared_by": users.get(b.prepared_by), "replay_of": b.replay_of, "created_at": b.created_at},
        "summary": b.plan["summary"], "allocations": rows,
        "exceptions": [{k: e[k] for k in ("type", "severity", "subject_type", "subject_id", "amount_minor", "currency")} for e in b.plan["exceptions"]],
        "three_way": b.plan["three_way"], "history": events,
    }
    if ctx.can("approve") or ctx.can("prepare"):
        ap = db.get(m.Approval, b.approval_id) if b.approval_id else None
        pack["approval"] = None if ap is None else {"reviewer": users.get(ap.reviewer_id), "action": ap.action, "input_hash": ap.input_hash,
                                                    "expires_at": ap.expires_at, "status": ap.status, "findings": ap.findings}
    return pack


def batch_csv(pack: dict) -> str:
    out = io.StringIO()
    cols = ["group", "rule", "bank_line", "posting_date", "counterparty", "bank_reference", "invoice_number", "invoice_date",
            "currency", "allocated_minor", "group_residual_minor", "days_early"]
    w = csv.writer(out, lineterminator="\n")
    w.writerow(cols)
    for r in pack["allocations"]:
        w.writerow([csv_safe(r[c]) for c in cols])
    return out.getvalue()


def batch_html(pack: dict) -> str:
    e = html.escape
    b = pack["batch"]
    rows = "".join(f"<tr><td>{e(str(r['bank_line']))}</td><td>{e(str(r['counterparty']))}</td><td>{e(str(r['invoice_number']))}</td>"
                   f"<td class=n>{e(r['allocated'])}</td><td>{e(r['rule'])}</td></tr>" for r in pack["allocations"])
    sums = "".join(f"<li><b>{e(c)}</b>: payments {e(fmt(s['payments_minor'], c))}, allocated {e(fmt(s['allocated_minor'], c))}, "
                   f"unallocated {e(fmt(s['unallocated_minor'], c))}, accepted discrepancy {e(fmt(s['accepted_discrepancy_minor'], c))}, "
                   f"quarantined {s['quarantined_count']}, pending receipt {e(fmt(s['pending_receipt_minor'], c))}</li>" for c, s in pack["summary"].items())
    hist = "".join(f"<li>{e(h['ts'])} · {e(h['type'])} · {e(str(h['actor']))}</li>" for h in pack["history"])
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>LEDGER batch {e(b['id'][:8])}</title>
<style>body{{font:14px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#19273a}}table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #ccd;padding:.4rem .6rem;text-align:left}}.n{{font-variant-numeric:tabular-nums;text-align:right;font-family:ui-monospace,monospace}}
.tag{{border:1px solid #2949b5;color:#2949b5;padding:.1rem .5rem;border-radius:1rem;font-size:12px}}</style>
<h1>Close rehearsal brief</h1><p><span class=tag>Simulated · no external posting</span> Policy: {e(str(b['policy'].get('label')))} · status {e(b['status'])} ·
prepared by {e(str(b['prepared_by']))} · generated {e(pack['export']['generated_at'])}</p>
<h2>Position</h2><ul>{sums}</ul><h2>Allocations</h2><table><tr><th>Bank line</th><th>Counterparty</th><th>Invoice</th><th>Allocated</th><th>Rule</th></tr>{rows}</table>
<h2>History</h2><ol>{hist}</ol><p>Input hash {e(b['input_hash'])}<br>Balance hash {e(str(b['balance_hash']))}</p></html>"""
