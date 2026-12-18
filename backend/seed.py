"""Realistic IIT-Roorkee hostel demo dataset for instant exploration and testing."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from backend.algorithms import (
    compute_equal_splits,
    compute_exact_splits,
    compute_percentage_splits,
)
from backend.auth import hash_password
from backend.db import utc_now_iso


def seed_demo_data(conn: sqlite3.Connection) -> dict[str, Any]:
    """Ensure IIT-R demo users and groups exist; return Arjun Mehta's user record."""
    now = utc_now_iso()
    demo_users = [
        ("Arjun Mehta", "arjun@iitr.ac.in", "Rajendra Bhawan", "arjun.mehta@okicici"),
        ("Kavya Chandak", "kavya@iitr.ac.in", "Sarojini Bhawan", "kavya.c@okaxis"),
        ("Rohan Verma", "rohan@iitr.ac.in", "Govind Bhawan", "rohan.v@oksbi"),
        ("Meera Nair", "meera@iitr.ac.in", "Kasturba Bhawan", "meera.nair@ybl"),
    ]
    pw_hash = hash_password("hostel123")
    user_ids: dict[str, int] = {}

    for name, email, bhawan, upi in demo_users:
        row = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if row is None:
            cur = conn.execute(
                """
                INSERT INTO users (name, email, password_hash, bhawan, upi_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (name, email, pw_hash, bhawan, upi, now),
            )
            user_ids[email] = int(cur.lastrowid)
        else:
            user_ids[email] = int(row["id"])

    arjun = user_ids["arjun@iitr.ac.in"]
    kavya = user_ids["kavya@iitr.ac.in"]
    rohan = user_ids["rohan@iitr.ac.in"]
    meera = user_ids["meera@iitr.ac.in"]

    existing_group = conn.execute(
        "SELECT id FROM groups WHERE invite_code = 'RJB214'"
    ).fetchone()
    if existing_group is None:
        today = date.today()
        cur = conn.execute(
            """
            INSERT INTO groups (name, category, invite_code, created_by, created_at)
            VALUES (?, 'hostel', 'RJB214', ?, ?)
            """,
            ("Rajendra Bhawan Room 214", arjun, now),
        )
        g1 = int(cur.lastrowid)
        for uid in (arjun, kavya, rohan, meera):
            conn.execute(
                "INSERT OR IGNORE INTO group_members (group_id, user_id, joined_at) VALUES (?, ?, ?)",
                (g1, uid, now),
            )

        # Carefully crafted mix of Equal, Exact, and Percentage bills creating messy raw debts
        # that simplify cleanly via the greedy debt-simplification algorithm.
        demo_expenses = [
            (
                "Tapri Chai & Maggi Night",
                "canteen",
                48000,
                arjun,
                "equal",
                (today - timedelta(days=4)).isoformat(),
                "Post-lab midnight snack",
                compute_equal_splits(48000, [arjun, kavya, rohan, meera]),
            ),
            (
                "Dominos Pizza Party",
                "mess",
                120000,
                kavya,
                "exact",
                (today - timedelta(days=3)).isoformat(),
                "Extra cheese burst for Rohan & Meera",
                compute_exact_splits(
                    120000,
                    [(arjun, 25000), (kavya, 25000), (rohan, 40000), (meera, 30000)],
                ),
            ),
            (
                "Hostel Wi-Fi Router & LAN Cables",
                "utilities",
                90000,
                rohan,
                "percentage",
                (today - timedelta(days=2)).isoformat(),
                "Shared wing setup",
                compute_percentage_splits(
                    90000,
                    [(arjun, 3500), (kavya, 2500), (rohan, 2500), (meera, 1500)],
                ),
            ),
            (
                "Bhawan Groceries & Coffee",
                "groceries",
                60000,
                meera,
                "equal",
                (today - timedelta(days=1)).isoformat(),
                "Nescafe, biscuits, and water cans",
                compute_equal_splits(60000, [arjun, kavya, rohan]),
            ),
        ]

        for title, category, amt, payer, stype, exp_date, notes, splits in demo_expenses:
            exp_cur = conn.execute(
                """
                INSERT INTO expenses (
                    group_id, title, category, amount_paise, paid_by, split_type,
                    is_settlement, notes, created_by, expense_date, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
                """,
                (g1, title, category, amt, payer, stype, notes, payer, exp_date, now, now),
            )
            eid = int(exp_cur.lastrowid)
            conn.executemany(
                "INSERT INTO splits (expense_id, user_id, owed_paise, percent_bps) VALUES (?, ?, ?, ?)",
                [(eid, uid, owed, bps) for uid, owed, bps in splits],
            )

    existing_trip = conn.execute(
        "SELECT id FROM groups WHERE invite_code = 'RISH26'"
    ).fetchone()
    if existing_trip is None:
        today = date.today()
        cur = conn.execute(
            """
            INSERT INTO groups (name, category, invite_code, created_by, created_at)
            VALUES (?, 'trip', 'RISH26', ?, ?)
            """,
            ("Rishikesh Rafting Weekend", kavya, now),
        )
        g2 = int(cur.lastrowid)
        for uid in (arjun, kavya, rohan):
            conn.execute(
                "INSERT OR IGNORE INTO group_members (group_id, user_id, joined_at) VALUES (?, ?, ?)",
                (g2, uid, now),
            )
        trip_splits = compute_equal_splits(240000, [arjun, kavya, rohan])
        exp_cur = conn.execute(
            """
            INSERT INTO expenses (
                group_id, title, category, amount_paise, paid_by, split_type,
                is_settlement, notes, created_by, expense_date, created_at, updated_at
            )
            VALUES (?, ?, 'travel', 240000, ?, 'equal', 0, ?, ?, ?, ?, ?)
            """,
            (
                g2,
                "Tempo Traveller & Rafting Passes",
                kavya,
                "Roorkee to Shivpuri round trip",
                kavya,
                (today - timedelta(days=5)).isoformat(),
                now,
                now,
            ),
        )
        eid = int(exp_cur.lastrowid)
        conn.executemany(
            "INSERT INTO splits (expense_id, user_id, owed_paise, percent_bps) VALUES (?, ?, ?, ?)",
            [(eid, uid, owed, bps) for uid, owed, bps in trip_splits],
        )

    arjun_row = conn.execute(
        "SELECT id, name, email, bhawan, upi_id, created_at FROM users WHERE id = ?",
        (arjun,),
    ).fetchone()
    return dict(arjun_row)
