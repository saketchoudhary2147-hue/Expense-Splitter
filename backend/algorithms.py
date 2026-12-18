"""Integer-paise split calculations and greedy debt-simplification algorithms."""

from __future__ import annotations

import heapq
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode


def parse_rupees_to_paise(value: str | int | float, *, allow_zero: bool = False) -> int:
    """Convert a rupee amount (e.g. '125.50' or 125) into exact integer paise."""
    if isinstance(value, bool):
        raise ValueError("Amount cannot be a boolean")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValueError(f"Invalid rupee amount: {value!r}") from exc

    if not dec.is_finite():
        raise ValueError("Amount must be a finite number")

    scaled = dec * Decimal("100")
    if scaled != scaled.to_integral_value():
        raise ValueError("Amount can have at most 2 decimal places (paise)")

    paise = int(scaled)
    if allow_zero:
        if paise < 0:
            raise ValueError("Amount cannot be negative")
    elif paise <= 0:
        raise ValueError("Amount must be greater than ₹0.00")
    return paise


def parse_percent_to_bps(value: str | int | float) -> int:
    """Convert a percentage (e.g. 33.33 or 50) into integer basis points (100% = 10000)."""
    if isinstance(value, bool):
        raise ValueError("Percentage cannot be a boolean")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValueError(f"Invalid percentage: {value!r}") from exc

    if not dec.is_finite():
        raise ValueError("Percentage must be finite")

    scaled = dec * Decimal("100")
    if scaled != scaled.to_integral_value():
        raise ValueError("Percentage can have at most 2 decimal places")

    bps = int(scaled)
    if bps < 0 or bps > 10000:
        raise ValueError("Each participant percentage must be between 0% and 100%")
    return bps


def paise_to_rupees_str(paise: int) -> str:
    """Format integer paise into a 2-decimal rupee string (e.g. 12550 -> '125.50')."""
    sign = "-" if paise < 0 else ""
    abs_p = abs(paise)
    return f"{sign}{abs_p // 100}.{abs_p % 100:02d}"


def compute_equal_splits(
    amount_paise: int,
    participant_ids: list[int],
) -> list[tuple[int, int, None]]:
    """Split integer paise equally across unique participants, keeping exact sum."""
    if amount_paise <= 0:
        raise ValueError("Expense amount must be positive")
    if not participant_ids:
        raise ValueError("Select at least one participant for an equal split")
    if len(set(participant_ids)) != len(participant_ids):
        raise ValueError("Duplicate participants are not allowed")

    n = len(participant_ids)
    base, remainder = divmod(amount_paise, n)
    results: list[tuple[int, int, None]] = []
    for idx, uid in enumerate(participant_ids):
        share = base + (1 if idx < remainder else 0)
        results.append((uid, share, None))
    return results


def compute_exact_splits(
    amount_paise: int,
    shares: list[tuple[int, int]],
) -> list[tuple[int, int, None]]:
    """Validate exact-amount splits so individual paise sum cleanly to amount_paise."""
    if amount_paise <= 0:
        raise ValueError("Expense amount must be positive")
    if not shares:
        raise ValueError("Provide at least one participant share for an exact split")

    seen: set[int] = set()
    total = 0
    results: list[tuple[int, int, None]] = []
    for uid, owed_paise in shares:
        if uid in seen:
            raise ValueError("Duplicate participants are not allowed")
        if owed_paise < 0:
            raise ValueError("Individual exact share cannot be negative")
        seen.add(uid)
        total += owed_paise
        results.append((uid, owed_paise, None))

    if total != amount_paise:
        diff = amount_paise - total
        direction = "short" if diff > 0 else "over"
        raise ValueError(
            f"Exact splits total ₹{paise_to_rupees_str(total)}, which is "
            f"₹{paise_to_rupees_str(abs(diff))} {direction} of ₹{paise_to_rupees_str(amount_paise)}"
        )
    return results


def compute_percentage_splits(
    amount_paise: int,
    shares: list[tuple[int, int]],
) -> list[tuple[int, int, int]]:
    """Split amount_paise by percentage (bps), distributing leftover paise via Largest Remainder."""
    if amount_paise <= 0:
        raise ValueError("Expense amount must be positive")
    if not shares:
        raise ValueError("Provide at least one participant share for a percentage split")

    seen: set[int] = set()
    total_bps = 0
    for uid, bps in shares:
        if uid in seen:
            raise ValueError("Duplicate participants are not allowed")
        if bps < 0 or bps > 10000:
            raise ValueError("Each percentage must be between 0% and 100%")
        seen.add(uid)
        total_bps += bps

    if total_bps != 10000:
        raise ValueError(
            f"Percentages must total 100.00% (currently {total_bps / 100:.2f}%)"
        )

    floors: list[int] = []
    remainders: list[tuple[int, int]] = []
    for idx, (uid, bps) in enumerate(shares):
        raw = amount_paise * bps
        floor_share = raw // 10000
        rem = raw % 10000
        floors.append(floor_share)
        remainders.append((-rem, idx))

    leftover = amount_paise - sum(floors)
    remainders.sort()
    for _, idx in remainders[:leftover]:
        floors[idx] += 1

    return [(uid, floors[idx], bps) for idx, (uid, bps) in enumerate(shares)]


def compute_member_balances(
    member_ids: list[int],
    expenses: list[dict[str, Any]],
    splits: list[dict[str, Any]],
) -> dict[int, dict[str, int]]:
    """Compute paid_paise, share_paise, and net_balance_paise per member (sum of net == 0)."""
    stats: dict[int, dict[str, int]] = {
        uid: {"paid_paise": 0, "share_paise": 0, "net_balance_paise": 0}
        for uid in member_ids
    }
    for exp in expenses:
        payer = int(exp["paid_by"])
        amt = int(exp["amount_paise"])
        if payer not in stats:
            stats[payer] = {"paid_paise": 0, "share_paise": 0, "net_balance_paise": 0}
        stats[payer]["paid_paise"] += amt
        stats[payer]["net_balance_paise"] += amt

    for sp in splits:
        uid = int(sp["user_id"])
        owed = int(sp["owed_paise"])
        if uid not in stats:
            stats[uid] = {"paid_paise": 0, "share_paise": 0, "net_balance_paise": 0}
        stats[uid]["share_paise"] += owed
        stats[uid]["net_balance_paise"] -= owed

    return stats


def compute_raw_pairwise_debts(
    expenses: list[dict[str, Any]],
    splits_by_expense: dict[int, list[dict[str, Any]]],
) -> list[dict[str, int]]:
    """Compute un-simplified net pairwise debts (after direct mutual offset only)."""
    directed: dict[tuple[int, int], int] = defaultdict(int)
    for exp in expenses:
        payer = int(exp["paid_by"])
        for sp in splits_by_expense.get(int(exp["id"]), []):
            debtor = int(sp["user_id"])
            owed = int(sp["owed_paise"])
            if debtor != payer and owed > 0:
                directed[(debtor, payer)] += owed

    pairs_seen: set[tuple[int, int]] = set()
    raw_transfers: list[dict[str, int]] = []
    for a, b in list(directed.keys()):
        pair_key = (min(a, b), max(a, b))
        if pair_key in pairs_seen:
            continue
        pairs_seen.add(pair_key)
        a_to_b = directed.get((a, b), 0)
        b_to_a = directed.get((b, a), 0)
        diff = a_to_b - b_to_a
        if diff > 0:
            raw_transfers.append({"from_user_id": a, "to_user_id": b, "amount_paise": diff})
        elif diff < 0:
            raw_transfers.append({"from_user_id": b, "to_user_id": a, "amount_paise": -diff})

    raw_transfers.sort(key=lambda item: (-item["amount_paise"], item["from_user_id"], item["to_user_id"]))
    return raw_transfers


def simplify_debts_greedy(balances: dict[int, int]) -> list[dict[str, int]]:
    """Minimize number of settle-up transfers via greedy max-heap creditor/debtor matching."""
    total_check = sum(balances.values())
    if total_check != 0:
        raise ValueError(f"Group balances must sum to 0 paise (got {total_check})")

    # Max-heap via negative amount for creditors; debtors already store negative balances.
    creditors: list[tuple[int, int]] = [(-amt, uid) for uid, amt in balances.items() if amt > 0]
    debtors: list[tuple[int, int]] = [(amt, uid) for uid, amt in balances.items() if amt < 0]
    heapq.heapify(creditors)
    heapq.heapify(debtors)

    transfers: list[dict[str, int]] = []
    while creditors and debtors:
        neg_cred, cred_id = heapq.heappop(creditors)
        neg_debt, debt_id = heapq.heappop(debtors)
        cred_amt = -neg_cred
        debt_amt = -neg_debt

        pay = min(cred_amt, debt_amt)
        transfers.append(
            {
                "from_user_id": debt_id,
                "to_user_id": cred_id,
                "amount_paise": pay,
            }
        )

        if cred_amt > pay:
            heapq.heappush(creditors, (-(cred_amt - pay), cred_id))
        if debt_amt > pay:
            heapq.heappush(debtors, (-(debt_amt - pay), debt_id))

    return transfers


def build_upi_link(
    upi_id: str,
    payee_name: str,
    amount_paise: int,
    note: str,
) -> str | None:
    """Build a standard upi://pay deep link when the receiver has a saved UPI ID."""
    clean_upi = upi_id.strip()
    if not clean_upi or amount_paise <= 0:
        return None
    params = urlencode(
        {
            "pa": clean_upi,
            "pn": payee_name.strip() or "Friend",
            "am": paise_to_rupees_str(amount_paise),
            "cu": "INR",
            "tn": note.strip()[:50] or "Hostel Split Settle-Up",
        }
    )
    return f"upi://pay?{params}"
