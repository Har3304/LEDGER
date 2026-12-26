"""Demo workspaces and synthetic input files. Inputs only: every outcome is computed by the normal services.

Demo data never touches a standard workspace: seeding refuses any workspace whose kind is not 'demo'.
"""
from __future__ import annotations

import io

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import ingest
from . import models as m
from .security import issue_token
from .state import DEFAULT_POLICIES
from .util import new_id, now

PERSONAS = {"preparer": ("Asha Rao", "preparer"), "approver": ("Ravi Menon", "approver"),
            "viewer": ("Meera Shah", "viewer"), "admin": ("Dev Kapoor", "admin")}


def invoice_pdf(supplier: str, number: str, lines: list[tuple[str, str, str, str]], total: str, *, date: str = "2026-11-03",
                due: str = "2026-12-03", currency: str = "INR", tax: str = "0.00", po: str | None = None, note: str = "",
                credit: bool = False) -> bytes:
    """A plain text-layer invoice. lines = [(description, qty, unit_price, amount)]."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1)
    y = 800
    c.setFont("Helvetica-Bold", 16)
    c.drawString(50, y, "CREDIT NOTE" if credit else "TAX INVOICE")
    c.setFont("Helvetica", 11)
    head = [f"Supplier: {supplier}", f"{'Credit Note' if credit else 'Invoice'} No: {number}", f"Date: {date}", f"Due Date: {due}", f"Currency: {currency}"]
    if po:
        head.append(f"PO Number: {po}")
    if note:
        head.append(note)
    for h in head:
        y -= 20
        c.drawString(50, y, h)
    y -= 30
    c.drawString(50, y, "Line  Description  Qty  Unit price  Amount")
    for n, (desc, qty, unit, amt) in enumerate(lines, start=1):
        y -= 18
        c.drawString(50, y, f"{n} {desc} {qty} {unit} {amt}")
    y -= 26
    c.drawString(50, y, f"Tax {tax}")
    y -= 18
    c.drawString(50, y, f"Total {total}")
    c.showPage()
    c.save()
    return buf.getvalue()


def dataset(name: str) -> list[tuple[str, str, bytes]]:
    """(kind, filename, bytes). 'acceptance' mirrors the specification's acceptance inputs; 'month_end' adds near-misses."""
    bank = ["line_id,posting_date,amount,currency,counterparty,reference,account",
            "BL-0001,2026-11-28,1000.00,INR,Supplier A Pvt Ltd,Payment INV 101 and 102,004512349876"]
    files: list[tuple[str, str, bytes]] = [
        ("invoice_pdf", "invoice_A_101.pdf", invoice_pdf("Supplier A Pvt Ltd", "101", [("Design retainer", "1", "600.00", "600.00")], "600.00", date="2026-11-03")),
        ("invoice_pdf", "invoice_A_102.pdf", invoice_pdf("Supplier A Pvt Ltd", "102", [("Print run", "1", "400.00", "400.00")], "400.00", date="2026-11-10")),
        ("invoice_pdf", "invoice_A_102_copy.pdf", invoice_pdf("Supplier A Pvt Ltd", "102", [("Print run", "1", "400.00", "400.00")], "400.00", date="2026-11-10", note="Resent copy")),
    ]
    po = ["po_number,line_no,supplier,sku,qty,unit_price,currency", "77,1,Supplier B Traders,Packing crate,10,20.00,INR"]
    rc = ["receipt_ref,po_number,line_no,qty,received_date", "GRN-0001,77,1,8,2026-11-20"]
    if name == "month_end":
        bank += ["BL-0002,2026-11-29,2498.00,INR,Supplier C Logistics,INV C-220 freight,004512349876",
                 "BL-0003,2026-11-27,750.00,INR,Supplier D Works,Advance for D-9,004512349876",
                 "BL-0004,2026-11-30,1200.00,INR,Supplier E Foods,November settlement,004512349876",
                 "BL-0005,2026-11-30,300.00,INR,Supplier F Media,Misc,004512349876",
                 "BL-0006,2026-11-30,500.00,INR,Supplier G Tools,Tools,004512349876"]
        inv = ["supplier,number,date,due_date,currency,total,tax,po_number,kind",
               "Supplier C Logistics,C-220,2026-11-12,2026-12-12,INR,2500.00,0,,invoice",
               "Supplier D Works,D-9,2026-11-29,2026-12-29,INR,750.00,0,,invoice",
               "Supplier E Foods,E-1,2026-11-05,2026-12-05,INR,700.00,0,,invoice",
               "Supplier E Foods,E-2,2026-11-06,2026-12-06,INR,500.00,0,,invoice",
               "Supplier E Foods,E-3,2026-11-07,2026-12-18,INR,900.00,0,,invoice",
               "Supplier G Tools,G-1,2026-11-08,2026-12-08,INR,500.00,0,,invoice",
               "Supplier G Tools,G-2,2026-11-09,2026-12-09,INR,500.00,0,,invoice"]
        files.append(("invoice_csv", "invoices_november.csv", "\n".join(inv).encode()))
    elif name != "acceptance":
        raise ValueError("unknown dataset")
    return [("bank_csv", "bank_november.csv", "\n".join(bank).encode()), *files,
            ("po_csv", "purchase_orders.csv", "\n".join(po).encode()), ("receipt_csv", "receipts.csv", "\n".join(rc).encode())]


def seed(db: Session, ws: m.Workspace, user_id: str, name: str = "acceptance") -> None:
    if ws.kind != "demo":
        raise PermissionError("sample records may only be loaded into a demo workspace")
    for kind, filename, data in dataset(name):
        batch = ingest.create_import(db, ws, user_id, kind, filename, data)
        ingest.commit_import(db, ws, user_id, batch)
    ws.policy = {**(ws.policy or {}), "dataset": name}


def create_demo(db: Session, persona: str, presenter: bool, name: str = "acceptance") -> tuple[str, m.Workspace]:
    ws = m.Workspace(id=new_id(), name="Demo workspace (synthetic)", kind="demo", mode="offline", base_currency="INR",
                     policy={"policies": DEFAULT_POLICIES, "automation_allowlist": ["run_rehearsal"]}, theme={}, llm_data_authorized=True, created_at=now())
    db.add(ws)
    users = {}
    for key, (full, role) in PERSONAS.items():
        u = m.User(id=new_id(), email=f"{key}+{ws.id[:10]}@demo.invalid", name=full, pw_hash=None)
        db.add(u)
        db.flush()
        db.add(m.Membership(user_id=u.id, workspace_id=ws.id, role=role))
        users[key] = u
    db.flush()
    seed(db, ws, users["preparer"].id, name)
    return issue_token(db, users[persona].id, ws.id, presenter), ws


def reset_demo(db: Session, ws: m.Workspace, user_id: str, name: str) -> None:
    """One-click reset: removes every record of this demo workspace (and only this one), then re-imports the inputs."""
    if ws.kind != "demo":
        raise PermissionError("only a demo workspace can be reset")
    preparer = db.scalars(select(m.User).join(m.Membership, m.Membership.user_id == m.User.id)
                          .where(m.Membership.workspace_id == ws.id, m.Membership.role == "preparer")).first()
    for model in (m.Journal, m.BatchEvent, m.Approval, m.Batch, m.RunEvent, m.Trace, m.Run, m.Decision, m.Audit, m.Idem, m.FxRate,
                  m.Receipt, m.POLine, m.Invoice, m.BankLine, m.ImportRow, m.ImportBatch, m.Document):
        db.execute(delete(model).where(model.workspace_id == ws.id))
    db.flush()
    ws.mode = "offline"
    seed(db, ws, preparer.id if preparer else user_id, name)
