"""Runs (events, step-through, cancel, recovery), approvals (stale, expiry), idempotency, modes, prefs."""
from __future__ import annotations

from conftest import BANK_H, H, csv_bytes, load_case, ok, post_batch, rehearse, upload
from test_acceptance import INPUTS

from ledger import models as m
from ledger import runs
from ledger.db import session


def sse(client, path, token, **headers):
    text = client.get(path, headers=H(token, **headers)).text
    out = []
    for block in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":"))
        if "id" in fields:
            out.append((int(fields["id"]), fields["event"]))
    return out, text


def test_step_through_events_are_sequenced_and_reconnect_deduplicates(client, ws):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    run = ok(client.post("/api/runs", headers=H(t), json={"step_mode": True}), 202)
    assert run["status"] == "queued" and run["next_step"] == "snapshot" and run["result"] is None
    seen = []
    for name in runs.STEPS:
        cur = ok(client.get(f"/api/runs/{run['id']}", headers=H(t)))
        assert cur["next_step"] == name
        cur = ok(client.post(f"/api/runs/{run['id']}/advance", headers=H(t)))
        seen.append(cur["status"])
    assert seen == ["paused"] * 5 + ["succeeded"]
    events, text = sse(client, f"/api/runs/{run['id']}/events?follow=false", t)
    seqs = [s for s, _ in events]
    assert seqs == list(range(1, len(seqs) + 1)) and len(set(seqs)) == len(seqs)
    assert [e for _, e in events].count("step.completed") == 6 and events[-1][1] == "run.succeeded" and "stream.end" in text
    later, _ = sse(client, f"/api/runs/{run['id']}/events?follow=false&after={seqs[3]}", t)
    assert [s for s, _ in later] == seqs[4:], "reconnecting with ?after returns only unseen events"
    via_header, _ = sse(client, f"/api/runs/{run['id']}/events?follow=false", t, **{"Last-Event-ID": str(seqs[-2])})
    assert [s for s, _ in via_header] == seqs[-1:]
    stepped = ok(client.get(f"/api/runs/{run['id']}", headers=H(t)))["result"]
    assert stepped["policies"]["a"]["plan_hash"] == rehearse(client, t)["result"]["policies"]["a"]["plan_hash"], "step-through equals a straight run"
    assert client.post(f"/api/runs/{run['id']}/advance", headers=H(t)).status_code == 409


def test_cancel_and_changed_input_mid_run(client, ws):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    run = ok(client.post("/api/runs", headers=H(t), json={"step_mode": True}), 202)
    ok(client.post(f"/api/runs/{run['id']}/advance", headers=H(t)))
    assert ok(client.post(f"/api/runs/{run['id']}/cancel", headers=H(t)))["status"] == "cancelled"
    assert client.post(f"/api/runs/{run['id']}/advance", headers=H(t)).status_code == 409
    assert client.post(f"/api/runs/{run['id']}/cancel", headers=H(t)).status_code == 409
    run = ok(client.post("/api/runs", headers=H(t), json={"step_mode": True}), 202)
    ok(client.post(f"/api/runs/{run['id']}/advance", headers=H(t)))
    upload(client, t, "bank_csv", "late.csv", csv_bytes(BANK_H, "BL-late,2026-11-29,5.00,INR,Late,x,"))
    failed = ok(client.post(f"/api/runs/{run['id']}/advance", headers=H(t)))
    assert failed["status"] == "failed" and failed["error"].startswith("input_changed")


def test_interrupted_run_resumes_from_its_checkpoint(client, ws):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    run = ok(client.post("/api/runs", headers=H(t), json={"step_mode": True}), 202)
    for _ in range(3):
        ok(client.post(f"/api/runs/{run['id']}/advance", headers=H(t)))
    db = session()
    try:  # simulate a process that died mid-step
        r = db.get(m.Run, run["id"])
        r.status = "running"
        db.commit()
    finally:
        db.close()
    assert runs.recover() >= 1
    cur = ok(client.get(f"/api/runs/{run['id']}", headers=H(t)))
    assert cur["status"] == "interrupted" and cur["next_step"] == "match_b"
    done = ok(client.post(f"/api/runs/{run['id']}/resume", headers=H(t)))
    assert done["status"] == "succeeded"
    events, _ = sse(client, f"/api/runs/{run['id']}/events?follow=false", t)
    names = [e for _, e in events]
    assert names.count("step.completed") == 6 and "run.interrupted" in names, "completed steps were not repeated"
    assert done["result"]["policies"]["a"]["plan_hash"] == rehearse(client, t)["result"]["policies"]["a"]["plan_hash"]


def test_async_run_returns_a_durable_id_and_finishes(client, ws):
    import time
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    run = ok(client.post("/api/runs", headers=H(t), json={}), 202)
    for _ in range(100):
        cur = ok(client.get(f"/api/runs/{run['id']}", headers=H(t)))
        if cur["status"] == "succeeded":
            break
        time.sleep(0.05)
    assert cur["status"] == "succeeded" and cur["result"]["simulated"] is True
    events, _ = sse(client, f"/api/runs/{run['id']}/events", t)
    assert events[-1][1] == "run.succeeded"
    tr = ok(client.get(f"/api/runs/{run['id']}/trace", headers=H(t)))["trace"]
    assert [x["role"] for x in tr] == ["matcher", "matcher"] and all(x["source"] == "deterministic" and x["cost"]["tokens"] == 0 for x in tr)


def test_approval_goes_stale_when_data_changes_and_expires(client, ws):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    run = rehearse(client, t)
    b = ok(client.post("/api/batches", headers=H(t), json={"run_id": run["id"], "policy_key": "a"}))
    ok(client.post(f"/api/batches/{b['id']}/submit", headers=H(t)))
    ap = ok(client.post(f"/api/batches/{b['id']}/approve", headers=H(ws["approver"]), json={"expires_in_minutes": 5}))
    assert ap["approval"]["input_hash"] == b["input_hash"] and ap["approval"]["action"] == "post_simulated_batch" and ap["approval"]["reviewer"]["name"] == "Approver"
    res = upload(client, t, "bank_csv", "new.csv", csv_bytes(BANK_H, "BL-2,2026-11-29,5.00,INR,Other,x,"))
    assert res["invalidated_batches"] == [b["id"]]
    cur = ok(client.get(f"/api/batches/{b['id']}", headers=H(t)))
    assert cur["status"] == "stale" and cur["approval"]["status"] == "stale" and cur["history"][-1]["type"] == "invalidated_by_data_change"
    assert client.post(f"/api/batches/{b['id']}/post", headers=H(t)).status_code == 409
    assert client.post("/api/batches", headers=H(t), json={"run_id": run["id"], "policy_key": "a"}).json()["error"]["code"] == "stale_run"

    run2 = rehearse(client, t)
    b2 = ok(client.post("/api/batches", headers=H(t), json={"run_id": run2["id"], "policy_key": "a"}))
    ok(client.post(f"/api/batches/{b2['id']}/submit", headers=H(t)))
    ap2 = ok(client.post(f"/api/batches/{b2['id']}/approve", headers=H(ws["approver"])))
    db = session()
    try:
        a = db.get(m.Approval, ap2["approval"]["id"])
        a.expires_at = "2000-01-01T00:00:00.000+00:00"
        db.commit()
    finally:
        db.close()
    r = client.post(f"/api/batches/{b2['id']}/post", headers=H(t))
    assert r.status_code == 409 and r.json()["error"]["code"] == "approval_expired"
    assert ok(client.get("/api/ledger", headers=H(t)))["balances"]["INR"]["allocated_minor"] == 0, "nothing was posted"


def test_idempotency_keys_prevent_double_posting(client, ws):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    run = rehearse(client, t)
    k = {"Idempotency-Key": "create-1"}
    b1 = ok(client.post("/api/batches", headers=H(t, **k), json={"run_id": run["id"], "policy_key": "a"}))
    again = client.post("/api/batches", headers=H(t, **k), json={"run_id": run["id"], "policy_key": "a"})
    assert again.json()["id"] == b1["id"] and again.headers["idempotent-replay"] == "true"
    assert client.post("/api/batches", headers=H(t, **k), json={"run_id": run["id"], "policy_key": "b"}).json()["error"]["code"] == "idempotency_conflict"
    assert len(ok(client.get("/api/batches", headers=H(t)))["batches"]) == 1
    ok(client.post(f"/api/batches/{b1['id']}/submit", headers=H(t)))
    ok(client.post(f"/api/batches/{b1['id']}/approve", headers=H(ws["approver"])))
    p1 = ok(client.post(f"/api/batches/{b1['id']}/post", headers=H(t, **{"Idempotency-Key": "post-1"})))
    p2 = ok(client.post(f"/api/batches/{b1['id']}/post", headers=H(t, **{"Idempotency-Key": "post-1"})))
    assert p1["journal_rows"] == p2["journal_rows"] == 2
    assert client.post(f"/api/batches/{b1['id']}/post", headers=H(t)).status_code == 409, "without the key a second post is refused by state"
    assert ok(client.get(f"/api/batches/{b1['id']}", headers=H(t)))["journal_rows"] == 2
    led = ok(client.get("/api/ledger", headers=H(t)))
    assert led["balances"]["INR"]["allocated_minor"] == 100000


def test_wrong_order_replay_does_not_poison_a_shared_approval(client, ws):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    first = post_batch(client, ws, rehearse(client, t)["id"])
    assert client.post(f"/api/batches/{first['id']}/replay", headers=H(t)).status_code == 409, "cannot replay a batch that is still posted"
    ok(client.post(f"/api/batches/{first['id']}/reverse", headers=H(t)))
    r1 = ok(client.post(f"/api/batches/{first['id']}/replay", headers=H(t)))
    bad = client.post(f"/api/batches/{first['id']}/replay", headers=H(t))
    assert bad.status_code == 409 and bad.json()["error"]["code"] == "approval_stale"
    ok(client.post(f"/api/batches/{r1['id']}/reverse", headers=H(t)))
    assert ok(client.post(f"/api/batches/{r1['id']}/replay", headers=H(t)))["balance_hash"] == first["balance_hash"]


def test_modes_keep_validated_work_recheck_pending_and_bounded_automation(client, ws):
    t, a = ws["preparer"], H(ws["admin"])
    load_case(client, t, INPUTS)
    run = rehearse(client, t)
    posted = post_batch(client, ws, run["id"])
    caps = ok(client.get("/api/me", headers=a))["capabilities"]
    assert caps["modes"]["assisted"]["model_available"] is False and caps["provider"]["unavailable_reason"] == "no provider configured"
    assert caps["external_posting"]["available"] is False
    res = ok(client.put("/api/workspace/settings", headers=a, json={"mode": "bounded"}))
    assert res["mode"] == "bounded" and res["invalidated_batches"] == []
    assert ok(client.get(f"/api/batches/{posted['id']}", headers=a))["status"] == "posted", "switching mode keeps validated work"
    before = len(ok(client.get("/api/runs", headers=a))["runs"])
    out = upload(client, t, "bank_csv", "n.csv", csv_bytes(BANK_H, "BL-7,2026-11-29,5.00,INR,Other,x,"))
    assert out["automation"]["action"] == "run_rehearsal"
    listed = ok(client.get("/api/runs", headers=a))["runs"]
    assert len(listed) == before + 1 and listed[0]["status"] == "succeeded"
    assert ok(client.get("/api/batches", headers=a))["batches"][0]["id"] == posted["id"], "automation never drafts, approves or posts by default"
    hist = [e["action"] for e in ok(client.get("/api/history", headers=a))["events"]]
    assert "automation.run_rehearsal" in hist and "settings.update" in hist
    ok(client.put("/api/workspace/settings", headers=a, json={"mode": "offline"}))


def test_personal_preferences_override_workspace_default_and_reset(client, ws):
    a, v = H(ws["admin"]), H(ws["viewer"])
    ok(client.put("/api/workspace/settings", headers=a, json={"theme": {"preset": "blueprint", "mode": "dark"}}))
    me = ok(client.get("/api/me", headers=v))
    assert me["workspace"]["theme"]["preset"] == "blueprint" and me["prefs"] == {}
    ok(client.put("/api/prefs", headers=v, json={"appearance": {"preset": "orchid", "density": "compact", "accent": "#AA66CC"}}))
    assert ok(client.get("/api/me", headers=v))["prefs"]["appearance"]["preset"] == "orchid"
    assert ok(client.get("/api/me", headers=a))["prefs"] == {}, "personal choices do not leak to other users"
    ok(client.put("/api/prefs", headers=v, json={"appearance": None}))
    assert "appearance" not in ok(client.get("/api/me", headers=v))["prefs"]
