# RoorkeeSplit — IIT-R Hostel Expense Splitter

A clean, fast, full-stack Splitwise-style web app tailored for IIT Roorkee hostel rooms, mess tables, Tapri canteen runs, weekend trips, and club events.

Built with **FastAPI + SQLite + Responsive HTML/CSS/Vanilla JS** — using **exact integer paise** arithmetic (`₹1 = 100 paise`) so balances always sum to `₹0.00`, and a **greedy max-heap debt-simplification algorithm** that minimizes total transfers.

> **Live Website:** [https://expense-splitter-96sj.onrender.com](https://expense-splitter-96sj.onrender.com)  
> *(Hosted on Render's free tier — first load after idle may take ~1 minute to wake up. Click **Try Pre-Loaded IIT-R Demo Workspace** on the login page to explore immediately.)*

---

## Features Covered Across the 4-Week Roadmap

### Week 1 — Auth, Groups & Relational Database Design
- **4 Core Tables** ([backend/db.py](backend/db.py)):
  - `users`: accounts with salted `scrypt` password hashes, Bhawan/Hostel, and optional UPI ID
  - `groups`: hostel/mess/trip/club groups with unique 6-character invite codes (e.g. `RJB214`)
  - `group_members`: many-to-many membership join table
  - `expenses`: shared bills and settlement records stored in integer `amount_paise`
  - `splits`: per-participant `owed_paise` and optional `percent_bps` (basis points)
- Sign up, log in (HS256 JWT bearer auth), create groups, invite roommates by email, or join via invite code.

### Week 2 — Expense Tracking & Integer-Paise Splits
- **Equal Split**: Divides `amount_paise` evenly and distributes remainder paise deterministically (`10000 / 3 → 3334, 3333, 3333`).
- **Exact Split**: Validates custom rupee shares add up to the exact total (`sum(owed_paise) == amount_paise`).
- **Percentage Split**: Stores basis points (`100.00% = 10000 bps`) and uses **Largest Remainder (Hamilton) apportionment** so rounding leftovers always preserve exact `amount_paise` sum.
- Full **Edit & Delete** support on expenses; live balance updates after every change.

### Week 3 — Greedy Debt-Simplification & Settle-Up UX
- **Greedy Max-Heap Algorithm** ([backend/algorithms.py](backend/algorithms.py)):
  1. Computes each member's net balance (`paid_paise - share_paise`), strictly summing to `0`.
  2. Pushes creditors (`net > 0`) and debtors (`net < 0`) into max-heaps via `heapq`.
  3. Repeatedly matches the largest creditor with the largest debtor for `min(cred, debt)` until all debts clear.
- Displays **Before vs. After** (`raw_transfer_count → simplified_transfer_count`), e.g. 6 tangled pairwise debts simplified into 2–3 transfers.
- One-tap **Record Settlement** button + custom settlement logger.

### Week 4 — Real Hostel Testing, Stretch & Deployment
- **Stretch 1 — UPI Payment Links**: Generates standard `upi://pay?pa=...&pn=...&am=...&cu=INR&tn=...` links when the receiver has a saved UPI ID.
- **Stretch 2 — CSV Export**: Download any group's complete expense & settlement ledger via `/api/groups/{group_id}/export.csv`.
- **1-Click Demo Workspace**: Click **Try Pre-Loaded IIT-R Demo Workspace** on the login page (or log in with `arjun@iitr.ac.in` / `hostel123`).

---

## Project Structure

```text
expance spilter/
├── backend/
│   ├── algorithms.py   # Paise parsers, Equal/Exact/Percentage splits, greedy heap Settle-Up, UPI link builder
│   ├── auth.py         # Salted scrypt password hashing + HS256 JWT tokens
│   ├── config.py       # Env configuration (DB_PATH, JWT_SECRET, CORS_ORIGINS)
│   ├── db.py           # SQLite schema initialization & connection context manager
│   ├── main.py         # FastAPI REST endpoints + static frontend serving
│   ├── schemas.py      # Pydantic v2 input validation
│   └── seed.py         # Pre-loaded IIT-R Bhawan & Rishikesh demo dataset
├── frontend/
│   ├── index.html      # Responsive mobile-first UI
│   ├── styles.css      # Clean campus-themed styling
│   ├── config.js       # API base URL (empty for same-origin, Render URL for Vercel split deploy)
│   └── app.js          # Client state, live split calculator, Settle-Up & CSV export
├── tests/
│   ├── conftest.py
│   ├── test_algorithms.py
│   └── test_api.py
├── docs/
│   └── supabase_schema.sql
├── render.yaml
├── vercel.json
└── requirements.txt
```

---

## Running Locally (Windows PowerShell)

1. Activate or use the virtual environment created with `uv`:
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --port 8000
   ```
2. Open your browser to:
   **http://127.0.0.1:8000**
3. Click **"Try Pre-Loaded IIT-R Demo Workspace"** or sign up with a new account!

---

## Running Automated Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## Deploying Live (Week 4)

### Option A — Single Full-Stack Deploy on Render (Easiest)
Live deployment: **[https://expense-splitter-96sj.onrender.com](https://expense-splitter-96sj.onrender.com)**

1. Push this repository to GitHub.
2. Create a new **Web Service** on [Render](https://render.com) connected to your repo (it will auto-detect [render.yaml](render.yaml)).
3. Add a persistent disk mounted at `/opt/render/project/src/data` if you want SQLite data to persist across restarts, or migrate to Supabase/Postgres using [docs/supabase_schema.sql](docs/supabase_schema.sql).

### Option B — Split Deploy (Render Backend + Vercel Frontend)
1. Deploy the backend on Render and copy its live URL (e.g. `https://roorkeesplit-api.onrender.com`).
2. Edit `frontend/config.js` to set `API_BASE_URL` to your Render URL.
3. Deploy the repo on [Vercel](https://vercel.com) (using [vercel.json](vercel.json), which publishes `frontend/`).

---

## 2-Minute Demo Video

Watch the full 2-minute live walkthrough of RoorkeeSplit: **[docs/demo.mp4](docs/demo.mp4)** (`1280×720`, H.264 MP4).

<video src="docs/demo.mp4" controls width="100%"></video>

1. **0:00–0:22**: Landing screen with 3D iOS Liquid Glass UI, Dark/Light mode toggle, and 1-click **Try Pre-Loaded IIT-R Demo Workspace**.
2. **0:22–0:42**: Cross-group net balance overview, switching into *Rajendra Bhawan Room 214* (`RJB214`), category breakdown bar, and live ledger search.
3. **0:42–1:18**: Logging bills using **Equal**, **Exact ₹**, and **Percentage %** splits with live remainder/total validation.
4. **1:18–1:38**: **Balances** visualization (`₹0.00` zero-sum verified) and **Settle-Up Plan** greedy max-heap debt simplification + one-tap settlement recording.
5. **1:38–2:02**: **Export CSV**, real-time **Live SSE Sync** as a roommate adds an expense remotely without refreshing, and final Dark/Light showcase.
