"""Authentication, tenant scoping, role permissions and API-boundary redaction."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import models as m
from .config import get_settings
from .db import get_db
from .util import now, party_key, sha

PERMS = {
    "admin": {"read", "import", "run", "prepare", "approve", "post", "reverse", "settings", "members", "export", "decide", "originals", "ask"},
    "preparer": {"read", "import", "run", "prepare", "post", "reverse", "export", "decide", "originals", "ask"},
    "approver": {"read", "run", "approve", "post", "reverse", "export", "originals", "ask"},
    "viewer": {"read", "export", "ask"},
}
PRESENTER_PERMS = {"read", "export", "ask", "run"}


def hash_pw(pw: str) -> str:
    salt = os.urandom(16)
    return salt.hex() + "$" + hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def check_pw(pw: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, digest = stored.split("$", 1)
    return hmac.compare_digest(hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex(), digest)


def issue_token(db: Session, user_id: str, ws_id: str, presenter: bool = False) -> str:
    token = secrets.token_urlsafe(32)
    exp = (datetime.now(UTC) + timedelta(hours=get_settings().session_hours)).isoformat(timespec="milliseconds")
    db.add(m.AuthSession(token_hash=sha(token), user_id=user_id, workspace_id=ws_id, presenter=presenter, expires_at=exp))
    db.flush()
    return token


@dataclass
class Ctx:
    user: m.User
    ws: m.Workspace
    role: str
    presenter: bool
    token_hash: str

    def can(self, perm: str) -> bool:
        allowed = PERMS.get(self.role, set())
        return perm in (allowed & PRESENTER_PERMS if self.presenter else allowed)

    # --- redaction at the API boundary -------------------------------------------------
    def party(self, name: str | None) -> str:
        if not self.presenter or not name:
            return name or ""
        return "Party " + sha(self.ws.id + party_key(name))[:4].upper()

    def text(self, value: str | None) -> str:
        return "hidden in presenter view" if self.presenter and value else (value or "")


def get_ctx(request: Request, db: Session = Depends(get_db)) -> Ctx:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(401, {"code": "unauthenticated", "message": "sign in first"})
    th = sha(auth[7:].strip())
    s = db.get(m.AuthSession, th)
    if s is None or s.expires_at < now():
        raise HTTPException(401, {"code": "session_expired", "message": "session is missing or expired"})
    mem = db.get(m.Membership, (s.user_id, s.workspace_id))
    user, ws = db.get(m.User, s.user_id), db.get(m.Workspace, s.workspace_id)
    if mem is None or user is None or ws is None:
        raise HTTPException(401, {"code": "no_membership", "message": "membership was removed"})
    return Ctx(user=user, ws=ws, role=mem.role, presenter=s.presenter, token_hash=th)


def need(perm: str):
    def dep(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        if not ctx.can(perm):
            raise HTTPException(403, {"code": "forbidden", "message": f"your role ({ctx.role}{', presenter view' if ctx.presenter else ''}) cannot {perm}"})
        return ctx
    return dep


def owned(db: Session, model, obj_id: str, ctx: Ctx):
    """Fetch by id inside the caller's workspace. A foreign or unknown id is indistinguishable: 404."""
    obj = db.get(model, obj_id)
    if obj is None or getattr(obj, "workspace_id", None) != ctx.ws.id:
        raise HTTPException(404, {"code": "not_found", "message": "no such record in this workspace"})
    return obj
