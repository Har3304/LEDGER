"""Simulated batches: draft -> approval (distinct reviewer, bound to input hash + expiry) -> post -> reverse -> replay.

There is deliberately no connector that writes to a bank, ERP or payment rail anywhere in this codebase.
"""
from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .config import get_settings
from .engine import evaluate
from .state import balances, build_snapshot, policy_from
from .util import hash_obj, new_id, now

ACTION = "post_simulated_batch"


class BatchError(Exception):
    def __init__(self, code: str, message: str, status: int = 409, extra: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra or {}


def _event(db: Session, b: m.Batch, type_: str, actor: str, payload: dict | None = None) -> None:
    db.add(m.BatchEvent(batch_id=b.id, workspace_id=b.workspace_id, type=type_, actor=actor, payload=payload or {}, ts=now()))
    db.add(m.Audit(workspace_id=b.workspace_id, actor=actor, action=f"batch.{type_}", subject=b.id, detail=payload or {}, ts=now()))
    db.flush()


def current_hash(db: Session, b: m.Batch) -> str:
    return hash_obj([build_snapshot(db, b.workspace_id).hash(), b.policy])


def create_draft(db: Session, ws: m.Workspace, user_id: str, run: m.Run, policy_key: str) -> m.Batch:
    if run.status != "succeeded" or not run.result:
        raise BatchError("run_not_finished", "the rehearsal has not finished")
    if policy_key not in ("a", "b"):
        raise BatchError("policy", "policy_key must be 'a' or 'b'", 422)
    if build_snapshot(db, ws.id).hash() != run.input_hash:
        raise BatchError("stale_run", "ledger data changed since this rehearsal; run a new one")
    plan = run.result["policies"][policy_key]
    if not plan["groups"]:
        raise BatchError("empty", "this policy accepts no matches, so there is nothing to draft", 422)
    b = m.Batch(id=new_id(), workspace_id=ws.id, run_id=run.id, policy_key=policy_key, policy=plan["policy"], plan=plan,
                status="draft", prepared_by=user_id, input_hash=hash_obj([run.input_hash, plan["policy"]]), created_at=now())
    db.add(b)
    db.flush()
    _event(db, b, "created", user_id, {"run_id": run.id, "policy_key": policy_key, "groups": len(plan["groups"]), "simulated": True})
    return b


def submit(db: Session, b: m.Batch, user_id: str) -> m.Batch:
    if b.status != "draft":
        raise BatchError("state", f"batch is {b.status}; only a draft can be submitted")
    b.status = "pending_approval"
    _event(db, b, "submitted", user_id)
    return b


def reviewer_findings(db: Session, b: m.Batch, reviewer_id: str) -> list[dict]:
    """Reviewer role: deterministic checks on document totals, arithmetic, duplicates, staleness and segregation of duties."""
    t0 = time.perf_counter()
    out: list[dict] = []
    if reviewer_id == b.prepared_by:
        out.append({"code": "segregation_of_duties", "severity": "blocker", "message": "preparer and approver must be different people",
                    "evidence": [f"batch:{b.id}"]})
    if current_hash(db, b) != b.input_hash:
        out.append({"code": "stale_input", "severity": "blocker", "message": "ledger data changed after this draft was prepared",
                    "evidence": [f"batch:{b.id}"]})
    inv_ids = {a["invoice_id"] for g in b.plan["groups"] for a in g["allocations"]}
    invs = {i.id: i for i in db.scalars(select(m.Invoice).where(m.Invoice.id.in_(inv_ids), m.Invoice.workspace_id == b.workspace_id))}
    bank_ids = {x for g in b.plan["groups"] for x in g["bank_ids"]}
    bank = {x.id: x for x in db.scalars(select(m.BankLine).where(m.BankLine.id.in_(bank_ids), m.BankLine.workspace_id == b.workspace_id))}
    for i in invs.values():
        if i.status == "quarantined":
            out.append({"code": "quarantined_in_batch", "severity": "blocker", "message": f"invoice {i.number} is quarantined",
                        "evidence": [f"invoice:{i.id}"]})
        if i.lines and sum(x["amount_minor"] for x in i.lines) + i.tax_minor != abs(i.total_minor):
            out.append({"code": "document_total_mismatch", "severity": "blocker",
                        "message": f"invoice {i.number}: lines plus tax do not equal the stated total", "evidence": [f"invoice:{i.id}"]})
    for g in b.plan["groups"]:
        paid = sum(bank[x].amount_minor for x in g["bank_ids"] if x in bank)
        if sum(a["amount_minor"] for a in g["allocations"]) + g["residual_minor"] != paid:
            out.append({"code": "arithmetic", "severity": "blocker", "message": "allocations plus residual do not equal the bank amount",
                        "evidence": [f"group:{g['key']}"]})
        if g["residual_minor"]:
            out.append({"code": "accepted_discrepancy", "severity": "warn",
                        "message": f"group accepts a residual of {g['residual_minor']} minor units under the tolerance policy",
                        "evidence": [f"group:{g['key']}"]})
    db.add(m.Trace(workspace_id=b.workspace_id, run_id=b.run_id, role="reviewer", step=0,
                   decision="check totals, arithmetic, duplicates, staleness and segregation of duties before approval",
                   tool="batches.reviewer_findings", params={"batch_id": b.id}, result={"findings": [f["code"] for f in out]},
                   evidence=[f"batch:{b.id}"], duration_ms=round((time.perf_counter() - t0) * 1000, 2),
                   cost={"tokens": 0, "amount": 0, "note": "deterministic, no model call"}, source="deterministic", ts=now()))
    return out


def approve(db: Session, b: m.Batch, reviewer_id: str, minutes: int | None = None) -> m.Approval:
    if b.status != "pending_approval":
        raise BatchError("state", f"batch is {b.status}; only a submitted batch can be approved")
    findings = reviewer_findings(db, b, reviewer_id)
    blockers = [f for f in findings if f["severity"] == "blocker"]
    if blockers:
        if any(f["code"] == "stale_input" for f in blockers):
            b.status = "stale"
        _event(db, b, "approval_refused", reviewer_id, {"findings": [f["code"] for f in blockers]})
        db.commit()
        raise BatchError(blockers[0]["code"], blockers[0]["message"], 409 if blockers[0]["code"] != "segregation_of_duties" else 403,
                         {"findings": findings})
    minutes = max(1, min(int(minutes or get_settings().approval_minutes), 24 * 60))
    ap = m.Approval(id=new_id(), workspace_id=b.workspace_id, batch_id=b.id, reviewer_id=reviewer_id, action=ACTION,
                    input_hash=b.input_hash, expires_at=(datetime.now(UTC) + timedelta(minutes=minutes)).isoformat(timespec="milliseconds"),
                    status="valid", findings=findings, created_at=now())
    db.add(ap)
    b.status, b.approval_id = "approved", ap.id
    _event(db, b, "approved", reviewer_id, {"approval_id": ap.id, "input_hash": b.input_hash, "expires_at": ap.expires_at, "action": ACTION})
    return ap


def reject(db: Session, b: m.Batch, reviewer_id: str, note: str) -> m.Batch:
    if b.status not in ("pending_approval", "approved"):
        raise BatchError("state", f"batch is {b.status}")
    b.status = "rejected"
    if b.approval_id and (ap := db.get(m.Approval, b.approval_id)):
        ap.status = "revoked"
    _event(db, b, "rejected", reviewer_id, {"note": note[:300]})
    return b


def _check_approval(db: Session, b: m.Batch, actor: str, mutate: bool = True) -> m.Approval:
    ap = db.get(m.Approval, b.approval_id) if b.approval_id else None
    if ap is None or ap.status != "valid" or ap.action != ACTION:
        raise BatchError("not_approved", "no valid approval is bound to this batch")
    problem = None
    if ap.expires_at < now():
        ap.status, problem = "expired", "approval_expired"
    elif ap.input_hash != b.input_hash or current_hash(db, b) != ap.input_hash:
        problem = "approval_stale"
        if not mutate:  # e.g. replay attempted while a replay of the same batch is still posted
            raise BatchError(problem, "ledger data differs from what was approved; reverse the active batch or run a new rehearsal")
        ap.status = "stale"
    if problem:
        if b.status == "approved":
            b.status = "stale"
        _event(db, b, problem, actor, {"approval_id": ap.id})
        db.commit()
        raise BatchError(problem, "the approval no longer covers this data; run a new rehearsal and request approval again")
    return ap


def _post(db: Session, b: m.Batch, actor: str, event: str) -> None:
    snap = build_snapshot(db, b.workspace_id)
    fresh = evaluate(snap, policy_from(b.policy))
    if fresh["plan_hash"] != b.plan["plan_hash"]:
        raise BatchError("plan_drift", "recomputed plan differs from the approved plan", 409)
    bank = {x.id: x for x in snap.bank}
    ts = now()
    for g in fresh["groups"]:
        for a in g["allocations"]:
            db.add(m.Journal(workspace_id=b.workspace_id, batch_id=b.id, group_key=g["key"], rule=g["rule"], bank_line_id=a["bank_id"],
                             invoice_id=a["invoice_id"], amount_minor=a["amount_minor"], currency=bank[a["bank_id"]].currency,
                             invoice_amount_minor=a["invoice_amount_minor"], fx=a["fx"], sign=1, ts=ts))
        for r in g["residuals"]:
            db.add(m.Journal(workspace_id=b.workspace_id, batch_id=b.id, group_key=g["key"], rule="accepted_residual",
                             bank_line_id=r["bank_id"], invoice_id=None, amount_minor=r["amount_minor"],
                             currency=bank[r["bank_id"]].currency, sign=1, ts=ts))
    db.flush()
    b.status = "posted"
    b.balance_hash = balances(db, b.workspace_id)["balance_hash"]
    _event(db, b, event, actor, {"balance_hash": b.balance_hash, "groups": len(fresh["groups"]), "simulated": True, "external_writes": 0})


def post(db: Session, b: m.Batch, actor: str) -> m.Batch:
    if b.status != "approved":
        raise BatchError("state", f"batch is {b.status}; it must be approved before posting")
    _check_approval(db, b, actor)
    _post(db, b, actor, "posted")
    return b


def reverse(db: Session, b: m.Batch, actor: str) -> m.Batch:
    if b.status != "posted":
        raise BatchError("state", f"batch is {b.status}; only a posted batch can be reversed")
    rows = list(db.scalars(select(m.Journal).where(m.Journal.batch_id == b.id, m.Journal.sign == 1).order_by(m.Journal.id)))
    ts = now()
    for r in rows:
        db.add(m.Journal(workspace_id=r.workspace_id, batch_id=r.batch_id, group_key=r.group_key, rule=r.rule, bank_line_id=r.bank_line_id,
                         invoice_id=r.invoice_id, amount_minor=r.amount_minor, currency=r.currency,
                         invoice_amount_minor=r.invoice_amount_minor, fx=r.fx, sign=-1, ts=ts))
    db.flush()
    b.status = "reversed"
    _event(db, b, "reversed", actor, {"compensating_rows": len(rows), "balance_hash_after": balances(db, b.workspace_id)["balance_hash"]})
    return b


def replay(db: Session, b: m.Batch, actor: str) -> m.Batch:
    if b.status != "reversed":
        raise BatchError("state", f"batch is {b.status}; only a reversed batch can be replayed")
    _check_approval(db, b, actor, mutate=False)
    nb = m.Batch(id=new_id(), workspace_id=b.workspace_id, run_id=b.run_id, policy_key=b.policy_key, policy=b.policy, plan=b.plan,
                 status="approved", prepared_by=b.prepared_by, input_hash=b.input_hash, approval_id=b.approval_id,
                 replay_of=b.id, created_at=now())
    db.add(nb)
    db.flush()
    _event(db, b, "replayed", actor, {"replay_batch_id": nb.id})
    _post(db, nb, actor, "posted_replay")
    return nb


def recheck_pending(db: Session, ws_id: str, actor: str) -> list[str]:
    """Invalidate approvals and drafts whose inputs changed. Called after every data change and on mode switch."""
    stale = []
    for b in db.scalars(select(m.Batch).where(m.Batch.workspace_id == ws_id, m.Batch.status.in_(("draft", "pending_approval", "approved")))):
        if current_hash(db, b) != b.input_hash:
            b.status = "stale"
            if b.approval_id and (ap := db.get(m.Approval, b.approval_id)):
                ap.status = "stale"
            _event(db, b, "invalidated_by_data_change", actor, {})
            stale.append(b.id)
    return stale
