"""Shared fixtures. Tests run against a throwaway SQLite file and data directory; no credentials, no network."""
from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="ledger-test-")
os.environ["LEDGER_DATA_DIR"] = _TMP
os.environ["LEDGER_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
for k in list(os.environ):
    if k.startswith("LEDGER_LLM"):
        del os.environ[k]

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from ledger.demo import invoice_pdf  # noqa: E402
from ledger.main import create_app  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PW = "correct-horse-battery"


@pytest.fixture(scope="session")
def client():
    with TestClient(create_app()) as c:
        yield c


def H(token: str, **extra) -> dict:
    return {"Authorization": f"Bearer {token}", **extra}


def ok(resp, status=200):
    assert resp.status_code == status, f"{resp.status_code}: {resp.text[:500]}"
    return resp.json()


def new_workspace(client, name="Acme Finance") -> dict:
    """A fresh standard workspace with four members. Returns {role: token, 'id': workspace id}."""
    tag = uuid.uuid4().hex[:10]
    r = ok(client.post("/api/auth/register-workspace", json={"workspace_name": name, "email": f"admin-{tag}@example.test", "name": "Admin", "password": PW}))
    out = {"admin": r["token"], "id": r["workspace"]["id"], "tag": tag}
    for role in ("preparer", "approver", "viewer"):
        ok(client.post("/api/workspace/members", headers=H(out["admin"]), json={"email": f"{role}-{tag}@example.test", "name": role.title(), "password": PW, "role": role}))
        out[role] = ok(client.post("/api/auth/login", json={"email": f"{role}-{tag}@example.test", "password": PW, "workspace_id": out["id"]}))["token"]
    return out


@pytest.fixture
def ws(client):
    return new_workspace(client)


def upload(client, token, kind, filename, data: bytes, commit=True, expect=200):
    r = client.post("/api/imports", headers=H(token), data={"kind": kind}, files={"file": (filename, data)})
    body = ok(r, expect)
    if commit and expect == 200:
        return ok(client.post(f"/api/imports/{body['id']}/commit", headers=H(token)))
    return body


def csv_bytes(header: str, *rows: str) -> bytes:
    return ("\n".join([header, *rows])).encode()


BANK_H = "line_id,posting_date,amount,currency,counterparty,reference,account"
INV_H = "supplier,number,date,due_date,currency,total,tax,po_number,kind"
PO_H = "po_number,line_no,supplier,sku,qty,unit_price,currency"
RC_H = "receipt_ref,po_number,line_no,qty,received_date"


def load_case(client, token, inputs: dict, reference: str = "Payment INV 101 102", as_pdf: bool = True) -> None:
    """Feed the acceptance INPUTS through the real import path. Expected values are never passed to the service."""
    ccy = inputs["currency"]
    upload(client, token, "bank_csv", "bank.csv", csv_bytes(BANK_H, f"BL-1,2026-11-28,{inputs['payment']}.00,{ccy},Supplier {inputs['invoices'][0][0]},{reference},998877665544"))
    for n, (sup, num, amt) in enumerate(inputs["invoices"]):
        if as_pdf:
            pdf = invoice_pdf(f"Supplier {sup}", num, [("Services", "1", f"{amt}.00", f"{amt}.00")], f"{amt}.00", currency=ccy, note=f"copy {n}")
            upload(client, token, "invoice_pdf", f"inv-{num}-{n}.pdf", pdf)
        else:
            upload(client, token, "invoice_csv", f"inv-{n}.csv", csv_bytes(INV_H, f"Supplier {sup},{num},2026-11-0{n + 1},2026-12-01,{ccy},{amt}.00,0,,invoice"))
    o = inputs["separate_order"]
    upload(client, token, "po_csv", "po.csv", csv_bytes(PO_H, f"77,1,Supplier Z,Crate,{o['units']},{o['rate']}.00,{ccy}"))
    upload(client, token, "receipt_csv", "rc.csv", csv_bytes(RC_H, f"GRN-1,77,1,{o['received']},2026-11-20"))


def rehearse(client, token, **kw) -> dict:
    r = ok(client.post("/api/runs", headers=H(token), json={"wait": True, **kw}), 202)
    assert r["status"] == "succeeded", r
    return r


def post_batch(client, ws: dict, run_id: str, key: str = "a") -> dict:
    b = ok(client.post("/api/batches", headers=H(ws["preparer"]), json={"run_id": run_id, "policy_key": key}))
    ok(client.post(f"/api/batches/{b['id']}/submit", headers=H(ws["preparer"])))
    ok(client.post(f"/api/batches/{b['id']}/approve", headers=H(ws["approver"])))
    return ok(client.post(f"/api/batches/{b['id']}/post", headers=H(ws["preparer"])))
