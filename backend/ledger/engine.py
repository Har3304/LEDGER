"""Deterministic reconciliation engine. Pure functions: no I/O, no clock, no randomness, integer arithmetic.

Order of work (see docs/ARCHITECTURE.md):
  1. exact identifiers  - an invoice number found in the bank reference, same counterparty
  2. bounded matching   - subset search within one counterparty and currency, 1:n, n:1 and m:n, with a
                          uniqueness constraint: more than one admissible answer is an exception, never a guess
  3. three-way check    - ordered vs received quantity per purchase-order line
Quarantined duplicates are never candidates, so a duplicate cannot absorb a payment.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import date
from decimal import Decimal
from itertools import combinations

from .money import convert, qty_times_price
from .util import hash_obj, ref_tokens

ENGINE_VERSION = "1.0"


@dataclass(frozen=True)
class Policy:
    key: str = "a"
    label: str = "Exact amounts"
    amount_abs_minor: int = 0  # absolute tolerance, minor units of the bank line currency
    amount_bp: int = 0  # relative tolerance, basis points of the bank amount (larger of the two applies)
    date_window_days: int = 0  # a payment may precede the invoice date by at most this many days
    max_group: int = 6  # invoices per group
    max_bank_group: int = 3  # bank lines per group
    max_candidates: int = 16  # bound on the candidate pool per search
    exact_only: bool = False  # baseline: exact reference + exact amount only
    allow_partial_payment: bool = False  # off by default: an underpayment is an exception unless the policy opts in

    def tol(self, amount: int) -> int:
        return max(self.amount_abs_minor, abs(amount) * self.amount_bp // 10000)


@dataclass(frozen=True)
class BankItem:
    id: str
    fp: str
    date: str | None
    currency: str
    amount: int
    party: str
    reference: str


@dataclass(frozen=True)
class InvItem:
    id: str
    fp: str
    supplier: str
    number: str
    currency: str
    amount: int  # open amount, signed (credits negative)
    date: str | None
    due: str | None
    status: str  # open | quarantined
    cleared: bool = False
    seq: int = 0


@dataclass(frozen=True)
class PoItem:
    id: str
    po: str
    line: str
    supplier: str
    sku: str
    qty: Decimal
    price_minor: int
    currency: str


@dataclass(frozen=True)
class RcptItem:
    id: str
    po: str
    line: str
    qty: Decimal
    date: str | None


@dataclass
class Snapshot:
    bank: list[BankItem] = field(default_factory=list)
    invoices: list[InvItem] = field(default_factory=list)
    po_lines: list[PoItem] = field(default_factory=list)
    receipts: list[RcptItem] = field(default_factory=list)
    fx: dict[tuple[str, str, str], Decimal] = field(default_factory=dict)  # (base, quote, date) -> rate
    settled: frozenset[tuple[str, str]] = frozenset()  # (supplier, number) already fully allocated

    def hash(self) -> str:
        return hash_obj({
            "v": ENGINE_VERSION,
            "bank": sorted([b.fp, b.amount] for b in self.bank),
            "inv": sorted([i.fp, i.amount, i.status, i.cleared] for i in self.invoices),
            "po": sorted([p.po, p.line, str(p.qty), p.price_minor, p.currency] for p in self.po_lines),
            "rc": sorted([r.po, r.line, str(r.qty), r.date or "", r.id] for r in self.receipts),
            "fx": sorted([*k, str(v)] for k, v in self.fx.items()),
            "settled": sorted(self.settled),
        })


def _days(a: str | None, b: str | None) -> int | None:
    if not a or not b:
        return None
    return (date.fromisoformat(a) - date.fromisoformat(b)).days


def duplicate_candidates(invoices: list[InvItem]) -> dict[str, tuple[str, str]]:
    """Later arrivals sharing (supplier, number) with an earlier invoice -> {dup_id: (original_id, reason)}."""
    first: dict[tuple[str, str], InvItem] = {}
    out: dict[str, tuple[str, str]] = {}
    for inv in sorted(invoices, key=lambda i: (i.seq, i.fp)):
        if inv.cleared or not inv.number:
            continue
        k = (inv.supplier, inv.number)
        if k in first:
            o = first[k]
            out[inv.id] = (o.id, "same_supplier_number_amount" if o.amount == inv.amount else "same_supplier_number_conflicting_amount")
        else:
            first[k] = inv
    return out


class _Matcher:
    def __init__(self, snap: Snapshot, policy: Policy):
        self.s, self.p = snap, policy
        self.groups: list[dict] = []
        self.exceptions: list[dict] = []
        dups = duplicate_candidates(snap.invoices)
        self.quarantined = [i for i in snap.invoices if i.status == "quarantined"]
        self.unquarantined_dups = [i for i in snap.invoices if i.status != "quarantined" and i.id in dups]
        blocked = {i.id for i in self.quarantined} | {i.id for i in self.unquarantined_dups}
        self.inv = {i.id: i for i in snap.invoices if i.id not in blocked and i.amount != 0}
        self.bank = {b.id: b for b in sorted(snap.bank, key=lambda b: (b.date or "", b.fp)) if b.amount > 0}
        self.skipped_bank = [b for b in snap.bank if b.amount <= 0]
        self.note: dict[str, dict] = {}  # bank id -> exception hint

    # -- helpers
    def conv(self, inv: InvItem, b: BankItem) -> tuple[int, dict | None] | None:
        if inv.currency == b.currency:
            return inv.amount, None
        if not b.date:
            return None
        rate = self.s.fx.get((inv.currency, b.currency, b.date))
        if rate is None:
            return None  # never mix currencies without a rate dated on the posting date
        return convert(inv.amount, rate, inv.currency, b.currency), {
            "base": inv.currency, "quote": b.currency, "rate": str(rate), "rate_date": b.date}

    def eligible(self, b: BankItem, inv: InvItem) -> bool:
        gap = _days(inv.date, b.date)  # >0: invoice dated after the payment
        return gap is None or gap <= self.p.date_window_days

    def add_group(self, rule: str, banks: list[BankItem], invs: list[InvItem], partial: bool = False) -> None:
        amounts = {i.id: self.conv(i, banks[0]) for i in invs}
        allocations: list[dict] = []
        residuals: list[dict] = []
        if len(banks) == 1:
            b = banks[0]
            if partial:
                allocations.append(self._alloc(b, invs[0], b.amount, amounts[invs[0].id]))
            else:
                for i in invs:
                    allocations.append(self._alloc(b, i, amounts[i.id][0], amounts[i.id]))  # type: ignore[index]
            res = b.amount - sum(a["amount_minor"] for a in allocations)
            if res:
                residuals.append({"bank_id": b.id, "amount_minor": res})
        else:
            cap = [[b, b.amount] for b in banks]
            bi = 0
            for i in invs:
                need = amounts[i.id][0]  # type: ignore[index]
                while need > 0 and bi < len(cap):
                    take = min(need, cap[bi][1])
                    if take > 0:
                        allocations.append(self._alloc(cap[bi][0], i, take, amounts[i.id]))
                        cap[bi][1] -= take
                        need -= take
                    if cap[bi][1] == 0:
                        bi += 1
                if need > 0:  # underpaid within tolerance: last bank line settles the invoice in full
                    allocations[-1]["amount_minor"] += need
                    residuals.append({"bank_id": allocations[-1]["bank_id"], "amount_minor": -need})
            for b, left in cap:
                if left > 0:
                    residuals.append({"bank_id": b.id, "amount_minor": left})
                    if not any(a["bank_id"] == b.id for a in allocations):
                        allocations.append(self._alloc(b, invs[-1], 0, amounts[invs[-1].id]))
        for a in allocations:
            if a["fx"] is None:
                a["invoice_amount_minor"] = a["amount_minor"]
        residual = sum(r["amount_minor"] for r in residuals)
        gaps = [g for g in (_days(i.date, b.date) for b in banks for i in invs) if g is not None]
        days_early = max([g for g in gaps if g > 0], default=0)
        self.groups.append({
            "key": hash_obj([sorted(b.fp for b in banks), sorted(i.fp for i in invs), partial])[:24],
            "rule": rule,
            "currency": banks[0].currency,
            "bank_ids": [b.id for b in banks],
            "invoice_ids": [i.id for i in invs],
            "allocations": allocations,
            "residuals": residuals,
            "residual_minor": residual,
            "days_early": days_early,
            "within_tolerance": bool(residual) or days_early > 0,
            "evidence": "amount_only" if rule.startswith("bounded") else "identifier",  # amount-only matches carry no document reference
            "fact_kind": "calculated",
        })
        for b in banks:
            self.bank.pop(b.id, None)
            self.note.pop(b.id, None)
        if partial:
            self.inv[invs[0].id] = replace(invs[0], amount=invs[0].amount - banks[0].amount)
        else:
            for i in invs:
                self.inv.pop(i.id, None)

    @staticmethod
    def _alloc(b: BankItem, i: InvItem, amount: int, conv: tuple[int, dict | None] | None) -> dict:
        fx = conv[1] if conv else None
        return {"bank_id": b.id, "invoice_id": i.id, "amount_minor": amount, "fx": fx,
                "invoice_amount_minor": i.amount if fx else amount}

    # -- pass 1
    def exact_pass(self) -> None:
        for b in list(self.bank.values()):
            toks = ref_tokens(b.reference)
            if not toks:
                continue
            named = [i for i in self.inv.values() if len(i.number) >= 2 and i.number in toks and (not b.party or i.supplier == b.party)]
            settled_hit = [n for (s, n) in self.s.settled if n in toks and len(n) >= 2 and (not b.party or s == b.party)]
            quarantined_hit = [i for i in self.quarantined if i.number in toks and (not b.party or i.supplier == b.party)]
            if len({i.supplier for i in named}) > 1:
                self.note[b.id] = {"type": "ambiguous_match", "detail": {"reason": "reference matches several suppliers",
                                                                         "candidate_invoice_ids": sorted(i.id for i in named)}}
                continue
            if not named:
                if settled_hit:
                    self.note[b.id] = {"type": "possible_double_payment", "detail": {"invoice_numbers": sorted(settled_hit)}}
                elif quarantined_hit:
                    self.note[b.id] = {"type": "references_quarantined_invoice", "detail": {"invoice_ids": [i.id for i in quarantined_hit]}}
                continue
            usable = [i for i in named if self.conv(i, b) is not None]
            if len(usable) < len(named):
                self.note[b.id] = {"type": "missing_dated_rate", "detail": {
                    "invoice_ids": [i.id for i in named if i not in usable], "needed": f"rate dated {b.date}"}}
                continue
            if not all(self.eligible(b, i) for i in usable):
                self.note[b.id] = {"type": "payment_predates_invoice", "detail": {
                    "invoice_ids": [i.id for i in usable], "days_early": max(_days(i.date, b.date) or 0 for i in usable)}}
                continue
            total = sum(self.conv(i, b)[0] for i in usable)  # type: ignore[index]
            residual = b.amount - total
            usable.sort(key=lambda i: (i.number, i.fp))
            if residual == 0:
                self.add_group("exact_reference", [b], usable)
            elif self.p.exact_only:
                self.note[b.id] = {"type": "reference_amount_mismatch", "detail": {"residual_minor": residual}}
            elif abs(residual) <= self.p.tol(b.amount):
                self.add_group("reference_within_tolerance", [b], usable)
            elif self.p.allow_partial_payment and len(usable) == 1 and 0 < b.amount < total and usable[0].currency == b.currency:
                self.add_group("partial_payment", [b], usable, partial=True)
            else:
                self.note[b.id] = {"type": "reference_amount_mismatch", "detail": {"residual_minor": residual}}

    # -- pass 2
    def _solutions(self, banks: list[BankItem]) -> tuple[list[tuple[InvItem, ...]], bool]:
        b0 = banks[0]
        target = sum(b.amount for b in banks)
        pool = [i for i in self.inv.values()
                if i.supplier == b0.party and self.conv(i, b0) is not None and all(self.eligible(b, i) for b in banks)
                and (len(banks) == 1 or (i.amount > 0 and i.currency == b0.currency))]
        pool.sort(key=lambda i: (abs(_days(i.date, b0.date) or 0), i.fp))
        bounded = len(pool) > self.p.max_candidates
        pool = pool[: self.p.max_candidates]
        vals = [self.conv(i, b0)[0] for i in pool]  # type: ignore[index]
        tol = self.p.tol(target)
        exact: list[tuple[int, ...]] = []
        near: list[tuple[int, ...]] = []
        for k in range(1, min(self.p.max_group, len(pool)) + 1):
            for combo in combinations(range(len(pool)), k):
                d = target - sum(vals[c] for c in combo)
                if d == 0:
                    exact.append(combo)
                elif abs(d) <= tol:
                    near.append(combo)
        chosen = exact or near
        if not chosen:
            return [], bounded
        m = min(len(c) for c in chosen)
        minimal = [c for c in chosen if len(c) == m]
        if len(minimal) == 1 and all(set(minimal[0]) <= set(c) for c in chosen):
            chosen = minimal  # every other answer only adds a zero-sum set to the unique minimal one
        return [tuple(pool[c] for c in combo) for combo in chosen], bounded

    def bounded_pass(self) -> None:
        for size in range(1, self.p.max_bank_group + 1):
            by_party: dict[tuple[str, str], list[BankItem]] = {}
            for b in self.bank.values():
                if b.party:
                    by_party.setdefault((b.party, b.currency), []).append(b)
            accepted: list[tuple[list[BankItem], tuple[InvItem, ...]]] = []
            ambiguous: dict[str, dict] = {}
            for banks_all in by_party.values():
                banks_all = banks_all[: self.p.max_candidates]
                for combo in combinations(banks_all, size):
                    sols, bounded = self._solutions(list(combo))
                    if size > 1:
                        sols = [s for s in sols if len(s) >= 1]
                    if len(sols) == 1:
                        accepted.append((list(combo), sols[0]))
                    elif len(sols) > 1 and size == 1:
                        ambiguous[combo[0].id] = {"type": "ambiguous_match", "detail": {
                            "solutions": len(sols), "candidate_invoice_ids": sorted({i.id for s in sols for i in s}),
                            "search_bounded": bounded}}
            use_b: dict[str, int] = {}
            use_i: dict[str, int] = {}
            for banks, invs in accepted:
                for b in banks:
                    use_b[b.id] = use_b.get(b.id, 0) + 1
                for i in invs:
                    use_i[i.id] = use_i.get(i.id, 0) + 1
            for banks, invs in accepted:
                clash = any(use_b[b.id] > 1 for b in banks) or any(use_i[i.id] > 1 for i in invs)
                if clash:
                    for b in banks:
                        if size == 1:
                            self.note[b.id] = {"type": "competing_payments", "detail": {"invoice_ids": [i.id for i in invs]}}
                    continue
                residual = sum(b.amount for b in banks) - sum(self.conv(i, banks[0])[0] for i in invs)  # type: ignore[index]
                shape = ("one" if len(banks) == 1 else "many") + "_to_" + ("one" if len(invs) == 1 else "many")
                rule = f"bounded_{shape}" + ("_within_tolerance" if residual else "")
                self.add_group(rule, banks, sorted(invs, key=lambda i: (i.number, i.fp)))
            for bid, exc in ambiguous.items():
                if bid in self.bank:
                    self.note[bid] = exc

    def run(self) -> dict:
        self.exact_pass()
        if not self.p.exact_only:
            self.bounded_pass()
        for inv in self.quarantined:
            self.exceptions.append({"type": "duplicate_invoice", "severity": "hold", "subject_type": "invoice",
                                    "subject_id": inv.id, "amount_minor": inv.amount, "currency": inv.currency, "detail": {}})
        for inv in self.unquarantined_dups:
            self.exceptions.append({"type": "unquarantined_duplicate", "severity": "hold", "subject_type": "invoice",
                                    "subject_id": inv.id, "amount_minor": inv.amount, "currency": inv.currency, "detail": {}})
        for b in self.bank.values():
            n = self.note.get(b.id, {"type": "unmatched_bank", "detail": {}})
            self.exceptions.append({"type": n["type"], "severity": "review", "subject_type": "bank_line", "subject_id": b.id,
                                    "amount_minor": b.amount, "currency": b.currency, "detail": n["detail"]})
        for b in self.skipped_bank:
            self.exceptions.append({"type": "non_payment_line", "severity": "info", "subject_type": "bank_line",
                                    "subject_id": b.id, "amount_minor": b.amount, "currency": b.currency, "detail": {}})
        return {"groups": self.groups, "exceptions": self.exceptions, "open_invoice_ids": sorted(self.inv),
                "open_amounts": {k: v.amount for k, v in self.inv.items()}}


def three_way(snap: Snapshot) -> list[dict]:
    """Ordered vs received per PO line. pending = (ordered - received) x unit price, when positive."""
    got: dict[tuple[str, str], Decimal] = {}
    for r in snap.receipts:
        got[(r.po, r.line)] = got.get((r.po, r.line), Decimal(0)) + r.qty
    out = []
    for p in sorted(snap.po_lines, key=lambda p: (p.po, p.line)):
        rec = got.pop((p.po, p.line), Decimal(0))
        pend = max(p.qty - rec, Decimal(0))
        out.append({
            "po_line_id": p.id, "po_number": p.po, "line_no": p.line, "sku": p.sku, "supplier": p.supplier,
            "currency": p.currency, "ordered_qty": str(p.qty), "received_qty": str(rec), "pending_qty": str(pend),
            "unit_price_minor": p.price_minor, "ordered_minor": qty_times_price(p.qty, p.price_minor),
            "received_minor": qty_times_price(min(rec, p.qty), p.price_minor),
            "pending_minor": qty_times_price(pend, p.price_minor),
            "over_received_qty": str(max(rec - p.qty, Decimal(0))),
            "status": "complete" if pend == 0 and rec == p.qty else "over_received" if rec > p.qty else "pending_receipt",
            "fact_kind": "calculated",
            "derived_from": "po_lines.qty, po_lines.unit_price_minor, sum(receipts.qty)",
        })
    for (po, line), q in sorted(got.items()):
        out.append({"po_line_id": None, "po_number": po, "line_no": line, "status": "receipt_without_po",
                    "received_qty": str(q), "pending_minor": 0, "currency": None, "fact_kind": "calculated"})
    return out


def evaluate(snap: Snapshot, policy: Policy) -> dict:
    """Full calculated result for one policy. Every number is derived here, per currency, never across currencies."""
    m = _Matcher(snap, policy)
    res = m.run()
    tw = three_way(snap)
    for row in tw:
        if row["status"] == "pending_receipt":
            res["exceptions"].append({"type": "pending_receipt", "severity": "hold", "subject_type": "po_line",
                                      "subject_id": row["po_line_id"], "amount_minor": row["pending_minor"],
                                      "currency": row["currency"], "detail": {"po_number": row["po_number"], "pending_qty": row["pending_qty"]}})
        elif row["status"] in ("over_received", "receipt_without_po"):
            res["exceptions"].append({"type": row["status"], "severity": "review", "subject_type": "po_line",
                                      "subject_id": row["po_line_id"], "amount_minor": 0, "currency": row["currency"],
                                      "detail": {"po_number": row["po_number"]}})
    summary: dict[str, dict] = {}

    def cur(c: str) -> dict:
        return summary.setdefault(c, {"payments_minor": 0, "allocated_minor": 0, "unallocated_minor": 0, "unexplained_minor": 0,
                                      "accepted_discrepancy_minor": 0, "quarantined_count": 0, "quarantined_minor": 0,
                                      "pending_receipt_minor": 0, "open_invoices_minor": 0, "groups": 0, "unmatched_bank_lines": 0})

    matched_bank = {bid for g in res["groups"] for bid in g["bank_ids"]}
    for b in snap.bank:
        if b.amount > 0:
            cur(b.currency)["payments_minor"] += b.amount
            if b.id not in matched_bank:
                cur(b.currency)["unexplained_minor"] += b.amount
                cur(b.currency)["unmatched_bank_lines"] += 1
    for g in res["groups"]:
        c = cur(g["currency"])
        c["groups"] += 1
        c["allocated_minor"] += sum(a["amount_minor"] for a in g["allocations"])
        c["accepted_discrepancy_minor"] += sum(abs(r["amount_minor"]) for r in g["residuals"])
    for c in summary.values():
        c["unallocated_minor"] = c["payments_minor"] - c["allocated_minor"]
    for i in snap.invoices:
        if i.status == "quarantined":
            cur(i.currency)["quarantined_count"] += 1
            cur(i.currency)["quarantined_minor"] += i.amount
    ccy_of = {i.id: i.currency for i in snap.invoices}
    for iid, amt in res["open_amounts"].items():
        cur(ccy_of[iid])["open_invoices_minor"] += amt
    for row in tw:
        if row.get("currency"):
            cur(row["currency"])["pending_receipt_minor"] += row["pending_minor"]
    fps_b = {b.id: b.fp for b in snap.bank}
    fps_i = {i.id: i.fp for i in snap.invoices}
    plan_hash = hash_obj({
        "alloc": sorted([fps_b[a["bank_id"]], fps_i[a["invoice_id"]], a["amount_minor"]] for g in res["groups"] for a in g["allocations"]),
        "resid": sorted([fps_b[r["bank_id"]], r["amount_minor"]] for g in res["groups"] for r in g["residuals"]),
        "quarantined": sorted(i.fp for i in snap.invoices if i.status == "quarantined"),
        "pending": sorted([r["po_number"], r["line_no"], r["pending_minor"]] for r in tw),
        "summary": summary,
    })
    return {"policy": asdict(policy), "groups": res["groups"], "exceptions": res["exceptions"], "summary": summary,
            "three_way": tw, "plan_hash": plan_hash, "engine_version": ENGINE_VERSION, "open_invoice_ids": res["open_invoice_ids"]}


def diff(a: dict, b: dict) -> dict:
    """What policy B accepts that policy A does not (and the reverse). The rehearsal's central output."""
    ka = {g["key"]: g for g in a["groups"]}
    kb = {g["key"]: g for g in b["groups"]}
    newly = [kb[k] for k in kb if k not in ka]
    lost = [ka[k] for k in ka if k not in kb]
    return {
        "newly_accepted": newly, "no_longer_accepted": lost, "unchanged": len(set(ka) & set(kb)),
        "newly_accepted_discrepancy_minor": {c: sum(abs(r["amount_minor"]) for g in newly for r in g["residuals"] if g["currency"] == c)
                                             for c in sorted({g["currency"] for g in newly})},
        "fact_kind": "calculated",
    }


def cashflow(snap: Snapshot, open_ids: list[str], tw: list[dict], today: str) -> list[dict]:
    """Projected outflow from open payables, bucketed by due week, per currency. Undated items go to 'undated'."""
    buckets: dict[tuple[str, str], dict] = {}
    for inv in snap.invoices:
        if inv.id not in open_ids:
            continue
        due = inv.due or inv.date
        if due:
            d = date.fromisoformat(due)
            label = "overdue" if due < today else date.fromordinal(d.toordinal() - d.weekday()).isoformat()
        else:
            label = "undated"
        k = (inv.currency, label)
        bkt = buckets.setdefault(k, {"currency": inv.currency, "bucket": label, "due_minor": 0, "count": 0, "held_minor": 0})
        bkt["due_minor"] += inv.amount
        bkt["count"] += 1
    for row in tw:
        if row.get("pending_minor"):
            bkt = buckets.setdefault((row["currency"], "held_pending_receipt"), {
                "currency": row["currency"], "bucket": "held_pending_receipt", "due_minor": 0, "count": 0, "held_minor": 0})
            bkt["held_minor"] += row["pending_minor"]
            bkt["count"] += 1
    order = {"overdue": "0", "undated": "9998", "held_pending_receipt": "9999"}
    return sorted(buckets.values(), key=lambda b: (b["currency"], order.get(b["bucket"], b["bucket"])))
