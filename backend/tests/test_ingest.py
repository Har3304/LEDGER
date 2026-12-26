"""Ingestion: preview, confidence flags, rejected-row reasons, corrections, duplicates, limits, reversible reprocessing."""
from __future__ import annotations

from conftest import BANK_H, INV_H, PO_H, RC_H, H, csv_bytes, ok, upload

from ledger.demo import invoice_pdf


def test_preview_flags_rejects_and_correction(client, ws):
    data = csv_bytes(BANK_H, "BL-1,03/04/2026,100.00,,Acme Ltd,INV 7,1234567890123", "BL-2,2026-11-01,12.345,INR,Acme Ltd,x,", "BL-3,2026-11-01,,INR,Acme,x,",
                     "BL-4,31/31/2026,5,INR,Acme,x,")
    p = upload(client, ws["preparer"], "bank_csv", "b.csv", data, commit=False)
    rows = p["rows"]
    assert p["status"] == "preview" and p["stats"] == {"rows": 4, "accepted": 1, "rejected": 3, "flagged": 1, "corrected": 0}
    assert set(rows[0]["flags"]) == {"currency_defaulted", "ambiguous_posting_date"} and rows[0]["confidence"] == 0.7
    assert rows[0]["parsed"]["account_masked"] == "••••0123" and "1234567890123" not in str(rows[0]), "account numbers are masked at ingestion"
    assert "finer than INR minor units" in rows[1]["reason"] and rows[2]["reason"] == "missing amount" and "unparsable posting_date" in rows[3]["reason"]
    assert ok(client.get("/api/ledger", headers=H(ws["viewer"])))["bank_lines"] == [], "nothing reaches the ledger before commit"
    fixed = ok(client.patch(f"/api/imports/{p['id']}/rows/{rows[1]['id']}", headers=H(ws["preparer"]), json={"fields": {"amount": "12.35"}}))
    r1 = fixed["rows"][1]
    assert r1["status"] == "accepted" and r1["parsed"]["amount_minor"] == 1235 and r1["fact_kind"] == "human_decision" and "human_corrected" in r1["flags"]
    done = ok(client.post(f"/api/imports/{p['id']}/commit", headers=H(ws["preparer"])))
    assert done["created"] == 2 and done["rejected"] == 2
    assert client.patch(f"/api/imports/{p['id']}/rows/{rows[2]['id']}", headers=H(ws["preparer"]), json={"fields": {"amount": "1"}}).status_code == 409


def test_duplicate_bank_lines_are_rejected_within_and_across_files(client, ws):
    line = "BL-1,2026-11-01,100.00,INR,Acme,INV 7,"
    first = upload(client, ws["preparer"], "bank_csv", "b.csv", csv_bytes(BANK_H, line, line))
    assert first["created"] == 1 and first["rejected"] == 1
    again = upload(client, ws["preparer"], "bank_csv", "b2.csv", csv_bytes(BANK_H, line, "BL-9,2026-11-02,5.00,INR,Acme,x,"))
    assert again["created"] == 1 and again["rejected"] == 1
    assert len(ok(client.get("/api/ledger", headers=H(ws["viewer"])))["bank_lines"]) == 2


def test_invoice_pdf_extraction_confidence_totals_and_image(client, ws):
    good = invoice_pdf("Globex Pvt Ltd", "INV-0042", [("Widgets", "3", "100.00", "300.00"), ("Freight", "1", "50.00", "50.00")], "413.00", tax="63.00", po="PO-9")
    p = upload(client, ws["preparer"], "invoice_pdf", "g.pdf", good, commit=False)
    row = p["rows"][0]
    assert row["status"] == "accepted" and row["fact_kind"] == "suggestion" and row["flags"] == []
    pr = row["parsed"]
    assert (pr["supplier"], pr["number"], pr["total_minor"], pr["tax_minor"], pr["po_number"], pr["currency"]) == ("Globex Pvt Ltd", "INV-0042", 41300, 6300, "PO-9", "INR")
    assert [ln["amount_minor"] for ln in pr["lines"]] == [30000, 5000] and pr["lines"][0]["line_id"] == "1"
    assert pr["field_confidence"]["total"] == 0.9 and row["confidence"] == 0.9
    ok(client.post(f"/api/imports/{p['id']}/commit", headers=H(ws["preparer"])))
    inv = ok(client.get("/api/ledger", headers=H(ws["viewer"])))["invoices"][0]
    img = client.get(f"/api/documents/{inv['document_id']}/page.png", headers=H(ws["viewer"]))
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG"
    orig = client.get(f"/api/documents/{inv['document_id']}/original", headers=H(ws["preparer"]))
    assert orig.content == good, "the original is preserved byte for byte"
    assert client.get(f"/api/documents/{inv['document_id']}/original", headers=H(ws["viewer"])).status_code == 403

    bad = invoice_pdf("Globex Pvt Ltd", "INV-0043", [("Widgets", "3", "100.00", "300.00")], "999.00")
    row = upload(client, ws["preparer"], "invoice_pdf", "bad.pdf", bad, commit=False)["rows"][0]
    assert "total_mismatch" in row["flags"] and row["confidence"] < 0.9


def test_missing_dependency_scanned_pdf_is_refused_honestly(client, ws):
    import io

    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.rect(50, 50, 200, 200, fill=1)  # a picture, no text layer
    c.save()
    row = upload(client, ws["preparer"], "invoice_pdf", "scan.pdf", buf.getvalue(), commit=False)["rows"][0]
    assert row["status"] == "rejected" and "OCR is not installed" in row["reason"]
    assert ok(client.get("/api/meta"))["ocr"]["available"] is False


def test_adversarial_files_and_limits(client, ws, monkeypatch):
    t = ws["preparer"]
    for name, data, code in [("x.pdf", b"MZ\x90\x00 not a pdf", "not_pdf"), ("x.pdf", b"%PDF-1.4 garbage \x00\x01", "pdf_unreadable")]:
        r = client.post("/api/imports", headers=H(t), data={"kind": "invoice_pdf"}, files={"file": (name, data)})
        assert r.status_code == 422 and r.json()["error"]["code"] == code
    for data, code in [(b"\xff\xfe\x00bad", "encoding"), (b"a,b\n", "header"), (BANK_H.encode(), "empty"), (b"", "empty")]:
        r = client.post("/api/imports", headers=H(t), data={"kind": "bank_csv"}, files={"file": ("b.csv", data)})
        assert r.status_code == 422 and r.json()["error"]["code"] == code, (data, r.text)
    assert client.post("/api/imports", headers=H(t), data={"kind": "shell"}, files={"file": ("b.csv", b"a")}).status_code == 422
    big = client.post("/api/imports", headers=H(t), data={"kind": "bank_csv"}, files={"file": ("b.csv", b"x" * 2_000_001)})
    assert big.status_code == 413
    long_cell = csv_bytes(BANK_H, f"BL-1,2026-11-01,1.00,INR,{'A' * 600},x,")
    assert upload(client, t, "bank_csv", "b.csv", long_cell, commit=False)["rows"][0]["reason"] == "cell exceeds length limit"
    from ledger.config import get_settings
    monkeypatch.setattr(get_settings(), "max_rows", 3)
    many = csv_bytes(BANK_H, *[f"BL-{i},2026-11-01,1.00,INR,A,x," for i in range(5)])
    assert client.post("/api/imports", headers=H(t), data={"kind": "bank_csv"}, files={"file": ("b.csv", many)}).status_code == 413
    # formula and script payloads are stored as inert text and neutralised on export (see test_security)
    evil = csv_bytes(BANK_H, 'BL-1,2026-11-01,10.00,INR,"=HYPERLINK(""http://x"",""pay"")",<script>alert(1)</script>,')
    assert upload(client, t, "bank_csv", "evil.csv", evil)["created"] == 1


def test_duplicate_invoice_handling_and_human_release(client, ws):
    t = ws["preparer"]
    upload(client, t, "invoice_csv", "a.csv", csv_bytes(INV_H, "Acme Ltd,INV-0007,2026-11-01,,INR,400.00,0,,invoice"))
    dup = upload(client, t, "invoice_csv", "b.csv", csv_bytes(INV_H, "ACME LIMITED,inv 7,2026-11-01,,INR,400.00,0,,invoice", "Acme Ltd,INV-7,2026-11-02,,INR,450.00,0,,invoice"))
    assert len(dup["quarantined"]) == 2, "normalised supplier and number catch reformatted duplicates"
    invs = ok(client.get("/api/ledger", headers=H(t)))["invoices"]
    assert [i["dup_reason"] for i in invs] == [None, "same_supplier_number_amount", "same_supplier_number_conflicting_amount"]
    assert client.post("/api/actions/apply", headers=H(ws["viewer"]), json={"action": "release_quarantine", "params": {"invoice_id": invs[2]["id"], "note": "distinct"}}).status_code == 403
    assert client.post("/api/actions/apply", headers=H(t), json={"action": "release_quarantine", "params": {"invoice_id": invs[2]["id"], "note": ""}}).status_code == 422
    pv = ok(client.post("/api/actions/preview", headers=H(t), json={"action": "release_quarantine", "params": {"invoice_id": invs[2]["id"]}}))
    assert pv["writes"] == 0 and pv["changes"][0]["after"] == "open"
    res = ok(client.post("/api/actions/apply", headers=H(t), json={"action": "release_quarantine", "params": {"invoice_id": invs[2]["id"], "note": "Supplier reissued with a new amount"}}))
    assert res["status"] == "open" and res["fact_kind"] == "human_decision"
    hist = ok(client.get("/api/history", headers=H(t)))
    assert hist["decisions"][0]["action"] == "release_quarantine" and hist["decisions"][0]["actor"] == "Preparer"


def test_revert_and_reprocess_are_reversible_and_keep_the_original(client, ws):
    t = ws["preparer"]
    up = upload(client, t, "po_csv", "po.csv", csv_bytes(PO_H, "77,1,S,crate,10,20.00,INR"))
    upload(client, t, "receipt_csv", "rc.csv", csv_bytes(RC_H, "G1,77,1,8,2026-11-20"))
    assert ok(client.get("/api/ledger", headers=H(t)))["balances"]["INR"]["pending_receipt_minor"] == 4000
    ok(client.post(f"/api/imports/{up['id']}/revert", headers=H(t)))
    assert ok(client.get("/api/ledger", headers=H(t)))["three_way"][0]["status"] == "receipt_without_po"
    assert client.post(f"/api/imports/{up['id']}/revert", headers=H(t)).status_code == 409
    again = ok(client.post(f"/api/imports/{up['id']}/reprocess", headers=H(t)))
    assert again["status"] == "preview" and again["reprocess_of"] == up["id"] and again["document"]["sha256"] == up["document"]["sha256"]
    ok(client.post(f"/api/imports/{again['id']}/commit", headers=H(t)))
    assert ok(client.get("/api/ledger", headers=H(t)))["balances"]["INR"]["pending_receipt_minor"] == 4000
    kinds = [i["status"] for i in ok(client.get("/api/imports", headers=H(t)))["imports"]]
    assert sorted(kinds) == ["committed", "committed", "reverted"], "the reverted import stays in history"


def test_imports_in_use_by_a_posted_batch_cannot_be_reverted(client, ws):
    from conftest import post_batch, rehearse
    t = ws["preparer"]
    b = upload(client, t, "bank_csv", "b.csv", csv_bytes(BANK_H, "BL-1,2026-11-28,100.00,INR,Acme,INV 7,"))
    upload(client, t, "invoice_csv", "a.csv", csv_bytes(INV_H, "Acme,7,2026-11-01,,INR,100.00,0,,invoice"))
    post_batch(client, ws, rehearse(client, t)["id"])
    r = client.post(f"/api/imports/{b['id']}/revert", headers=H(t))
    assert r.status_code == 409 and r.json()["error"]["code"] == "in_use"
