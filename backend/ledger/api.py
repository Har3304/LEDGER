"""HTTP API. Every route resolves the caller's workspace from the session and filters by it; ids alone grant nothing."""
from __future__ import annotations

import asyncio
import json
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import agents, batches, demo, exports, ingest, runs
from . import models as m
from .config import get_settings
from .db import get_db, session
from .engine import RcptItem, cashflow, evaluate, three_way
from .money import EXPONENT
from .providers import get_provider
from .providers import status as provider_status
from .security import Ctx, check_pw, get_ctx, hash_pw, issue_token, need, owned
from .state import AUTOMATION_ALLOWLIST, DEFAULT_POLICIES, balances, build_snapshot, journal_totals, policy_from
from .util import hash_obj, new_id, now, sha

router = APIRouter(prefix="/api")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status, {"code": code, "message": message, **extra})


def audit(db: Session, ctx: Ctx, action: str, subject: str, detail: dict | None = None) -> None:
    db.add(m.Audit(workspace_id=ctx.ws.id, actor=ctx.user.id, action=action, subject=subject, detail=detail or {}, ts=now()))


def idempotent(db: Session, ctx: Ctx, request: Request, body: dict, fn):
    """Same key + same request -> the stored response, without repeating the write. Same key + different request -> 422."""
    key = request.headers.get("idempotency-key")
    if not key:
        return fn()
    h = hash_obj([request.method, request.url.path, body])
    prior = db.get(m.Idem, (key[:100], ctx.ws.id, ctx.user.id))
    if prior:
        if prior.request_hash != h:
            err(422, "idempotency_conflict", "this Idempotency-Key was already used for a different request")
        return JSONResponse(prior.response, status_code=prior.status_code, headers={"Idempotent-Replay": "true"})
    res = fn()
    db.add(m.Idem(key=key[:100], workspace_id=ctx.ws.id, user_id=ctx.user.id, request_hash=h, status_code=200, response=res))
    db.commit()
    return res


# ------------------------------------------------------------------ meta / auth

@router.get("/health")
def health():
    return {"ok": True}


def capabilities(ws: m.Workspace | None = None) -> dict:
    s = get_settings()
    p = provider_status(s)
    return {
        "modes": {
            "offline": {"available": True, "detail": "Rules and exact arithmetic only. No external requests are made."},
            "assisted": {"available": True, "model_available": p["configured"],
                         "detail": "Model proposes; you preview and confirm." if p["configured"]
                         else "No model provider is configured, so explanations come from the rule planner and are labelled as such."},
            "bounded": {"available": True, "allowlist": ((ws.policy or {}).get("automation_allowlist") if ws else None) or ["run_rehearsal"],
                        "detail": "Runs only allowlisted, reversible, internal steps. Never approves or posts."},
        },
        "provider": p,
        "ocr": {"available": False, "detail": "OCR is not installed. Scanned invoices without a text layer are rejected with a reason."},
        "external_posting": {"available": False, "detail": "LEDGER has no bank, ERP or payment writer. Batches are simulated."},
        "limits": {"max_upload_bytes": s.max_upload_bytes, "max_rows": s.max_rows, "max_pdf_pages": s.max_pdf_pages},
        "currencies": sorted(EXPONENT),
    }


@router.get("/meta")
def meta():
    return capabilities()


class DemoIn(Strict):
    persona: Literal["preparer", "approver", "viewer", "admin"] = "preparer"
    presenter: bool = False
    dataset: Literal["acceptance", "month_end"] = "acceptance"


@router.post("/demo/session")
def demo_session(body: DemoIn, db: Session = Depends(get_db)):
    token, ws = demo.create_demo(db, body.persona, body.presenter, body.dataset)
    db.commit()
    return {"token": token, "workspace": {"id": ws.id, "name": ws.name, "kind": ws.kind}, "persona": body.persona}


class PersonaIn(Strict):
    persona: Literal["preparer", "approver", "viewer", "admin"]
    presenter: bool = False


@router.post("/demo/persona")
def demo_persona(body: PersonaIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    if ctx.ws.kind != "demo":
        err(403, "not_demo", "persona switching exists only in a demo workspace")
    u = db.scalars(select(m.User).join(m.Membership, m.Membership.user_id == m.User.id)
                   .where(m.Membership.workspace_id == ctx.ws.id, m.Membership.role == body.persona)).first()
    token = issue_token(db, u.id, ctx.ws.id, body.presenter)  # type: ignore[union-attr]
    db.commit()
    return {"token": token, "persona": body.persona}


class ResetIn(Strict):
    dataset: Literal["acceptance", "month_end"] = "acceptance"


@router.post("/demo/reset")
def demo_reset(body: ResetIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    if ctx.ws.kind != "demo":
        err(403, "not_demo", "only a demo workspace can be reset")
    if ctx.presenter or ctx.role == "viewer":
        err(403, "forbidden", "this role cannot reset the demo")
    demo.reset_demo(db, ctx.ws, ctx.user.id, body.dataset)
    db.commit()
    return {"ok": True, "dataset": body.dataset}


class RegisterIn(Strict):
    workspace_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=10, max_length=200)
    base_currency: str = "INR"


@router.post("/auth/register-workspace")
def register(body: RegisterIn, db: Session = Depends(get_db)):
    """A fresh workspace is empty: no sample records are ever seeded into it."""
    if body.base_currency not in EXPONENT:
        err(422, "currency", "unsupported base currency")
    user = db.scalars(select(m.User).where(m.User.email == body.email.lower())).first()
    if user is not None:
        if not check_pw(body.password, user.pw_hash):
            err(409, "email_in_use", "this email already has an account; sign in instead")
    else:
        user = m.User(id=new_id(), email=body.email.lower(), name=body.name, pw_hash=hash_pw(body.password))
        db.add(user)
    ws = m.Workspace(id=new_id(), name=body.workspace_name, kind="standard", mode="offline", base_currency=body.base_currency,
                     policy={"policies": DEFAULT_POLICIES, "automation_allowlist": ["run_rehearsal"]}, theme={}, created_at=now())
    db.add(ws)
    db.flush()
    db.add(m.Membership(user_id=user.id, workspace_id=ws.id, role="admin"))
    token = issue_token(db, user.id, ws.id)
    db.commit()
    return {"token": token, "workspace": {"id": ws.id, "name": ws.name, "kind": ws.kind}, "user": {"id": user.id}}


class LoginIn(Strict):
    email: str
    password: str
    workspace_id: str | None = None


@router.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalars(select(m.User).where(m.User.email == body.email.lower())).first()
    if user is None or not check_pw(body.password, user.pw_hash):
        err(401, "bad_credentials", "email or password is wrong")
    mems = list(db.scalars(select(m.Membership).where(m.Membership.user_id == user.id)))  # type: ignore[union-attr]
    mem = next((x for x in mems if x.workspace_id == body.workspace_id), None) if body.workspace_id else (mems[0] if mems else None)
    if mem is None:
        err(403, "no_membership", "you are not a member of that workspace")
    token = issue_token(db, user.id, mem.workspace_id)  # type: ignore[union-attr]
    db.commit()
    return {"token": token, "workspace_id": mem.workspace_id}  # type: ignore[union-attr]


@router.post("/auth/logout")
def logout(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    s = db.get(m.AuthSession, ctx.token_hash)
    if s:
        db.delete(s)
        db.commit()
    return {"ok": True}


class SwitchIn(Strict):
    workspace_id: str


@router.post("/auth/switch")
def switch(body: SwitchIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    if db.get(m.Membership, (ctx.user.id, body.workspace_id)) is None:
        err(404, "not_found", "no such workspace for this account")
    token = issue_token(db, ctx.user.id, body.workspace_id)
    db.commit()
    return {"token": token}


@router.get("/me")
def me(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    mems = db.execute(select(m.Membership, m.Workspace).join(m.Workspace, m.Workspace.id == m.Membership.workspace_id)
                      .where(m.Membership.user_id == ctx.user.id)).all()
    pref = db.get(m.Pref, (ctx.user.id, ctx.ws.id))
    perms = sorted(p for p in ("read", "import", "run", "prepare", "approve", "post", "reverse", "settings", "members", "export", "decide", "originals", "ask") if ctx.can(p))
    return {"user": {"id": ctx.user.id, "name": ctx.user.name, "email": ctx.user.email if not ctx.presenter else None}, "role": ctx.role,
            "presenter": ctx.presenter, "permissions": perms,
            "workspace": {"id": ctx.ws.id, "name": ctx.ws.name, "kind": ctx.ws.kind, "mode": ctx.ws.mode, "base_currency": ctx.ws.base_currency,
                          "policies": (ctx.ws.policy or {}).get("policies", DEFAULT_POLICIES), "dataset": (ctx.ws.policy or {}).get("dataset"),
                          "theme": ctx.ws.theme or {}, "llm_data_authorized": ctx.ws.llm_data_authorized},
            "workspaces": [{"id": w.id, "name": w.name, "kind": w.kind, "role": mem.role} for mem, w in mems],
            "prefs": pref.data if pref else {}, "capabilities": capabilities(ctx.ws)}


class MemberIn(Strict):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=10, max_length=200)
    role: Literal["admin", "preparer", "approver", "viewer"]


@router.post("/workspace/members")
def add_member(body: MemberIn, ctx: Ctx = Depends(need("members")), db: Session = Depends(get_db)):
    user = db.scalars(select(m.User).where(m.User.email == body.email.lower())).first()
    if user is None:
        user = m.User(id=new_id(), email=body.email.lower(), name=body.name, pw_hash=hash_pw(body.password))
        db.add(user)
        db.flush()
    if db.get(m.Membership, (user.id, ctx.ws.id)):
        err(409, "already_member", "already a member")
    db.add(m.Membership(user_id=user.id, workspace_id=ctx.ws.id, role=body.role))
    audit(db, ctx, "member.add", user.id, {"role": body.role})
    db.commit()
    return {"user_id": user.id, "role": body.role}


class Appearance(Strict):
    version: Literal[1] = 1
    preset: Literal["neural-nexus", "porcelain", "blueprint", "copper-atelier", "orchid", "field-notes"] = "porcelain"
    mode: Literal["light", "dark", "system"] = "system"
    contrast: Literal["normal", "high"] = "normal"
    density: Literal["compact", "comfortable", "spacious"] = "comfortable"
    motion: Literal["full", "reduced", "off"] = "full"
    font_scale: float = Field(default=1.0, ge=0.85, le=1.4)
    accent: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class SettingsIn(Strict):
    mode: Literal["offline", "assisted", "bounded"] | None = None
    policies: dict | None = None
    theme: Appearance | None = None
    llm_data_authorized: bool | None = None
    automation_allowlist: list[str] | None = None


@router.put("/workspace/settings")
def put_settings(body: SettingsIn, ctx: Ctx = Depends(need("settings")), db: Session = Depends(get_db)):
    pol = dict(ctx.ws.policy or {})
    if body.policies is not None:
        try:
            pol["policies"] = {k: {**DEFAULT_POLICIES[k], **body.policies.get(k, {}), "key": k} for k in ("a", "b")}
            for v in pol["policies"].values():
                policy_from(v)
        except (ValueError, TypeError) as e:
            err(422, "policy", str(e))
    if body.automation_allowlist is not None:
        bad = [a for a in body.automation_allowlist if a not in AUTOMATION_ALLOWLIST]
        if bad:
            err(422, "allowlist", f"not automatable: {', '.join(bad)}. Only reversible internal steps are allowed: {', '.join(AUTOMATION_ALLOWLIST)}")
        pol["automation_allowlist"] = body.automation_allowlist
    ctx.ws.policy = pol
    if body.theme is not None:
        ctx.ws.theme = body.theme.model_dump()
    if body.llm_data_authorized is not None:
        ctx.ws.llm_data_authorized = body.llm_data_authorized
    invalidated: list[str] = []
    if body.mode is not None and body.mode != ctx.ws.mode:
        ctx.ws.mode = body.mode
        invalidated = batches.recheck_pending(db, ctx.ws.id, ctx.user.id)  # validated work is kept; pending actions are rechecked
    audit(db, ctx, "settings.update", ctx.ws.id, body.model_dump(exclude_none=True))
    db.commit()
    return {"ok": True, "mode": ctx.ws.mode, "invalidated_batches": invalidated, "capabilities": capabilities(ctx.ws)}


class PrefsIn(Strict):
    appearance: Appearance | None = None
    ui: dict | None = None


@router.put("/prefs")
def put_prefs(body: PrefsIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    pref = db.get(m.Pref, (ctx.user.id, ctx.ws.id))
    data = dict(pref.data) if pref else {}
    if "appearance" in body.model_fields_set:
        if body.appearance is None:
            data.pop("appearance", None)  # reset to workspace default
        else:
            data["appearance"] = body.appearance.model_dump()
    if body.ui is not None:
        if len(json.dumps(body.ui)) > 4000:
            err(413, "too_large", "ui preferences are too large")
        data["ui"] = body.ui
    if pref:
        pref.data = data
    else:
        db.add(m.Pref(user_id=ctx.user.id, workspace_id=ctx.ws.id, data=data))
    db.commit()
    return {"prefs": data}


@router.post("/themes/validate")
def validate_theme(body: Appearance, ctx: Ctx = Depends(get_ctx)):
    return {"valid": True, "appearance": body.model_dump()}


# ------------------------------------------------------------------ imports

def _import_json(db: Session, ctx: Ctx, b: m.ImportBatch, with_rows: bool = True) -> dict:
    doc = db.get(m.Document, b.document_id)
    out = {"id": b.id, "kind": b.kind, "status": b.status, "parser_version": b.parser_version, "reprocess_of": b.reprocess_of,
           "created_at": b.created_at, "committed_at": b.committed_at, "reverted_at": b.reverted_at,
           "document": {"id": doc.id, "filename": ctx.text(doc.filename) if ctx.presenter else doc.filename, "sha256": doc.sha256, "size": doc.size}}  # type: ignore[union-attr]
    rows = list(db.scalars(select(m.ImportRow).where(m.ImportRow.batch_id == b.id).order_by(m.ImportRow.row_no)))
    out["stats"] = {"rows": len(rows), "accepted": sum(r.status == "accepted" for r in rows), "rejected": sum(r.status == "rejected" for r in rows),
                    "flagged": sum(bool(r.flags) for r in rows), "corrected": sum(r.corrected_by is not None for r in rows)}
    if with_rows:
        out["rows"] = [{"id": r.id, "row_no": r.row_no, "raw": {"hidden": True} if ctx.presenter else r.raw,
                        "parsed": _mask_parsed(ctx, r.parsed), "confidence": r.confidence, "flags": r.flags, "status": r.status,
                        "reason": r.reason, "fact_kind": "human_decision" if r.corrected_by else "suggestion", "corrected": r.corrected_by is not None}
                       for r in rows[:500]]
    return out


def _mask_parsed(ctx: Ctx, p: dict) -> dict:
    if not ctx.presenter:
        return p
    q = dict(p)
    for k in ("supplier", "counterparty"):
        if k in q:
            q[k] = ctx.party(q[k])
    if "reference" in q:
        q["reference"] = ctx.text(q["reference"])
    return q


def _after_data_change(db: Session, ctx: Ctx) -> dict:
    """Recheck pending approvals; in bounded mode run the allowlisted rehearsal automatically."""
    out: dict = {"invalidated_batches": batches.recheck_pending(db, ctx.ws.id, ctx.user.id)}
    if ctx.ws.mode == "bounded" and "run_rehearsal" in ((ctx.ws.policy or {}).get("automation_allowlist") or []):
        run = runs.create_run(db, ctx.ws, ctx.user.id, None, None, False)
        audit(db, ctx, "automation.run_rehearsal", run.id, {"allowlisted": True, "reversible": True})
        db.commit()
        runs.start(run.id, wait=True)
        out["automation"] = {"action": "run_rehearsal", "run_id": run.id}
    return out


@router.post("/imports")
async def create_import(kind: str = Form(...), file: UploadFile = File(...), ctx: Ctx = Depends(need("import")), db: Session = Depends(get_db)):
    limit = get_settings().max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        err(413, "too_large", f"file exceeds {limit} bytes")
    try:
        b = ingest.create_import(db, ctx.ws, ctx.user.id, kind, file.filename or "upload", data)
    except ingest.IngestError as e:
        err(e.status, e.code, e.message)
    audit(db, ctx, "import.preview", b.id, {"kind": kind})
    db.commit()
    return _import_json(db, ctx, b)


@router.get("/imports")
def list_imports(ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    bs = db.scalars(select(m.ImportBatch).where(m.ImportBatch.workspace_id == ctx.ws.id).order_by(m.ImportBatch.created_at.desc()).limit(200))
    return {"imports": [_import_json(db, ctx, b, with_rows=False) for b in bs]}


@router.get("/imports/{import_id}")
def get_import(import_id: str, ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    return _import_json(db, ctx, owned(db, m.ImportBatch, import_id, ctx))


class RowFix(Strict):
    fields: dict[str, str | list | None]


@router.patch("/imports/{import_id}/rows/{row_id}")
def fix_row(import_id: str, row_id: str, body: RowFix, ctx: Ctx = Depends(need("import")), db: Session = Depends(get_db)):
    b = owned(db, m.ImportBatch, import_id, ctx)
    row = owned(db, m.ImportRow, row_id, ctx)
    if row.batch_id != b.id:
        err(404, "not_found", "no such row in this import")
    try:
        ingest.correct_row(db, ctx.ws, ctx.user.id, b, row, body.fields)
    except ingest.IngestError as e:
        err(e.status, e.code, e.message)
    audit(db, ctx, "import.correct_row", row.id, {"fields": sorted(body.fields)})
    db.commit()
    return _import_json(db, ctx, b)


@router.post("/imports/{import_id}/{action}")
def import_action(import_id: str, action: Literal["commit", "revert", "reprocess"], request: Request, ctx: Ctx = Depends(need("import")), db: Session = Depends(get_db)):
    b = owned(db, m.ImportBatch, import_id, ctx)

    def go():
        try:
            if action == "commit":
                res = ingest.commit_import(db, ctx.ws, ctx.user.id, b)
            elif action == "revert":
                res = ingest.revert_import(db, ctx.ws, ctx.user.id, b)
            else:
                nb = ingest.reprocess_import(db, ctx.ws, ctx.user.id, b)
                db.commit()
                return _import_json(db, ctx, nb)
        except ingest.IngestError as e:
            db.rollback()
            err(e.status, e.code, e.message)
        db.commit()
        extra = _after_data_change(db, ctx)
        db.commit()
        return {**_import_json(db, ctx, b, with_rows=False), **res, **extra}
    return idempotent(db, ctx, request, {"action": action}, go)


# ------------------------------------------------------------------ ledger views

def _ledger(db: Session, ctx: Ctx) -> dict:
    used_bank, settled_inv, active = journal_totals(db, ctx.ws.id)
    by_bank: dict[str, list] = {}
    by_inv: dict[str, list] = {}
    for r in active:
        by_bank.setdefault(r.bank_line_id, []).append(r)
        if r.invoice_id:
            by_inv.setdefault(r.invoice_id, []).append(r)
    bank = []
    for b in db.scalars(select(m.BankLine).where(m.BankLine.workspace_id == ctx.ws.id, m.BankLine.valid_to.is_(None)).order_by(m.BankLine.seq)):
        rows = by_bank.get(b.id, [])
        bank.append({"id": b.id, "line_ref": b.line_ref, "posting_date": b.posting_date, "currency": b.currency, "amount_minor": b.amount_minor,
                     "counterparty": ctx.party(b.counterparty), "reference": ctx.text(b.reference), "account": b.account_masked,
                     "state": "allocated" if rows else "open", "batch_id": rows[0].batch_id if rows else None,
                     "fact_kind": "observed", "source": f"import_row:{b.import_row_id}"})
    invs = []
    for i in db.scalars(select(m.Invoice).where(m.Invoice.workspace_id == ctx.ws.id, m.Invoice.valid_to.is_(None)).order_by(m.Invoice.seq)):
        invs.append({"id": i.id, "supplier": ctx.party(i.supplier), "number": i.number, "kind": i.kind, "currency": i.currency,
                     "total_minor": i.total_minor, "tax_minor": i.tax_minor, "open_minor": i.total_minor - settled_inv.get(i.id, 0),
                     "issue_date": i.issue_date, "due_date": i.due_date, "po_number": i.po_number, "status": i.status,
                     "duplicate_of": i.duplicate_of, "dup_reason": i.dup_reason, "dup_cleared": i.dup_cleared, "lines": i.lines,
                     "document_id": i.document_id, "has_image": bool(i.document_id) and not ctx.presenter,
                     "state": "quarantined" if i.status == "quarantined" else "settled" if i.id in by_inv and i.total_minor - settled_inv.get(i.id, 0) == 0
                     else "part_settled" if i.id in by_inv else "open", "fact_kind": "observed", "source": f"import_row:{i.import_row_id}"})
    bal = balances(db, ctx.ws.id)
    snap = build_snapshot(db, ctx.ws.id)
    proposal = evaluate(snap, policy_from((ctx.ws.policy or {}).get("policies", DEFAULT_POLICIES)["a"]))
    return {"bank_lines": bank, "invoices": invs, "three_way": bal["three_way"], "balances": bal["by_currency"], "balance_hash": bal["balance_hash"],
            "cashflow": cashflow(snap, proposal["open_invoice_ids"], bal["three_way"], date.today().isoformat()),
            "input_hash": snap.hash(), "as_of": now()}


@router.get("/ledger")
def ledger(ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    return _ledger(db, ctx)


@router.get("/documents/{doc_id}/page.png")
def doc_page(doc_id: str, ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    doc = owned(db, m.Document, doc_id, ctx)
    if ctx.presenter:
        err(403, "hidden_in_presenter_view", "document images are hidden in presenter view")
    if doc.kind != "invoice_pdf":
        err(415, "no_image", "only invoice PDFs have a page image")
    import io
    from pathlib import Path

    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(Path(doc.path).read_bytes())
    try:
        img = pdf[0].render(scale=1.3).to_pil()
    finally:
        pdf.close()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.get("/documents/{doc_id}/original")
def doc_original(doc_id: str, ctx: Ctx = Depends(need("originals")), db: Session = Depends(get_db)):
    doc = owned(db, m.Document, doc_id, ctx)
    if ctx.presenter:
        err(403, "hidden_in_presenter_view", "originals are hidden in presenter view")
    from pathlib import Path
    audit(db, ctx, "document.download", doc.id)
    db.commit()
    return Response(Path(doc.path).read_bytes(), media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{doc.filename}"', "X-Content-Type-Options": "nosniff"})


# ------------------------------------------------------------------ runs

def _run_json(r: m.Run, full: bool = True) -> dict:
    out = {"id": r.id, "kind": r.kind, "status": r.status, "mode": r.mode, "step_mode": r.step_mode, "params": r.params,
           "input_hash": r.input_hash, "next_step": runs.STEPS[r.checkpoint.get("next", 0)] if r.kind == "rehearsal" and r.checkpoint.get("next", 0) < len(runs.STEPS) else None,
           "steps": runs.STEPS if r.kind == "rehearsal" else None, "error": r.error, "created_at": r.created_at, "updated_at": r.updated_at, "created_by": r.created_by}
    if full:
        out["result"] = r.result
    elif r.result and r.kind == "rehearsal":
        out["headline"] = {"newly_accepted": len(r.result["diff"]["newly_accepted"]), "summary_a": r.result["policies"]["a"]["summary"]}
    return out


class RunIn(Strict):
    kind: Literal["rehearsal"] = "rehearsal"
    policy_a: dict | None = None
    policy_b: dict | None = None
    step_mode: bool = False
    wait: bool = False


@router.post("/runs", status_code=202)
def create_run(body: RunIn, request: Request, ctx: Ctx = Depends(need("run")), db: Session = Depends(get_db)):
    def go():
        try:
            run = runs.create_run(db, ctx.ws, ctx.user.id, body.policy_a, body.policy_b, body.step_mode)
        except (ValueError, TypeError) as e:
            err(422, "policy", str(e))
        audit(db, ctx, "run.create", run.id, {"step_mode": body.step_mode})
        db.commit()
        if not body.step_mode:
            runs.start(run.id, wait=body.wait)
        db.refresh(run)
        return _run_json(run)
    return idempotent(db, ctx, request, body.model_dump(), go)


@router.get("/runs")
def list_runs(ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    rs = db.scalars(select(m.Run).where(m.Run.workspace_id == ctx.ws.id).order_by(m.Run.created_at.desc()).limit(100))
    return {"runs": [_run_json(r, full=False) for r in rs]}


@router.get("/runs/{run_id}")
def get_run(run_id: str, ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    return _run_json(owned(db, m.Run, run_id, ctx))


@router.post("/runs/{run_id}/{action}")
def run_action(run_id: str, action: Literal["advance", "cancel", "resume"], ctx: Ctx = Depends(need("run")), db: Session = Depends(get_db)):
    run = owned(db, m.Run, run_id, ctx)
    if run.kind != "rehearsal":
        err(409, "state", "only rehearsal runs can be controlled")
    if action == "cancel":
        if run.status in ("succeeded", "failed", "cancelled"):
            err(409, "state", f"run already {run.status}")
        run.cancel_requested = True
        if run.status in ("paused", "interrupted", "queued"):
            run.status = "cancelled"
            runs.emit(db, run, "run.cancelled", {"at_step": run.checkpoint.get("next", 0)})
        db.commit()
    elif action == "advance":
        if run.status not in ("paused", "queued"):
            err(409, "state", f"run is {run.status}; only a paused step-through run can be advanced")
        db.commit()
        runs.drive(run.id, one_step=True)
    else:
        if run.status not in ("interrupted", "paused"):
            err(409, "state", f"run is {run.status}; nothing to resume")
        run.step_mode = False
        db.commit()
        runs.drive(run.id)
    db.refresh(run)
    return _run_json(run)


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, after: int = 0, follow: bool = True, ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    """Server-sent events. Each event carries its sequence as the SSE id; reconnect with ?after=<last seq> or Last-Event-ID."""
    owned(db, m.Run, run_id, ctx)
    ws_id = ctx.ws.id
    try:
        after = max(after, int(request.headers.get("last-event-id", "0")))
    except ValueError:
        pass

    async def gen():
        last = after
        idle = 0
        while True:
            s = session()
            try:
                evs = list(s.scalars(select(m.RunEvent).where(m.RunEvent.run_id == run_id, m.RunEvent.workspace_id == ws_id, m.RunEvent.seq > last).order_by(m.RunEvent.seq)))
                r = s.get(m.Run, run_id)
                status = "paused" if (r.step_mode and r.status == "queued") else r.status  # type: ignore[union-attr]
            finally:
                s.close()
            for e in evs:
                last = e.seq
                yield f"id: {e.seq}\nevent: {e.type}\ndata: {json.dumps({'seq': e.seq, 'type': e.type, 'ts': e.ts, **e.payload})}\n\n"
            if not follow or (not evs and status in ("succeeded", "failed", "cancelled", "paused", "interrupted")):
                yield f"event: stream.end\ndata: {json.dumps({'status': status, 'last_seq': last})}\n\n"
                return
            idle = 0 if evs else idle + 1
            if idle and idle % 20 == 0:
                yield ": keep-alive\n\n"
            if await request.is_disconnected():
                return
            await asyncio.sleep(0.15)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/runs/{run_id}/trace")
def run_trace(run_id: str, ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    owned(db, m.Run, run_id, ctx)
    ts = db.scalars(select(m.Trace).where(m.Trace.run_id == run_id, m.Trace.workspace_id == ctx.ws.id).order_by(m.Trace.id))
    return {"run_id": run_id, "trace": [{"role": t.role, "step": t.step, "decision": t.decision, "tool": t.tool, "params": t.params,
                                         "result": {"hidden": True} if ctx.presenter else t.result, "evidence": t.evidence,
                                         "duration_ms": t.duration_ms, "cost": t.cost, "source": t.source, "ts": t.ts} for t in ts]}


# ------------------------------------------------------------------ batches

def _batch_json(db: Session, ctx: Ctx, b: m.Batch, full: bool = True) -> dict:
    users = {u.id: u.name for u in db.scalars(select(m.User).join(m.Membership, m.Membership.user_id == m.User.id).where(m.Membership.workspace_id == ctx.ws.id))}
    ap = db.get(m.Approval, b.approval_id) if b.approval_id else None
    out = {"id": b.id, "run_id": b.run_id, "status": b.status, "policy_key": b.policy_key, "policy": b.policy, "input_hash": b.input_hash,
           "balance_hash": b.balance_hash, "replay_of": b.replay_of, "created_at": b.created_at, "simulated": True,
           "prepared_by": {"id": b.prepared_by, "name": users.get(b.prepared_by)}, "summary": b.plan["summary"],
           "approval": None if ap is None else {"id": ap.id, "reviewer": {"id": ap.reviewer_id, "name": users.get(ap.reviewer_id)}, "action": ap.action,
                                                "input_hash": ap.input_hash, "expires_at": ap.expires_at, "status": ap.status, "findings": ap.findings,
                                                "fact_kind": "human_decision"},
           "can": {"submit": b.status == "draft" and ctx.can("prepare"), "approve": b.status == "pending_approval" and ctx.can("approve") and ctx.user.id != b.prepared_by,
                   "approve_blocked_reason": "You prepared this batch; a different person must approve it." if b.status == "pending_approval" and ctx.user.id == b.prepared_by
                   else None if ctx.can("approve") else "Your role cannot approve.",
                   "post": b.status == "approved" and ctx.can("post"), "reverse": b.status == "posted" and ctx.can("reverse"),
                   "replay": b.status == "reversed" and ctx.can("post")}}
    if full:
        out["plan"] = {"groups": b.plan["groups"], "exceptions": b.plan["exceptions"], "three_way": b.plan["three_way"], "plan_hash": b.plan["plan_hash"]}
        out["history"] = [{"type": e.type, "actor": users.get(e.actor, "system"), "ts": e.ts, "payload": e.payload}
                          for e in db.scalars(select(m.BatchEvent).where(m.BatchEvent.batch_id == b.id).order_by(m.BatchEvent.id))]
        out["journal_rows"] = len(list(db.scalars(select(m.Journal.id).where(m.Journal.batch_id == b.id))))
    return out


class BatchIn(Strict):
    run_id: str
    policy_key: Literal["a", "b"]


@router.post("/batches")
def create_batch(body: BatchIn, request: Request, ctx: Ctx = Depends(need("prepare")), db: Session = Depends(get_db)):
    run = owned(db, m.Run, body.run_id, ctx)

    def go():
        try:
            b = batches.create_draft(db, ctx.ws, ctx.user.id, run, body.policy_key)
        except batches.BatchError as e:
            err(e.status, e.code, e.message)
        db.commit()
        return _batch_json(db, ctx, b)
    return idempotent(db, ctx, request, body.model_dump(), go)


@router.get("/batches")
def list_batches(ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    bs = db.scalars(select(m.Batch).where(m.Batch.workspace_id == ctx.ws.id).order_by(m.Batch.created_at.desc()).limit(100))
    return {"batches": [_batch_json(db, ctx, b, full=False) for b in bs]}


@router.get("/batches/{batch_id}")
def get_batch(batch_id: str, ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    return _batch_json(db, ctx, owned(db, m.Batch, batch_id, ctx))


class BatchAct(Strict):
    expires_in_minutes: int | None = Field(default=None, ge=1, le=1440)
    note: str = Field(default="", max_length=300)


_ACT_PERM = {"submit": "prepare", "approve": "approve", "reject": "approve", "post": "post", "reverse": "reverse", "replay": "post"}


@router.post("/batches/{batch_id}/{action}")
def batch_action(batch_id: str, action: Literal["submit", "approve", "reject", "post", "reverse", "replay"], request: Request,
                 body: BatchAct | None = None, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    if not ctx.can(_ACT_PERM[action]):
        err(403, "forbidden", f"your role ({ctx.role}) cannot {action} a batch")
    b = owned(db, m.Batch, batch_id, ctx)
    body = body or BatchAct()

    def go():
        try:
            if action == "submit":
                res = batches.submit(db, b, ctx.user.id)
            elif action == "approve":
                batches.approve(db, b, ctx.user.id, body.expires_in_minutes)
                res = b
            elif action == "reject":
                res = batches.reject(db, b, ctx.user.id, body.note)
            elif action == "post":
                res = batches.post(db, b, ctx.user.id)
            elif action == "reverse":
                res = batches.reverse(db, b, ctx.user.id)
            else:
                res = batches.replay(db, b, ctx.user.id)
        except batches.BatchError as e:
            db.commit() if e.code in ("approval_stale", "approval_expired", "stale_input", "segregation_of_duties") else db.rollback()
            err(e.status, e.code, e.message, **e.extra)
        db.commit()
        return _batch_json(db, ctx, res)
    return idempotent(db, ctx, request, {"action": action, **body.model_dump()}, go)


# ------------------------------------------------------------------ ask, actions, decisions

class AskIn(Strict):
    question: str = Field(min_length=3, max_length=500)
    selected: dict | None = None


@router.post("/ask")
def ask(body: AskIn, ctx: Ctx = Depends(need("ask")), db: Session = Depends(get_db)):
    provider = None
    if ctx.ws.mode in ("assisted", "bounded"):
        provider = get_provider(get_settings())
    res = agents.investigate(db, ctx.ws, ctx.user.id, body.question, body.selected, provider)
    res["mode"] = ctx.ws.mode
    res["model_available"] = provider is not None
    if ctx.ws.mode != "offline" and provider is None:
        res["notes"].insert(0, "No model provider is configured; this answer was computed by the rule planner.")
    if ctx.ws.mode != "offline" and provider is not None and not ctx.ws.llm_data_authorized:
        res["notes"].insert(0, "This workspace has not authorised sending data to a model; the rule planner was used.")
    if not ctx.can("import"):
        res["proposals"] = []
    db.commit()
    return res


@router.get("/ask/suggestions")
def ask_suggestions(type: str | None = None, id: str | None = None, ctx: Ctx = Depends(need("ask")), db: Session = Depends(get_db)):
    return {"suggestions": agents.suggestions(db, ctx.ws, {"type": type, "id": id} if type and id else None)}


class ActionIn(Strict):
    action: Literal["record_receipt", "release_quarantine", "confirm_duplicate"]
    params: dict


def _receipt_params(p: dict) -> dict:
    try:
        return ingest.normalize("receipt_csv", {k: str(p.get(k) or "") for k in ("po_number", "line_no", "qty", "received_date", "receipt_ref")}, "INR")[0]
    except ValueError as e:
        err(422, "invalid", str(e))
        raise


@router.post("/actions/preview")
def action_preview(body: ActionIn, ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    """Shows what would change. Writes nothing."""
    snap = build_snapshot(db, ctx.ws.id)
    before = three_way(snap)
    h0 = snap.hash()
    if body.action == "record_receipt":
        from decimal import Decimal
        p = _receipt_params(body.params)
        snap.receipts.append(RcptItem("preview", p["po_number"], p["line_no"], Decimal(p["qty"]), p["received_date"]))
        after = three_way(snap)
        changes = [{"po_number": a["po_number"], "line_no": a["line_no"], "field": "pending_minor", "currency": a.get("currency"),
                    "before": b.get("pending_minor"), "after": a.get("pending_minor")}
                   for a in after for b in before if (a["po_number"], a["line_no"]) == (b["po_number"], b["line_no"]) and a.get("pending_minor") != b.get("pending_minor")]
        if not any((r["po_number"], r["line_no"]) == (p["po_number"], p["line_no"]) for r in before):
            changes.append({"po_number": p["po_number"], "line_no": p["line_no"], "field": "status", "before": None, "after": "receipt_without_po"})
    else:
        inv = owned(db, m.Invoice, str(body.params.get("invoice_id", "")), ctx)
        changes = [{"invoice": inv.number, "field": "status", "before": inv.status,
                    "after": "open" if body.action == "release_quarantine" else "quarantined (confirmed)"}]
        if body.action == "release_quarantine":
            for i in snap.invoices:
                if i.id == inv.id:
                    snap.invoices[snap.invoices.index(i)] = type(i)(i.id, i.fp, i.supplier, i.number, i.currency, i.amount, i.date, i.due, "open", True, i.seq)
    pending = [b.id for b in db.scalars(select(m.Batch).where(m.Batch.workspace_id == ctx.ws.id, m.Batch.status.in_(("draft", "pending_approval", "approved"))))]
    return {"action": body.action, "writes": 0, "changes": changes, "input_hash_changes": snap.hash() != h0,
            "would_invalidate_batches": pending if snap.hash() != h0 else [], "fact_kind": "calculated"}


@router.post("/actions/apply")
def action_apply(body: ActionIn, request: Request, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    perm = "import" if body.action == "record_receipt" else "decide"
    if not ctx.can(perm):
        err(403, "forbidden", f"your role ({ctx.role}) cannot {perm}")

    def go():
        if body.action == "record_receipt":
            p = _receipt_params(body.params)
            csv_bytes = ("receipt_ref,po_number,line_no,qty,received_date\n" + ",".join([p["receipt_ref"], p["po_number"], p["line_no"], p["qty"], p["received_date"] or ""])).encode()
            try:
                b = ingest.create_import(db, ctx.ws, ctx.user.id, "receipt_csv", "manual_receipt.csv", csv_bytes)
                res = ingest.commit_import(db, ctx.ws, ctx.user.id, b)
            except ingest.IngestError as e:
                db.rollback()
                err(e.status, e.code, e.message)
            out = {"import_id": b.id, **res}
        else:
            inv = owned(db, m.Invoice, str(body.params.get("invoice_id", "")), ctx)
            note = str(body.params.get("note", ""))[:500]
            if len(note) < 5:
                err(422, "note_required", "a short reason is required for this decision")
            if body.action == "release_quarantine":
                if inv.status != "quarantined":
                    err(409, "state", "invoice is not quarantined")
                inv.dup_cleared = True
                ingest.requarantine(db, ctx.ws.id)
            db.add(m.Decision(id=new_id(), workspace_id=ctx.ws.id, subject_type="invoice", subject_id=inv.id, action=body.action, note=note, actor=ctx.user.id, ts=now()))
            audit(db, ctx, f"decision.{body.action}", inv.id, {"note": note})
            out = {"invoice_id": inv.id, "status": inv.status, "fact_kind": "human_decision"}
        db.commit()
        out.update(_after_data_change(db, ctx))
        db.commit()
        return out
    return idempotent(db, ctx, request, body.model_dump(), go)


# ------------------------------------------------------------------ exports, history

@router.get("/exports/batch/{batch_id}.{fmt}")
def export_batch(batch_id: str, fmt: Literal["json", "csv", "html"], ctx: Ctx = Depends(need("export")), db: Session = Depends(get_db)):
    b = owned(db, m.Batch, batch_id, ctx)
    pack = exports.batch_pack(db, ctx, b)
    audit(db, ctx, "export.batch", b.id, {"format": fmt, "redacted": ctx.presenter})
    db.commit()
    name = f"ledger-batch-{b.id[:8]}.{fmt}"
    disp = {"Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff"}
    if fmt == "json":
        return JSONResponse(pack, headers=disp)
    if fmt == "csv":
        return Response(exports.batch_csv(pack), media_type="text/csv; charset=utf-8", headers=disp)
    return Response(exports.batch_html(pack), media_type="text/html; charset=utf-8",
                    headers={**disp, "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})


@router.get("/exports/run/{run_id}.json")
def export_run(run_id: str, ctx: Ctx = Depends(need("export")), db: Session = Depends(get_db)):
    r = owned(db, m.Run, run_id, ctx)
    return JSONResponse({"export": {"generated_at": now(), "simulated": True, "kind": "rehearsal_result"}, "run": _run_json(r)},
                        headers={"Content-Disposition": f'attachment; filename="ledger-run-{r.id[:8]}.json"'})


@router.get("/history")
def history(ctx: Ctx = Depends(need("read")), db: Session = Depends(get_db)):
    users = {u.id: u.name for u in db.scalars(select(m.User).join(m.Membership, m.Membership.user_id == m.User.id).where(m.Membership.workspace_id == ctx.ws.id))}
    rows = db.scalars(select(m.Audit).where(m.Audit.workspace_id == ctx.ws.id).order_by(m.Audit.id.desc()).limit(200))
    decisions = db.scalars(select(m.Decision).where(m.Decision.workspace_id == ctx.ws.id).order_by(m.Decision.ts.desc()).limit(100))
    return {"events": [{"id": a.id, "ts": a.ts, "actor": users.get(a.actor, "system"), "action": a.action, "subject": a.subject, "detail": a.detail} for a in rows],
            "decisions": [{"ts": d.ts, "actor": users.get(d.actor), "action": d.action, "subject": f"{d.subject_type}:{d.subject_id}", "note": d.note,
                           "fact_kind": "human_decision"} for d in decisions]}


def token_fingerprint(token: str) -> str:  # used by tests to prove tokens are stored hashed
    return sha(token)
