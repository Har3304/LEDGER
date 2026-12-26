"""Ingestion: original file -> preview rows (proposal + confidence + flags) -> human corrections -> commit.

Imported content is untrusted. Originals are stored untouched; every transformation is a separate ImportRow.
The extractor role lives here: it only *proposes* fields. Nothing reaches the ledger tables before commit.
"""
from __future__ import annotations

import csv
import io
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import models as m
from .config import get_settings
from .engine import InvItem, duplicate_candidates
from .money import EXPONENT, MoneyError, to_minor
from .util import hash_obj, mask_account, new_id, now, number_key, parse_date, party_key, sha

PARSER_VERSION = "1.0"
KINDS = ("bank_csv", "invoice_pdf", "invoice_csv", "po_csv", "receipt_csv", "fx_csv")


class IngestError(Exception):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


ALIASES = {
    "bank_csv": {
        "line_ref": ["line_id", "line_ref", "id", "transaction_id", "txn_id"],
        "posting_date": ["posting_date", "date", "value_date", "txn_date"],
        "amount": ["amount", "debit", "paid"],
        "currency": ["currency", "ccy"],
        "counterparty": ["counterparty", "payee", "beneficiary", "name"],
        "reference": ["reference", "narration", "remarks", "memo", "details", "description"],
        "account": ["account", "account_number", "iban"],
    },
    "invoice_csv": {
        "supplier": ["supplier", "vendor"], "number": ["number", "invoice_number", "invoice_no"],
        "issue_date": ["issue_date", "date", "invoice_date"], "due_date": ["due_date", "due"],
        "currency": ["currency", "ccy"], "total": ["total", "amount"], "tax": ["tax", "gst", "vat"],
        "po_number": ["po_number", "po"], "kind": ["kind", "type"],
    },
    "po_csv": {
        "po_number": ["po_number", "po"], "line_no": ["line_no", "line", "line_id"], "supplier": ["supplier", "vendor"],
        "sku": ["sku", "item", "description"], "qty": ["qty", "quantity", "units"],
        "unit_price": ["unit_price", "rate", "price"], "currency": ["currency", "ccy"],
    },
    "receipt_csv": {
        "receipt_ref": ["receipt_ref", "grn", "receipt_id", "id"], "po_number": ["po_number", "po"],
        "line_no": ["line_no", "line", "line_id"], "qty": ["qty", "quantity", "received", "units"],
        "received_date": ["received_date", "date"],
    },
    "fx_csv": {"base": ["base", "from"], "quote": ["quote", "to"], "rate": ["rate"], "rate_date": ["rate_date", "date"]},
}


def _qty(text: str) -> Decimal:
    try:
        q = Decimal(str(text).strip().replace(",", ""))
    except (InvalidOperation, ValueError) as e:
        raise ValueError(f"unparsable quantity {text!r}") from e
    if not q.is_finite() or q < 0 or q > Decimal(10) ** 9:
        raise ValueError("quantity out of range")
    return q


def _ccy(fields: dict, base: str, flags: list[str]) -> str:
    c = (fields.get("currency") or "").strip().upper()
    if not c:
        flags.append("currency_defaulted")
        return base
    if c not in EXPONENT:
        raise ValueError(f"unsupported currency {c!r}")
    return c


def _date(fields: dict, key: str, flags: list[str], required: bool = False) -> str | None:
    raw = (fields.get(key) or "").strip()
    iso, amb = parse_date(raw)
    if raw and not iso:
        raise ValueError(f"unparsable {key} {raw!r}")
    if amb:
        flags.append(f"ambiguous_{key}")
    if not iso:
        if required:
            raise ValueError(f"missing {key}")
        flags.append(f"missing_{key}")
    return iso


def normalize(kind: str, f: dict, base_ccy: str) -> tuple[dict, list[str]]:
    """Validate one row of string fields. Raises ValueError with the rejection reason. Shared by parsers and corrections."""
    flags: list[str] = []
    if kind == "bank_csv":
        if not (f.get("amount") or "").strip():
            raise ValueError("missing amount")
        ccy = _ccy(f, base_ccy, flags)
        amount = to_minor(f["amount"], ccy)
        d = _date(f, "posting_date", flags)
        if not (f.get("counterparty") or "").strip():
            flags.append("missing_counterparty")
        p = {"line_ref": (f.get("line_ref") or "").strip(), "posting_date": d, "currency": ccy, "amount_minor": amount,
             "counterparty": (f.get("counterparty") or "").strip(), "reference": (f.get("reference") or "").strip(),
             "account_masked": mask_account(f.get("account"))}
        if not p["line_ref"]:
            flags.append("line_id_generated")
            p["line_ref"] = "gen-" + hash_obj([d, ccy, amount, p["counterparty"], p["reference"]])[:10]
        return p, flags
    if kind in ("invoice_csv", "invoice_pdf"):
        for req in ("supplier", "number", "total"):
            if not str(f.get(req) or "").strip():
                raise ValueError(f"missing {req}")
        ccy = _ccy(f, base_ccy, flags)
        kind_ = (f.get("kind") or "invoice").strip().lower()
        if kind_ not in ("invoice", "credit"):
            raise ValueError(f"unknown document kind {kind_!r}")
        total = to_minor(f["total"], ccy)
        if kind_ == "credit":
            total = -abs(total)
        elif total < 0:
            raise ValueError("negative total on an invoice; mark it as a credit")
        tax = to_minor(f["tax"], ccy) if str(f.get("tax") or "").strip() else 0
        lines = []
        for ln in f.get("lines") or []:
            lines.append({"line_id": str(ln["line_id"]), "description": str(ln["description"])[:200], "qty": str(_qty(ln["qty"])),
                          "unit_price_minor": to_minor(ln["unit_price"], ccy), "amount_minor": to_minor(ln["amount"], ccy)})
        if lines:
            if sum(x["amount_minor"] for x in lines) + tax != abs(total):
                flags.append("total_mismatch")
        elif kind == "invoice_pdf":
            flags.append("no_lines_found")
        return {"supplier": f["supplier"].strip(), "number": f["number"].strip(), "kind": kind_, "currency": ccy,
                "total_minor": total, "tax_minor": tax, "issue_date": _date(f, "issue_date", flags),
                "due_date": _date(f, "due_date", flags), "po_number": (f.get("po_number") or "").strip() or None,
                "lines": lines}, flags
    if kind == "po_csv":
        for req in ("po_number", "qty", "unit_price"):
            if not (f.get(req) or "").strip():
                raise ValueError(f"missing {req}")
        ccy = _ccy(f, base_ccy, flags)
        return {"po_number": f["po_number"].strip(), "line_no": (f.get("line_no") or "1").strip(),
                "supplier": (f.get("supplier") or "").strip(), "sku": (f.get("sku") or "").strip(),
                "qty": str(_qty(f["qty"])), "unit_price_minor": to_minor(f["unit_price"], ccy), "currency": ccy}, flags
    if kind == "receipt_csv":
        for req in ("po_number", "qty"):
            if not (f.get(req) or "").strip():
                raise ValueError(f"missing {req}")
        p = {"po_number": f["po_number"].strip(), "line_no": (f.get("line_no") or "1").strip(), "qty": str(_qty(f["qty"])),
             "received_date": _date(f, "received_date", flags), "receipt_ref": (f.get("receipt_ref") or "").strip()}
        if not p["receipt_ref"]:
            flags.append("receipt_ref_generated")
        return p, flags
    if kind == "fx_csv":
        base, quote = (f.get("base") or "").upper().strip(), (f.get("quote") or "").upper().strip()
        if base not in EXPONENT or quote not in EXPONENT or base == quote:
            raise ValueError("unsupported currency pair")
        rate = Decimal((f.get("rate") or "").strip() or "x") if re.fullmatch(r"\d+(\.\d+)?", (f.get("rate") or "").strip()) else None
        if rate is None or rate <= 0:
            raise ValueError("rate must be a positive decimal")
        return {"base": base, "quote": quote, "rate": str(rate), "rate_date": _date(f, "rate_date", flags, required=True)}, flags
    raise ValueError(f"unknown import kind {kind}")


def _row(kind: str, raw: dict, fields: dict, base: str, extra_flags: list[str] | None = None) -> dict:
    try:
        parsed, flags = normalize(kind, fields, base)
    except (ValueError, MoneyError) as e:
        return {"raw": raw, "parsed": {}, "confidence": 0.0, "flags": extra_flags or [], "status": "rejected", "reason": str(e)[:200]}
    flags = (extra_flags or []) + flags
    return {"raw": raw, "parsed": parsed, "confidence": round(max(0.3, 1.0 - 0.15 * len(flags)), 2), "flags": flags,
            "status": "accepted", "reason": None}


def parse_csv(kind: str, data: bytes, base: str) -> list[dict]:
    s = get_settings()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise IngestError("encoding", "file is not UTF-8 text") from e
    if "\x00" in text:
        raise IngestError("binary", "file contains NUL bytes; expected CSV text")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration as e:
        raise IngestError("empty", "file has no header row") from e
    norm = [re.sub(r"[^a-z0-9]+", "_", h.strip().lower()).strip("_") for h in header]
    colmap: dict[str, int] = {}
    for canon, names in ALIASES[kind].items():
        for n in names:
            if n in norm:
                colmap[canon] = norm.index(n)
                break
    if len(colmap) < 2:
        raise IngestError("header", f"no recognised {kind} columns in header: {', '.join(header)[:200]}")
    rows = []
    for n, cells in enumerate(reader, start=1):
        if n > s.max_rows:
            raise IngestError("too_many_rows", f"more than {s.max_rows} rows", 413)
        if not any(c.strip() for c in cells):
            continue
        raw = {norm[i] if i < len(norm) else f"col{i}": c[: s.max_cell_chars] for i, c in enumerate(cells)}
        if any(len(c) > s.max_cell_chars for c in cells):
            rows.append({"raw": raw, "parsed": {}, "confidence": 0.0, "flags": [], "status": "rejected", "reason": "cell exceeds length limit"})
            continue
        fields = {k: (cells[i] if i < len(cells) else "") for k, i in colmap.items()}
        if kind == "bank_csv" and "account" in colmap:
            raw[norm[colmap["account"]]] = mask_account(fields["account"])  # never persist full account numbers in rows
        rows.append(_row(kind, raw, fields, base))
    if not rows:
        raise IngestError("empty", "file has a header but no data rows")
    return rows


_LINE = re.compile(r"^\s*(\d{1,3})\s+(.+?)\s+(\d+(?:\.\d+)?)\s+(-?[\d,]+(?:\.\d+)?)\s+(-?[\d,]+(?:\.\d+)?)\s*$")
_AMT = r"\(?-?[\d,]+(?:\.\d+)?\)?"


def extract_invoice_fields(text: str) -> tuple[dict, dict]:
    """Regex extractor for text-layer invoices. Returns (fields, per-field confidence)."""
    f: dict = {"lines": []}
    conf: dict[str, float] = {}

    def grab(key: str, pattern: str, c: float = 0.95) -> None:
        mm = re.search(pattern, text, re.I | re.M)
        if mm and key not in f:
            f[key] = mm.group(1).strip()
            conf[key] = c

    grab("supplier", r"^\s*(?:Supplier|Vendor|From|Seller)\s*[:\-]\s*(.+)$")
    grab("number", r"(?:Invoice|Credit\s*Note)\s*(?:No\.?|Number|#)\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*)")
    grab("issue_date", r"^\s*(?:Invoice\s*|Issue\s*)?Date\s*[:\-]\s*([0-9A-Za-z /.\-]+?)\s*$")
    grab("due_date", r"^\s*Due(?:\s*Date)?\s*[:\-]\s*([0-9A-Za-z /.\-]+?)\s*$")
    grab("currency", r"Currency\s*[:\-]\s*([A-Za-z]{3})\b")
    grab("po_number", r"(?:PO|Purchase\s*Order)\s*(?:No\.?|Number|#)?\s*[:\-]\s*([A-Za-z0-9][A-Za-z0-9\-/]*)")
    grab("tax", rf"^\s*(?:Tax|GST|VAT|IGST)\b[^\n\d(\-]*({_AMT})\s*$", 0.9)
    grab("total", rf"^\s*(?:Grand\s+)?Total(?:\s+Due|\s+Amount)?\s*[:\-]?\s*(?:[A-Z]{{3}}|\u20b9|\$)?\s*({_AMT})\s*$", 0.9)
    if "currency" not in f and "\u20b9" in text:
        f["currency"], conf["currency"] = "INR", 0.7
    f["kind"] = "credit" if re.search(r"credit\s*note", text, re.I) else "invoice"
    for line in text.splitlines():
        mm = _LINE.match(line)
        if mm:
            f["lines"].append({"line_id": mm.group(1), "description": mm.group(2), "qty": mm.group(3),
                               "unit_price": mm.group(4), "amount": mm.group(5)})
    return f, conf


def parse_invoice_pdf(data: bytes, base: str) -> list[dict]:
    import pdfplumber

    if not data.startswith(b"%PDF"):
        raise IngestError("not_pdf", "file does not start with a PDF header")
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > get_settings().max_pdf_pages:
                raise IngestError("too_many_pages", f"PDF has more than {get_settings().max_pdf_pages} pages", 413)
            text = "\n".join((pg.extract_text() or "") for pg in pdf.pages)
            pages = len(pdf.pages)
    except IngestError:
        raise
    except Exception as e:  # malformed PDF: report, never crash the worker
        raise IngestError("pdf_unreadable", f"PDF could not be read: {type(e).__name__}") from e
    raw = {"pages": pages, "text_chars": len(text)}
    if len(text.strip()) < 20:
        return [{"raw": raw, "parsed": {}, "confidence": 0.0, "flags": ["no_text_layer"], "status": "rejected",
                 "reason": "no text layer: OCR is not installed, so this scan needs manual entry or a text PDF"}]
    fields, conf = extract_invoice_fields(text)
    row = _row("invoice_pdf", {**raw, "extracted": {k: v for k, v in fields.items() if k != "lines"}}, fields, base)
    if row["status"] == "accepted":
        row["parsed"]["field_confidence"] = conf
        row["confidence"] = round(min([row["confidence"], *conf.values()]), 2)
    return [row]


# ---------------------------------------------------------------- service

def create_import(db: Session, ws: m.Workspace, user_id: str, kind: str, filename: str, data: bytes,
                  reprocess_of: str | None = None, document: m.Document | None = None) -> m.ImportBatch:
    s = get_settings()
    if kind not in KINDS:
        raise IngestError("kind", f"unknown import kind {kind!r}")
    if len(data) > s.max_upload_bytes:
        raise IngestError("too_large", f"file exceeds {s.max_upload_bytes} bytes", 413)
    if not data:
        raise IngestError("empty", "file is empty")
    rows = parse_invoice_pdf(data, ws.base_currency) if kind == "invoice_pdf" else parse_csv(kind, data, ws.base_currency)
    digest = sha(data)
    if document is None:
        folder = s.data_path / "originals" / ws.id
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / digest
        if not path.exists():
            path.write_bytes(data)
        safe_name = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(filename or "upload").name)[:120]
        document = m.Document(id=new_id(), workspace_id=ws.id, kind=kind, filename=safe_name, sha256=digest, size=len(data),
                              path=str(path), uploaded_by=user_id, created_at=now())
        db.add(document)
    batch = m.ImportBatch(id=new_id(), workspace_id=ws.id, document_id=document.id, kind=kind, status="preview",
                          parser_version=PARSER_VERSION, reprocess_of=reprocess_of, created_by=user_id, created_at=now())
    db.add(batch)
    seen_doc = db.scalar(select(func.count()).select_from(m.Document).where(
        m.Document.workspace_id == ws.id, m.Document.sha256 == digest, m.Document.id != document.id))
    for n, r in enumerate(rows, start=1):
        flags = list(r["flags"])
        if seen_doc and not reprocess_of:
            flags.append("document_seen_before")
        db.add(m.ImportRow(id=new_id(), batch_id=batch.id, workspace_id=ws.id, row_no=n, raw=r["raw"], parsed=r["parsed"],
                           confidence=r["confidence"], flags=flags, status=r["status"], reason=r["reason"]))
    db.flush()
    return batch


def correct_row(db: Session, ws: m.Workspace, user_id: str, batch: m.ImportBatch, row: m.ImportRow, fields: dict) -> m.ImportRow:
    if batch.status != "preview":
        raise IngestError("state", "only preview batches can be corrected", 409)
    base = dict(row.correction or {})
    base.update({k: v for k, v in fields.items()})
    seed: dict = {}
    if row.parsed:  # start from the proposal, expressed as strings again
        p = row.parsed
        seed = {k: ("" if v is None else str(v)) for k, v in p.items() if k not in ("lines", "field_confidence")}
        ccy = p.get("currency") or ws.base_currency
        exp = EXPONENT[ccy]
        for mk, fk in (("amount_minor", "amount"), ("total_minor", "total"), ("tax_minor", "tax"), ("unit_price_minor", "unit_price")):
            if mk in p:
                seed[fk] = str(Decimal(p[mk]).scaleb(-exp))
        if "lines" in p:
            seed["lines"] = [{"line_id": x["line_id"], "description": x["description"], "qty": x["qty"],
                              "unit_price": str(Decimal(x["unit_price_minor"]).scaleb(-exp)),
                              "amount": str(Decimal(x["amount_minor"]).scaleb(-exp))} for x in p["lines"]]
        if p.get("kind") == "credit" and "total" in seed:
            seed["total"] = seed["total"].lstrip("-")
    seed.update(base)
    res = _row(batch.kind, row.raw, seed, ws.base_currency, ["human_corrected"])
    row.parsed, row.flags, row.status, row.reason = res["parsed"], res["flags"], res["status"], res["reason"]
    row.confidence = 1.0 if res["status"] == "accepted" else 0.0
    row.corrected_by, row.correction = user_id, base
    db.flush()
    return row


def _next_seq(db: Session, model, ws_id: str) -> int:
    return (db.scalar(select(func.max(model.seq)).where(model.workspace_id == ws_id)) or 0) + 1


def requarantine(db: Session, ws_id: str) -> list[str]:
    """Recompute duplicate quarantine over active invoices. Idempotent. Returns newly quarantined ids."""
    invs = list(db.scalars(select(m.Invoice).where(m.Invoice.workspace_id == ws_id, m.Invoice.valid_to.is_(None))))
    items = [InvItem(i.id, i.fingerprint, party_key(i.supplier), number_key(i.number), i.currency, i.total_minor,
                     i.issue_date, i.due_date, "open", i.dup_cleared, i.seq) for i in invs]
    dups = duplicate_candidates(items)
    newly = []
    for i in invs:
        if i.id in dups:
            if i.status != "quarantined":
                newly.append(i.id)
            i.status, i.duplicate_of, i.dup_reason = "quarantined", dups[i.id][0], dups[i.id][1]
        elif i.status == "quarantined":
            i.status, i.duplicate_of, i.dup_reason = "open", None, None
    db.flush()
    return newly


def commit_import(db: Session, ws: m.Workspace, user_id: str, batch: m.ImportBatch) -> dict:
    if batch.status != "preview":
        raise IngestError("state", f"batch is {batch.status}, not preview", 409)
    doc = db.get(m.Document, batch.document_id)
    assert doc is not None
    rows = list(db.scalars(select(m.ImportRow).where(m.ImportRow.batch_id == batch.id).order_by(m.ImportRow.row_no)))
    ts = now()
    created = 0
    existing_fp = set(db.scalars(select(m.BankLine.fingerprint).where(m.BankLine.workspace_id == ws.id, m.BankLine.valid_to.is_(None)))) \
        if batch.kind == "bank_csv" else set()
    for r in rows:
        if r.status != "accepted":
            continue
        p = r.parsed
        if batch.kind == "bank_csv":
            fp = hash_obj([p["line_ref"], p["posting_date"], p["currency"], p["amount_minor"], party_key(p["counterparty"]), p["reference"]])
            if fp in existing_fp:
                r.status, r.reason = "rejected", "duplicate bank line (same id, date, amount, counterparty and reference already imported)"
                continue
            existing_fp.add(fp)
            db.add(m.BankLine(id=new_id(), workspace_id=ws.id, batch_id=batch.id, import_row_id=r.id, fingerprint=fp,
                              seq=_next_seq(db, m.BankLine, ws.id), valid_from=ts, **p))
        elif batch.kind in ("invoice_pdf", "invoice_csv"):
            body = {k: v for k, v in p.items() if k != "field_confidence"}
            fp = hash_obj([party_key(p["supplier"]), number_key(p["number"]), p["total_minor"], p["currency"], p["issue_date"], doc.sha256, r.row_no])
            db.add(m.Invoice(id=new_id(), workspace_id=ws.id, batch_id=batch.id, import_row_id=r.id, fingerprint=fp,
                             document_id=doc.id if batch.kind == "invoice_pdf" else None, status="open",
                             seq=_next_seq(db, m.Invoice, ws.id), valid_from=ts, **body))
        elif batch.kind == "po_csv":
            db.add(m.POLine(id=new_id(), workspace_id=ws.id, batch_id=batch.id, import_row_id=r.id, valid_from=ts,
                            fingerprint=hash_obj([p["po_number"], p["line_no"], p["qty"], p["unit_price_minor"], p["currency"]]), **p))
        elif batch.kind == "receipt_csv":
            rid = new_id()
            body = dict(p)
            body["receipt_ref"] = body["receipt_ref"] or "rcpt-" + rid[:8]
            db.add(m.Receipt(id=rid, workspace_id=ws.id, batch_id=batch.id, import_row_id=r.id, valid_from=ts,
                             fingerprint=hash_obj([body["receipt_ref"], p["po_number"], p["line_no"], p["qty"], p["received_date"]]), **body))
        elif batch.kind == "fx_csv":
            db.add(m.FxRate(id=new_id(), workspace_id=ws.id, batch_id=batch.id, **p))
        created += 1
        db.flush()
    batch.status, batch.committed_at = "committed", ts
    quarantined = requarantine(db, ws.id) if batch.kind.startswith("invoice") else []
    db.add(m.Audit(workspace_id=ws.id, actor=user_id, action="import.commit", subject=batch.id,
                   detail={"kind": batch.kind, "created": created, "quarantined": len(quarantined)}, ts=ts))
    db.flush()
    return {"created": created, "quarantined": quarantined,
            "rejected": sum(1 for r in rows if r.status == "rejected")}


_TABLES = {"bank_csv": m.BankLine, "invoice_pdf": m.Invoice, "invoice_csv": m.Invoice, "po_csv": m.POLine,
           "receipt_csv": m.Receipt, "fx_csv": m.FxRate}


def revert_import(db: Session, ws: m.Workspace, user_id: str, batch: m.ImportBatch) -> dict:
    """Reversible reprocessing: closes validity intervals; originals and import rows stay."""
    if batch.status != "committed":
        raise IngestError("state", f"batch is {batch.status}, not committed", 409)
    model = _TABLES[batch.kind]
    rows = list(db.scalars(select(model).where(model.batch_id == batch.id)))
    ids = {r.id for r in rows}
    if model in (m.BankLine, m.Invoice):
        col = m.Journal.bank_line_id if model is m.BankLine else m.Journal.invoice_id
        used = db.execute(select(col, func.sum(m.Journal.sign)).where(m.Journal.workspace_id == ws.id, col.in_(ids)).group_by(col)).all()
        if any(total and total > 0 for _, total in used):
            raise IngestError("in_use", "records from this import are allocated in a posted batch; reverse that batch first", 409)
    ts = now()
    for r in rows:
        r.valid_to = ts
    batch.status, batch.reverted_at = "reverted", ts
    db.flush()
    if model is m.Invoice:
        requarantine(db, ws.id)
    db.add(m.Audit(workspace_id=ws.id, actor=user_id, action="import.revert", subject=batch.id, detail={"rows": len(rows)}, ts=ts))
    db.flush()
    return {"reverted": len(rows)}


def reprocess_import(db: Session, ws: m.Workspace, user_id: str, batch: m.ImportBatch) -> m.ImportBatch:
    doc = db.get(m.Document, batch.document_id)
    assert doc is not None
    data = Path(doc.path).read_bytes()
    if sha(data) != doc.sha256:
        raise IngestError("original_changed", "stored original no longer matches its fingerprint", 500)
    return create_import(db, ws, user_id, batch.kind, doc.filename, data, reprocess_of=batch.id, document=doc)
