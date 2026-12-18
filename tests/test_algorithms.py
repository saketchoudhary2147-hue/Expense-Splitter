"""Unit tests for integer-paise splitting and greedy debt simplification."""

from __future__ import annotations

import pytest

from backend.algorithms import (
    build_upi_link,
    compute_equal_splits,
    compute_exact_splits,
    compute_member_balances,
    compute_percentage_splits,
    compute_raw_pairwise_debts,
    parse_percent_to_bps,
    parse_rupees_to_paise,
    simplify_debts_greedy,
)


def test_parse_rupees_to_paise_precision_and_bounds():
    assert parse_rupees_to_paise("125.50") == 12550
    assert parse_rupees_to_paise(100) == 10000
    assert parse_rupees_to_paise("0", allow_zero=True) == 0

    with pytest.raises(ValueError):
        parse_rupees_to_paise("0")
    with pytest.raises(ValueError):
        parse_rupees_to_paise("-10.00")
    with pytest.raises(ValueError):
        parse_rupees_to_paise("10.125")


def test_equal_splits_distribute_remainder_paise_cleanly():
    splits = compute_equal_splits(10000, [1, 2, 3])
    amounts = [owed for _, owed, _ in splits]
    assert amounts == [3334, 3333, 3333]
    assert sum(amounts) == 10000


def test_exact_splits_validation():
    ok = compute_exact_splits(50000, [(1, 20000), (2, 30000)])
    assert [o for _, o, _ in ok] == [20000, 30000]

    with pytest.raises(ValueError, match="short"):
        compute_exact_splits(50000, [(1, 20000), (2, 25000)])


def test_percentage_splits_hamilton_apportionment():
    bps_list = [parse_percent_to_bps("33.34"), parse_percent_to_bps("33.33"), parse_percent_to_bps("33.33")]
    splits = compute_percentage_splits(1001, list(zip([1, 2, 3], bps_list)))
    owed = [o for _, o, _ in splits]
    assert sum(owed) == 1001
    assert owed == [334, 334, 333]

    with pytest.raises(ValueError, match="100.00%"):
        compute_percentage_splits(1000, [(1, 5000), (2, 4000)])


def test_greedy_debt_simplification_reduces_messy_debts_and_clears_all_balances():
    # 4 friends with 6 messy pairwise debts (every pair has an edge)
    expenses = [
        {"id": 1, "paid_by": 1, "amount_paise": 60000},
        {"id": 2, "paid_by": 2, "amount_paise": 50000},
        {"id": 3, "paid_by": 3, "amount_paise": 35000},
        {"id": 4, "paid_by": 4, "amount_paise": 20000},
    ]
    splits = [
        {"expense_id": 1, "user_id": 2, "owed_paise": 20000},
        {"expense_id": 1, "user_id": 3, "owed_paise": 25000},
        {"expense_id": 1, "user_id": 4, "owed_paise": 15000},
        {"expense_id": 2, "user_id": 1, "owed_paise": 10000},
        {"expense_id": 2, "user_id": 3, "owed_paise": 20000},
        {"expense_id": 2, "user_id": 4, "owed_paise": 20000},
        {"expense_id": 3, "user_id": 1, "owed_paise": 5000},
        {"expense_id": 3, "user_id": 2, "owed_paise": 15000},
        {"expense_id": 3, "user_id": 4, "owed_paise": 15000},
        {"expense_id": 4, "user_id": 1, "owed_paise": 5000},
        {"expense_id": 4, "user_id": 2, "owed_paise": 5000},
        {"expense_id": 4, "user_id": 3, "owed_paise": 10000},
    ]
    splits_by_exp: dict[int, list[dict]] = {}
    for sp in splits:
        splits_by_exp.setdefault(sp["expense_id"], []).append(sp)

    raw = compute_raw_pairwise_debts(expenses, splits_by_exp)
    stats = compute_member_balances([1, 2, 3, 4], expenses, splits)
    net = {uid: s["net_balance_paise"] for uid, s in stats.items()}
    assert sum(net.values()) == 0

    simplified = simplify_debts_greedy(net)
    assert len(raw) == 6
    assert len(simplified) <= 3

    # Verify applying simplified transfers zeros out every single member's net balance
    simulated = dict(net)
    for t in simplified:
        simulated[t["from_user_id"]] += t["amount_paise"]
        simulated[t["to_user_id"]] -= t["amount_paise"]
    assert all(val == 0 for val in simulated.values())


def test_build_upi_link():
    assert build_upi_link("", "Arjun", 5000, "Test") is None
    link = build_upi_link("arjun@okicici", "Arjun Mehta", 12550, "Room 214")
    assert link is not None
    assert link.startswith("upi://pay?")
    assert "pa=arjun%40okicici" in link
    assert "am=125.50" in link
    assert "cu=INR" in link
