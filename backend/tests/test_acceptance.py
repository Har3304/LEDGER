"""LEDGER-01 / LEDGER-02 / LEDGER-04 (API): the specification's acceptance case, end to end through the real services.

Expected values are derived HERE from the case inputs with independent arithmetic, then cross-checked against the
kit's `expected` block. The application never reads spec/ACCEPTANCE_CASE.json (see test_expectations_stay_outside_runtime).
"""
from __future__ import annotations

import json

from conftest import ROOT, H, load_case, ok, post_batch, rehearse

CASE = json.loads((ROOT / "spec" / "ACCEPTANCE_CASE.json").read_text())
INPUTS = CASE["inputs"]
CCY = INPUTS["currency"]
MINOR = 100  # INR has two minor digits


def derive(inputs: dict, received: int | None = None) -> dict:
    """Independent oracle: plain arithmetic on the inputs, no LEDGER code involved."""
    seen, distinct, dup = set(), [], 0
    for supplier, number, amount in inputs["invoices"]:
        if (supplier, number) in seen:
            dup += 1
        else:
            seen.add((supplier, number))
            distinct.append(amount)
    allocated = sum(distinct) if sum(distinct) == inputs["payment"] else 0
    o = inputs["separate_order"]
    rec = o["received"] if received is None else received
    return {"allocated": allocated, "residual": inputs["payment"] - allocated, "quarantined": dup, "pending": (o["units"] - rec) * o["rate"]}


def test_oracle_agrees_with_the_kit():
    assert derive(INPUTS) == CASE["expected"]


def test_expectations_stay_outside_runtime():
    for folder in ("backend/ledger", "frontend/src"):
        for p in (ROOT / folder).rglob("*"):
            if p.is_file() and p.suffix in (".py", ".ts", ".tsx", ".json", ".html"):
                assert "ACCEPTANCE_CASE" not in p.read_text(errors="ignore"), f"{p} references the acceptance file"


def check_summary(summary: dict, exp: dict) -> None:
    s = summary[CCY]
    assert s["payments_minor"] == INPUTS["payment"] * MINOR
    assert s["allocated_minor"] == exp["allocated"] * MINOR
    assert s["unallocated_minor"] == exp["residual"] * MINOR
    assert s["quarantined_count"] == exp["quarantined"]
    assert s["pending_receipt_minor"] == exp["pending"] * MINOR


def test_ledger_01_match_quarantine_pending_reverse_replay(client, ws):
    exp = derive(INPUTS)
    load_case(client, ws["preparer"], INPUTS)
    run = rehearse(client, ws["preparer"])
    plan = run["result"]["policies"]["a"]
    check_summary(plan["summary"], exp)

    led = ok(client.get("/api/ledger", headers=H(ws["viewer"])))
    quarantined = [i for i in led["invoices"] if i["status"] == "quarantined"]
    assert len(quarantined) == exp["quarantined"] and quarantined[0]["number"] == "102" and quarantined[0]["total_minor"] == 400 * MINOR
    allocated_ids = {a["invoice_id"] for g in plan["groups"] for a in g["allocations"]}
    assert quarantined[0]["id"] not in allocated_ids, "a duplicate must never absorb payment"
    assert sorted(a["amount_minor"] for g in plan["groups"] for a in g["allocations"]) == [400 * MINOR, 600 * MINOR]
    before = led["balance_hash"]

    posted = post_batch(client, ws, run["id"])
    assert posted["status"] == "posted" and posted["simulated"] is True
    h1 = posted["balance_hash"]
    led1 = ok(client.get("/api/ledger", headers=H(ws["viewer"])))
    assert led1["balances"][CCY]["allocated_minor"] == exp["allocated"] * MINOR
    assert led1["balances"][CCY]["unallocated_minor"] == exp["residual"] * MINOR
    assert led1["balances"][CCY]["pending_receipt_minor"] == exp["pending"] * MINOR

    rev = ok(client.post(f"/api/batches/{posted['id']}/reverse", headers=H(ws["approver"])))
    assert rev["status"] == "reversed"
    assert ok(client.get("/api/ledger", headers=H(ws["viewer"])))["balance_hash"] == before, "reversal restores the prior position"
    types = [e["type"] for e in rev["history"]]
    assert types[:4] == ["created", "submitted", "approved", "posted"] and types[-1] == "reversed", "history is kept, not erased"
    assert rev["journal_rows"] == 4, "two allocations posted plus two compensating rows"

    rep = ok(client.post(f"/api/batches/{posted['id']}/replay", headers=H(ws["preparer"])))
    assert rep["status"] == "posted" and rep["replay_of"] == posted["id"]
    assert rep["balance_hash"] == h1, "replay must produce identical balances"
    assert ok(client.get("/api/ledger", headers=H(ws["viewer"])))["balances"] == led1["balances"]


def test_ledger_01_without_reference_uses_bounded_matching(client, ws):
    load_case(client, ws["preparer"], INPUTS, reference="November settlement", as_pdf=False)
    plan = rehearse(client, ws["preparer"])["result"]["policies"]["a"]
    check_summary(plan["summary"], derive(INPUTS))
    assert [g["rule"] for g in plan["groups"]] == ["bounded_one_to_many"]


def test_ledger_02_changed_evidence_and_idempotent_replay(client, ws):
    load_case(client, ws["preparer"], INPUTS)
    run = rehearse(client, ws["preparer"])
    first = post_batch(client, ws, run["id"])
    pay_before = ok(client.get("/api/ledger", headers=H(ws["viewer"])))

    # receive one more unit
    prev = ok(client.post("/api/actions/preview", headers=H(ws["preparer"]), json={"action": "record_receipt", "params": {"po_number": "77", "line_no": "1", "qty": "1"}}))
    assert prev["writes"] == 0 and prev["changes"][0]["before"] == 40 * MINOR and prev["changes"][0]["after"] == 20 * MINOR
    assert ok(client.get("/api/ledger", headers=H(ws["viewer"])))["input_hash"] == pay_before["input_hash"], "preview must not write"
    ok(client.post("/api/actions/apply", headers=H(ws["preparer"]), json={"action": "record_receipt", "params": {"po_number": "77", "line_no": "1", "qty": "1", "received_date": "2026-12-01"}}))
    exp = derive(INPUTS, received=INPUTS["separate_order"]["received"] + 1)
    assert exp["pending"] == 20
    led = ok(client.get("/api/ledger", headers=H(ws["viewer"])))
    assert led["balances"][CCY]["pending_receipt_minor"] == exp["pending"] * MINOR
    for k in ("payments_minor", "allocated_minor", "unallocated_minor"):
        assert led["balances"][CCY][k] == pay_before["balances"][CCY][k], "the payment must not change"
    assert [b["state"] for b in led["bank_lines"]] == ["allocated"]

    # the old approval covered the old data: replay under it is refused
    ok(client.post(f"/api/batches/{first['id']}/reverse", headers=H(ws["approver"])))
    r = client.post(f"/api/batches/{first['id']}/replay", headers=H(ws["preparer"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "approval_stale"

    # new rehearsal on the changed evidence; distinct reviewer enforced
    run2 = rehearse(client, ws["preparer"])
    check_summary(run2["result"]["policies"]["a"]["summary"], exp)
    b = ok(client.post("/api/batches", headers=H(ws["preparer"]), json={"run_id": run2["id"], "policy_key": "a"}))
    ok(client.post(f"/api/batches/{b['id']}/submit", headers=H(ws["preparer"])))
    admin_b = ok(client.post("/api/batches", headers=H(ws["admin"]), json={"run_id": run2["id"], "policy_key": "a"}))
    ok(client.post(f"/api/batches/{admin_b['id']}/submit", headers=H(ws["admin"])))
    self_ok = client.post(f"/api/batches/{admin_b['id']}/approve", headers=H(ws["admin"]))
    assert self_ok.status_code == 403 and self_ok.json()["error"]["code"] == "segregation_of_duties"
    assert client.post(f"/api/batches/{b['id']}/approve", headers=H(ws["preparer"])).status_code == 403, "preparers cannot approve at all"
    ok(client.post(f"/api/batches/{b['id']}/approve", headers=H(ws["approver"])))
    posted = ok(client.post(f"/api/batches/{b['id']}/post", headers=H(ws["preparer"])))
    hashes = [posted["balance_hash"]]
    current = posted
    for _ in range(2):  # reverse and replay twice
        ok(client.post(f"/api/batches/{current['id']}/reverse", headers=H(ws["approver"])))
        current = ok(client.post(f"/api/batches/{current['id']}/replay", headers=H(ws["preparer"])))
        hashes.append(current["balance_hash"])
    assert len(set(hashes)) == 1, "replays are idempotent in their effect on balances"
    final = ok(client.get("/api/ledger", headers=H(ws["viewer"])))
    dup = next(i for i in final["invoices"] if i["status"] == "quarantined")
    assert dup["open_minor"] == dup["total_minor"] and dup["state"] == "quarantined", "the duplicate absorbed nothing"
    assert final["balances"][CCY]["allocated_minor"] == exp["allocated"] * MINOR
    assert final["balances"][CCY]["pending_receipt_minor"] == exp["pending"] * MINOR


def test_ledger_04_api_and_export_agree(client, ws):
    load_case(client, ws["preparer"], INPUTS)
    run = rehearse(client, ws["preparer"])
    posted = post_batch(client, ws, run["id"])
    exp = derive(INPUTS)
    pack = ok(client.get(f"/api/exports/batch/{posted['id']}.json", headers=H(ws["approver"])))
    assert pack["export"]["simulated"] is True and pack["batch"]["balance_hash"] == posted["balance_hash"]
    check_summary(pack["summary"], exp)
    assert sum(r["allocated_minor"] for r in pack["allocations"]) == exp["allocated"] * MINOR
    assert pack["approval"]["reviewer"] == "Approver" and pack["batch"]["prepared_by"] == "Preparer"
    csv_text = client.get(f"/api/exports/batch/{posted['id']}.csv", headers=H(ws["viewer"])).text
    assert csv_text.count("\n") == 3 and "60000" in csv_text and "40000" in csv_text
    html = client.get(f"/api/exports/batch/{posted['id']}.html", headers=H(ws["viewer"]))
    assert html.status_code == 200 and "Simulated" in html.text
    assert ok(client.get(f"/api/exports/run/{run['id']}.json", headers=H(ws["viewer"])))["run"]["result"]["policies"]["a"]["summary"][CCY]["pending_receipt_minor"] == exp["pending"] * MINOR


def test_demo_uses_the_same_services_and_resets(client):
    d = ok(client.post("/api/demo/session", json={"persona": "preparer"}))
    tok = d["token"]
    run = rehearse(client, tok)
    check_summary(run["result"]["policies"]["a"]["summary"], derive(INPUTS))
    imports = ok(client.get("/api/imports", headers=H(tok)))["imports"]
    assert {i["kind"] for i in imports} == {"bank_csv", "invoice_pdf", "po_csv", "receipt_csv"}, "demo data came through the import path"
    ok(client.post("/api/actions/apply", headers=H(tok), json={"action": "record_receipt", "params": {"po_number": "77", "line_no": "1", "qty": "2"}}))
    assert ok(client.get("/api/ledger", headers=H(tok)))["balances"][CCY]["pending_receipt_minor"] == 0
    ok(client.post("/api/demo/reset", headers=H(tok), json={"dataset": "acceptance"}))
    led = ok(client.get("/api/ledger", headers=H(tok)))
    assert led["balances"][CCY]["pending_receipt_minor"] == 40 * MINOR and ok(client.get("/api/runs", headers=H(tok)))["runs"] == []


def test_fresh_workspace_is_empty_and_cannot_be_seeded(client, ws):
    led = ok(client.get("/api/ledger", headers=H(ws["admin"])))
    assert led["bank_lines"] == [] and led["invoices"] == [] and led["three_way"] == []
    assert client.post("/api/demo/reset", headers=H(ws["admin"]), json={}).status_code == 403
