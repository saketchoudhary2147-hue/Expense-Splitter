"""FastAPI application entrypoint and REST API routes for RoorkeeSplit."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import secrets
import string
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.algorithms import (
    build_upi_link,
    compute_equal_splits,
    compute_exact_splits,
    compute_member_balances,
    compute_percentage_splits,
    compute_raw_pairwise_debts,
    paise_to_rupees_str,
    parse_percent_to_bps,
    parse_rupees_to_paise,
    simplify_debts_greedy,
)
from backend.auth import (
    create_access_token,
    get_current_user,
    get_user_from_token,
    hash_password,
    verify_password,
)
from backend.config import BASE_DIR, get_cors_origins
from backend.db import get_connection, init_db, utc_now_iso
from backend.schemas import (
    AddMemberRequest,
    ExpenseCreateRequest,
    GroupCreateRequest,
    JoinGroupRequest,
    LoginRequest,
    ProfileUpdateRequest,
    SettlementCreateRequest,
    SignupRequest,
)
from backend.seed import seed_demo_data

FRONTEND_DIR = BASE_DIR / "frontend"
INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class LiveSyncHub:
    """Thread-safe in-memory SSE hub broadcasting real-time group updates to members."""

    def __init__(self) -> None:
        self._subscribers: dict[int, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._revisions: dict[int, int] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self.shutdown_event: asyncio.Event | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self.shutdown_event = asyncio.Event()

    def trigger_shutdown(self) -> None:
        if self.shutdown_event is not None:
            self.shutdown_event.set()

    def subscribe(self, user_id: int) -> asyncio.Queue[dict[str, Any]]:
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        if self.shutdown_event is None:
            self.shutdown_event = asyncio.Event()
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        self._subscribers.setdefault(user_id, set()).add(q)
        return q

    def unsubscribe(self, user_id: int, q: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(user_id)
        if subs:
            subs.discard(q)
            if not subs:
                self._subscribers.pop(user_id, None)

    def get_revision(self, group_id: int) -> int:
        return self._revisions.get(group_id, 0)

    def _enqueue(self, user_ids: list[int], payload: dict[str, Any]) -> None:
        for uid in user_ids:
            for q in list(self._subscribers.get(uid, ())):
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    q.put_nowait(payload)
                except asyncio.QueueFull:
                    pass

    def notify_group(
        self,
        member_ids: set[int] | list[int],
        group_id: int,
        action: str,
        actor_id: int,
        actor_name: str,
        message: str,
    ) -> int:
        rev = self._revisions.get(group_id, 0) + 1
        self._revisions[group_id] = rev
        payload = {
            "event": "group_updated",
            "group_id": group_id,
            "revision": rev,
            "action": action,
            "actor_id": actor_id,
            "actor_name": actor_name,
            "message": message,
        }
        targets = [int(uid) for uid in member_ids]
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._enqueue, targets, payload)
        else:
            self._enqueue(targets, payload)
        return rev


live_hub = LiveSyncHub()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    live_hub.bind_loop(asyncio.get_running_loop())
    try:
        yield
    finally:
        live_hub.trigger_shutdown()


app = FastAPI(
    title="RoorkeeSplit — IIT-R Hostel Expense Splitter",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _generate_invite_code(conn) -> str:
    """Generate a unique 6-character group invite code."""
    for _ in range(25):
        code = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(6))
        exists = conn.execute("SELECT 1 FROM groups WHERE invite_code = ?", (code,)).fetchone()
        if not exists:
            return code
    raise HTTPException(status_code=500, detail="Could not generate unique invite code")


def _require_group_member(conn, group_id: int, user_id: int) -> dict[str, Any]:
    """Verify the group exists and the caller is a member; return the group row."""
    group = conn.execute(
        "SELECT id, name, category, invite_code, created_by, created_at FROM groups WHERE id = ?",
        (group_id,),
    ).fetchone()
    if group is None:
        raise HTTPException(status_code=404, detail="Group not found")

    member = conn.execute(
        "SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?",
        (group_id, user_id),
    ).fetchone()
    if member is None:
        raise HTTPException(status_code=403, detail="You are not a member of this group")
    return dict(group)


def _get_group_member_ids(conn, group_id: int) -> set[int]:
    rows = conn.execute(
        "SELECT user_id FROM group_members WHERE group_id = ?",
        (group_id,),
    ).fetchall()
    return {int(r["user_id"]) for r in rows}


def _resolve_expense_splits(
    payload: ExpenseCreateRequest,
    member_ids: set[int],
) -> tuple[int, list[tuple[int, int, int | None]]]:
    """Validate payer/participants and compute exact integer-paise splits."""
    if payload.paid_by not in member_ids:
        raise HTTPException(status_code=400, detail="Payer must be a member of the group")

    try:
        amount_paise = parse_rupees_to_paise(payload.amount_rupees)
        if payload.split_type == "equal":
            participants = payload.participant_ids or [s.user_id for s in payload.shares]
            if not participants:
                raise ValueError("Select at least one participant to split equally")
            if any(uid not in member_ids for uid in participants):
                raise ValueError("All split participants must be group members")
            splits = compute_equal_splits(amount_paise, participants)
        elif payload.split_type == "exact":
            if not payload.shares:
                raise ValueError("Provide exact rupee amounts for participants")
            if any(s.user_id not in member_ids for s in payload.shares):
                raise ValueError("All split participants must be group members")
            exact_pairs = [
                (
                    s.user_id,
                    parse_rupees_to_paise(
                        0 if s.amount_rupees is None or str(s.amount_rupees).strip() == "" else s.amount_rupees,
                        allow_zero=True,
                    ),
                )
                for s in payload.shares
            ]
            splits = compute_exact_splits(amount_paise, exact_pairs)
        else:
            if not payload.shares:
                raise ValueError("Provide percentages for participants")
            if any(s.user_id not in member_ids for s in payload.shares):
                raise ValueError("All split participants must be group members")
            pct_pairs = [
                (
                    s.user_id,
                    parse_percent_to_bps(
                        0 if s.percent is None or str(s.percent).strip() == "" else s.percent
                    ),
                )
                for s in payload.shares
            ]
            splits = compute_percentage_splits(amount_paise, pct_pairs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return amount_paise, splits


def _build_group_detail(conn, group: dict[str, Any]) -> dict[str, Any]:
    """Assemble full group ledger, balances, raw debts, and simplified settle-up plan."""
    group_id = int(group["id"])
    member_rows = conn.execute(
        """
        SELECT u.id, u.name, u.email, u.bhawan, u.upi_id, gm.joined_at
        FROM group_members gm
        JOIN users u ON u.id = gm.user_id
        WHERE gm.group_id = ?
        ORDER BY u.name COLLATE NOCASE ASC, u.id ASC
        """,
        (group_id,),
    ).fetchall()
    members_by_id = {int(r["id"]): dict(r) for r in member_rows}
    member_ids = list(members_by_id.keys())

    expense_rows = conn.execute(
        """
        SELECT id, group_id, title, category, amount_paise, paid_by, split_type,
               is_settlement, notes, created_by, expense_date, created_at, updated_at
        FROM expenses
        WHERE group_id = ?
        ORDER BY expense_date DESC, id DESC
        """,
        (group_id,),
    ).fetchall()
    expenses = [dict(r) for r in expense_rows]

    split_rows = conn.execute(
        """
        SELECT s.id, s.expense_id, s.user_id, s.owed_paise, s.percent_bps
        FROM splits s
        JOIN expenses e ON e.id = s.expense_id
        WHERE e.group_id = ?
        ORDER BY s.id ASC
        """,
        (group_id,),
    ).fetchall()
    splits = [dict(r) for r in split_rows]

    splits_by_expense: dict[int, list[dict[str, Any]]] = {}
    for sp in splits:
        uid = int(sp["user_id"])
        user_info = members_by_id.get(uid, {"name": f"User #{uid}"})
        enriched_split = {
            **sp,
            "user_name": user_info["name"],
            "owed_rupees": paise_to_rupees_str(int(sp["owed_paise"])),
            "percent": round(sp["percent_bps"] / 100, 2) if sp["percent_bps"] is not None else None,
        }
        splits_by_expense.setdefault(int(sp["expense_id"]), []).append(enriched_split)

    enriched_expenses: list[dict[str, Any]] = []
    total_spent_paise = 0
    settlement_count = 0
    expense_count = 0
    for exp in expenses:
        payer_id = int(exp["paid_by"])
        if exp["is_settlement"]:
            settlement_count += 1
        else:
            expense_count += 1
            total_spent_paise += int(exp["amount_paise"])
        enriched_expenses.append(
            {
                **exp,
                "is_settlement": bool(exp["is_settlement"]),
                "paid_by_name": members_by_id.get(payer_id, {}).get("name", f"User #{payer_id}"),
                "amount_rupees": paise_to_rupees_str(int(exp["amount_paise"])),
                "splits": splits_by_expense.get(int(exp["id"]), []),
            }
        )

    balance_stats = compute_member_balances(member_ids, expenses, splits)
    net_balances = {uid: balance_stats[uid]["net_balance_paise"] for uid in member_ids}
    raw_debts = compute_raw_pairwise_debts(expenses, splits_by_expense)
    simplified_debts = simplify_debts_greedy(net_balances)

    members_out = [
        {
            **members_by_id[uid],
            **balance_stats[uid],
            "net_balance_rupees": paise_to_rupees_str(balance_stats[uid]["net_balance_paise"]),
        }
        for uid in member_ids
    ]

    def _enrich_transfer(item: dict[str, int]) -> dict[str, Any]:
        from_user = members_by_id.get(item["from_user_id"], {})
        to_user = members_by_id.get(item["to_user_id"], {})
        amt = item["amount_paise"]
        to_upi = to_user.get("upi_id", "")
        return {
            **item,
            "from_user_name": from_user.get("name", f"User #{item['from_user_id']}"),
            "to_user_name": to_user.get("name", f"User #{item['to_user_id']}"),
            "to_user_upi_id": to_upi,
            "amount_rupees": paise_to_rupees_str(amt),
            "upi_link": build_upi_link(
                to_upi,
                to_user.get("name", "Friend"),
                amt,
                f"{group['name']} Settle-Up",
            ),
        }

    return {
        "group": group,
        "members": members_out,
        "expenses": enriched_expenses,
        "raw_debts": [_enrich_transfer(t) for t in raw_debts],
        "simplified_debts": [_enrich_transfer(t) for t in simplified_debts],
        "summary": {
            "total_spent_paise": total_spent_paise,
            "total_spent_rupees": paise_to_rupees_str(total_spent_paise),
            "expense_count": expense_count,
            "settlement_count": settlement_count,
            "raw_transfer_count": len(raw_debts),
            "simplified_transfer_count": len(simplified_debts),
            "zero_sum_check_paise": sum(net_balances.values()),
            "revision": live_hub.get_revision(group_id),
        },
    }


def _get_user_live_fingerprint(conn, user_id: int) -> str:
    """Compute a deterministic state signature across all groups the user belongs to."""
    row = conn.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM group_members gm WHERE gm.user_id = ?) AS grp_cnt,
            (SELECT COUNT(*) FROM group_members gm2
             JOIN group_members my ON my.group_id = gm2.group_id
             WHERE my.user_id = ?) AS mbr_cnt,
            (SELECT COUNT(*) FROM expenses e
             JOIN group_members my ON my.group_id = e.group_id
             WHERE my.user_id = ?) AS exp_cnt,
            (SELECT COALESCE(MAX(e.updated_at), '') FROM expenses e
             JOIN group_members my ON my.group_id = e.group_id
             WHERE my.user_id = ?) AS last_exp
        """,
        (user_id, user_id, user_id, user_id),
    ).fetchone()
    return f"{row['grp_cnt']}:{row['mbr_cnt']}:{row['exp_cnt']}:{row['last_exp']}"


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "roorkeesplit"}


@app.get("/api/live/status")
def live_status(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """Return a lightweight live-sync fingerprint for the signed-in user."""
    user_id = int(current_user["id"])
    with get_connection() as conn:
        fingerprint = _get_user_live_fingerprint(conn, user_id)
    return {
        "status": "live",
        "fingerprint": fingerprint,
        "server_time": utc_now_iso(),
    }


@app.get("/api/live/stream")
async def live_stream(
    request: Request,
    token: str = Query(..., min_length=10),
    once: bool = Query(default=False),
) -> StreamingResponse:
    """Server-Sent Events stream pushing instant group updates to signed-in users."""
    user = get_user_from_token(token)
    user_id = int(user["id"])

    async def event_generator():
        q = live_hub.subscribe(user_id)
        try:
            hello = json.dumps({"event": "connected", "user_id": user_id, "server_time": utc_now_iso()})
            yield f"event: connected\ndata: {hello}\n\n"
            if once:
                return

            shutdown = live_hub.shutdown_event
            while True:
                if await request.is_disconnected():
                    break
                if shutdown is not None and shutdown.is_set():
                    break

                get_task = asyncio.create_task(q.get())
                wait_tasks: set[asyncio.Task[Any]] = {get_task}
                shutdown_task: asyncio.Task[bool] | None = None
                if shutdown is not None:
                    shutdown_task = asyncio.create_task(shutdown.wait())
                    wait_tasks.add(shutdown_task)

                done, pending = await asyncio.wait(
                    wait_tasks,
                    timeout=15.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()

                if shutdown_task is not None and shutdown_task in done:
                    break

                if get_task in done:
                    payload = get_task.result()
                    yield f"event: group_updated\ndata: {json.dumps(payload)}\n\n"
                else:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            return
        finally:
            live_hub.unsubscribe(user_id, q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/auth/signup", status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest) -> dict[str, Any]:
    now = utc_now_iso()
    pw_hash = hash_password(payload.password)
    with get_connection() as conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (payload.email,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="An account with this email already exists")

        cur = conn.execute(
            """
            INSERT INTO users (name, email, password_hash, bhawan, upi_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (payload.name, payload.email, pw_hash, payload.bhawan, payload.upi_id, now),
        )
        user_id = int(cur.lastrowid)
        user_row = conn.execute(
            "SELECT id, name, email, bhawan, upi_id, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()

    token = create_access_token(user_id, payload.email)
    return {"access_token": token, "token_type": "bearer", "user": dict(user_row)}


@app.post("/api/auth/login")
def login(payload: LoginRequest) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, email, password_hash, bhawan, upi_id, created_at FROM users WHERE email = ?",
            (payload.email,),
        ).fetchone()
    if row is None or not verify_password(payload.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    user = {k: row[k] for k in ("id", "name", "email", "bhawan", "upi_id", "created_at")}
    token = create_access_token(int(row["id"]), row["email"])
    return {"access_token": token, "token_type": "bearer", "user": user}


@app.post("/api/demo/login")
def demo_login() -> dict[str, Any]:
    """Seed realistic IIT-R hostel groups on demand and sign in as Arjun Mehta."""
    with get_connection() as conn:
        demo_user = seed_demo_data(conn)
    token = create_access_token(int(demo_user["id"]), demo_user["email"])
    return {"access_token": token, "token_type": "bearer", "user": demo_user}


@app.get("/api/auth/me")
def get_me(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return current_user


@app.patch("/api/auth/me")
def update_me(
    payload: ProfileUpdateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    new_name = payload.name.strip() if payload.name is not None else current_user["name"]
    new_bhawan = payload.bhawan.strip() if payload.bhawan is not None else current_user["bhawan"]
    new_upi = payload.upi_id.strip() if payload.upi_id is not None else current_user["upi_id"]
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET name = ?, bhawan = ?, upi_id = ? WHERE id = ?",
            (new_name, new_bhawan, new_upi, current_user["id"]),
        )
        updated = conn.execute(
            "SELECT id, name, email, bhawan, upi_id, created_at FROM users WHERE id = ?",
            (current_user["id"],),
        ).fetchone()
        group_rows = conn.execute(
            "SELECT group_id FROM group_members WHERE user_id = ?",
            (current_user["id"],),
        ).fetchall()
        for gr in group_rows:
            gid = int(gr["group_id"])
            mids = _get_group_member_ids(conn, gid)
            live_hub.notify_group(
                mids, gid, "profile_updated", int(current_user["id"]), new_name, f"{new_name} updated their profile"
            )
    return dict(updated)


@app.get("/api/groups")
def list_groups(current_user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    user_id = int(current_user["id"])
    with get_connection() as conn:
        group_rows = conn.execute(
            """
            SELECT g.id, g.name, g.category, g.invite_code, g.created_by, g.created_at
            FROM groups g
            JOIN group_members gm ON gm.group_id = g.id
            WHERE gm.user_id = ?
            ORDER BY g.id DESC
            """,
            (user_id,),
        ).fetchall()

        results: list[dict[str, Any]] = []
        for grp in group_rows:
            gid = int(grp["id"])
            member_count = conn.execute(
                "SELECT COUNT(*) AS cnt FROM group_members WHERE group_id = ?",
                (gid,),
            ).fetchone()["cnt"]
            paid_row = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) AS total FROM expenses WHERE group_id = ? AND paid_by = ?",
                (gid, user_id),
            ).fetchone()
            owed_row = conn.execute(
                """
                SELECT COALESCE(SUM(s.owed_paise), 0) AS total
                FROM splits s
                JOIN expenses e ON e.id = s.expense_id
                WHERE e.group_id = ? AND s.user_id = ?
                """,
                (gid, user_id),
            ).fetchone()
            spent_row = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) AS total FROM expenses WHERE group_id = ? AND is_settlement = 0",
                (gid,),
            ).fetchone()
            net_paise = int(paid_row["total"]) - int(owed_row["total"])
            results.append(
                {
                    **dict(grp),
                    "member_count": int(member_count),
                    "total_spent_paise": int(spent_row["total"]),
                    "total_spent_rupees": paise_to_rupees_str(int(spent_row["total"])),
                    "my_balance_paise": net_paise,
                    "my_balance_rupees": paise_to_rupees_str(net_paise),
                }
            )
    return results


@app.post("/api/groups", status_code=status.HTTP_201_CREATED)
def create_group(
    payload: GroupCreateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    now = utc_now_iso()
    creator_id = int(current_user["id"])
    with get_connection() as conn:
        invite_code = _generate_invite_code(conn)
        cur = conn.execute(
            """
            INSERT INTO groups (name, category, invite_code, created_by, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (payload.name, payload.category, invite_code, creator_id, now),
        )
        group_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO group_members (group_id, user_id, joined_at) VALUES (?, ?, ?)",
            (group_id, creator_id, now),
        )

        missing_emails: list[str] = []
        for email in payload.member_emails:
            if email == current_user["email"]:
                continue
            member_row = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
            if member_row is None:
                missing_emails.append(email)
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO group_members (group_id, user_id, joined_at) VALUES (?, ?, ?)",
                    (group_id, int(member_row["id"]), now),
                )

        if missing_emails:
            raise HTTPException(
                status_code=400,
                detail=f"No registered account found for: {', '.join(missing_emails)}",
            )

        group = dict(
            conn.execute(
                "SELECT id, name, category, invite_code, created_by, created_at FROM groups WHERE id = ?",
                (group_id,),
            ).fetchone()
        )
        mids = _get_group_member_ids(conn, group_id)
        live_hub.notify_group(
            mids,
            group_id,
            "group_created",
            creator_id,
            current_user["name"],
            f"{current_user['name']} created {group['name']}",
        )
        return _build_group_detail(conn, group)


@app.post("/api/groups/join")
def join_group(
    payload: JoinGroupRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_connection() as conn:
        group_row = conn.execute(
            "SELECT id, name, category, invite_code, created_by, created_at FROM groups WHERE invite_code = ?",
            (payload.invite_code,),
        ).fetchone()
        if group_row is None:
            raise HTTPException(status_code=404, detail="Invalid group invite code")

        gid = int(group_row["id"])
        conn.execute(
            "INSERT OR IGNORE INTO group_members (group_id, user_id, joined_at) VALUES (?, ?, ?)",
            (gid, int(current_user["id"]), now),
        )
        mids = _get_group_member_ids(conn, gid)
        live_hub.notify_group(
            mids,
            gid,
            "member_joined",
            int(current_user["id"]),
            current_user["name"],
            f"{current_user['name']} joined {group_row['name']}",
        )
        return _build_group_detail(conn, dict(group_row))


@app.get("/api/groups/{group_id}")
def get_group_detail(
    group_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    with get_connection() as conn:
        group = _require_group_member(conn, group_id, int(current_user["id"]))
        return _build_group_detail(conn, group)


@app.post("/api/groups/{group_id}/members")
def add_group_member(
    group_id: int,
    payload: AddMemberRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_connection() as conn:
        group = _require_group_member(conn, group_id, int(current_user["id"]))
        user_row = conn.execute("SELECT id FROM users WHERE email = ?", (payload.email,)).fetchone()
        if user_row is None:
            if not payload.name or len(payload.name.strip()) < 2:
                raise HTTPException(
                    status_code=404,
                    detail="User email not registered yet. Share the invite code or enter their name to add a roommate profile.",
                )
            temp_pw_hash = hash_password(secrets.token_urlsafe(24))
            cur = conn.execute(
                """
                INSERT INTO users (name, email, password_hash, bhawan, upi_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (payload.name.strip(), payload.email, temp_pw_hash, payload.bhawan.strip(), payload.upi_id.strip(), now),
            )
            member_id = int(cur.lastrowid)
        else:
            member_id = int(user_row["id"])

        conn.execute(
            "INSERT OR IGNORE INTO group_members (group_id, user_id, joined_at) VALUES (?, ?, ?)",
            (group_id, member_id, now),
        )
        mids = _get_group_member_ids(conn, group_id)
        live_hub.notify_group(
            mids,
            group_id,
            "member_added",
            int(current_user["id"]),
            current_user["name"],
            f"{current_user['name']} added a member to {group['name']}",
        )
        return _build_group_detail(conn, group)


@app.post("/api/groups/{group_id}/expenses", status_code=status.HTTP_201_CREATED)
def create_expense(
    group_id: int,
    payload: ExpenseCreateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_connection() as conn:
        group = _require_group_member(conn, group_id, int(current_user["id"]))
        member_ids = _get_group_member_ids(conn, group_id)
        amount_paise, computed_splits = _resolve_expense_splits(payload, member_ids)

        cur = conn.execute(
            """
            INSERT INTO expenses (
                group_id, title, category, amount_paise, paid_by, split_type,
                is_settlement, notes, created_by, expense_date, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
            """,
            (
                group_id,
                payload.title,
                payload.category,
                amount_paise,
                payload.paid_by,
                payload.split_type,
                payload.notes,
                int(current_user["id"]),
                payload.expense_date,
                now,
                now,
            ),
        )
        expense_id = int(cur.lastrowid)
        conn.executemany(
            "INSERT INTO splits (expense_id, user_id, owed_paise, percent_bps) VALUES (?, ?, ?, ?)",
            [(expense_id, uid, owed, pct_bps) for uid, owed, pct_bps in computed_splits],
        )
        live_hub.notify_group(
            member_ids,
            group_id,
            "expense_created",
            int(current_user["id"]),
            current_user["name"],
            f"{current_user['name']} added \"{payload.title}\"",
        )
        return _build_group_detail(conn, group)


@app.put("/api/groups/{group_id}/expenses/{expense_id}")
def update_expense(
    group_id: int,
    expense_id: int,
    payload: ExpenseCreateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_connection() as conn:
        group = _require_group_member(conn, group_id, int(current_user["id"]))
        existing = conn.execute(
            "SELECT id, is_settlement FROM expenses WHERE id = ? AND group_id = ?",
            (expense_id, group_id),
        ).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="Expense not found in this group")
        if existing["is_settlement"]:
            raise HTTPException(status_code=400, detail="Settlement records can be deleted, not edited")

        member_ids = _get_group_member_ids(conn, group_id)
        amount_paise, computed_splits = _resolve_expense_splits(payload, member_ids)

        conn.execute(
            """
            UPDATE expenses
            SET title = ?, category = ?, amount_paise = ?, paid_by = ?,
                split_type = ?, notes = ?, expense_date = ?, updated_at = ?
            WHERE id = ? AND group_id = ?
            """,
            (
                payload.title,
                payload.category,
                amount_paise,
                payload.paid_by,
                payload.split_type,
                payload.notes,
                payload.expense_date,
                now,
                expense_id,
                group_id,
            ),
        )
        conn.execute("DELETE FROM splits WHERE expense_id = ?", (expense_id,))
        conn.executemany(
            "INSERT INTO splits (expense_id, user_id, owed_paise, percent_bps) VALUES (?, ?, ?, ?)",
            [(expense_id, uid, owed, pct_bps) for uid, owed, pct_bps in computed_splits],
        )
        live_hub.notify_group(
            member_ids,
            group_id,
            "expense_updated",
            int(current_user["id"]),
            current_user["name"],
            f"{current_user['name']} updated \"{payload.title}\"",
        )
        return _build_group_detail(conn, group)


@app.delete("/api/groups/{group_id}/expenses/{expense_id}")
def delete_expense(
    group_id: int,
    expense_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    with get_connection() as conn:
        group = _require_group_member(conn, group_id, int(current_user["id"]))
        existing = conn.execute(
            "SELECT id, title FROM expenses WHERE id = ? AND group_id = ?",
            (expense_id, group_id),
        ).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="Expense not found in this group")

        conn.execute("DELETE FROM expenses WHERE id = ? AND group_id = ?", (expense_id, group_id))
        mids = _get_group_member_ids(conn, group_id)
        live_hub.notify_group(
            mids,
            group_id,
            "expense_deleted",
            int(current_user["id"]),
            current_user["name"],
            f"{current_user['name']} deleted \"{existing['title']}\"",
        )
        return _build_group_detail(conn, group)


@app.post("/api/groups/{group_id}/settlements", status_code=status.HTTP_201_CREATED)
def record_settlement(
    group_id: int,
    payload: SettlementCreateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if payload.from_user_id == payload.to_user_id:
        raise HTTPException(status_code=400, detail="Payer and receiver must be different members")
    now = utc_now_iso()
    try:
        amount_paise = parse_rupees_to_paise(payload.amount_rupees)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with get_connection() as conn:
        group = _require_group_member(conn, group_id, int(current_user["id"]))
        member_ids = _get_group_member_ids(conn, group_id)
        if payload.from_user_id not in member_ids or payload.to_user_id not in member_ids:
            raise HTTPException(status_code=400, detail="Both members must belong to this group")

        names = {
            int(r["id"]): r["name"]
            for r in conn.execute(
                "SELECT id, name FROM users WHERE id IN (?, ?)",
                (payload.from_user_id, payload.to_user_id),
            ).fetchall()
        }
        title = f"Settlement: {names.get(payload.from_user_id, 'Member')} → {names.get(payload.to_user_id, 'Member')}"
        cur = conn.execute(
            """
            INSERT INTO expenses (
                group_id, title, category, amount_paise, paid_by, split_type,
                is_settlement, notes, created_by, expense_date, created_at, updated_at
            )
            VALUES (?, ?, 'settlement', ?, ?, 'settlement', 1, ?, ?, ?, ?, ?)
            """,
            (
                group_id,
                title,
                amount_paise,
                payload.from_user_id,
                payload.notes or "Settle-Up transfer recorded",
                int(current_user["id"]),
                payload.expense_date,
                now,
                now,
            ),
        )
        expense_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO splits (expense_id, user_id, owed_paise, percent_bps) VALUES (?, ?, ?, NULL)",
            (expense_id, payload.to_user_id, amount_paise),
        )
        live_hub.notify_group(
            member_ids,
            group_id,
            "settlement_recorded",
            int(current_user["id"]),
            current_user["name"],
            f"{current_user['name']} recorded a settlement",
        )
        return _build_group_detail(conn, group)


@app.get("/api/groups/{group_id}/export.csv")
def export_group_csv(
    group_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    with get_connection() as conn:
        group = _require_group_member(conn, group_id, int(current_user["id"]))
        detail = _build_group_detail(conn, group)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["Date", "Type", "Title", "Category", "Paid By", "Amount (INR)", "Split Type", "Participants & Shares", "Notes"]
    )
    for exp in detail["expenses"]:
        share_summary = "; ".join(
            f"{sp['user_name']}: ₹{sp['owed_rupees']}" for sp in exp["splits"]
        )
        writer.writerow(
            [
                exp["expense_date"],
                "Settlement" if exp["is_settlement"] else "Expense",
                exp["title"],
                exp["category"],
                exp["paid_by_name"],
                exp["amount_rupees"],
                exp["split_type"],
                share_summary,
                exp["notes"],
            ]
        )

    safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in group["name"]).strip("_") or "group"
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}_ledger.csv"'},
    )


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found")
    return FileResponse(index_path)
