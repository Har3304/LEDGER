"""Exception investigator + verifier.

Logical roles (docs/AGENTS.md): extractor (ingest.py), matcher (engine.py via runs.py), reviewer (batches.py),
investigator and verifier (here). The investigator may only call the read-only tools below. Two planners exist:

  * rule planner  - a fixed decision table whose branches depend on evidence already gathered. No model. Labelled
                    'deterministic' in every trace. This is what offline mode uses.
  * model planner - a bounded loop where a model picks the next tool as JSON. Used only in assisted/bounded mode,
                    with a configured provider and workspace authorisation. Labelled by provider source.

Every answer is a list of claims, each tied to an evidence reference. The verifier recomputes each claim from the
evidence and challenges anything unsupported, including false premises in the question. No hidden reasoning is
requested, stored or shown: traces hold the decision, tool, sanitised parameters and results only.
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .config import get_settings
from .engine import evaluate
from .money import fmt, to_minor
from .providers import Budget, Provider, ProviderError
from .state import DEFAULT_POLICIES, balances, build_snapshot, journal_totals, policy_from
from .util import new_id, now

MAX_STEPS = 6


class NoArgs(BaseModel):
    model_config = {"extra": "forbid"}


class PoArgs(BaseModel):
    model_config = {"extra": "forbid"}
    po_number: str


class RecordArgs(BaseModel):
    model_config = {"extra": "forbid"}
    type: str
    id: str


def _policy(ws: m.Workspace):
    return policy_from((ws.policy or {}).get("policies", DEFAULT_POLICIES)["a"])


def t_position(db: Session, ws: m.Workspace, a: NoArgs) -> dict:
    bal = balances(db, ws.id)
    prop = evaluate(build_snapshot(db, ws.id), _policy(ws))
    facts: dict[str, Any] = {}
    for c in sorted(set(bal["by_currency"]) | set(prop["summary"])):
        b, p = bal["by_currency"].get(c, {}), prop["summary"].get(c, {})
        pay = b.get("payments_minor", 0)
        alloc = b.get("allocated_minor", 0) + p.get("allocated_minor", 0)
        facts.update({f"position.{c}.payments_minor": pay, f"position.{c}.posted_allocated_minor": b.get("allocated_minor", 0),
                      f"position.{c}.proposed_allocated_minor": p.get("allocated_minor", 0),
                      f"position.{c}.unallocated_minor": pay - alloc - b.get("accepted_discrepancy_minor", 0) - p.get("accepted_discrepancy_minor", 0),
                      f"position.{c}.pending_receipt_minor": b.get("pending_receipt_minor", 0),
                      f"position.{c}.quarantined_count": b.get("quarantined_count", 0)})
    return {"facts": facts, "records": []}


def t_po_pending(db: Session, ws: m.Workspace, a: NoArgs) -> dict:
    facts: dict[str, Any] = {}
    recs = []
    last = {(r.po_number, r.line_no): r.valid_from for r in db.scalars(
        select(m.Receipt).where(m.Receipt.workspace_id == ws.id, m.Receipt.valid_to.is_(None)).order_by(m.Receipt.valid_from))}
    for row in balances(db, ws.id)["three_way"]:
        if not row.get("po_line_id"):
            continue
        k = f"po.{row['po_number']}.{row['line_no']}"
        for f in ("ordered_qty", "received_qty", "pending_qty", "unit_price_minor", "pending_minor", "currency", "status"):
            facts[f"{k}.{f}"] = row[f]
        facts[f"{k}.last_receipt_at"] = last.get((row["po_number"], row["line_no"]))
        recs.append(f"po_line:{row['po_line_id']}")
    return {"facts": facts, "records": recs}


def t_receipt_history(db: Session, ws: m.Workspace, a: PoArgs) -> dict:
    rows = list(db.scalars(select(m.Receipt).where(m.Receipt.workspace_id == ws.id, m.Receipt.po_number == a.po_number,
                                                   m.Receipt.valid_to.is_(None)).order_by(m.Receipt.valid_from)))
    k = f"receipts.{a.po_number}"
    facts: dict[str, Any] = {f"{k}.count": len(rows)}
    for n, r in enumerate(rows, 1):
        facts[f"{k}.{n}.qty"], facts[f"{k}.{n}.recorded_at"], facts[f"{k}.{n}.received_date"] = r.qty, r.valid_from, r.received_date
    return {"facts": facts, "records": [f"receipt:{r.id}" for r in rows]}


def t_allocations(db: Session, ws: m.Workspace, a: NoArgs) -> dict:
    _, _, active = journal_totals(db, ws.id)
    prop = evaluate(build_snapshot(db, ws.id), _policy(ws))
    inv = {i.id: i for i in db.scalars(select(m.Invoice).where(m.Invoice.workspace_id == ws.id))}
    bank = {b.id: b for b in db.scalars(select(m.BankLine).where(m.BankLine.workspace_id == ws.id))}
    pairs = [(r.bank_line_id, r.invoice_id, r.amount_minor, "posted") for r in active if r.invoice_id]
    pairs += [(x["bank_id"], x["invoice_id"], x["amount_minor"], "proposed") for g in prop["groups"] for x in g["allocations"]]
    facts: dict[str, Any] = {"alloc.count": len(pairs), "alloc.to_quarantined_count": sum(1 for p in pairs if inv[p[1]].status == "quarantined")}
    recs = []
    for n, (b, i, amt, state) in enumerate(sorted(pairs, key=lambda p: (bank[p[0]].seq, inv[p[1]].seq)), 1):
        facts[f"alloc.{n}.amount_minor"], facts[f"alloc.{n}.state"] = amt, state
        facts[f"alloc.{n}.invoice_number"], facts[f"alloc.{n}.bank_amount_minor"] = inv[i].number, bank[b].amount_minor
        facts[f"alloc.{n}.currency"] = bank[b].currency
        recs += [f"bank_line:{b}", f"invoice:{i}"]
    return {"facts": facts, "records": sorted(set(recs))}


def t_duplicates(db: Session, ws: m.Workspace, a: NoArgs) -> dict:
    rows = list(db.scalars(select(m.Invoice).where(m.Invoice.workspace_id == ws.id, m.Invoice.status == "quarantined",
                                                   m.Invoice.valid_to.is_(None)).order_by(m.Invoice.seq)))
    facts: dict[str, Any] = {"dup.count": len(rows)}
    for n, r in enumerate(rows, 1):
        facts[f"dup.{n}.number"], facts[f"dup.{n}.total_minor"], facts[f"dup.{n}.reason"] = r.number, r.total_minor, r.dup_reason
        facts[f"dup.{n}.currency"] = r.currency
    return {"facts": facts, "records": [f"invoice:{r.id}" for r in rows]}


def t_exceptions(db: Session, ws: m.Workspace, a: NoArgs) -> dict:
    prop = evaluate(build_snapshot(db, ws.id), _policy(ws))
    facts: dict[str, Any] = {"exceptions.count": len(prop["exceptions"])}
    for e in prop["exceptions"]:
        facts[f"exceptions.by_type.{e['type']}"] = facts.get(f"exceptions.by_type.{e['type']}", 0) + 1
    return {"facts": facts, "records": [f"{e['subject_type']}:{e['subject_id']}" for e in prop["exceptions"] if e["subject_id"]]}


def t_record(db: Session, ws: m.Workspace, a: RecordArgs) -> dict:
    model = {"invoice": m.Invoice, "bank_line": m.BankLine, "po_line": m.POLine}.get(a.type)
    obj = db.get(model, a.id) if model else None
    if obj is None or obj.workspace_id != ws.id:
        return {"facts": {"record.found": False}, "records": []}
    facts: dict[str, Any] = {"record.found": True, "record.type": a.type}
    for f in ("number", "total_minor", "status", "dup_reason", "amount_minor", "currency", "po_number", "qty", "unit_price_minor", "posting_date"):
        if hasattr(obj, f):
            facts[f"record.{f}"] = getattr(obj, f)
    return {"facts": facts, "records": [f"{a.type}:{a.id}"]}


TOOLS: dict[str, tuple] = {
    "position": (t_position, NoArgs, "Payments, allocated, unallocated, pending-receipt and quarantine totals per currency."),
    "po_pending": (t_po_pending, NoArgs, "Ordered, received and pending quantity and amount per purchase-order line."),
    "receipt_history": (t_receipt_history, PoArgs, "Receipts recorded for one purchase order, in order of recording."),
    "allocations": (t_allocations, NoArgs, "Every payment-to-invoice allocation, posted or proposed."),
    "duplicates": (t_duplicates, NoArgs, "Quarantined duplicate invoices."),
    "exceptions": (t_exceptions, NoArgs, "Open exception counts by type."),
    "record": (t_record, RecordArgs, "Fields of one selected record."),
}


def sanitize(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: ("[redacted]" if re.search(r"account|iban|token|key|password|secret", k, re.I) else sanitize(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize(v) for v in obj[:50]]
    if isinstance(obj, str):
        return re.sub(r"\b\d{9,18}\b", "[redacted-number]", obj)[:300]
    return obj


def topic_of(q: str) -> str:
    ql = q.lower()
    if re.search(r"pending|receipt|received|hold|unit", ql):
        return "pending"
    if re.search(r"duplicate|quarantin|copy|twice", ql):
        return "duplicate"
    if re.search(r"unmatched|unexplained|residual|unallocated|exception", ql):
        return "unmatched"
    return "general"


def rule_next(topic: str, ev: dict, done: list[str], previous: dict | None, selected: dict | None) -> tuple[str | None, dict, str]:
    """Fixed decision table. Returns (tool, args, decision label). Branches read evidence gathered so far."""
    if "position" not in done:
        return "position", {}, "start from the workspace position"
    pending = sum(v for k, v in ev.items() if k.endswith(".pending_receipt_minor") and k.startswith("position."))
    if topic == "pending":
        if "po_pending" not in done and "exceptions" not in done:
            if pending > 0:
                return "po_pending", {}, "position shows a pending-receipt amount, so inspect purchase-order lines"
            return "exceptions", {}, "position shows nothing pending, so look at open exceptions instead"
        if "po_pending" in done and "receipt_history" not in done and previous:
            changed = sorted({k.split(".")[1] for k, v in ev.items() if k.endswith(".last_receipt_at") and v and v > previous["at"]})
            if changed:
                return "receipt_history", {"po_number": changed[0]}, "a receipt was recorded after the previous answer, so read the receipt history"
        if "allocations" not in done:
            return "allocations", {}, "confirm independently that the payment is fully allocated"
        if "duplicates" not in done and any(v for k, v in ev.items() if k.endswith(".quarantined_count")):
            return "duplicates", {}, "a quarantined invoice exists, so confirm it absorbed no payment"
        return None, {}, "enough evidence to answer"
    if topic == "duplicate":
        for tool in ("duplicates", "allocations"):
            if tool not in done:
                return tool, {}, f"gather {tool}"
        return None, {}, "enough evidence to answer"
    if selected and "record" not in done:
        return "record", {"type": selected.get("type", ""), "id": selected.get("id", "")}, "read the selected record"
    if "exceptions" not in done:
        return "exceptions", {}, "list open exceptions"
    if "allocations" not in done:
        return "allocations", {}, "list allocations"
    return None, {}, "enough evidence to answer"


def compose(topic: str, ev: dict, previous: dict | None) -> list[dict]:
    """Build the answer as claims computed from evidence. Each claim names the evidence it rests on."""
    claims: list[dict] = []
    for c in sorted({k.split(".")[1] for k in ev if k.startswith("position.")}):
        p = f"position.{c}"
        claims.append({"text": f"Payments total {fmt(ev[p + '.payments_minor'], c)}; {fmt(ev[p + '.unallocated_minor'], c)} is unallocated.",
                       "refs": {p + ".payments_minor": ev[p + ".payments_minor"], p + ".unallocated_minor": ev[p + ".unallocated_minor"]}})
    for k in sorted(k for k in ev if k.startswith("po.") and k.endswith(".pending_minor") and ev[k] > 0):
        base = k[: -len(".pending_minor")]
        _, po, line = base.split(".", 2)
        c = ev[base + ".currency"]
        claims.append({"text": f"Order {po} line {line}: {ev[base + '.ordered_qty']} ordered, {ev[base + '.received_qty']} received, so "
                               f"{ev[base + '.pending_qty']} x {fmt(ev[base + '.unit_price_minor'], c)} = {fmt(ev[k], c)} is held pending receipt.",
                       "refs": {k: ev[k], base + ".ordered_qty": ev[base + ".ordered_qty"], base + ".received_qty": ev[base + ".received_qty"]}})
    if topic == "pending" and "alloc.count" in ev:
        nums = [ev[f"alloc.{n}.invoice_number"] for n in range(1, ev["alloc.count"] + 1)]
        claims.append({"text": f"The pending amount is a goods-receipt hold on a purchase order. It is separate from the payment, which is allocated to "
                               f"invoice(s) {', '.join(nums) or 'none'}.", "refs": {"alloc.count": ev["alloc.count"]}})
    if "dup.count" in ev and ev["dup.count"]:
        claims.append({"text": f"{ev['dup.count']} duplicate invoice(s) are quarantined; {ev.get('alloc.to_quarantined_count', 0)} allocation(s) touch a quarantined invoice.",
                       "refs": {"dup.count": ev["dup.count"], **({"alloc.to_quarantined_count": ev["alloc.to_quarantined_count"]} if "alloc.to_quarantined_count" in ev else {})}})
    for k in sorted(k for k in ev if k.startswith("receipts.") and k.endswith(".count")):
        po = k.split(".")[1]
        n = ev[k]
        if n and previous is not None:
            now_pending = sum(v for kk, v in ev.items() if kk.startswith(f"po.{po}.") and kk.endswith(".pending_minor"))
            claims.append({"text": f"Order {po} now has {n} receipt(s); the latest (quantity {ev[f'{k[:-6]}.{n}.qty']}) was recorded after the previous answer. "
                                   f"Pending was {previous['pending_minor']} minor units then and is {now_pending} now.",
                           "refs": {k: n, f"{k[:-6]}.{n}.qty": ev[f"{k[:-6]}.{n}.qty"]}})
    if "exceptions.count" in ev:
        kinds = ", ".join(f"{k.split('.')[-1]} x{v}" for k, v in sorted(ev.items()) if k.startswith("exceptions.by_type."))
        claims.append({"text": f"{ev['exceptions.count']} open exception(s): {kinds or 'none'}.", "refs": {"exceptions.count": ev["exceptions.count"]}})
    if ev.get("record.found"):
        fields = ", ".join(f"{k[7:]}={v}" for k, v in sorted(ev.items()) if k.startswith("record.") and k not in ("record.found",))
        claims.append({"text": f"Selected record: {fields}.", "refs": {"record.found": True}})
    return claims


def verify(question: str, topic: str, claims: list[dict], ev: dict, base_ccy: str) -> dict:
    """Verifier: every referenced value must equal gathered evidence; question premises are checked against evidence."""
    challenges, kept = [], []
    for c in claims:
        refs = c.get("refs") or {}
        bad = [r for r, v in refs.items() if r not in ev or ev[r] != v]
        if not refs:
            challenges.append({"kind": "unsupported_claim", "claim": c.get("text", "")[:200], "reason": "claim cites no evidence"})
        elif bad:
            challenges.append({"kind": "unsupported_claim", "claim": c.get("text", "")[:200],
                               "reason": "cited value differs from evidence or reference does not exist", "refs": bad})
        else:
            kept.append(c)
    if topic == "pending":
        actual = sum(v for k, v in ev.items() if k.startswith(f"position.{base_ccy}.") and k.endswith("pending_receipt_minor"))
        for raw in re.findall(r"(?:\u20b9|INR|Rs\.?|\$|USD)\s*([\d,]+(?:\.\d+)?)", question):
            try:
                stated = to_minor(raw, base_ccy)
            except ValueError:
                continue
            if f"position.{base_ccy}.pending_receipt_minor" in ev and stated != actual:
                challenges.append({"kind": "question_premise", "stated_minor": stated, "evidence_minor": actual,
                                   "refs": [f"position.{base_ccy}.pending_receipt_minor"],
                                   "reason": f"the question says {fmt(stated, base_ccy)} is pending; evidence shows {fmt(actual, base_ccy)}"})
    if ev.get("alloc.to_quarantined_count"):
        challenges.append({"kind": "control_breach", "reason": "an allocation touches a quarantined invoice", "refs": ["alloc.to_quarantined_count"]})
    return {"checked": len(claims), "supported": len(kept), "challenges": challenges, "kept": kept}


SYSTEM = ("You are an exception investigator for an accounts-payable reconciliation tool. You may only call the listed read-only tools. "
          "Reply with ONE JSON object and nothing else. To call a tool: {\"tool\": name, \"args\": {...}}. To finish: "
          "{\"final\": {\"claims\": [{\"text\": sentence, \"refs\": {evidence_key: value}}]}}. Every claim must cite evidence keys exactly "
          "as returned by tools, with their values. Do not state anything the evidence does not show. Do not include reasoning.")


def _parse_model(text: str) -> dict:
    mm = re.search(r"\{.*\}", text, re.S)
    if not mm:
        raise ValueError("no JSON object in model output")
    obj = json.loads(mm.group(0))
    if not isinstance(obj, dict):
        raise ValueError("model output is not an object")
    return obj


def investigate(db: Session, ws: m.Workspace, user_id: str, question: str, selected: dict | None,
                provider: Provider | None = None, cancel: threading.Event | None = None) -> dict:
    s = get_settings()
    question = question.strip()[:500]
    topic = topic_of(question)
    qkey = re.sub(r"[^a-z]+", " ", re.sub(r"[\d,.]+", "", question.lower())).strip()
    prev_run = db.scalars(select(m.Run).where(m.Run.workspace_id == ws.id, m.Run.kind == "investigation", m.Run.status == "succeeded")
                          .order_by(m.Run.created_at.desc())).first()
    previous = None
    if prev_run and prev_run.result and prev_run.params.get("qkey") == qkey:
        previous = {"at": prev_run.created_at, "run_id": prev_run.id, "pending_minor": prev_run.result.get("pending_minor", 0),
                    "tools": prev_run.result.get("tools", [])}
    use_model = provider is not None and ws.mode in ("assisted", "bounded") and ws.llm_data_authorized
    run = m.Run(id=new_id(), workspace_id=ws.id, kind="investigation", status="running", mode=ws.mode, step_mode=False,
                params={"question": question, "qkey": qkey, "selected": selected, "planner": "model" if use_model else "rules"},
                checkpoint={}, created_by=user_id, created_at=now(), updated_at=now())
    db.add(run)
    db.flush()
    ev: dict[str, Any] = {}
    done: list[str] = []
    records: set[str] = set()
    budget = Budget(s.llm_max_tokens_per_run, s.llm_max_cost_per_run)
    notes: list[str] = []
    step = 0
    messages = [{"role": "system", "content": SYSTEM + " Tools: " + json.dumps({k: {"description": v[2], "args": list(v[1].model_fields)} for k, v in TOOLS.items()})},
                {"role": "user", "content": json.dumps({"question": question, "selected": sanitize(selected), "previous_answer": previous})}]
    model_claims: list[dict] | None = None
    failures = 0

    def trace(role: str, decision: str, tool: str | None, params: dict, result: dict, t0: float, source: str, cost: dict) -> None:
        nonlocal step
        step += 1
        db.add(m.Trace(workspace_id=ws.id, run_id=run.id, role=role, step=step, decision=decision[:300], tool=tool, params=sanitize(params),
                       result=sanitize(result), evidence=sorted(result.get("records", []))[:30] if isinstance(result, dict) else [],
                       duration_ms=round((time.perf_counter() - t0) * 1000, 2), cost=cost, source=source, ts=now()))

    def call_tool(name: str, args: dict, decision: str, source: str, cost: dict) -> dict:
        t0 = time.perf_counter()
        fn, model, _ = TOOLS[name]
        out = fn(db, ws, model(**args))
        ev.update(out["facts"])
        records.update(out["records"])
        done.append(name)
        trace("investigator", decision, name, args, {"facts": out["facts"], "records": out["records"]}, t0, source, cost)
        return out

    zero = {"tokens": 0, "amount": 0, "note": "deterministic, no model call"}
    while len(done) < MAX_STEPS:
        if cancel is not None and cancel.is_set():
            notes.append("cancelled by the user")
            break
        if use_model and failures < 2:
            t0 = time.perf_counter()
            try:
                comp = provider.complete(messages, budget, cancel=cancel)  # type: ignore[union-attr]
                cost = {"tokens": (comp.tokens_in or 0) + (comp.tokens_out or 0), "amount": comp.cost if comp.cost is not None else "unknown",
                        "model": comp.model, "latency_ms": comp.latency_ms}
                obj = _parse_model(comp.text)
                if "final" in obj:
                    model_claims = [c for c in (obj["final"].get("claims") or []) if isinstance(c, dict)]
                    trace("investigator", "model returned a final answer", None, {}, {"claims": len(model_claims), "records": []}, t0, comp.source, cost)
                    break
                name = obj.get("tool")
                if name not in TOOLS:
                    raise ValueError(f"model asked for a tool that is not permitted: {str(name)[:40]}")
                out = call_tool(name, obj.get("args") or {}, f"model selected {name}", comp.source, cost)
                messages += [{"role": "assistant", "content": json.dumps({"tool": name, "args": obj.get("args") or {}})},
                             {"role": "user", "content": json.dumps({"tool_result": sanitize(out["facts"])})}]
                continue
            except (ProviderError, ValueError, ValidationError, json.JSONDecodeError) as e:
                failures += 1
                msg = e.message if isinstance(e, ProviderError) else str(e)[:160]
                notes.append(f"model step failed ({msg}); " + ("retrying" if failures < 2 else "continuing with the rule planner"))
                trace("investigator", "model step failed", None, {}, {"error": msg, "records": []}, t0, provider.source, {"tokens": 0, "amount": 0})  # type: ignore[union-attr]
                if isinstance(e, ProviderError) and e.code in ("token_ceiling", "cost_ceiling", "cooldown", "unavailable", "cancelled", "provider_rejected"):
                    failures = 2
                continue
        tool, args, decision = rule_next(topic, ev, done, previous, selected)
        if tool is None:
            break
        call_tool(tool, args, decision, "deterministic", zero)

    t0 = time.perf_counter()
    source = "deterministic"
    claims = compose(topic, ev, previous)
    result_v = verify(question, topic, claims, ev, ws.base_currency)
    if model_claims is not None:
        mv = verify(question, topic, model_claims, ev, ws.base_currency)
        if mv["challenges"] and failures < 2 and use_model:
            try:  # one bounded revision round
                messages += [{"role": "user", "content": json.dumps({"verifier_challenges": mv["challenges"], "instruction": "revise the final answer"})}]
                comp = provider.complete(messages, budget, cancel=cancel)  # type: ignore[union-attr]
                revised = [c for c in (_parse_model(comp.text).get("final", {}).get("claims") or []) if isinstance(c, dict)]
                mv2 = verify(question, topic, revised, ev, ws.base_currency)
                mv2["challenges"] = [{**c, "round": 1} for c in mv["challenges"]] + [{**c, "round": 2} for c in mv2["challenges"]]
                mv = mv2
            except (ProviderError, ValueError, json.JSONDecodeError) as e:
                notes.append(f"revision failed ({str(e)[:120]}); unsupported claims were removed")
        if mv["kept"]:
            claims, result_v, source = mv["kept"], mv, provider.source  # type: ignore[union-attr]
        else:
            notes.append("no model claim survived verification; the answer below was computed by the rule planner")
            result_v["challenges"] = mv["challenges"] + result_v["challenges"]
    trace("verifier", "recompute each claim from evidence and check the question's premises", "agents.verify", {"claims": result_v["checked"]},
          {"supported": result_v["supported"], "challenges": result_v["challenges"], "records": []}, t0, "deterministic", zero)
    pending = sum(v for k, v in ev.items() if k.startswith("position.") and k.endswith(".pending_receipt_minor"))
    proposals = []
    for k in sorted(k for k in ev if k.startswith("po.") and k.endswith(".pending_qty") and ev[k] not in ("0", "0.0")):
        _, po, line, _ = k.split(".", 3)
        proposals.append({"action": "record_receipt", "label": f"Record goods received for order {po} (needs a goods-received note)",
                          "params": {"po_number": po, "line_no": line, "qty": "1"}, "requires": "import", "preview_only_until_confirmed": True})
    result = {
        "run_id": run.id, "question": question, "topic": topic, "planner": "model" if (use_model and source != "deterministic") else "rules",
        "answer_source": source, "claims": [{"text": c["text"], "refs": c["refs"], "fact_kind": "suggestion"} for c in result_v["kept"]] if model_claims is not None and source != "deterministic"
        else [{"text": c["text"], "refs": c["refs"], "fact_kind": "calculated"} for c in claims],
        "verifier": {"checked": result_v["checked"], "supported": result_v["supported"], "challenges": result_v["challenges"]},
        "tools": done, "tools_previous": previous["tools"] if previous else None, "previous_run_id": previous["run_id"] if previous else None,
        "evidence_records": sorted(records), "pending_minor": pending, "notes": notes, "proposals": proposals,
        "usage": {"model_calls": budget.calls, "tokens": budget.tokens, "cost": budget.cost if budget.cost is not None else "unknown", "calls": budget.log},
        "human_decision": None,
    }
    run.result, run.status, run.updated_at = result, "succeeded", now()
    db.flush()
    return result


def suggestions(db: Session, ws: m.Workspace, selected: dict | None) -> list[str]:
    """Suggested questions derived from the selected record and the live position (no canned numbers)."""
    bal = balances(db, ws.id)
    c = ws.base_currency
    pending = bal["by_currency"].get(c, {}).get("pending_receipt_minor", 0)
    out = []
    t = (selected or {}).get("type")
    if t == "invoice":
        inv = db.get(m.Invoice, selected.get("id", ""))  # type: ignore[union-attr]
        if inv and inv.workspace_id == ws.id:
            out.append(f"Why is invoice {inv.number} quarantined as a duplicate?" if inv.status == "quarantined" else f"Which payment settles invoice {inv.number}?")
    elif t == "bank_line":
        out.append("Why is this payment unmatched or matched the way it is?")
        out.append("Could this payment be a duplicate of an earlier one?")
    if pending or t == "po_line":
        out.append(f"Why is {fmt(pending, c)} pending when the payment balances?")
    if bal["by_currency"].get(c, {}).get("quarantined_count"):
        out.append("Did any duplicate invoice absorb a payment?")
    out.append("What exceptions are still open before close?")
    return out[:4]
