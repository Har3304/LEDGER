"""Synthetic benchmark: exact-reference baseline vs LEDGER matching on identical generated ledgers with known truth.

Everything here is synthetic. It measures the matcher on invented data with a fixed generator; it says nothing about
any real customer's ledger and nothing about any other vendor's product.

    python -m ledger.bench --seeds 101 102 103 104 105 --payments 200 --out ../docs/benchmarks
"""
from __future__ import annotations

import argparse
import json
import platform
import random
import sys
import time
from dataclasses import asdict, replace
from pathlib import Path

from .engine import ENGINE_VERSION, BankItem, InvItem, Policy, Snapshot, duplicate_candidates, evaluate
from .util import hash_obj, number_key, party_key

MIX = [("exact_ref", 0.38), ("multi_ref", 0.10), ("no_ref_one_to_many", 0.14), ("near_amount", 0.08), ("early_payment", 0.05),
       ("ambiguous_twins", 0.05), ("no_invoice", 0.07), ("disputed_amount", 0.05), ("coincidence", 0.04), ("double_payment", 0.04)]
METHODS = {
    "baseline_exact_reference": Policy(key="x", label="Exact reference and amount only", exact_only=True),
    "ledger_policy_a": Policy(key="a", label="Policy A exact amounts"),
    "ledger_policy_b": Policy(key="b", label="Policy B +/-5.00 and 3 days", amount_abs_minor=500, date_window_days=3),
}


def generate(seed: int, payments: int = 200, suppliers: int = 25) -> tuple[Snapshot, dict]:
    """Returns (snapshot, truth). truth = {bank_id: frozenset(invoice_ids) or None, 'duplicates': set(invoice ids)}."""
    r = random.Random(seed)
    names = [f"Supplier {i:02d} {'Pvt Ltd' if i % 3 else 'LLP'}" for i in range(suppliers)]
    bank: list[BankItem] = []
    invs: list[InvItem] = []
    truth: dict = {}
    dups: set[str] = set()
    counter = {"inv": 0}

    def new_inv(sup: str, amount: int, date: str, number: str | None = None) -> InvItem:
        counter["inv"] += 1
        n = counter["inv"]
        num = number or f"{sup[9:11]}-{1000 + n}"
        i = InvItem(f"i{n}", hash_obj([seed, "i", n]), party_key(sup), number_key(num), "INR", amount, date, None, "open", False, n)
        invs.append(i)
        return i

    def amount() -> int:
        return r.randrange(5_000, 900_000) // 50 * 50 + r.choice([0, 0, 0, 25, 99])

    for n in range(payments):
        kind = r.choices([k for k, _ in MIX], [w for _, w in MIX])[0]
        sup = r.choice(names)
        day = r.randrange(5, 27)
        idate, pdate = f"2026-11-{r.randrange(1, day):02d}", f"2026-11-{day:02d}"
        bid = f"b{n}"
        truth.setdefault("kind", {})[bid] = kind

        def add(amt: int, ref: str, date: str = pdate, party: str = sup, bid: str = bid, n: int = n) -> None:
            bank.append(BankItem(bid, hash_obj([seed, "b", n]), date, "INR", amt, party_key(party), ref))

        if kind == "exact_ref":
            i = new_inv(sup, amount(), idate)
            add(i.amount, f"PAYMENT INV {i.number}")
            truth[bid] = frozenset([i.id])
        elif kind == "multi_ref":
            its = [new_inv(sup, amount(), idate) for _ in range(r.choice([2, 2, 3]))]
            add(sum(i.amount for i in its), "INV " + " ".join(i.number for i in its))
            truth[bid] = frozenset(i.id for i in its)
        elif kind == "no_ref_one_to_many":
            its = [new_inv(sup, amount(), idate) for _ in range(r.choice([1, 2, 3]))]
            add(sum(i.amount for i in its), "MONTHLY SETTLEMENT")
            truth[bid] = frozenset(i.id for i in its)
        elif kind == "near_amount":  # bank charge or rounding: belongs to the invoice, off by up to 5.00
            i = new_inv(sup, amount(), idate)
            add(i.amount - r.randrange(1, 500), f"INV {i.number}")
            truth[bid] = frozenset([i.id])
        elif kind == "early_payment":  # advance paid 1-3 days before the invoice date
            gap = r.choice([1, 2, 3])
            i = new_inv(sup, amount(), f"2026-11-{day + gap:02d}")
            add(i.amount, f"ADVANCE INV {i.number}")
            truth[bid] = frozenset([i.id])
        elif kind == "ambiguous_twins":  # two open invoices of the same amount; the bank line does not say which
            a = amount()
            i1, _ = new_inv(sup, a, idate), new_inv(sup, a, idate)
            add(a, "SETTLEMENT")
            truth[bid] = frozenset([i1.id])
        elif kind == "no_invoice":
            add(amount(), "MISC TRANSFER")
            truth[bid] = None
        elif kind == "disputed_amount":  # references an invoice but is short by more than any tolerance: must be reviewed
            i = new_inv(sup, amount(), idate)
            add(i.amount - r.randrange(2_000, 40_000), f"PART INV {i.number}")
            truth[bid] = None
        elif kind == "coincidence":  # unrelated payment whose amount happens to equal one open invoice of that supplier
            i = new_inv(sup, amount(), idate)
            add(i.amount, "RENT DEPOSIT")
            truth[bid] = None
        else:  # double_payment: the same invoice paid twice; the second payment must not be matched
            i = new_inv(sup, amount(), idate)
            add(i.amount, f"INV {i.number}")
            truth[bid] = frozenset([i.id])
            truth.setdefault("pair", {})[f"b{n}x"] = bid
            truth["pair"][bid] = f"b{n}x"
            bid = f"b{n}x"
            truth["kind"][bid] = kind
            bank.append(BankItem(bid, hash_obj([seed, "bx", n]), pdate, "INR", i.amount, party_key(sup), f"INV {i.number} RESEND"))
            truth[bid] = None
    # duplicates: 10% of invoices re-sent; a third exactly, a third reformatted, a third with a mistyped number (hard case)
    for src in r.sample(invs, max(1, len(invs) // 10)):
        counter["inv"] += 1
        n = counter["inv"]
        style = r.choice(["exact", "reformatted", "mistyped"])
        raw = src.number if style == "exact" else ("INV/00" + src.number) if style == "reformatted" else src.number[:-1] + str((int(src.number[-1]) + 1) % 10)
        d = InvItem(f"i{n}", hash_obj([seed, "i", n]), src.supplier, number_key(raw) if style != "reformatted" else number_key(src.number), "INR", src.amount, src.date, None, "open", False, n)
        invs.append(d)
        dups.add(d.id)
        truth.setdefault("dup_style", {})[d.id] = style
    q = duplicate_candidates(invs)  # same function the ingestion service uses to quarantine
    invs = [replace(i, status="quarantined") if i.id in q else i for i in invs]
    truth["duplicates"] = dups
    truth["quarantined"] = set(q)
    return Snapshot(bank=bank, invoices=invs), truth


def score(snap: Snapshot, truth: dict, policy: Policy) -> dict:
    t0 = time.perf_counter()
    res = evaluate(snap, policy)
    ms = (time.perf_counter() - t0) * 1000
    amount = {b.id: b.amount for b in snap.bank}
    auto = false = correct = tolerant = 0
    matched: set[str] = set()
    false_by_kind: dict[str, int] = {}
    by_evidence: dict[str, dict] = {}
    by_bank = {bid: g for g in res["groups"] for bid in g["bank_ids"]}
    for bid, g in by_bank.items():
        auto += 1
        matched.add(bid)
        got = frozenset(g["invoice_ids"])
        ok = len(g["bank_ids"]) == 1 and truth.get(bid) == got
        pair = truth.get("pair", {}).get(bid)
        if not ok and pair and pair not in by_bank and len(g["bank_ids"]) == 1 and got == (truth.get(pair) or truth.get(bid)):
            ok = True  # of two payments for one invoice, either may settle it as long as the other is held
        correct += ok
        false += not ok
        if not ok:
            k = truth["kind"][bid]
            false_by_kind[k] = false_by_kind.get(k, 0) + 1
        tolerant += bool(g["within_tolerance"])
        tier = by_evidence.setdefault(g["evidence"], {"auto": 0, "false": 0})
        tier["auto"] += 1
        tier["false"] += not ok
    should = [b for b in amount if truth.get(b) is not None]
    unexplained = sum(amount[b] for b in amount if b not in matched)
    dup_hit = len(truth["duplicates"] & truth["quarantined"])
    return {
        "bank_lines": len(amount), "auto_matched": auto, "correct_auto_matches": correct, "false_auto_matches": false, "false_by_kind": false_by_kind, "by_evidence": by_evidence,
        "false_auto_match_rate": {"numerator": false, "denominator": auto, "value": round(false / auto, 6) if auto else None, "unit": "share of auto-matched bank lines"},
        "amount_left_unexplained": {"numerator": unexplained, "denominator": sum(amount.values()), "value": round(unexplained / sum(amount.values()), 6), "unit": "INR minor units; share of payment value"},
        "match_recall": {"numerator": correct, "denominator": len(should), "unit": "correct auto-matches over bank lines that have a true match"},
        "duplicate_recall": {"numerator": dup_hit, "denominator": len(truth["duplicates"]), "value": round(dup_hit / len(truth["duplicates"]), 6), "unit": "injected duplicate invoices quarantined",
                             "false_quarantines": len(truth["quarantined"] - truth["duplicates"]), "note": "quarantine happens at ingestion and is identical for every method"},
        "reviewer_effort": {"unmatched_bank_lines": len(amount) - len(matched), "tolerance_accepted_to_review": tolerant,
                            "total_touches": len(amount) - len(matched) + tolerant, "unit": "items a reviewer must open"},
        "quarantined_absorbing_payment": sum(1 for g in res["groups"] for a in g["allocations"] if a["invoice_id"] in truth["quarantined"]),
        "engine_ms": round(ms, 1),
    }


def run(seeds: list[int], payments: int) -> dict:
    out: dict = {"kind": "synthetic", "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "engine_version": ENGINE_VERSION,
                 "python": sys.version.split()[0], "platform": platform.platform(), "seeds": seeds, "payments_per_seed": payments,
                 "generator_mix": dict(MIX), "configuration": {k: asdict(v) for k, v in METHODS.items()}, "raw": [], "totals": {}}
    for seed in seeds:
        snap, truth = generate(seed, payments)
        for name, pol in METHODS.items():
            out["raw"].append({"seed": seed, "method": name, **score(snap, truth, pol)})
    for name in METHODS:
        rows = [r for r in out["raw"] if r["method"] == name]
        def agg(path: str, rows: list = rows) -> int:
            return sum(_dig(r, path) for r in rows)

        fa, au = agg("false_auto_match_rate.numerator"), agg("false_auto_match_rate.denominator")
        un, tot = agg("amount_left_unexplained.numerator"), agg("amount_left_unexplained.denominator")
        dn, dd = agg("duplicate_recall.numerator"), agg("duplicate_recall.denominator")
        out["totals"][name] = {
            "sample_size_bank_lines": agg("bank_lines"),
            "false_auto_match_rate": {"numerator": fa, "denominator": au, "value": round(fa / au, 6) if au else None},
            "amount_left_unexplained": {"numerator_minor": un, "denominator_minor": tot, "value": round(un / tot, 6)},
            "match_recall": {"numerator": agg("match_recall.numerator"), "denominator": agg("match_recall.denominator")},
            "duplicate_recall": {"numerator": dn, "denominator": dd, "value": round(dn / dd, 6), "false_quarantines": agg("duplicate_recall.false_quarantines")},
            "reviewer_effort": {"unmatched_bank_lines": agg("reviewer_effort.unmatched_bank_lines"), "tolerance_accepted_to_review": agg("reviewer_effort.tolerance_accepted_to_review"),
                                "total_touches": agg("reviewer_effort.total_touches")},
            "quarantined_absorbing_payment": agg("quarantined_absorbing_payment"),
            "by_evidence": {e: {"auto": sum(r["by_evidence"].get(e, {}).get("auto", 0) for r in rows), "false": sum(r["by_evidence"].get(e, {}).get("false", 0) for r in rows)}
                            for e in ("identifier", "amount_only")},
            "false_by_kind": {k: sum(r["false_by_kind"].get(k, 0) for r in rows) for k in sorted({k for r in rows for k in r["false_by_kind"]})},
        }
    return out


def _dig(d: dict, path: str):
    for k in path.split("."):
        d = d[k]
    return d


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[101, 102, 103, 104, 105])
    ap.add_argument("--payments", type=int, default=200)
    ap.add_argument("--out", default="../docs/benchmarks")
    a = ap.parse_args()
    res = run(a.seeds, a.payments)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(res, indent=1, default=list))
    for name, t in res["totals"].items():
        print(f"{name:26s} n={t['sample_size_bank_lines']} false_auto={t['false_auto_match_rate']['numerator']}/{t['false_auto_match_rate']['denominator']} "
              f"unexplained={t['amount_left_unexplained']['value']:.4f} recall={t['match_recall']['numerator']}/{t['match_recall']['denominator']} "
              f"dup_recall={t['duplicate_recall']['numerator']}/{t['duplicate_recall']['denominator']} touches={t['reviewer_effort']['total_touches']} by_evidence={t['by_evidence']}")


if __name__ == "__main__":
    main()
