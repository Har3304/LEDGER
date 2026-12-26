"""Unit tests for the pure engine: boundaries, adversarial inputs, uniqueness, currencies, three-way."""
from __future__ import annotations

import random
from decimal import Decimal

import pytest

from ledger.engine import BankItem, InvItem, PoItem, Policy, RcptItem, Snapshot, diff, evaluate, three_way
from ledger.money import MoneyError, convert, fmt, qty_times_price, to_minor


def bank(i, amount, party="A", ref="", date="2026-11-28", ccy="INR"):
    return BankItem(f"b{i}", f"fb{i}", date, ccy, amount, party, ref)


def inv(i, amount, number=None, supplier="A", date="2026-11-01", status="open", ccy="INR", seq=None):
    return InvItem(f"i{i}", f"fi{i}", supplier, number or f"N{i}", ccy, amount, date, None, status, False, seq if seq is not None else i)


def ev(banks, invs, policy=None, **kw):
    return evaluate(Snapshot(bank=banks, invoices=invs, **kw), policy or Policy())


def rules(res):
    return [g["rule"] for g in res["groups"]]


def exc(res):
    return sorted(e["type"] for e in res["exceptions"])


def test_boundary_tolerance_is_inclusive_and_one_minor_unit_over_is_rejected():
    pol = Policy(key="b", amount_abs_minor=500)
    at = ev([bank(1, 100000 - 500, ref="N1")], [inv(1, 100000)], pol)
    over = ev([bank(1, 100000 - 501, ref="N1")], [inv(1, 100000)], pol)
    assert rules(at) == ["reference_within_tolerance"] and at["groups"][0]["residual_minor"] == -500
    assert rules(over) == [] and exc(over) == ["reference_amount_mismatch"]


def test_boundary_date_window_is_inclusive():
    b = [bank(1, 5000, ref="N1", date="2026-11-27")]
    assert rules(ev(b, [inv(1, 5000, date="2026-11-30")], Policy(date_window_days=3))) == ["exact_reference"]
    assert rules(ev(b, [inv(1, 5000, date="2026-12-01")], Policy(date_window_days=3))) == []
    assert exc(ev(b, [inv(1, 5000, date="2026-11-28")])) == ["payment_predates_invoice"]


def test_uniqueness_two_equal_answers_is_an_exception_not_a_guess():
    res = ev([bank(1, 50000)], [inv(1, 50000), inv(2, 50000)])
    assert rules(res) == [] and exc(res) == ["ambiguous_match"]


def test_competing_payments_for_one_invoice_are_both_held():
    res = ev([bank(1, 50000), bank(2, 50000)], [inv(1, 50000)])
    assert rules(res) == [] and exc(res) == ["competing_payments", "competing_payments"]


def test_second_payment_naming_a_settled_invoice_is_flagged_as_possible_double_payment():
    res = evaluate(Snapshot(bank=[bank(2, 60000, ref="INV N1")], invoices=[inv(1, 0)], settled=frozenset({("A", "N1")})), Policy())
    assert rules(res) == [] and exc(res) == ["possible_double_payment"]


def test_many_to_one_and_many_to_many():
    res = ev([bank(1, 30000), bank(2, 70000)], [inv(1, 100000)])
    assert rules(res) == ["bounded_many_to_one"]
    assert sorted(a["amount_minor"] for a in res["groups"][0]["allocations"]) == [30000, 70000]
    res = ev([bank(1, 90000), bank(2, 60000)], [inv(1, 80000), inv(2, 70000)])
    assert rules(res) == ["bounded_many_to_many"]
    g = res["groups"][0]
    assert sum(a["amount_minor"] for a in g["allocations"]) == 150000 and g["residual_minor"] == 0


def test_credit_note_nets_inside_one_payment():
    res = ev([bank(1, 90000, ref="N1 N2")], [inv(1, 100000), inv(2, -10000)])
    assert rules(res) == ["exact_reference"] and res["summary"]["INR"]["unallocated_minor"] == 0


def test_partial_payment_leaves_the_invoice_open():
    assert exc(ev([bank(1, 40000, ref="N1")], [inv(1, 100000)])) == ["reference_amount_mismatch"], "off unless the policy opts in"
    res = ev([bank(1, 40000, ref="N1")], [inv(1, 100000)], Policy(key="b", amount_abs_minor=100, allow_partial_payment=True))
    assert rules(res) == ["partial_payment"] and res["groups"][0]["allocations"][0]["amount_minor"] == 40000
    assert res["summary"]["INR"]["open_invoices_minor"] == 60000


def test_quarantined_and_unquarantined_duplicates_never_absorb_payment():
    q = ev([bank(1, 40000, ref="N2")], [inv(2, 40000, number="N2", status="quarantined")])
    assert rules(q) == [] and "references_quarantined_invoice" in exc(q)
    # adversarial: a duplicate that slipped past quarantine is still excluded by the engine itself
    res = ev([bank(1, 80000)], [inv(1, 40000, number="N2", seq=1), inv(2, 40000, number="N2", seq=2)])
    assert "unquarantined_duplicate" in exc(res)
    assert all(a["invoice_id"] != "i2" for g in res["groups"] for a in g["allocations"])


def test_currencies_are_never_mixed_without_a_rate_dated_on_the_posting_date():
    b = [bank(1, 830000, ref="N1", ccy="INR")]
    i = [inv(1, 10000, ccy="USD")]
    assert exc(ev(b, i)) == ["missing_dated_rate"]
    assert exc(ev(b, i, fx={("USD", "INR", "2026-11-27"): Decimal("83")})) == ["missing_dated_rate"], "yesterday's rate is not accepted"
    res = ev(b, i, fx={("USD", "INR", "2026-11-28"): Decimal("83")})
    assert rules(res) == ["exact_reference"] and res["groups"][0]["allocations"][0]["fx"]["rate"] == "83"
    assert res["summary"]["INR"]["allocated_minor"] == 830000 and res["groups"][0]["allocations"][0]["invoice_amount_minor"] == 10000


def test_three_way_partial_over_and_orphan_receipts():
    po = [PoItem("p1", "77", "1", "B", "crate", Decimal(10), 2000, "INR"), PoItem("p2", "78", "1", "B", "bolt", Decimal("2.5"), 333, "INR")]
    rc = [RcptItem("r1", "77", "1", Decimal(8), None), RcptItem("r2", "78", "1", Decimal(3), None), RcptItem("r3", "99", "1", Decimal(1), None)]
    rows = {r["po_number"]: r for r in three_way(Snapshot(po_lines=po, receipts=rc))}
    assert rows["77"]["pending_minor"] == 4000 and rows["77"]["status"] == "pending_receipt"
    assert rows["78"]["status"] == "over_received" and rows["78"]["pending_minor"] == 0
    assert rows["99"]["status"] == "receipt_without_po"
    assert qty_times_price(Decimal("2.5"), 333) == 832, "half-even rounding of 832.5"


def test_diff_lists_exactly_what_policy_b_newly_accepts():
    banks = [bank(1, 100000, ref="N1"), bank(2, 49800, ref="N2"), bank(3, 7500, ref="N3", date="2026-11-27")]
    invs = [inv(1, 100000), inv(2, 50000), inv(3, 7500, date="2026-11-29")]
    a = ev(banks, invs, Policy(key="a"))
    b = ev(banks, invs, Policy(key="b", amount_abs_minor=500, date_window_days=3))
    d = diff(a, b)
    assert d["unchanged"] == 1 and len(d["newly_accepted"]) == 2 and d["no_longer_accepted"] == []
    assert sorted((g["residual_minor"], g["days_early"]) for g in d["newly_accepted"]) == [(-200, 0), (0, 2)]
    assert d["newly_accepted_discrepancy_minor"] == {"INR": 200}


def test_exact_only_baseline_skips_bounded_matching():
    res = ev([bank(1, 100000)], [inv(1, 60000), inv(2, 40000)], Policy(exact_only=True))
    assert rules(res) == [] and res["summary"]["INR"]["unexplained_minor"] == 100000


def test_adversarial_subset_bomb_stays_bounded_and_deterministic():
    invs = [inv(i, 1000 + i) for i in range(1, 60)]
    res1 = ev([bank(1, 999999)], invs)
    res2 = ev([bank(1, 999999)], list(reversed(invs)))
    assert rules(res1) == [] and res1["plan_hash"] == res2["plan_hash"]


@pytest.mark.parametrize("seed", range(25))
def test_property_money_is_conserved(seed):
    rnd = random.Random(seed)
    invs = [inv(i, rnd.choice([10000, 25000, 40000, 55500, 99999]), supplier=rnd.choice("AB")) for i in range(1, 9)]
    banks = [bank(i, rnd.choice([10000, 35000, 50000, 65500, 95500, 99990]), party=rnd.choice("AB")) for i in range(1, 6)]
    res = ev(banks, invs, Policy(key="b", amount_abs_minor=rnd.choice([0, 10, 500])))
    amount = {b.id: b.amount for b in banks}
    used_b, used_i = [], []
    for g in res["groups"]:
        used_b += g["bank_ids"]
        used_i += g["invoice_ids"]
        for bid in g["bank_ids"]:
            got = sum(a["amount_minor"] for a in g["allocations"] if a["bank_id"] == bid) + sum(r["amount_minor"] for r in g["residuals"] if r["bank_id"] == bid)
            assert got == amount[bid], "each bank line is fully explained by allocations plus recorded residual"
        assert abs(g["residual_minor"]) <= 500
    assert len(used_b) == len(set(used_b)) and len(used_i) == len(set(used_i)), "no record is used twice"
    s = res["summary"]["INR"]
    assert s["payments_minor"] == sum(amount.values())
    assert s["allocated_minor"] + sum(g["residual_minor"] for g in res["groups"]) + s["unexplained_minor"] == s["payments_minor"]


def test_money_parsing_is_exact_and_strict():
    assert to_minor("1,000.00", "INR") == 100000 and to_minor("(12.50)", "INR") == -1250 and to_minor("500", "JPY") == 500
    assert to_minor("0.1", "INR") + to_minor("0.2", "INR") == to_minor("0.3", "INR")
    for bad in ("10.005", "abc", "1e400", "NaN", ""):
        with pytest.raises(MoneyError):
            to_minor(bad, "INR")
    with pytest.raises(MoneyError):
        to_minor(1.1, "INR")
    with pytest.raises(MoneyError):
        to_minor("5", "XXX")
    assert fmt(100000, "INR") == "₹1,000.00" and fmt(-5, "INR") == "-₹0.05" and fmt(500, "JPY") == "¥500"
    assert convert(10000, Decimal("83.125"), "USD", "INR") == 831250 and convert(1000, Decimal("0.0067"), "JPY", "USD") == 670
