"""Tenant isolation, role permissions, ID guessing, presenter redaction, export sanitising, sessions."""
from __future__ import annotations

import json

import pytest
from conftest import BANK_H, INV_H, H, csv_bytes, load_case, new_workspace, ok, post_batch, rehearse, upload
from test_acceptance import INPUTS

from ledger.util import csv_safe


@pytest.fixture
def two(client):
    a, b = new_workspace(client, "Tenant A"), new_workspace(client, "Tenant B")
    load_case(client, a["preparer"], INPUTS)
    run = rehearse(client, a["preparer"])
    batch = post_batch(client, a, run["id"])
    led = ok(client.get("/api/ledger", headers=H(a["viewer"])))
    imp = ok(client.get("/api/imports", headers=H(a["viewer"])))["imports"][0]
    return a, b, {"run": run["id"], "batch": batch["id"], "invoice": led["invoices"][0]["id"], "doc": led["invoices"][0]["document_id"], "import": imp["id"]}


def test_unauthorised_user_cannot_retrieve_results_by_guessing_ids(client, two):
    a, b, ids = two
    paths = [f"/api/runs/{ids['run']}", f"/api/runs/{ids['run']}/events?follow=false", f"/api/runs/{ids['run']}/trace", f"/api/batches/{ids['batch']}",
             f"/api/exports/batch/{ids['batch']}.json", f"/api/exports/batch/{ids['batch']}.csv", f"/api/exports/run/{ids['run']}.json",
             f"/api/documents/{ids['doc']}/page.png", f"/api/documents/{ids['doc']}/original", f"/api/imports/{ids['import']}"]
    for path in paths:
        assert client.get(path, headers=H(a["admin"])).status_code == 200, path  # the owner can
        for role in ("admin", "preparer", "approver", "viewer"):
            r = client.get(path, headers=H(b[role]))
            if path.endswith("/original") and role == "viewer":
                assert r.status_code == 403  # refused by role before any lookup, so it reveals nothing about the id
                continue
            assert r.status_code == 404 and r.json()["error"]["code"] == "not_found", (path, role, r.status_code)
        assert client.get(path).status_code == 401, path
        assert client.get(path, headers=H("guessed-token")).status_code == 401
    for method, path, body in [("post", f"/api/batches/{ids['batch']}/reverse", None), ("post", f"/api/runs/{ids['run']}/cancel", None),
                               ("post", f"/api/imports/{ids['import']}/revert", None), ("post", "/api/batches", {"run_id": ids["run"], "policy_key": "a"}),
                               ("post", "/api/actions/apply", {"action": "release_quarantine", "params": {"invoice_id": ids["invoice"], "note": "let me in"}}),
                               ("post", "/api/actions/preview", {"action": "release_quarantine", "params": {"invoice_id": ids["invoice"]}}),
                               ("post", "/api/ask", {"question": "what is this record?", "selected": {"type": "invoice", "id": ids["invoice"]}})]:
        r = getattr(client, method)(path, headers=H(b["admin"]), json=body)
        if path == "/api/ask":
            assert r.status_code == 200 and all("record.number" not in c["refs"] for c in r.json()["claims"]), "foreign record must not leak through Ask"
        else:
            assert r.status_code == 404, (path, r.status_code, r.text)
    assert ok(client.get(f"/api/batches/{ids['batch']}", headers=H(a["viewer"])))["status"] == "posted", "nothing was changed by the attempts"
    b_led = ok(client.get("/api/ledger", headers=H(b["admin"])))
    assert b_led["bank_lines"] == [] and b_led["invoices"] == []
    assert ok(client.get("/api/runs", headers=H(b["admin"])))["runs"][0]["kind"] == "investigation", "only tenant B's own run is listed"


def test_role_permissions_are_enforced_on_every_write(client, ws):
    load_case(client, ws["preparer"], INPUTS)
    run = rehearse(client, ws["preparer"])
    v, ap, pr = H(ws["viewer"]), H(ws["approver"]), H(ws["preparer"])
    assert client.post("/api/imports", headers=v, data={"kind": "bank_csv"}, files={"file": ("b.csv", b"a,b\n1,2")}).status_code == 403
    assert client.post("/api/imports", headers=ap, data={"kind": "bank_csv"}, files={"file": ("b.csv", b"a,b\n1,2")}).status_code == 403
    assert client.post("/api/runs", headers=v, json={}).status_code == 403
    assert client.post("/api/batches", headers=v, json={"run_id": run["id"], "policy_key": "a"}).status_code == 403
    assert client.post("/api/batches", headers=ap, json={"run_id": run["id"], "policy_key": "a"}).status_code == 403
    b = ok(client.post("/api/batches", headers=pr, json={"run_id": run["id"], "policy_key": "a"}))
    assert client.post(f"/api/batches/{b['id']}/post", headers=pr).status_code == 409, "cannot post before approval"
    ok(client.post(f"/api/batches/{b['id']}/submit", headers=pr))
    for h in (v, pr):
        assert client.post(f"/api/batches/{b['id']}/approve", headers=h).status_code == 403
    ok(client.post(f"/api/batches/{b['id']}/approve", headers=ap))
    assert client.post(f"/api/batches/{b['id']}/post", headers=v).status_code == 403
    assert client.put("/api/workspace/settings", headers=pr, json={"mode": "bounded"}).status_code == 403
    assert client.post("/api/workspace/members", headers=pr, json={"email": "x@example.test", "name": "x", "password": "long-enough-pw", "role": "admin"}).status_code == 403
    assert client.put("/api/workspace/settings", headers=H(ws["admin"]), json={"automation_allowlist": ["approve_batch"]}).status_code == 422, "approval can never be automated"


def test_presenter_view_redacts_at_the_api_boundary(client):
    tok = ok(client.post("/api/demo/session", json={"persona": "preparer"}))["token"]
    pres = ok(client.post("/api/demo/persona", headers=H(tok), json={"persona": "viewer", "presenter": True}))["token"]
    full, red = ok(client.get("/api/ledger", headers=H(tok))), ok(client.get("/api/ledger", headers=H(pres)))
    raw = json.dumps(red)
    assert "Supplier A" in json.dumps(full) and "Supplier A" not in raw and "Payment INV" not in raw
    assert red["bank_lines"][0]["counterparty"].startswith("Party ") and red["bank_lines"][0]["amount_minor"] == full["bank_lines"][0]["amount_minor"]
    assert red["invoices"][0]["has_image"] is False
    doc = full["invoices"][0]["document_id"]
    assert client.get(f"/api/documents/{doc}/page.png", headers=H(pres)).status_code == 403
    assert client.get(f"/api/documents/{doc}/original", headers=H(pres)).status_code == 403
    imps = ok(client.get("/api/imports", headers=H(pres)))["imports"]
    assert "Supplier A" not in json.dumps(ok(client.get(f"/api/imports/{imps[0]['id']}", headers=H(pres))))
    me = ok(client.get("/api/me", headers=H(pres)))
    assert me["presenter"] is True and me["user"]["email"] is None and "import" not in me["permissions"]
    for t in (tok, pres):
        assert "004512349876" not in json.dumps(ok(client.get("/api/ledger", headers=H(t)))), "full account numbers are never returned"
    assert full["bank_lines"][0]["account"] == "••••9876"


def test_exports_neutralise_spreadsheet_formulas_and_html(client, ws):
    t = ws["preparer"]
    upload(client, t, "bank_csv", "b.csv", csv_bytes(BANK_H, 'BL-1,2026-11-28,10.00,INR,"=cmd|calc","@SUM(1) <script>alert(1)</script> INV 9",'))
    upload(client, t, "invoice_csv", "i.csv", csv_bytes(INV_H, '"=cmd|calc",9,2026-11-01,,INR,10.00,0,,invoice'))
    posted = post_batch(client, ws, rehearse(client, t)["id"])
    text = client.get(f"/api/exports/batch/{posted['id']}.csv", headers=H(t)).text
    cells = text.splitlines()[1].split(",")
    assert "'=cmd|calc" in text and not any(c.startswith(("=", "@", "+")) for c in cells)
    html = client.get(f"/api/exports/batch/{posted['id']}.html", headers=H(t))
    assert "<script>" not in html.text and "default-src 'none'" in html.headers["content-security-policy"]
    assert [csv_safe(x) for x in ("=1", "+1", "-1", "@a", "\tx", "ok", 5)] == ["'=1", "'+1", "'-1", "'@a", "'\tx", "ok", 5]


def test_sessions_are_stored_hashed_expire_and_log_out(client, ws):
    from ledger import models as m
    from ledger.db import session
    from ledger.util import sha
    db = session()
    try:
        assert db.get(m.AuthSession, ws["viewer"]) is None and db.get(m.AuthSession, sha(ws["viewer"])) is not None
        s = db.get(m.AuthSession, sha(ws["viewer"]))
        s.expires_at = "2000-01-01T00:00:00+00:00"
        db.commit()
        user = db.get(m.User, s.user_id)
        assert user.pw_hash and "correct-horse" not in user.pw_hash
    finally:
        db.close()
    assert client.get("/api/me", headers=H(ws["viewer"])).json()["error"]["code"] == "session_expired"
    ok(client.post("/api/auth/logout", headers=H(ws["approver"])))
    assert client.get("/api/me", headers=H(ws["approver"])).status_code == 401
    assert client.post("/api/auth/login", json={"email": f"admin-{ws['tag']}@example.test", "password": "wrong-password-x"}).status_code == 401
    other = new_workspace(client)
    assert client.post("/api/auth/switch", headers=H(ws["admin"]), json={"workspace_id": other["id"]}).status_code == 404
    assert client.post("/api/auth/login", json={"email": f"admin-{ws['tag']}@example.test", "password": "correct-horse-battery", "workspace_id": other["id"]}).status_code == 403


def test_strict_contracts_reject_unknown_fields_and_bad_values(client, ws):
    a = H(ws["admin"])
    assert client.post("/api/runs", headers=a, json={"kind": "rehearsal", "surprise": 1}).status_code == 422
    assert client.post("/api/runs", headers=a, json={"policy_b": {"amount_abs_minor": -1}}).status_code == 422
    assert client.post("/api/runs", headers=a, json={"policy_b": {"max_candidates": 5000}}).status_code == 422
    assert client.put("/api/prefs", headers=a, json={"appearance": {"preset": "porcelain", "accent": "red; background:url(x)"}}).status_code == 422
    assert client.put("/api/prefs", headers=a, json={"appearance": {"preset": "hacker"}}).status_code == 422
    assert client.post("/api/themes/validate", headers=a, json={"version": 2, "preset": "orchid"}).status_code == 422
    assert client.post("/api/themes/validate", headers=a, json={"preset": "orchid", "extra_token": "#fff"}).status_code == 422
    good = ok(client.post("/api/themes/validate", headers=a, json={"version": 1, "preset": "orchid", "mode": "dark", "accent": "#E4B6FF", "font_scale": 1.1}))
    assert good["appearance"]["density"] == "comfortable"
    r = client.get("/api/nope", headers=a)
    assert r.status_code == 404 and r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
