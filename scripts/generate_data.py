#!/usr/bin/env python3
"""Synthetic data generator. Writes importable files (bank CSV, invoice CSV + a few invoice PDFs, PO and receipt CSVs).

    python scripts/generate_data.py --seed 42 --payments 60 --out ./sample-data

Everything is invented. Use the files with the Import screen of a workspace you create yourself.
"""
import argparse
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from ledger import bench  # noqa: E402
from ledger.demo import invoice_pdf  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--seed", type=int, default=42)
ap.add_argument("--payments", type=int, default=60)
ap.add_argument("--out", default="./sample-data")
a = ap.parse_args()
snap, _ = bench.generate(a.seed, a.payments)
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)
amt = lambda m: str(Decimal(m).scaleb(-2))  # noqa: E731
sup = {i.supplier for i in snap.invoices}
(out / "bank.csv").write_text("line_id,posting_date,amount,currency,counterparty,reference\n" + "\n".join(
    f"{b.id},{b.date},{amt(b.amount)},INR,{b.party.title()},{b.reference}" for b in snap.bank))
(out / "invoices.csv").write_text("supplier,number,date,due_date,currency,total,tax,po_number,kind\n" + "\n".join(
    f"{i.supplier.title()},{i.number},{i.date},,INR,{amt(i.amount)},0,,invoice" for i in snap.invoices))
(out / "purchase_orders.csv").write_text("po_number,line_no,supplier,sku,qty,unit_price,currency\n77,1,Supplier 00,Packing crate,10,20.00,INR\n78,1,Supplier 01,Label roll,4,125.50,INR\n")
(out / "receipts.csv").write_text("receipt_ref,po_number,line_no,qty,received_date\nGRN-1,77,1,8,2026-11-20\nGRN-2,78,1,4,2026-11-21\n")
for i in snap.invoices[:3]:
    (out / f"invoice_{i.number}.pdf").write_bytes(invoice_pdf(i.supplier.title(), i.number + "-PDF", [("Services", "1", amt(i.amount), amt(i.amount))], amt(i.amount), date=i.date or "2026-11-01"))
print(f"wrote {len(snap.bank)} bank lines, {len(snap.invoices)} invoices ({len(sup)} suppliers) and 3 invoice PDFs to {out}")
