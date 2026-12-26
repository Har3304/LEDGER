"""Versioned relational model (schema v1; see alembic/versions and docs/DATA_CONTRACTS.md).

Conventions: ids are uuid4 hex; money is integer minor units next to an ISO-4217 currency; quantities are decimal
strings; timestamps are UTC ISO-8601 strings; dates are ISO dates. Observed rows carry validity intervals
(valid_from / valid_to) and are never deleted: reverting an import closes the interval.
"""
from __future__ import annotations

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA_VERSION = 1


class Base(DeclarativeBase):
    pass


def pk() -> Mapped[str]:
    return mapped_column(String(32), primary_key=True)


def ws() -> Mapped[str]:
    return mapped_column(String(32), ForeignKey("workspaces.id"), index=True)


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))  # standard | demo
    mode: Mapped[str] = mapped_column(String(16), default="offline")  # offline | assisted | bounded
    base_currency: Mapped[str] = mapped_column(String(3), default="INR")
    policy: Mapped[dict] = mapped_column(JSON, default=dict)  # tolerance policies + automation allowlist
    theme: Mapped[dict] = mapped_column(JSON, default=dict)  # workspace default appearance
    llm_data_authorized: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[str] = mapped_column(String(32))


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = pk()
    email: Mapped[str] = mapped_column(String(200), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    pw_hash: Mapped[str | None] = mapped_column(String(200), nullable=True)


class Membership(Base):
    __tablename__ = "memberships"
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id"), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(32), ForeignKey("workspaces.id"), primary_key=True)
    role: Mapped[str] = mapped_column(String(16))  # admin | preparer | approver | viewer


class AuthSession(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id"))
    workspace_id: Mapped[str] = ws()
    presenter: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[str] = mapped_column(String(32))


class Document(Base):
    """An original file, stored untouched on disk (data/originals/<workspace>/<sha256>)."""
    __tablename__ = "documents"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    kind: Mapped[str] = mapped_column(String(24))
    filename: Mapped[str] = mapped_column(String(200))
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(400))
    uploaded_by: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[str] = mapped_column(String(32))


class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    document_id: Mapped[str] = mapped_column(String(32), ForeignKey("documents.id"))
    kind: Mapped[str] = mapped_column(String(24))  # bank_csv | invoice_pdf | invoice_csv | po_csv | receipt_csv | fx_csv
    status: Mapped[str] = mapped_column(String(16))  # preview | committed | reverted
    parser_version: Mapped[str] = mapped_column(String(16))
    reprocess_of: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_by: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[str] = mapped_column(String(32))
    committed_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reverted_at: Mapped[str | None] = mapped_column(String(32), nullable=True)


class ImportRow(Base):
    """Transformation record: raw observed cells -> parsed proposal (+confidence, flags) -> human correction."""
    __tablename__ = "import_rows"
    id: Mapped[str] = pk()
    batch_id: Mapped[str] = mapped_column(String(32), ForeignKey("import_batches.id"), index=True)
    workspace_id: Mapped[str] = ws()
    row_no: Mapped[int] = mapped_column(Integer)
    raw: Mapped[dict] = mapped_column(JSON)  # observed (account numbers masked before storage)
    parsed: Mapped[dict] = mapped_column(JSON)  # extractor proposal
    confidence: Mapped[float] = mapped_column(Float)
    flags: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16))  # accepted | rejected
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    corrected_by: Mapped[str | None] = mapped_column(String(32), nullable=True)  # human decision marker
    correction: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class BankLine(Base):
    __tablename__ = "bank_lines"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    batch_id: Mapped[str] = mapped_column(String(32), ForeignKey("import_batches.id"))
    import_row_id: Mapped[str] = mapped_column(String(32))
    line_ref: Mapped[str] = mapped_column(String(80))
    posting_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    currency: Mapped[str] = mapped_column(String(3))
    amount_minor: Mapped[int] = mapped_column(Integer)
    counterparty: Mapped[str] = mapped_column(String(200))
    reference: Mapped[str] = mapped_column(String(300))
    account_masked: Mapped[str] = mapped_column(String(16))
    fingerprint: Mapped[str] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[str] = mapped_column(String(32))
    valid_to: Mapped[str | None] = mapped_column(String(32), nullable=True)
    __table_args__ = (Index("ix_bank_ws_fp", "workspace_id", "fingerprint"),)


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    batch_id: Mapped[str] = mapped_column(String(32), ForeignKey("import_batches.id"))
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    import_row_id: Mapped[str] = mapped_column(String(32))
    supplier: Mapped[str] = mapped_column(String(200))
    number: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(8))  # invoice | credit
    currency: Mapped[str] = mapped_column(String(3))
    total_minor: Mapped[int] = mapped_column(Integer)  # signed: credits are negative
    tax_minor: Mapped[int] = mapped_column(Integer, default=0)
    issue_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    due_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    po_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    lines: Mapped[list] = mapped_column(JSON, default=list)  # [{line_id, description, qty, unit_price_minor, amount_minor}]
    status: Mapped[str] = mapped_column(String(16))  # open | quarantined
    duplicate_of: Mapped[str | None] = mapped_column(String(32), nullable=True)
    dup_reason: Mapped[str | None] = mapped_column(String(60), nullable=True)
    dup_cleared: Mapped[bool] = mapped_column(Boolean, default=False)  # human decision: distinct document
    fingerprint: Mapped[str] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[str] = mapped_column(String(32))
    valid_to: Mapped[str | None] = mapped_column(String(32), nullable=True)


class POLine(Base):
    __tablename__ = "po_lines"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    batch_id: Mapped[str] = mapped_column(String(32), ForeignKey("import_batches.id"))
    import_row_id: Mapped[str] = mapped_column(String(32))
    po_number: Mapped[str] = mapped_column(String(80))
    line_no: Mapped[str] = mapped_column(String(20))
    supplier: Mapped[str] = mapped_column(String(200))
    sku: Mapped[str] = mapped_column(String(120))
    qty: Mapped[str] = mapped_column(String(32))
    unit_price_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3))
    fingerprint: Mapped[str] = mapped_column(String(64))
    valid_from: Mapped[str] = mapped_column(String(32))
    valid_to: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Receipt(Base):
    __tablename__ = "receipts"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    batch_id: Mapped[str] = mapped_column(String(32), ForeignKey("import_batches.id"))
    import_row_id: Mapped[str] = mapped_column(String(32))
    receipt_ref: Mapped[str] = mapped_column(String(80))
    po_number: Mapped[str] = mapped_column(String(80))
    line_no: Mapped[str] = mapped_column(String(20))
    qty: Mapped[str] = mapped_column(String(32))
    received_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    valid_from: Mapped[str] = mapped_column(String(32))
    valid_to: Mapped[str | None] = mapped_column(String(32), nullable=True)


class FxRate(Base):
    __tablename__ = "fx_rates"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    batch_id: Mapped[str] = mapped_column(String(32), ForeignKey("import_batches.id"))
    base: Mapped[str] = mapped_column(String(3))
    quote: Mapped[str] = mapped_column(String(3))
    rate: Mapped[str] = mapped_column(String(40))  # 1 base = rate quote
    rate_date: Mapped[str] = mapped_column(String(10))
    valid_to: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    kind: Mapped[str] = mapped_column(String(16))  # rehearsal | investigation
    status: Mapped[str] = mapped_column(String(16))  # queued|running|paused|succeeded|failed|cancelled|interrupted
    mode: Mapped[str] = mapped_column(String(16))
    step_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    checkpoint: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[str] = mapped_column(String(32))
    updated_at: Mapped[str] = mapped_column(String(32))


class RunEvent(Base):
    __tablename__ = "run_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(32), ForeignKey("runs.id"), index=True)
    workspace_id: Mapped[str] = ws()
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON)
    ts: Mapped[str] = mapped_column(String(32))
    __table_args__ = (UniqueConstraint("run_id", "seq"),)


class Batch(Base):
    """A simulated posting batch. Nothing here ever leaves the system: there is no bank or ERP writer."""
    __tablename__ = "batches"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    run_id: Mapped[str] = mapped_column(String(32), ForeignKey("runs.id"))
    policy_key: Mapped[str] = mapped_column(String(8))
    policy: Mapped[dict] = mapped_column(JSON)
    plan: Mapped[dict] = mapped_column(JSON)  # calculated result frozen at draft time
    status: Mapped[str] = mapped_column(String(20))  # draft|pending_approval|approved|posted|reversed|rejected|stale
    prepared_by: Mapped[str] = mapped_column(String(32))
    input_hash: Mapped[str] = mapped_column(String(64))
    balance_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    replay_of: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[str] = mapped_column(String(32))


class BatchEvent(Base):
    """Append-only history. Reversal adds events and compensating journal rows; nothing is erased."""
    __tablename__ = "batch_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(String(32), ForeignKey("batches.id"), index=True)
    workspace_id: Mapped[str] = ws()
    type: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict] = mapped_column(JSON)
    ts: Mapped[str] = mapped_column(String(32))


class Journal(Base):
    """Simulated allocation journal. sign=+1 posts, sign=-1 reverses. invoice_id NULL = accepted residual."""
    __tablename__ = "journal"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = ws()
    batch_id: Mapped[str] = mapped_column(String(32), ForeignKey("batches.id"), index=True)
    group_key: Mapped[str] = mapped_column(String(32))
    rule: Mapped[str] = mapped_column(String(40))
    bank_line_id: Mapped[str] = mapped_column(String(32))
    invoice_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    amount_minor: Mapped[int] = mapped_column(Integer)  # in bank-line currency
    currency: Mapped[str] = mapped_column(String(3))
    invoice_amount_minor: Mapped[int | None] = mapped_column(Integer, nullable=True)  # in invoice currency
    fx: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    sign: Mapped[int] = mapped_column(Integer)
    ts: Mapped[str] = mapped_column(String(32))


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    batch_id: Mapped[str] = mapped_column(String(32), ForeignKey("batches.id"))
    reviewer_id: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(40))
    input_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))  # valid | stale | expired | revoked
    findings: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[str] = mapped_column(String(32))


class Trace(Base):
    __tablename__ = "traces"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = ws()
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    role: Mapped[str] = mapped_column(String(24))  # extractor | matcher | investigator | reviewer
    step: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(String(300))
    tool: Mapped[str | None] = mapped_column(String(60), nullable=True)
    params: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)
    evidence: Mapped[list] = mapped_column(JSON)
    duration_ms: Mapped[float] = mapped_column(Float)
    cost: Mapped[dict] = mapped_column(JSON)
    source: Mapped[str] = mapped_column(String(24))  # deterministic | model_live | model_mock | replay
    ts: Mapped[str] = mapped_column(String(32))


class Decision(Base):
    """Human decisions, kept apart from model suggestions (traces) and calculated results (runs/batches)."""
    __tablename__ = "decisions"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = ws()
    subject_type: Mapped[str] = mapped_column(String(24))
    subject_id: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(String(500))
    actor: Mapped[str] = mapped_column(String(32))
    ts: Mapped[str] = mapped_column(String(32))


class Pref(Base):
    __tablename__ = "prefs"
    user_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON)


class Idem(Base):
    __tablename__ = "idempotency_keys"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int] = mapped_column(Integer)
    response: Mapped[dict] = mapped_column(JSON)


class Audit(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = ws()
    actor: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(60))
    subject: Mapped[str] = mapped_column(String(80))
    detail: Mapped[dict] = mapped_column(JSON)
    ts: Mapped[str] = mapped_column(String(32))
