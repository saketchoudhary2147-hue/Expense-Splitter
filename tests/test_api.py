"""End-to-end API tests covering auth, groups, splits, edit/delete, settle-up, and CSV export."""

from __future__ import annotations

from fastapi.testclient import TestClient


def _signup(client: TestClient, name: str, email: str, upi_id: str = "") -> tuple[dict, dict]:
    resp = client.post(
        "/api/auth/signup",
        json={
            "name": name,
            "email": email,
            "password": "password123",
            "bhawan": "Rajendra Bhawan",
            "upi_id": upi_id,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    headers = {"Authorization": f"Bearer {data['access_token']}"}
    return data["user"], headers


def test_health_and_frontend_served(client: TestClient):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    home = client.get("/")
    assert home.status_code == 200
    assert "RoorkeeSplit" in home.text
    assert "themeToggleBtn" in home.text
    assert "liveStatusPill" in home.text


def test_live_sync_status_and_sse_stream(client: TestClient):
    resp = client.post("/api/demo/login")
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    s1 = client.get("/api/live/status", headers=headers)
    assert s1.status_code == 200
    assert s1.json()["status"] == "live"
    fp1 = s1.json()["fingerprint"]

    # Mutating a group updates the live fingerprint
    groups = client.get("/api/groups", headers=headers).json()
    gid = groups[0]["id"]
    arjun_id = resp.json()["user"]["id"]
    created = client.post(
        f"/api/groups/{gid}/expenses",
        headers=headers,
        json={
            "title": "Live Sync Chai",
            "category": "canteen",
            "amount_rupees": "120.00",
            "paid_by": arjun_id,
            "split_type": "equal",
            "participant_ids": [arjun_id],
        },
    )
    assert created.status_code == 201
    assert created.json()["summary"]["revision"] >= 1

    s2 = client.get("/api/live/status", headers=headers)
    assert s2.status_code == 200
    assert s2.json()["fingerprint"] != fp1

    # SSE stream connects cleanly and rejects bad tokens
    stream_ok = client.get(f"/api/live/stream?token={token}&once=true")
    assert stream_ok.status_code == 200
    assert "text/event-stream" in stream_ok.headers["content-type"]
    assert "event: connected" in stream_ok.text

    stream_bad = client.get("/api/live/stream?token=invalid.token.value&once=true")
    assert stream_bad.status_code == 401


def test_full_hostel_split_lifecycle(client: TestClient):
    arjun, h_arjun = _signup(client, "Arjun", "arjun@test.iitr", upi_id="arjun@okicici")
    kavya, h_kavya = _signup(client, "Kavya", "kavya@test.iitr", upi_id="kavya@okaxis")
    rohan, h_rohan = _signup(client, "Rohan", "rohan@test.iitr")

    # Duplicate email fails
    dup = client.post(
        "/api/auth/signup",
        json={"name": "Arjun2", "email": "arjun@test.iitr", "password": "password123"},
    )
    assert dup.status_code == 409

    # Create group with Arjun & Kavya
    grp_resp = client.post(
        "/api/groups",
        headers=h_arjun,
        json={
            "name": "Room 214 Expenses",
            "category": "hostel",
            "member_emails": ["kavya@test.iitr"],
        },
    )
    assert grp_resp.status_code == 201, grp_resp.text
    group_data = grp_resp.json()
    gid = group_data["group"]["id"]
    invite_code = group_data["group"]["invite_code"]

    # Non-member cannot view group
    assert client.get(f"/api/groups/{gid}", headers=h_rohan).status_code == 403

    # Rohan joins via invite code
    join_resp = client.post("/api/groups/join", headers=h_rohan, json={"invite_code": invite_code})
    assert join_resp.status_code == 200
    assert len(join_resp.json()["members"]) == 3

    # 1) Equal split: Arjun pays ₹300 across all 3 -> ₹100 each
    exp1 = client.post(
        f"/api/groups/{gid}/expenses",
        headers=h_arjun,
        json={
            "title": "Tapri Chai & Snacks",
            "category": "canteen",
            "amount_rupees": "300.00",
            "paid_by": arjun["id"],
            "split_type": "equal",
            "participant_ids": [arjun["id"], kavya["id"], rohan["id"]],
        },
    )
    assert exp1.status_code == 201, exp1.text
    d1 = exp1.json()
    assert d1["summary"]["zero_sum_check_paise"] == 0

    # 2) Exact split: Kavya pays ₹600 (Arjun 100, Kavya 200, Rohan 300)
    exp2 = client.post(
        f"/api/groups/{gid}/expenses",
        headers=h_kavya,
        json={
            "title": "Mess Extra Bill",
            "category": "mess",
            "amount_rupees": "600",
            "paid_by": kavya["id"],
            "split_type": "exact",
            "shares": [
                {"user_id": arjun["id"], "amount_rupees": "100"},
                {"user_id": kavya["id"], "amount_rupees": "200"},
                {"user_id": rohan["id"], "amount_rupees": "300"},
            ],
        },
    )
    assert exp2.status_code == 201, exp2.text

    # 3) Percentage split: Rohan pays ₹1000 (Arjun 50%, Kavya 30%, Rohan 20%)
    exp3 = client.post(
        f"/api/groups/{gid}/expenses",
        headers=h_rohan,
        json={
            "title": "Wi-Fi Annual Plan",
            "category": "utilities",
            "amount_rupees": "1000.00",
            "paid_by": rohan["id"],
            "split_type": "percentage",
            "shares": [
                {"user_id": arjun["id"], "percent": "50"},
                {"user_id": kavya["id"], "percent": "30"},
                {"user_id": rohan["id"], "percent": "20"},
            ],
        },
    )
    assert exp3.status_code == 201, exp3.text
    d3 = exp3.json()
    assert d3["summary"]["zero_sum_check_paise"] == 0
    # Net balances:
    # Arjun: paid 300, share (100+100+500)=700 => -400 (-40000 paise)
    # Kavya: paid 600, share (100+200+300)=600 => 0
    # Rohan: paid 1000, share (100+300+200)=600 => +400 (+40000 paise)
    bal_map = {m["id"]: m["net_balance_paise"] for m in d3["members"]}
    assert bal_map[arjun["id"]] == -40000
    assert bal_map[kavya["id"]] == 0
    assert bal_map[rohan["id"]] == 40000
    assert len(d3["simplified_debts"]) == 1
    assert d3["simplified_debts"][0]["from_user_id"] == arjun["id"]
    assert d3["simplified_debts"][0]["to_user_id"] == rohan["id"]
    assert d3["simplified_debts"][0]["amount_paise"] == 40000

    # Edit exp1 to ₹450 equal split across all 3 -> ₹150 each
    exp1_id = d1["expenses"][0]["id"]
    upd = client.put(
        f"/api/groups/{gid}/expenses/{exp1_id}",
        headers=h_arjun,
        json={
            "title": "Tapri Chai & Maggi",
            "category": "canteen",
            "amount_rupees": "450.00",
            "paid_by": arjun["id"],
            "split_type": "equal",
            "participant_ids": [arjun["id"], kavya["id"], rohan["id"]],
        },
    )
    assert upd.status_code == 200
    bal_after_edit = {m["id"]: m["net_balance_paise"] for m in upd.json()["members"]}
    # Arjun paid +150 more, share +50 => +100 -> -30000
    assert bal_after_edit[arjun["id"]] == -30000

    # Settle all simplified debts and verify balances hit 0
    for transfer in upd.json()["simplified_debts"]:
        s_resp = client.post(
            f"/api/groups/{gid}/settlements",
            headers=h_arjun,
            json={
                "from_user_id": transfer["from_user_id"],
                "to_user_id": transfer["to_user_id"],
                "amount_rupees": transfer["amount_rupees"],
            },
        )
        assert s_resp.status_code == 201

    final_detail = client.get(f"/api/groups/{gid}", headers=h_arjun).json()
    assert final_detail["simplified_debts"] == []
    assert all(m["net_balance_paise"] == 0 for m in final_detail["members"])

    # Export CSV
    csv_resp = client.get(f"/api/groups/{gid}/export.csv", headers=h_arjun)
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "Tapri Chai & Maggi" in csv_resp.text

    # Delete an expense
    del_resp = client.delete(f"/api/groups/{gid}/expenses/{exp1_id}", headers=h_arjun)
    assert del_resp.status_code == 200


def test_demo_login_and_simplification_gain(client: TestClient):
    resp = client.post("/api/demo/login")
    assert resp.status_code == 200
    data = resp.json()
    headers = {"Authorization": f"Bearer {data['access_token']}"}

    groups = client.get("/api/groups", headers=headers).json()
    assert len(groups) >= 2

    room_group = next(g for g in groups if g["invite_code"] == "RJB214")
    detail = client.get(f"/api/groups/{room_group['id']}", headers=headers).json()
    assert detail["summary"]["zero_sum_check_paise"] == 0
    assert detail["summary"]["raw_transfer_count"] > detail["summary"]["simplified_transfer_count"]
    assert any(t["upi_link"] for t in detail["simplified_debts"])


def test_validation_errors_quick_member_and_profile_update(client: TestClient):
    arjun, h_arjun = _signup(client, "Arjun", "arjun2@test.iitr")

    # Update profile UPI & Bhawan
    prof = client.patch(
        "/api/auth/me",
        headers=h_arjun,
        json={"bhawan": "Azad Bhawan", "upi_id": "arjun.azad@okicici"},
    )
    assert prof.status_code == 200
    assert prof.json()["bhawan"] == "Azad Bhawan"
    assert prof.json()["upi_id"] == "arjun.azad@okicici"

    # Create group and quick-add unregistered roommate
    grp = client.post(
        "/api/groups",
        headers=h_arjun,
        json={"name": "Azad Wing", "category": "hostel"},
    ).json()
    gid = grp["group"]["id"]

    added = client.post(
        f"/api/groups/{gid}/members",
        headers=h_arjun,
        json={
            "email": "vikram@test.iitr",
            "name": "Vikram Singh",
            "bhawan": "Azad Bhawan",
            "upi_id": "vikram@ybl",
        },
    )
    assert added.status_code == 200
    vikram = next(m for m in added.json()["members"] if m["email"] == "vikram@test.iitr")

    # Exact mismatch rejected cleanly
    bad_exact = client.post(
        f"/api/groups/{gid}/expenses",
        headers=h_arjun,
        json={
            "title": "Tea",
            "category": "canteen",
            "amount_rupees": "100.00",
            "paid_by": arjun["id"],
            "split_type": "exact",
            "shares": [
                {"user_id": arjun["id"], "amount_rupees": "40"},
                {"user_id": vikram["id"], "amount_rupees": "50"},
            ],
        },
    )
    assert bad_exact.status_code == 400
    assert "short" in bad_exact.json()["detail"].lower()

    # Percentage != 100% rejected cleanly
    bad_pct = client.post(
        f"/api/groups/{gid}/expenses",
        headers=h_arjun,
        json={
            "title": "Tea",
            "category": "canteen",
            "amount_rupees": "100.00",
            "paid_by": arjun["id"],
            "split_type": "percentage",
            "shares": [
                {"user_id": arjun["id"], "percent": "60"},
                {"user_id": vikram["id"], "percent": "30"},
            ],
        },
    )
    assert bad_pct.status_code == 400
    assert "100.00%" in bad_pct.json()["detail"]
