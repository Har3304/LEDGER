"""Rehearsal runs: durable id, checkpointed steps, sequenced events, cancel, resume. The matcher role runs here."""
from __future__ import annotations

import threading
import time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import models as m
from .db import session
from .engine import diff, evaluate
from .state import DEFAULT_POLICIES, build_snapshot, policy_from
from .util import new_id, now

STEPS = ["snapshot", "duplicates", "match_a", "match_b", "three_way", "diff"]
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def emit(db: Session, run: m.Run, type_: str, payload: dict) -> int:
    seq = (db.scalar(select(func.max(m.RunEvent.seq)).where(m.RunEvent.run_id == run.id)) or 0) + 1
    db.add(m.RunEvent(run_id=run.id, workspace_id=run.workspace_id, seq=seq, type=type_, payload=payload, ts=now()))
    run.updated_at = now()
    db.flush()
    return seq


def create_run(db: Session, ws: m.Workspace, user_id: str, policy_a: dict | None, policy_b: dict | None, step_mode: bool) -> m.Run:
    pol = (ws.policy or {}).get("policies", DEFAULT_POLICIES)
    a = {**pol["a"], **(policy_a or {}), "key": "a"}
    b = {**pol["b"], **(policy_b or {}), "key": "b"}
    policy_from(a), policy_from(b)  # validate
    run = m.Run(id=new_id(), workspace_id=ws.id, kind="rehearsal", status="queued", mode=ws.mode, step_mode=step_mode,
                params={"policy_a": a, "policy_b": b}, checkpoint={"next": 0}, created_by=user_id, created_at=now(), updated_at=now())
    db.add(run)
    db.flush()
    emit(db, run, "run.created", {"steps": STEPS, "step_mode": step_mode, "simulated": True})
    return run


def _trace(db: Session, run: m.Run, step: int, decision: str, tool: str, params: dict, result: dict, started: float) -> None:
    db.add(m.Trace(workspace_id=run.workspace_id, run_id=run.id, role="matcher", step=step, decision=decision, tool=tool,
                   params=params, result=result, evidence=[f"run:{run.id}"], duration_ms=round((time.perf_counter() - started) * 1000, 2),
                   cost={"tokens": 0, "amount": 0, "note": "deterministic, no model call"}, source="deterministic", ts=now()))


def _do_step(db: Session, run: m.Run) -> None:
    idx = run.checkpoint.get("next", 0)
    name = STEPS[idx]
    t0 = time.perf_counter()
    snap = build_snapshot(db, run.workspace_id)
    cp = dict(run.checkpoint)
    if name == "snapshot":
        run.input_hash = snap.hash()
        payload = {"bank_lines": len(snap.bank), "invoices": len(snap.invoices), "po_lines": len(snap.po_lines),
                   "receipts": len(snap.receipts), "input_hash": run.input_hash}
    elif snap.hash() != run.input_hash:
        raise RuntimeError("input_changed: ledger data changed while the run was in progress; start a new rehearsal")
    elif name == "duplicates":
        q = [i.id for i in snap.invoices if i.status == "quarantined"]
        payload = {"quarantined_invoice_ids": q, "count": len(q)}
    elif name in ("match_a", "match_b"):
        key = name[-1]
        res = evaluate(snap, policy_from(run.params[f"policy_{key}"]))
        cp[key] = res
        payload = {"policy": key, "groups": len(res["groups"]), "exceptions": len(res["exceptions"]), "summary": res["summary"]}
        _trace(db, run, idx, f"apply policy {key}: exact identifiers, then bounded matching with uniqueness",
               "engine.evaluate", {"policy": run.params[f"policy_{key}"]}, payload, t0)
    elif name == "three_way":
        tw = cp["a"]["three_way"]
        payload = {"po_lines": len(tw), "pending": [{"po_number": r["po_number"], "pending_minor": r["pending_minor"], "currency": r["currency"]}
                                                    for r in tw if r.get("pending_minor")]}
    else:
        d = diff(cp["a"], cp["b"])
        run.result = {"input_hash": run.input_hash, "policies": {"a": cp["a"], "b": cp["b"]}, "diff": d,
                      "three_way": cp["a"]["three_way"], "simulated": True}
        payload = {"newly_accepted": len(d["newly_accepted"]), "no_longer_accepted": len(d["no_longer_accepted"])}
        cp.pop("a", None), cp.pop("b", None)
    cp["next"] = idx + 1
    run.checkpoint = cp
    emit(db, run, "step.completed", {"step": name, "index": idx, "of": len(STEPS), "duration_ms": round((time.perf_counter() - t0) * 1000, 2), **payload})


def drive(run_id: str, one_step: bool = False) -> None:
    """Advance a run until it finishes, pauses (step mode), is cancelled or fails. Safe to call again after a crash."""
    with _guard:
        lock = _locks.setdefault(run_id, threading.Lock())
    if not lock.acquire(blocking=False):
        return
    db = session()
    try:
        run = db.get(m.Run, run_id)
        if run is None or run.status in ("succeeded", "failed", "cancelled"):
            return
        run.status = "running"
        db.commit()
        while True:
            db.refresh(run)
            if run.cancel_requested:
                run.status = "cancelled"
                emit(db, run, "run.cancelled", {"at_step": run.checkpoint.get("next", 0)})
                db.commit()
                return
            try:
                _do_step(db, run)
            except Exception as e:  # recorded, never swallowed
                db.rollback()
                run = db.get(m.Run, run_id)
                assert run is not None
                run.status, run.error = "failed", str(e)[:500]
                emit(db, run, "run.failed", {"error": run.error})
                db.commit()
                return
            if run.checkpoint["next"] >= len(STEPS):
                run.status = "succeeded"
                emit(db, run, "run.succeeded", {"input_hash": run.input_hash})
                db.commit()
                return
            if run.step_mode or one_step:
                run.status = "paused"
                emit(db, run, "run.paused", {"next_step": STEPS[run.checkpoint["next"]]})
                db.commit()
                return
            db.commit()  # checkpoint
    finally:
        db.close()
        lock.release()


def start(run_id: str, wait: bool) -> None:
    if wait:
        drive(run_id)
    else:
        threading.Thread(target=drive, args=(run_id,), daemon=True, name=f"run-{run_id[:8]}").start()


def recover() -> int:
    """Called at startup: work that was mid-flight when the process died becomes 'interrupted' and can be resumed."""
    db = session()
    try:
        runs = list(db.scalars(select(m.Run).where(m.Run.status.in_(("running", "queued")))))
        for r in runs:
            r.status = "interrupted"
            emit(db, r, "run.interrupted", {"resume_from": STEPS[min(r.checkpoint.get("next", 0), len(STEPS) - 1)] if r.kind == "rehearsal" else None})
        db.commit()
        return len(runs)
    finally:
        db.close()
