#!/usr/bin/env python3
"""Smoke test of a running server: opens a demo workspace and walks the acceptance case through the public API."""
import json
import sys
import urllib.request

base = sys.argv[1].rstrip("/")


def call(path, body=None, token=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + "/api" + path, data=data, method=method or ("POST" if body is not None else "GET"))
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


prep = call("/demo/session", {"persona": "preparer"})["token"]
run = call("/runs", {"wait": True}, prep)
s = run["result"]["policies"]["a"]["summary"]["INR"]
keys = ("payments_minor", "allocated_minor", "unallocated_minor", "quarantined_count", "pending_receipt_minor")
print("rehearsal:", {k: s[k] for k in keys})
batch = call("/batches", {"run_id": run["id"], "policy_key": "a"}, prep)
call(f"/batches/{batch['id']}/submit", {}, prep)
appr = call("/demo/persona", {"persona": "approver"}, prep)["token"]
call(f"/batches/{batch['id']}/approve", {}, appr)
posted = call(f"/batches/{batch['id']}/post", {}, prep)
call(f"/batches/{batch['id']}/reverse", {}, appr)
replay = call(f"/batches/{batch['id']}/replay", {}, prep)
print("posted:", posted["status"], posted["balance_hash"][:12], "| replay:", replay["status"], replay["balance_hash"][:12])
assert tuple(s[k] for k in keys) == (100000, 100000, 0, 1, 4000), s
assert posted["balance_hash"] == replay["balance_hash"]
print("provider:", {k: v for k, v in call("/meta")["provider"].items() if k in ("provider", "configured", "key_present")})
print("SMOKE OK")
