"""Reads the relational state into engine snapshots and derives balances. Read-only."""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .engine import BankItem, InvItem, PoItem, Policy, RcptItem, Snapshot, three_way
from .util import hash_obj, number_key, party_key

DEFAULT_POLICIES = {
    "a": {"key": "a", "label": "Policy A · exact amounts", "amount_abs_minor": 0, "amount_bp": 0, "date_window_days": 0},
    "b": {"key": "b", "label": "Policy B · small differences", "amount_abs_minor": 500, "amount_bp": 0, "date_window_days": 3},
}
AUTOMATION_ALLOWLIST = ["run_rehearsal", "create_draft"]  # reversible, internal-only steps


def policy_from(d: dict) -> Policy:
    fields = {"key", "label", "amount_abs_minor", "amount_bp", "date_window_days", "max_group", "max_bank_group", "max_candidates", "exact_only", "allow_partial_payment"}
    p = Policy(**{k: v for k, v in d.items() if k in fields})
    if not (0 <= p.amount_abs_minor <= 10_000_000 and 0 <= p.amount_bp <= 1000 and 0 <= p.date_window_days <= 60
            and 1 <= p.max_group <= 8 and 1 <= p.max_bank_group <= 3 and 1 <= p.max_candidates <= 20):
        raise ValueError("policy value out of bounds")
    return p


def journal_totals(db: Session, ws_id: str) -> tuple[dict[str, int], dict[str, int], list[m.Journal]]:
    """(bank_line_id -> consumed minor, invoice_id -> settled minor in invoice currency, active rows)."""
    rows = list(db.scalars(select(m.Journal).where(m.Journal.workspace_id == ws_id).order_by(m.Journal.id)))
    bank: dict[str, int] = {}
    inv: dict[str, int] = {}
    net: dict[tuple, list] = {}
    for r in rows:
        bank[r.bank_line_id] = bank.get(r.bank_line_id, 0) + r.sign * r.amount_minor
        if r.invoice_id:
            inv[r.invoice_id] = inv.get(r.invoice_id, 0) + r.sign * (r.invoice_amount_minor or 0)
        k = (r.batch_id, r.group_key, r.bank_line_id, r.invoice_id, r.amount_minor)
        net.setdefault(k, [0, r])[0] += r.sign
    active = [row for cnt, row in net.values() if cnt > 0]
    used_bank: dict[str, int] = {}
    for r in active:
        used_bank[r.bank_line_id] = used_bank.get(r.bank_line_id, 0) + r.amount_minor
    return used_bank, {k: v for k, v in inv.items() if v}, active


def build_snapshot(db: Session, ws_id: str) -> Snapshot:
    used_bank, settled_inv, active = journal_totals(db, ws_id)
    consumed = {r.bank_line_id for r in active}
    snap = Snapshot()
    for b in db.scalars(select(m.BankLine).where(m.BankLine.workspace_id == ws_id, m.BankLine.valid_to.is_(None)).order_by(m.BankLine.seq)):
        if b.id not in consumed:
            snap.bank.append(BankItem(b.id, b.fingerprint, b.posting_date, b.currency, b.amount_minor, party_key(b.counterparty), b.reference))
    settled = set()
    for i in db.scalars(select(m.Invoice).where(m.Invoice.workspace_id == ws_id, m.Invoice.valid_to.is_(None)).order_by(m.Invoice.seq)):
        open_amt = i.total_minor - settled_inv.get(i.id, 0)
        sk, nk = party_key(i.supplier), number_key(i.number)
        if open_amt == 0 and i.status != "quarantined":
            settled.add((sk, nk))
        snap.invoices.append(InvItem(i.id, i.fingerprint, sk, nk, i.currency, open_amt, i.issue_date, i.due_date, i.status, i.dup_cleared, i.seq))
    snap.settled = frozenset(settled)
    for p in db.scalars(select(m.POLine).where(m.POLine.workspace_id == ws_id, m.POLine.valid_to.is_(None))):
        snap.po_lines.append(PoItem(p.id, p.po_number, p.line_no, party_key(p.supplier), p.sku, Decimal(p.qty), p.unit_price_minor, p.currency))
    for r in db.scalars(select(m.Receipt).where(m.Receipt.workspace_id == ws_id, m.Receipt.valid_to.is_(None))):
        snap.receipts.append(RcptItem(r.id, r.po_number, r.line_no, Decimal(r.qty), r.received_date))
    for f in db.scalars(select(m.FxRate).where(m.FxRate.workspace_id == ws_id, m.FxRate.valid_to.is_(None))):
        snap.fx[(f.base, f.quote, f.rate_date)] = Decimal(f.rate)
    return snap


def balances(db: Session, ws_id: str) -> dict:
    """Posted (simulated) position per currency plus a hash that is identical whenever the position is identical."""
    _, settled_inv, active = journal_totals(db, ws_id)
    bank = {b.id: b for b in db.scalars(select(m.BankLine).where(m.BankLine.workspace_id == ws_id, m.BankLine.valid_to.is_(None)))}
    invs = {i.id: i for i in db.scalars(select(m.Invoice).where(m.Invoice.workspace_id == ws_id, m.Invoice.valid_to.is_(None)))}
    cur: dict[str, dict] = {}

    def c(k: str) -> dict:
        return cur.setdefault(k, {"payments_minor": 0, "allocated_minor": 0, "unallocated_minor": 0, "accepted_discrepancy_minor": 0,
                                  "open_invoices_minor": 0, "quarantined_count": 0, "quarantined_minor": 0, "pending_receipt_minor": 0})
    for b in bank.values():
        if b.amount_minor > 0:
            c(b.currency)["payments_minor"] += b.amount_minor
    for r in active:
        if r.invoice_id:
            c(r.currency)["allocated_minor"] += r.amount_minor
        else:
            c(r.currency)["accepted_discrepancy_minor"] += abs(r.amount_minor)
    for i in invs.values():
        if i.status == "quarantined":
            c(i.currency)["quarantined_count"] += 1
            c(i.currency)["quarantined_minor"] += i.total_minor
        else:
            c(i.currency)["open_invoices_minor"] += i.total_minor - settled_inv.get(i.id, 0)
    snap = build_snapshot(db, ws_id)
    tw = three_way(snap)
    for row in tw:
        if row.get("currency"):
            c(row["currency"])["pending_receipt_minor"] += row["pending_minor"]
    for v in cur.values():
        v["unallocated_minor"] = v["payments_minor"] - v["allocated_minor"]
    h = hash_obj({
        "alloc": sorted([bank[r.bank_line_id].fingerprint if r.bank_line_id in bank else r.bank_line_id,
                         invs[r.invoice_id].fingerprint if r.invoice_id in invs else (r.invoice_id or ""), r.amount_minor] for r in active),
        "quarantined": sorted(i.fingerprint for i in invs.values() if i.status == "quarantined"),
        "pending": sorted([r["po_number"], r["line_no"], r["pending_minor"]] for r in tw),
        "cur": cur,
    })
    return {"by_currency": cur, "balance_hash": h, "three_way": tw, "fact_kind": "calculated"}
