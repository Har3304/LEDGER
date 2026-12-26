#!/usr/bin/env python3
"""Produces docs/verification/sample_trace.json from two real offline investigations (before and after a receipt)."""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

tmp = tempfile.mkdtemp(prefix="ledger-trace-")
os.environ.update({"LEDGER_DATA_DIR": tmp, "LEDGER_DATABASE_URL": f"sqlite:///{tmp}/t.db"})
from fastapi.testclient import TestClient  # noqa: E402

from ledger.main import create_app  # noqa: E402

Q = "Why is \u20b940 pending when the payment balances?"
out = []
with TestClient(create_app()) as c:
    tok = c.post("/api/demo/session", json={"persona": "preparer"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    for label in ("run 1: as imported", "run 2: after one more unit is received"):
        r = c.post("/api/ask", headers=h, json={"question": Q}).json()
        out.append({"label": label, "question": Q, "mode": r["mode"], "planner": r["planner"], "answer_source": r["answer_source"], "tools": r["tools"],
                    "claims": [x["text"] for x in r["claims"]], "verifier": r["verifier"], "usage": r["usage"],
                    "trace": c.get(f"/api/runs/{r['run_id']}/trace", headers=h).json()["trace"]})
        c.post("/api/actions/apply", headers=h, json={"action": "record_receipt", "params": {"po_number": "77", "line_no": "1", "qty": "1"}})
dest = Path(__file__).resolve().parents[1] / "docs" / "verification" / "sample_trace.json"
dest.parent.mkdir(parents=True, exist_ok=True)
dest.write_text(json.dumps(out, indent=1, ensure_ascii=False))
print("tools run 1:", out[0]["tools"])
print("tools run 2:", out[1]["tools"])
print("challenges run 2:", [x["reason"] for x in out[1]["verifier"]["challenges"]])
