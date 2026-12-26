"""LEDGER-03 and provider behaviour.

Three evidence classes are kept apart and labelled in every trace:
  deterministic - rule planner, no model                      (what offline mode runs)
  model_mock    - a local scripted HTTP test double           (proves the adapter and the verifier loop, NOT a model)
  replay        - recorded responses read from a file
No test here contacts a real provider. Live model behaviour is untested in this repository.
"""
from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import H, load_case, ok, rehearse
from test_acceptance import INPUTS

from ledger import providers
from ledger.config import get_settings

Q = "Why is ₹40 pending when the payment balances?"


def tools_of(res):
    return res["tools"]


def test_ledger_03_offline_two_contrasting_runs(client, ws, monkeypatch):
    """Same question before and after the evidence changes: the tool path and the verifier outcome both change."""
    calls = []
    real_connect = socket.socket.connect
    monkeypatch.setattr(socket.socket, "connect", lambda self, addr: (calls.append(addr), real_connect(self, addr))[1])
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    rehearse(client, t)
    r1 = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert r1["mode"] == "offline" and r1["planner"] == "rules" and r1["answer_source"] == "deterministic" and r1["usage"]["model_calls"] == 0
    assert tools_of(r1) == ["position", "po_pending", "allocations", "duplicates"]
    assert r1["verifier"] == {"checked": 4, "supported": 4, "challenges": []}
    text = " ".join(c["text"] for c in r1["claims"])
    assert "₹40.00 is held pending receipt" in text and "₹0.00 is unallocated" in text and "101, 102" in text and "1 duplicate invoice(s) are quarantined; 0 allocation(s)" in text
    assert all(c["refs"] and c["fact_kind"] == "calculated" for c in r1["claims"]) and r1["human_decision"] is None
    assert r1["proposals"][0]["action"] == "record_receipt" and r1["proposals"][0]["preview_only_until_confirmed"] is True

    time.sleep(0.01)
    ok(client.post("/api/actions/apply", headers=H(t), json={"action": "record_receipt", "params": {"po_number": "77", "line_no": "1", "qty": "1"}}))
    r2 = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert tools_of(r2) == ["position", "po_pending", "receipt_history", "allocations", "duplicates"], "new evidence changed the tool selection"
    assert r2["tools_previous"] == tools_of(r1) and r2["previous_run_id"] == r1["run_id"]
    ch = r2["verifier"]["challenges"]
    assert len(ch) == 1 and ch[0]["kind"] == "question_premise" and ch[0]["stated_minor"] == 4000 and ch[0]["evidence_minor"] == 2000
    text2 = " ".join(c["text"] for c in r2["claims"])
    assert "₹20.00 is held pending receipt" in text2 and "recorded after the previous answer" in text2 and "₹40.00 is held" not in text2
    assert r2["pending_minor"] == 2000 and r1["pending_minor"] == 4000

    tr = ok(client.get(f"/api/runs/{r2['run_id']}/trace", headers=H(t)))["trace"]
    assert [x["tool"] for x in tr] == ["position", "po_pending", "receipt_history", "allocations", "duplicates", "agents.verify"]
    assert tr[2]["decision"].startswith("a receipt was recorded after the previous answer") and tr[2]["params"] == {"po_number": "77"}
    assert all(x["source"] == "deterministic" and x["duration_ms"] >= 0 and x["cost"]["tokens"] == 0 for x in tr)
    assert tr[-1]["role"] == "verifier" and tr[-1]["result"]["challenges"][0]["kind"] == "question_premise"
    assert "998877665544" not in json.dumps(tr), "trace parameters and results are sanitised"
    assert calls == [], "offline mode made no outbound connection"


def test_branch_when_nothing_is_pending_and_other_topics(client, ws):
    t = ws["preparer"]
    load_case(client, t, {**INPUTS, "separate_order": {"units": 10, "received": 10, "rate": 20}})
    r = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert tools_of(r)[:2] == ["position", "exceptions"], "no pending amount, so a different tool is chosen"
    assert r["verifier"]["challenges"][0]["evidence_minor"] == 0
    d = ok(client.post("/api/ask", headers=H(t), json={"question": "Did any duplicate invoice absorb a payment?"}))
    assert tools_of(d) == ["position", "duplicates", "allocations"]
    led = ok(client.get("/api/ledger", headers=H(t)))
    sel = {"type": "invoice", "id": led["invoices"][2]["id"]}
    s = ok(client.get(f"/api/ask/suggestions?type=invoice&id={sel['id']}", headers=H(t)))["suggestions"]
    assert s[0] == "Why is invoice 102 quarantined as a duplicate?"
    g = ok(client.post("/api/ask", headers=H(t), json={"question": "Tell me about this", "selected": sel}))
    assert tools_of(g)[1] == "record" and "status=quarantined" in " ".join(c["text"] for c in g["claims"])
    assert ok(client.post("/api/ask", headers=H(ws["viewer"]), json={"question": Q}))["proposals"] == [], "viewers get no change proposals"


# --------------------------------------------------------------------------- scripted provider double

class Double:
    def __init__(self, script):
        self.script, self.requests = list(script), []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.requests.append({"auth": self.headers.get("authorization"), "body": body})
                step = outer.script.pop(0) if outer.script else {"status": 500}
                if step.get("sleep"):
                    time.sleep(step["sleep"])
                status = step.get("status", 200)
                payload = {"choices": [{"message": {"content": step.get("content", "")}}], "usage": step.get("usage", {"prompt_tokens": 100, "completion_tokens": 20})}
                data = json.dumps(payload if status == 200 else {"error": "scripted failure"}).encode()
                try:
                    self.send_response(status)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def double(monkeypatch):
    made = []

    def make(script, **env):
        d = Double(script)
        made.append(d)
        base = {"LEDGER_LLM_PROVIDER": "groq", "LEDGER_LLM_BASE_URL": d.url, "LEDGER_LLM_MODEL": "test-double-1", "LEDGER_LLM_API_KEY": "sk-test-not-a-real-key",
                "LEDGER_LLM_TIMEOUT_S": "0.4", "LEDGER_LLM_MAX_RETRIES": "1", "LEDGER_LLM_COOLDOWN_S": "30"}
        for k, v in {**base, **env}.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
        providers._cooldown_until.clear()
        return d
    yield make
    for d in made:
        d.server.shutdown()
    monkeypatch.undo()
    get_settings.cache_clear()
    providers._cooldown_until.clear()


def assisted(client, ws, authorised=True):
    ok(client.put("/api/workspace/settings", headers=H(ws["admin"]), json={"mode": "assisted", "llm_data_authorized": authorised}))


def J(obj):
    return {"content": json.dumps(obj)}


def test_ledger_03_assisted_with_scripted_double_verifier_challenges_and_revision(client, ws, double):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    unsupported = {"final": {"claims": [{"text": "The payment is short by ₹40.", "refs": {"position.INR.unallocated_minor": 4000}},
                                        {"text": "Trust me, it is fine."}]}}
    revised = {"final": {"claims": [{"text": "₹40.00 is pending receipt on order 77; the payment itself is fully allocated.",
                                     "refs": {"position.INR.pending_receipt_minor": 4000, "position.INR.unallocated_minor": 0}}]}}
    d = double([J({"tool": "position", "args": {}}), J({"tool": "po_pending", "args": {}}), J(unsupported), J(revised)],
               LEDGER_LLM_PRICE_IN_PER_MTOK="1.0", LEDGER_LLM_PRICE_OUT_PER_MTOK="2.0")
    assisted(client, ws)
    r = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert r["mode"] == "assisted" and r["model_available"] is True and r["planner"] == "model" and r["answer_source"] == "model_mock"
    assert tools_of(r) == ["position", "po_pending"]
    rounds = [(c["round"], c["kind"]) for c in r["verifier"]["challenges"]]
    assert rounds == [(1, "unsupported_claim"), (1, "unsupported_claim")], "the verifier challenged both unsupported claims; the revision passed"
    assert [c["fact_kind"] for c in r["claims"]] == ["suggestion"] and r["claims"][0]["refs"]["position.INR.unallocated_minor"] == 0
    assert r["usage"]["model_calls"] == 4 and r["usage"]["tokens"] == 480 and r["usage"]["cost"] == pytest.approx(4 * (100 * 1.0 + 20 * 2.0) / 1e6)
    assert d.requests[0]["auth"] == "Bearer sk-test-not-a-real-key" and d.requests[0]["body"]["model"] == "test-double-1"
    sent = json.dumps([q["body"] for q in d.requests])
    assert "998877665544" not in sent and "verifier_challenges" in sent
    tr = ok(client.get(f"/api/runs/{r['run_id']}/trace", headers=H(t)))["trace"]
    assert [x["source"] for x in tr] == ["model_mock", "model_mock", "model_mock", "deterministic"]
    assert tr[0]["cost"]["tokens"] == 120 and "sk-test" not in json.dumps(tr)
    assert ok(client.get("/api/me", headers=H(t)))["capabilities"]["provider"] == {**ok(client.get("/api/me", headers=H(t)))["capabilities"]["provider"], "kind": "model_mock", "key_present": True, "pricing": "configured"}


def test_model_asking_for_a_forbidden_tool_or_bad_args_falls_back(client, ws, double):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    double([J({"tool": "post_batch", "args": {}}), J({"tool": "receipt_history", "args": {"po_number": "77", "drop": "table"}})])
    assisted(client, ws)
    r = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert r["answer_source"] == "deterministic" and r["planner"] == "rules" and len(r["notes"]) == 2
    assert "not permitted" in r["notes"][0] and "rule planner" in r["notes"][1]
    assert tools_of(r) == ["position", "po_pending", "allocations", "duplicates"] and r["verifier"]["supported"] == 4


def test_provider_failure_retries_are_bounded_then_cooldown_and_fallback(client, ws, double):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    d = double([{"status": 500}, {"status": 503}, {"status": 500}])
    assisted(client, ws)
    r = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert len(d.requests) == 2, "one try plus one retry, then stop"
    assert r["answer_source"] == "deterministic" and "failed after 2 attempts" in r["notes"][0] and r["verifier"]["supported"] == 4
    r2 = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert len(d.requests) == 2 and "cooling down" in r2["notes"][0], "during cooldown the provider is not contacted"
    assert ok(client.get("/api/me", headers=H(t)))["capabilities"]["provider"]["cooling_down"] is True


def test_provider_timeout_rejection_and_ceilings(client, ws, double):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    d = double([{"sleep": 1.0, **J({"tool": "position", "args": {}})}, {"sleep": 1.0, **J({"tool": "position", "args": {}})}])
    assisted(client, ws)
    t0 = time.time()
    r = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert time.time() - t0 < 4 and r["answer_source"] == "deterministic" and "ReadTimeout" in r["notes"][0]
    d = double([{"status": 401}])
    r = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert len(d.requests) == 1 and "HTTP 401" in r["notes"][0], "a rejected key is not retried"
    d = double([{**J({"tool": "position", "args": {}}), "usage": {"prompt_tokens": 5000, "completion_tokens": 2000}}, J({"tool": "po_pending", "args": {}})])
    r = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert len(d.requests) == 1 and "token ceiling" in " ".join(r["notes"]) and r["usage"]["cost"] == "unknown", "unknown price stays unknown"
    assert tools_of(r)[0] == "position" and r["verifier"]["supported"] >= 3


def test_no_workspace_authorisation_means_no_model_call(client, ws, double):
    t = ws["preparer"]
    load_case(client, t, INPUTS)
    d = double([J({"tool": "position", "args": {}})])
    assisted(client, ws, authorised=False)
    r = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert d.requests == [] and r["answer_source"] == "deterministic" and "not authorised" in r["notes"][0]
    ok(client.put("/api/workspace/settings", headers=H(ws["admin"]), json={"mode": "offline", "llm_data_authorized": True}))
    r = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
    assert d.requests == [] and r["mode"] == "offline", "offline mode never calls the configured provider"


def test_replay_provider_is_labelled_replay(client, ws, monkeypatch, tmp_path):
    f = tmp_path / "recorded.jsonl"
    f.write_text("\n".join(json.dumps({"content": json.dumps(x)}) for x in [
        {"tool": "position", "args": {}}, {"final": {"claims": [{"text": "Unallocated is zero.", "refs": {"position.INR.unallocated_minor": 0}}]}}]))
    monkeypatch.setenv("LEDGER_LLM_PROVIDER", "replay")
    monkeypatch.setenv("LEDGER_LLM_REPLAY_FILE", str(f))
    get_settings.cache_clear()
    try:
        t = ws["preparer"]
        load_case(client, t, INPUTS)
        assisted(client, ws)
        r = ok(client.post("/api/ask", headers=H(t), json={"question": Q}))
        assert r["answer_source"] == "replay" and r["usage"]["tokens"] == 0 and r["claims"][0]["text"] == "Unallocated is zero."
        assert ok(client.get("/api/meta"))["provider"]["kind"] == "replay"
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_provider_units_cancel_ollama_shape_and_status(monkeypatch):
    from ledger.config import Settings
    s = Settings(llm_provider="ollama", llm_model="llama3.2:1b", llm_base_url="http://127.0.0.1:9", llm_max_retries=0, llm_timeout_s=0.2, llm_cooldown_s=0.01)
    p = providers.get_provider(s)
    assert isinstance(p, providers.Ollama) and providers.status(s)["configured"] is True
    ev = threading.Event()
    ev.set()
    with pytest.raises(providers.ProviderError) as e:
        p.complete([], providers.Budget(100, 1.0), cancel=ev)
    assert e.value.code == "cancelled"
    with pytest.raises(providers.ProviderError) as e:
        p.complete([], providers.Budget(100, 1.0))
    assert e.value.code == "unavailable"
    b = providers.Budget(max_tokens=10, max_cost=0.0)
    with pytest.raises(providers.ProviderError):
        b.check()
    assert providers.get_provider(Settings()) is None and providers.status(Settings())["configured"] is False
    assert providers.get_provider(Settings(llm_provider="huggingface", llm_model="x")) is None, "no key and no base url: not configured"
    hf = providers.get_provider(Settings(llm_provider="huggingface", llm_model="org/model", llm_api_key="k"))
    assert hf.base == "https://router.huggingface.co/v1" and hf.source == "model_live"
