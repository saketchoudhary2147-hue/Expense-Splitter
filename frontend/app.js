const API_BASE = (window.APP_CONFIG && window.APP_CONFIG.API_BASE_URL) || "";

const CATEGORY_META = {
  canteen: { label: "Canteen", short: "CT", color: "#f59e0b" },
  mess: { label: "Mess / Food", short: "MS", color: "#10b981" },
  groceries: { label: "Groceries", short: "GR", color: "#3b82f6" },
  travel: { label: "Travel", short: "TR", color: "#8b5cf6" },
  utilities: { label: "Utilities", short: "UT", color: "#06b6d4" },
  club: { label: "Club / Event", short: "CL", color: "#ec4899" },
  general: { label: "General", short: "GN", color: "#64748b" },
  settlement: { label: "Settlement", short: "✓", color: "#34d399" },
};

const state = {
  token: localStorage.getItem("roorkeesplit_token") || "",
  theme: localStorage.getItem("roorkeesplit_theme") === "light" ? "light" : "dark",
  user: null,
  groups: [],
  activeGroupId: null,
  activeGroup: null,
  activeTab: "ledger",
  splitType: "equal",
  groupSearch: "",
  ledgerSearch: "",
  ledgerFilter: "all",
  lastSyncedAt: null,
  lastFingerprint: "",
  liveSource: null,
  livePollTimer: null,
  syncInFlight: false,
  confirmDeleteId: null,
  confirmDeleteTimer: null,
};

const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function todayIso() {
  return new Date().toISOString().slice(0, 10);
}

function formatMoney(paise) {
  const neg = paise < 0;
  const abs = Math.abs(paise);
  const rupees = Math.floor(abs / 100);
  const rem = String(abs % 100).padStart(2, "0");
  return `${neg ? "-" : ""}₹${rupees.toLocaleString("en-IN")}.${rem}`;
}

function toPaiseInput(val) {
  const num = Number(val);
  if (!Number.isFinite(num) || num < 0) return NaN;
  return Math.round(num * 100);
}

function getInitials(name) {
  const parts = String(name || "U").trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }
  return (parts[0] || "U").slice(0, 2).toUpperCase();
}

function applyTheme(theme) {
  const next = theme === "light" ? "light" : "dark";
  state.theme = next;
  document.documentElement.setAttribute("data-theme", next);
  try {
    localStorage.setItem("roorkeesplit_theme", next);
  } catch {
    // ignore storage errors
  }
  const meta = $("metaThemeColor");
  if (meta) meta.setAttribute("content", next === "dark" ? "#050912" : "#dce8f5");
  const label = $("themeToggleLabel");
  if (label) label.textContent = next === "dark" ? "Dark" : "Light";
  if (window.Liquid3D && typeof window.Liquid3D.setTheme === "function") {
    window.Liquid3D.setTheme(next);
  }
}

let toastTimer = null;
function showToast(message, isError = false) {
  const el = $("toast");
  el.textContent = message;
  el.classList.toggle("error", isError);
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 3400);
}

async function apiFetch(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  if (state.token) {
    headers.Authorization = `Bearer ${state.token}`;
  }
  const resp = await fetch(`${API_BASE}${path}`, { ...options, headers });
  if (resp.status === 401) {
    logout(false);
    throw new Error("Session expired. Please log in again.");
  }
  if (!resp.ok) {
    let msg = `Request failed (${resp.status})`;
    try {
      const data = await resp.json();
      if (typeof data.detail === "string") {
        msg = data.detail;
      } else if (Array.isArray(data.detail) && data.detail.length) {
        msg = data.detail.map((d) => d.msg).join("; ");
      }
    } catch {
      // keep default error text
    }
    throw new Error(msg);
  }
  const contentType = resp.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    return resp.json();
  }
  return resp;
}

function setToken(token) {
  state.token = token;
  if (token) {
    localStorage.setItem("roorkeesplit_token", token);
  } else {
    localStorage.removeItem("roorkeesplit_token");
  }
}

function setLiveBadge(mode, text) {
  const pill = $("liveStatusPill");
  const label = $("liveStatusText");
  if (!pill || !label) return;
  pill.classList.toggle("hidden", !state.user);
  pill.classList.toggle("reconnecting", mode === "reconnecting");
  pill.classList.toggle("syncing", mode === "syncing");
  label.textContent = text;
}

function markSyncedNow() {
  state.lastSyncedAt = new Date();
  const label = $("lastSyncedLabel");
  if (label) {
    const timeStr = state.lastSyncedAt.toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    label.textContent = `Live synced · ${timeStr}`;
  }
}

function stopLiveSync() {
  if (state.liveSource) {
    state.liveSource.close();
    state.liveSource = null;
  }
  if (state.livePollTimer) {
    clearInterval(state.livePollTimer);
    state.livePollTimer = null;
  }
  state.lastFingerprint = "";
  setLiveBadge("offline", "Live");
}

function startLiveSync() {
  stopLiveSync();
  if (!state.token || !state.user) return;

  setLiveBadge("live", "Live");

  if (typeof EventSource !== "undefined") {
    const url = `${API_BASE}/api/live/stream?token=${encodeURIComponent(state.token)}`;
    const es = new EventSource(url);
    state.liveSource = es;

    es.addEventListener("connected", () => {
      setLiveBadge("live", "Live");
    });

    es.addEventListener("group_updated", async (ev) => {
      try {
        const data = JSON.parse(ev.data);
        if (data.actor_id && state.user && data.actor_id !== state.user.id && data.message) {
          showToast(`Live update: ${data.message}`);
        }
      } catch {
        // ignore parse issues
      }
      if (window.Liquid3D && typeof window.Liquid3D.pulse === "function") {
        window.Liquid3D.pulse();
      }
      await syncWorkspace(false);
    });

    es.onerror = () => {
      if (state.user) {
        setLiveBadge("reconnecting", "Syncing");
      }
    };
  }

  state.livePollTimer = setInterval(async () => {
    if (!state.token || !state.user || document.visibilityState !== "visible") return;
    try {
      const status = await apiFetch("/api/live/status");
      if (state.lastFingerprint && status.fingerprint !== state.lastFingerprint) {
        await syncWorkspace(false);
      }
      state.lastFingerprint = status.fingerprint;
      if (state.liveSource && state.liveSource.readyState === EventSource.OPEN) {
        setLiveBadge("live", "Live");
      }
    } catch {
      // silent fallback retry
    }
  }, 6000);
}

async function syncWorkspace(showFeedback = false) {
  if (!state.token || !state.user || state.syncInFlight) return;
  state.syncInFlight = true;
  setLiveBadge("syncing", "Syncing");
  const refreshBtn = $("manualRefreshBtn");
  if (refreshBtn) refreshBtn.classList.add("spinning");

  try {
    await refreshGroups(state.activeGroupId);
    const status = await apiFetch("/api/live/status");
    state.lastFingerprint = status.fingerprint;
    markSyncedNow();
    setLiveBadge("live", "Live");
    if (showFeedback) showToast("Synced latest balances");
  } catch (err) {
    if (showFeedback) showToast(err.message, true);
  } finally {
    state.syncInFlight = false;
    if (refreshBtn) setTimeout(() => refreshBtn.classList.remove("spinning"), 250);
  }
}

function logout(notify = true) {
  stopLiveSync();
  setToken("");
  state.user = null;
  state.groups = [];
  state.activeGroupId = null;
  state.activeGroup = null;
  state.ledgerSearch = "";
  state.ledgerFilter = "all";
  state.groupSearch = "";
  renderShell();
  if (notify) showToast("Logged out");
}

function openModal(id) {
  $(id).classList.remove("hidden");
}

function closeModal(id) {
  $(id).classList.add("hidden");
}

function renderShell() {
  const loggedIn = Boolean(state.user);
  $("authView").classList.toggle("hidden", loggedIn);
  $("appView").classList.toggle("hidden", !loggedIn);
  $("userActions").classList.toggle("hidden", !loggedIn);
  $("liveStatusPill").classList.toggle("hidden", !loggedIn);

  if (loggedIn) {
    $("userAvatar").textContent = getInitials(state.user.name);
    $("userNamePill").textContent = state.user.bhawan
      ? `${state.user.name} · ${state.user.bhawan}`
      : state.user.name;
  }
}

function renderOverallSummary() {
  const netPaise = state.groups.reduce((acc, g) => acc + (g.my_balance_paise || 0), 0);
  const totalSpentPaise = state.groups.reduce((acc, g) => acc + (g.total_spent_paise || 0), 0);

  const valEl = $("overallNetValue");
  valEl.textContent = netPaise > 0 ? `+${formatMoney(netPaise)}` : formatMoney(netPaise);
  valEl.className = `net-summary-value ${netPaise > 0 ? "amt-credit" : netPaise < 0 ? "amt-debt" : "amt-zero"}`;

  $("overallGroupCount").textContent = `${state.groups.length} group${state.groups.length === 1 ? "" : "s"}`;
  $("sidebarGroupBadge").textContent = String(state.groups.length);

  if (!state.groups.length) {
    $("overallNetSub").textContent = "Create or join a group to start splitting";
  } else if (netPaise > 0) {
    $("overallNetSub").textContent = `Owed to you · ${formatMoney(totalSpentPaise)} total tracked`;
  } else if (netPaise < 0) {
    $("overallNetSub").textContent = `You owe overall · ${formatMoney(totalSpentPaise)} total tracked`;
  } else {
    $("overallNetSub").textContent = `All settled · ${formatMoney(totalSpentPaise)} total tracked`;
  }
}

function renderGroupSidebar() {
  renderOverallSummary();
  const list = $("groupList");
  const query = state.groupSearch.trim().toLowerCase();
  const filtered = state.groups.filter((g) =>
    !query || g.name.toLowerCase().includes(query) || g.category.toLowerCase().includes(query)
  );

  if (!state.groups.length) {
    list.innerHTML = `<div class="empty-state" style="padding: 20px 10px;">
      <p style="margin:0;">No groups yet. Click <strong>+ New Group</strong> or <strong>Join Code</strong>.</p>
    </div>`;
    return;
  }

  if (!filtered.length) {
    list.innerHTML = `<div class="empty-state" style="padding: 18px 8px;">
      <p style="margin:0;">No groups match "${escapeHtml(state.groupSearch)}".</p>
    </div>`;
    return;
  }

  list.innerHTML = filtered
    .map((g) => {
      const bal = g.my_balance_paise;
      const balClass = bal > 0 ? "amt-credit" : bal < 0 ? "amt-debt" : "amt-zero";
      const balText =
        bal > 0
          ? `+${formatMoney(bal)}`
          : bal < 0
            ? formatMoney(bal)
            : "Settled";
      const activeClass = g.id === state.activeGroupId ? "active" : "";
      return `
        <button class="group-item ${activeClass}" data-group-id="${g.id}" type="button">
          <div class="group-item-top">
            <span class="group-item-name">${escapeHtml(g.name)}</span>
            <span class="badge">${escapeHtml(g.category)}</span>
          </div>
          <div class="group-item-meta">
            <span>${g.member_count} members · ${formatMoney(g.total_spent_paise)}</span>
            <span class="${balClass}">${balText}</span>
          </div>
        </button>
      `;
    })
    .join("");

  list.querySelectorAll(".group-item").forEach((btn) => {
    btn.addEventListener("click", () => selectGroup(Number(btn.dataset.groupId)));
  });
}

function renderCategoryBreakdown(expenses, totalSpentPaise) {
  const wrap = $("categoryBreakdownWrap");
  const bar = $("categoryBar");
  const legend = $("categoryLegend");

  const totals = {};
  expenses.forEach((exp) => {
    if (exp.is_settlement) return;
    const cat = exp.category || "general";
    totals[cat] = (totals[cat] || 0) + exp.amount_paise;
  });

  const entries = Object.entries(totals).sort((a, b) => b[1] - a[1]);
  if (!entries.length || totalSpentPaise <= 0) {
    wrap.classList.add("hidden");
    return;
  }

  wrap.classList.remove("hidden");
  $("breakdownTotalLabel").textContent = `${formatMoney(totalSpentPaise)} across ${entries.length} categor${entries.length === 1 ? "y" : "ies"}`;

  bar.innerHTML = entries
    .map(([cat, amt]) => {
      const pct = Math.max(2, (amt / totalSpentPaise) * 100);
      const meta = CATEGORY_META[cat] || CATEGORY_META.general;
      return `<div class="category-bar-seg" style="width:${pct.toFixed(2)}%; background:${meta.color};" title="${escapeHtml(meta.label)}: ${formatMoney(amt)}"></div>`;
    })
    .join("");

  legend.innerHTML = entries
    .map(([cat, amt]) => {
      const pct = ((amt / totalSpentPaise) * 100).toFixed(0);
      const meta = CATEGORY_META[cat] || CATEGORY_META.general;
      return `
        <span class="legend-item">
          <span class="legend-dot" style="background:${meta.color};"></span>
          <span>${escapeHtml(meta.label)}</span>
          <strong>${formatMoney(amt)}</strong>
          <span>(${pct}%)</span>
        </span>
      `;
    })
    .join("");
}

function renderGroupDetail() {
  const detail = state.activeGroup;
  $("noGroupSelected").classList.toggle("hidden", Boolean(detail));
  $("groupDetailPanel").classList.toggle("hidden", !detail);
  if (!detail) return;

  const { group, members, expenses, raw_debts, simplified_debts, summary } = detail;
  $("groupTitle").textContent = group.name;
  $("groupCategoryBadge").textContent = group.category;
  $("groupMemberCount").textContent = `${members.length} members`;
  $("groupInviteCode").textContent = group.invite_code;

  const avatarsEl = $("groupMembersAvatars");
  const visibleMembers = members.slice(0, 5);
  const extraCount = members.length - visibleMembers.length;
  avatarsEl.innerHTML =
    visibleMembers
      .map((m) => `<span class="avatar-chip" title="${escapeHtml(m.name)}">${escapeHtml(getInitials(m.name))}</span>`)
      .join("") +
    (extraCount > 0 ? `<span class="avatar-chip">+${extraCount}</span>` : "");

  $("kpiTotalSpend").textContent = formatMoney(summary.total_spent_paise);
  $("kpiExpenseCount").textContent = `${summary.expense_count} expenses · ${summary.settlement_count} settled`;

  const me = members.find((m) => m.id === state.user.id);
  const myBal = me ? me.net_balance_paise : 0;
  const myBalEl = $("kpiMyBalance");
  myBalEl.textContent = myBal > 0 ? `+${formatMoney(myBal)}` : formatMoney(myBal);
  myBalEl.className = `kpi-value ${myBal > 0 ? "amt-credit" : myBal < 0 ? "amt-debt" : "amt-zero"}`;
  $("kpiMyStatus").textContent =
    myBal > 0 ? "Owed to you overall" : myBal < 0 ? "You owe overall" : "All settled up";

  $("kpiSimplification").textContent = `${summary.raw_transfer_count} → ${summary.simplified_transfer_count}`;
  if (summary.raw_transfer_count > summary.simplified_transfer_count) {
    const saved = summary.raw_transfer_count - summary.simplified_transfer_count;
    const pct = Math.round((saved / summary.raw_transfer_count) * 100);
    $("kpiSimplificationSub").textContent = `Saved ${saved} transfer(s) (${pct}% fewer)`;
  } else {
    $("kpiSimplificationSub").textContent = "Already minimal transfers";
  }

  $("tabCountLedger").textContent = String(expenses.length);
  $("tabCountBalances").textContent = String(members.length);
  $("tabCountSettle").textContent = String(simplified_debts.length);

  renderCategoryBreakdown(expenses, summary.total_spent_paise);
  renderLedgerFilters(expenses);
  renderLedgerTab(expenses);
  renderBalancesTab(members, summary);
  renderSettleTab(members, raw_debts, simplified_debts, summary);
  updateActiveTabView();
  markSyncedNow();
}

function renderLedgerFilters(expenses) {
  const bar = $("ledgerFilterBar");
  const usedCats = Array.from(
    new Set(expenses.filter((e) => !e.is_settlement).map((e) => e.category || "general"))
  );

  const filters = [
    { id: "all", label: "All" },
    { id: "expenses", label: "Bills" },
    { id: "settlements", label: "Settlements" },
    ...usedCats.map((c) => ({ id: `cat:${c}`, label: (CATEGORY_META[c] || CATEGORY_META.general).label })),
  ];

  if (!filters.some((f) => f.id === state.ledgerFilter)) {
    state.ledgerFilter = "all";
  }

  bar.innerHTML = filters
    .map(
      (f) =>
        `<button class="filter-chip ${state.ledgerFilter === f.id ? "active" : ""}" data-ledger-filter="${escapeHtml(f.id)}" type="button">${escapeHtml(f.label)}</button>`
    )
    .join("");

  bar.querySelectorAll("[data-ledger-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.ledgerFilter = btn.dataset.ledgerFilter;
      renderLedgerFilters(state.activeGroup.expenses);
      renderLedgerTab(state.activeGroup.expenses);
    });
  });
}

function renderLedgerTab(expenses) {
  const el = $("ledgerList");
  if (!expenses.length) {
    el.innerHTML = `<div class="empty-state">
      <h3>No expenses logged yet</h3>
      <p>Click <strong>+ Add Expense</strong> to log a mess, canteen, room, or trip bill.</p>
    </div>`;
    return;
  }

  const q = state.ledgerSearch.trim().toLowerCase();
  const filtered = expenses.filter((exp) => {
    if (state.ledgerFilter === "expenses" && exp.is_settlement) return false;
    if (state.ledgerFilter === "settlements" && !exp.is_settlement) return false;
    if (state.ledgerFilter.startsWith("cat:")) {
      const cat = state.ledgerFilter.slice(4);
      if (exp.is_settlement || exp.category !== cat) return false;
    }
    if (!q) return true;
    const haystack = [
      exp.title,
      exp.notes,
      exp.paid_by_name,
      exp.category,
      ...exp.splits.map((s) => s.user_name),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(q);
  });

  if (!filtered.length) {
    el.innerHTML = `<div class="empty-state" style="padding: 26px 14px;">
      <h3>No matching entries</h3>
      <p>Try clearing your search text or changing the filter chip above.</p>
    </div>`;
    return;
  }

  el.innerHTML = filtered
    .map((exp) => {
      const catKey = exp.is_settlement ? "settlement" : exp.category || "general";
      const catMeta = CATEGORY_META[catKey] || CATEGORY_META.general;
      const splitTags = exp.splits
        .map((sp) => {
          const pct = sp.percent !== null && sp.percent !== undefined ? ` (${sp.percent}%)` : "";
          return `<span class="split-chip">${escapeHtml(sp.user_name)}: ${formatMoney(sp.owed_paise)}${pct}</span>`;
        })
        .join("");

      const badgeClass = exp.is_settlement ? "badge-settled" : "badge-amber";
      const badgeText = exp.is_settlement ? "Settled" : exp.split_type;
      const editBtn = exp.is_settlement
        ? ""
        : `<button class="btn btn-secondary btn-sm" data-edit-expense="${exp.id}" type="button">Edit</button>`;

      // Personal stake for the logged-in user
      const myPaid = state.user && exp.paid_by === state.user.id ? exp.amount_paise : 0;
      const mySplit = state.user ? exp.splits.find((s) => s.user_id === state.user.id) : null;
      const myShare = mySplit ? mySplit.owed_paise : 0;
      const myNet = myPaid - myShare;
      let stakeBadge = `<span class="stake-pill neutral">Not involved</span>`;
      if (exp.is_settlement) {
        if (myNet !== 0) {
          stakeBadge = `<span class="stake-pill lent">Settlement ${formatMoney(Math.abs(myNet))}</span>`;
        }
      } else if (myNet > 0) {
        stakeBadge = `<span class="stake-pill lent">You lent ${formatMoney(myNet)}</span>`;
      } else if (myNet < 0) {
        stakeBadge = `<span class="stake-pill owe">You owe ${formatMoney(-myNet)}</span>`;
      } else if (myPaid > 0 || myShare > 0) {
        stakeBadge = `<span class="stake-pill neutral">Even</span>`;
      }

      const isConfirming = state.confirmDeleteId === exp.id;
      const deleteLabel = isConfirming ? "Confirm?" : "Delete";
      const deleteClass = isConfirming ? "btn btn-danger btn-sm confirming" : "btn btn-danger btn-sm";

      return `
        <article class="expense-row ${exp.is_settlement ? "settlement-row" : ""}">
          <div class="expense-top">
            <div class="expense-main-left">
              <div class="cat-icon-box" style="color:${catMeta.color}; border-color:${catMeta.color}33;" title="${escapeHtml(catMeta.label)}">
                ${escapeHtml(catMeta.short)}
              </div>
              <div>
                <div class="expense-title">${escapeHtml(exp.title)}</div>
                <div class="expense-sub">
                  ${escapeHtml(exp.expense_date)} · Paid by <strong>${escapeHtml(exp.paid_by_name)}</strong>
                  · <span class="badge ${badgeClass}">${escapeHtml(badgeText)}</span>
                </div>
              </div>
            </div>
            <div class="expense-right">
              <div class="expense-amount">${formatMoney(exp.amount_paise)}</div>
              ${stakeBadge}
            </div>
          </div>
          <div class="split-chips">${splitTags}</div>
          <div class="expense-actions">
            <span class="expense-notes">${escapeHtml(exp.notes || "")}</span>
            <div style="display:flex; gap:6px;">
              ${editBtn}
              <button class="${deleteClass}" data-delete-expense="${exp.id}" type="button">${deleteLabel}</button>
            </div>
          </div>
        </article>
      `;
    })
    .join("");

  el.querySelectorAll("[data-edit-expense]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const exp = state.activeGroup.expenses.find((e) => e.id === Number(btn.dataset.editExpense));
      if (exp) openExpenseModal(exp);
    });
  });

  el.querySelectorAll("[data-delete-expense]").forEach((btn) => {
    btn.addEventListener("click", () => handleDeleteClick(Number(btn.dataset.deleteExpense)));
  });
}

function handleDeleteClick(expenseId) {
  if (state.confirmDeleteId === expenseId) {
    clearTimeout(state.confirmDeleteTimer);
    state.confirmDeleteId = null;
    deleteExpense(expenseId);
    return;
  }
  state.confirmDeleteId = expenseId;
  clearTimeout(state.confirmDeleteTimer);
  renderLedgerTab(state.activeGroup.expenses);
  state.confirmDeleteTimer = setTimeout(() => {
    state.confirmDeleteId = null;
    if (state.activeGroup) renderLedgerTab(state.activeGroup.expenses);
  }, 3000);
}

function renderBalancesTab(members, summary) {
  const el = $("balanceList");
  const maxAbs = Math.max(1, ...members.map((m) => Math.abs(m.net_balance_paise)));

  el.innerHTML = members
    .map((m) => {
      const net = m.net_balance_paise;
      const cls = net > 0 ? "amt-credit" : net < 0 ? "amt-debt" : "amt-zero";
      const barType = net > 0 ? "credit" : net < 0 ? "debt" : "zero";
      const widthPct = net === 0 ? 4 : Math.max(8, Math.round((Math.abs(net) / maxAbs) * 100));
      const label =
        net > 0 ? `Gets back ${formatMoney(net)}` : net < 0 ? `Owes ${formatMoney(-net)}` : "Settled";
      return `
        <div class="balance-row">
          <div class="balance-row-top">
            <div>
              <strong>${escapeHtml(m.name)}</strong>
              ${m.bhawan ? `<span class="badge" style="margin-left:6px;">${escapeHtml(m.bhawan)}</span>` : ""}
              <div class="expense-sub">
                Paid ${formatMoney(m.paid_paise)} · Share ${formatMoney(m.share_paise)}
                ${m.upi_id ? ` · UPI: <code>${escapeHtml(m.upi_id)}</code>` : ""}
              </div>
            </div>
            <div class="${cls}">${label}</div>
          </div>
          <div class="balance-bar-track">
            <div class="balance-bar-fill ${barType}" style="width:${widthPct}%;"></div>
          </div>
        </div>
      `;
    })
    .join("");

  $("zeroSumCheck").textContent = `✓ Ledger zero-sum verified: ${formatMoney(summary.zero_sum_check_paise)} (exact integer paise)`;
}

function renderSettleTab(members, rawDebts, simplifiedDebts, summary) {
  const banner = $("settleBanner");
  if (!simplifiedDebts.length) {
    banner.textContent = "Everyone in this group is completely settled up (₹0.00 pending)!";
  } else {
    banner.textContent = `Greedy max-heap debt-simplification condensed ${summary.raw_transfer_count} raw pairwise debt(s) into ${summary.simplified_transfer_count} minimal transfer(s).`;
  }

  const simpEl = $("simplifiedDebtList");
  if (!simplifiedDebts.length) {
    simpEl.innerHTML = `<div class="empty-state" style="padding: 20px;">No transfers needed.</div>`;
  } else {
    simpEl.innerHTML = simplifiedDebts
      .map(
        (t, idx) => `
        <div class="transfer-card optimized">
          <div class="transfer-main">
            <div class="transfer-route">
              ${escapeHtml(t.from_user_name)} → ${escapeHtml(t.to_user_name)}
            </div>
            <div class="expense-amount amt-credit">${formatMoney(t.amount_paise)}</div>
          </div>
          <div class="transfer-actions">
            <button
              class="btn btn-primary btn-sm"
              data-record-settlement="${idx}"
              type="button"
            >
              Record Settlement
            </button>
            ${
              t.upi_link
                ? `<a class="btn btn-soft btn-sm" href="${escapeHtml(t.upi_link)}">Pay via UPI</a>
                   <button class="btn btn-secondary btn-sm" data-copy-upi="${escapeHtml(t.to_user_upi_id)}" type="button">Copy ${escapeHtml(t.to_user_upi_id)}</button>`
                : `<span class="expense-sub">Add ${escapeHtml(t.to_user_name)}'s UPI ID for 1-tap UPI link</span>`
            }
          </div>
        </div>
      `
      )
      .join("");

    simpEl.querySelectorAll("[data-record-settlement]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = simplifiedDebts[Number(btn.dataset.recordSettlement)];
        if (item) {
          recordSettlement({
            from_user_id: item.from_user_id,
            to_user_id: item.to_user_id,
            amount_rupees: item.amount_rupees,
            expense_date: todayIso(),
            notes: "Recorded from Settle-Up plan",
          });
        }
      });
    });

    simpEl.querySelectorAll("[data-copy-upi]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const upi = btn.dataset.copyUpi;
        try {
          await navigator.clipboard.writeText(upi);
          showToast(`Copied UPI ID: ${upi}`);
        } catch {
          showToast(`UPI ID: ${upi}`);
        }
      });
    });
  }

  const rawEl = $("rawDebtList");
  if (!rawDebts.length) {
    rawEl.innerHTML = `<div class="empty-state" style="padding: 16px;">No raw debts pending.</div>`;
  } else {
    rawEl.innerHTML = rawDebts
      .map(
        (t) => `
        <div class="transfer-card">
          <div class="transfer-main">
            <span>${escapeHtml(t.from_user_name)} → ${escapeHtml(t.to_user_name)}</span>
            <strong>${formatMoney(t.amount_paise)}</strong>
          </div>
        </div>
      `
      )
      .join("");
  }

  // Populate custom settlement dropdowns
  const optionsHtml = members
    .map((m) => `<option value="${m.id}">${escapeHtml(m.name)}</option>`)
    .join("");
  $("settleFrom").innerHTML = optionsHtml;
  $("settleTo").innerHTML = optionsHtml;
  if (members.length >= 2) {
    const meIdx = members.findIndex((m) => m.id === state.user.id);
    $("settleFrom").value = String(members[meIdx >= 0 ? meIdx : 0].id);
    const other = members.find((m) => m.id !== Number($("settleFrom").value));
    if (other) $("settleTo").value = String(other.id);
  }
  $("settleDate").value = todayIso();
}

function updateActiveTabView() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === state.activeTab);
  });
  $("tabLedger").classList.toggle("hidden", state.activeTab !== "ledger");
  $("tabBalances").classList.toggle("hidden", state.activeTab !== "balances");
  $("tabSettle").classList.toggle("hidden", state.activeTab !== "settle");
}

async function refreshGroups(preferredGroupId = null) {
  state.groups = await apiFetch("/api/groups");
  renderGroupSidebar();
  const targetId =
    preferredGroupId ||
    (state.groups.some((g) => g.id === state.activeGroupId)
      ? state.activeGroupId
      : state.groups[0]?.id || null);

  if (targetId) {
    await selectGroup(targetId);
  } else {
    state.activeGroupId = null;
    state.activeGroup = null;
    renderGroupDetail();
  }
}

async function selectGroup(groupId) {
  state.confirmDeleteId = null;
  state.activeGroupId = groupId;
  state.activeGroup = await apiFetch(`/api/groups/${groupId}`);
  renderGroupSidebar();
  renderGroupDetail();
}

function openExpenseModal(existingExpense = null) {
  const detail = state.activeGroup;
  if (!detail) return;
  const members = detail.members;

  $("editingExpenseId").value = existingExpense ? String(existingExpense.id) : "";
  $("expenseModalTitle").textContent = existingExpense ? "Edit Expense" : "Add Expense";
  $("expTitle").value = existingExpense ? existingExpense.title : "";
  $("expAmount").value = existingExpense ? existingExpense.amount_rupees : "";
  $("expCategory").value = existingExpense ? existingExpense.category : "canteen";
  $("expDate").value = existingExpense ? existingExpense.expense_date : todayIso();
  $("expNotes").value = existingExpense ? existingExpense.notes || "" : "";

  $("expPaidBy").innerHTML = members
    .map((m) => `<option value="${m.id}">${escapeHtml(m.name)}</option>`)
    .join("");
  $("expPaidBy").value = String(existingExpense ? existingExpense.paid_by : state.user.id);

  state.splitType = existingExpense ? existingExpense.split_type : "equal";
  renderSplitEditor(existingExpense);
  openModal("expenseModal");
}

function renderSplitEditor(existingExpense = null) {
  const members = state.activeGroup?.members || [];
  document.querySelectorAll("[data-split-type]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.splitType === state.splitType);
  });

  const toggleAllBtn = $("toggleAllParticipantsBtn");
  if (toggleAllBtn) {
    toggleAllBtn.classList.toggle("hidden", state.splitType !== "equal");
  }

  const existingByUser = new Map();
  if (existingExpense) {
    existingExpense.splits.forEach((sp) => existingByUser.set(sp.user_id, sp));
  }

  const box = $("splitMembersBox");
  if (state.splitType === "equal") {
    box.innerHTML = members
      .map((m) => {
        const checked = existingExpense ? existingByUser.has(m.id) : true;
        return `
          <div class="split-member-line">
            <label class="split-member-check">
              <input type="checkbox" data-equal-uid="${m.id}" ${checked ? "checked" : ""} />
              <span>${escapeHtml(m.name)}</span>
            </label>
            <span class="expense-sub" data-equal-preview="${m.id}">₹0.00</span>
          </div>
        `;
      })
      .join("");
    box.querySelectorAll("input[type='checkbox']").forEach((cb) => {
      cb.addEventListener("change", updateSplitPreview);
    });
  } else if (state.splitType === "exact") {
    const evenDefault =
      !existingExpense && members.length && Number($("expAmount").value) > 0
        ? (toPaiseInput($("expAmount").value) / 100 / members.length).toFixed(2)
        : "0.00";
    box.innerHTML = members
      .map((m) => {
        const prev = existingByUser.get(m.id);
        const val = prev ? prev.owed_rupees : existingExpense ? "0.00" : evenDefault;
        return `
          <div class="split-member-line">
            <span class="split-member-check">${escapeHtml(m.name)}</span>
            <input class="split-num-input" type="number" step="0.01" min="0" data-exact-uid="${m.id}" value="${escapeHtml(val)}" />
          </div>
        `;
      })
      .join("");
    box.querySelectorAll("input").forEach((inp) => inp.addEventListener("input", updateSplitPreview));
  } else {
    const evenPct = members.length ? (100 / members.length).toFixed(2) : "0";
    box.innerHTML = members
      .map((m, idx) => {
        const prev = existingByUser.get(m.id);
        let pctVal = prev && prev.percent !== null ? String(prev.percent) : "";
        if (!existingExpense) {
          if (idx === 0 && members.length) {
            const othersSum = Number(evenPct) * (members.length - 1);
            pctVal = (100 - othersSum).toFixed(2);
          } else {
            pctVal = evenPct;
          }
        } else if (!pctVal) {
          pctVal = "0";
        }
        return `
          <div class="split-member-line">
            <span class="split-member-check">${escapeHtml(m.name)}</span>
            <div style="display:flex; align-items:center; gap:6px;">
              <span class="expense-sub" data-pct-preview="${m.id}">₹0.00</span>
              <input class="split-num-input" type="number" step="0.01" min="0" max="100" data-pct-uid="${m.id}" value="${escapeHtml(pctVal)}" />
              <span>%</span>
            </div>
          </div>
        `;
      })
      .join("");
    box.querySelectorAll("input").forEach((inp) => inp.addEventListener("input", updateSplitPreview));
  }

  updateSplitPreview();
}

function updateSplitPreview() {
  const totalPaise = toPaiseInput($("expAmount").value || 0);
  const validTotal = Number.isFinite(totalPaise) && totalPaise > 0;
  const bar = $("splitLiveBar");

  if (state.splitType === "equal") {
    const checks = Array.from(document.querySelectorAll("[data-equal-uid]"));
    const selected = checks.filter((c) => c.checked).map((c) => Number(c.dataset.equalUid));
    const toggleBtn = $("toggleAllParticipantsBtn");
    if (toggleBtn) {
      toggleBtn.textContent = selected.length === checks.length ? "Clear All" : "Select All";
    }
    checks.forEach((c) => {
      const uid = Number(c.dataset.equalUid);
      const previewEl = document.querySelector(`[data-equal-preview="${uid}"]`);
      if (!c.checked || !validTotal || !selected.length) {
        previewEl.textContent = "₹0.00";
        return;
      }
      const idx = selected.indexOf(uid);
      const base = Math.floor(totalPaise / selected.length);
      const rem = totalPaise % selected.length;
      previewEl.textContent = formatMoney(base + (idx < rem ? 1 : 0));
    });
    if (!selected.length) {
      bar.className = "split-live-bar warn";
      bar.textContent = "Select at least 1 participant";
    } else {
      bar.className = "split-live-bar ok";
      bar.textContent = `Split equally among ${selected.length} member(s)`;
    }
    return;
  }

  if (state.splitType === "exact") {
    let sumPaise = 0;
    document.querySelectorAll("[data-exact-uid]").forEach((inp) => {
      const p = toPaiseInput(inp.value || 0);
      if (Number.isFinite(p)) sumPaise += p;
    });
    const diff = (validTotal ? totalPaise : 0) - sumPaise;
    if (validTotal && diff === 0) {
      bar.className = "split-live-bar ok";
      bar.textContent = `Exact shares match total (${formatMoney(totalPaise)})`;
    } else {
      bar.className = "split-live-bar warn";
      bar.textContent =
        diff > 0
          ? `${formatMoney(diff)} remaining to allocate`
          : `${formatMoney(-diff)} over total`;
    }
    return;
  }

  let totalBps = 0;
  document.querySelectorAll("[data-pct-uid]").forEach((inp) => {
    const uid = Number(inp.dataset.pctUid);
    const bps = Math.round((Number(inp.value || 0) || 0) * 100);
    totalBps += bps;
    const previewEl = document.querySelector(`[data-pct-preview="${uid}"]`);
    if (previewEl) {
      const est = validTotal ? Math.round((totalPaise * bps) / 10000) : 0;
      previewEl.textContent = formatMoney(est);
    }
  });
  const remBps = 10000 - totalBps;
  if (remBps === 0) {
    bar.className = "split-live-bar ok";
    bar.textContent = "Percentages total 100.00%";
  } else {
    bar.className = "split-live-bar warn";
    bar.textContent = `Total: ${(totalBps / 100).toFixed(2)}% (need 100.00%)`;
  }
}

async function deleteExpense(expenseId) {
  if (!state.activeGroupId) return;
  try {
    state.activeGroup = await apiFetch(
      `/api/groups/${state.activeGroupId}/expenses/${expenseId}`,
      { method: "DELETE" }
    );
    await refreshGroups(state.activeGroupId);
    showToast("Entry deleted");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function recordSettlement(payload) {
  if (!state.activeGroupId) return;
  try {
    state.activeGroup = await apiFetch(`/api/groups/${state.activeGroupId}/settlements`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    await refreshGroups(state.activeGroupId);
    showToast("Settlement recorded! Balances updated.");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function finishLogin(data, toastMessage) {
  setToken(data.access_token);
  state.user = data.user;
  renderShell();
  await refreshGroups();
  startLiveSync();
  showToast(toastMessage);
}

function wireEvents() {
  $("themeToggleBtn").addEventListener("click", () => {
    applyTheme(state.theme === "dark" ? "light" : "dark");
  });

  $("liveStatusPill").addEventListener("click", () => syncWorkspace(true));
  $("manualRefreshBtn").addEventListener("click", () => syncWorkspace(true));

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state.user) {
      syncWorkspace(false);
    }
  });

  document.querySelectorAll("[data-toggle-pw]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const inp = $(btn.dataset.togglePw);
      if (!inp) return;
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      btn.textContent = show ? "Hide" : "Show";
    });
  });

  $("authTabLogin").addEventListener("click", () => {
    $("authTabLogin").classList.add("active");
    $("authTabSignup").classList.remove("active");
    $("loginForm").classList.remove("hidden");
    $("signupForm").classList.add("hidden");
  });

  $("authTabSignup").addEventListener("click", () => {
    $("authTabSignup").classList.add("active");
    $("authTabLogin").classList.remove("active");
    $("signupForm").classList.remove("hidden");
    $("loginForm").classList.add("hidden");
  });

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const data = await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: $("loginEmail").value,
          password: $("loginPassword").value,
        }),
      });
      await finishLogin(data, `Welcome back, ${data.user.name}!`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("signupForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const data = await apiFetch("/api/auth/signup", {
        method: "POST",
        body: JSON.stringify({
          name: $("signupName").value,
          email: $("signupEmail").value,
          bhawan: $("signupBhawan").value,
          upi_id: $("signupUpi").value,
          password: $("signupPassword").value,
        }),
      });
      await finishLogin(data, `Account created for ${data.user.name}!`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("demoLoginBtn").addEventListener("click", async () => {
    try {
      const data = await apiFetch("/api/demo/login", { method: "POST" });
      await finishLogin(data, "Loaded IIT-R Hostel Demo Workspace!");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("logoutBtn").addEventListener("click", () => logout(true));

  $("profileBtn").addEventListener("click", () => {
    $("profName").value = state.user.name || "";
    $("profBhawan").value = state.user.bhawan || "";
    $("profUpi").value = state.user.upi_id || "";
    openModal("profileModal");
  });

  $("profileForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      state.user = await apiFetch("/api/auth/me", {
        method: "PATCH",
        body: JSON.stringify({
          name: $("profName").value,
          bhawan: $("profBhawan").value,
          upi_id: $("profUpi").value,
        }),
      });
      renderShell();
      if (state.activeGroupId) await selectGroup(state.activeGroupId);
      closeModal("profileModal");
      showToast("Profile updated");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
  });

  document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) closeModal(backdrop.id);
    });
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.querySelectorAll(".modal-backdrop:not(.hidden)").forEach((m) => closeModal(m.id));
    }
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeTab = btn.dataset.tab;
      updateActiveTabView();
    });
  });

  $("groupSearchInput").addEventListener("input", (e) => {
    state.groupSearch = e.target.value;
    renderGroupSidebar();
  });

  $("ledgerSearchInput").addEventListener("input", (e) => {
    state.ledgerSearch = e.target.value;
    if (state.activeGroup) renderLedgerTab(state.activeGroup.expenses);
  });

  $("openCreateGroupBtn").addEventListener("click", () => {
    $("createGroupForm").reset();
    openModal("createGroupModal");
  });

  $("createGroupForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const emails = $("newGroupEmails")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      const detail = await apiFetch("/api/groups", {
        method: "POST",
        body: JSON.stringify({
          name: $("newGroupName").value,
          category: $("newGroupCategory").value,
          member_emails: emails,
        }),
      });
      closeModal("createGroupModal");
      await refreshGroups(detail.group.id);
      showToast(`Created "${detail.group.name}"!`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("openJoinGroupBtn").addEventListener("click", () => {
    $("joinGroupForm").reset();
    openModal("joinGroupModal");
  });

  $("joinGroupForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const detail = await apiFetch("/api/groups/join", {
        method: "POST",
        body: JSON.stringify({ invite_code: $("joinInviteCode").value }),
      });
      closeModal("joinGroupModal");
      await refreshGroups(detail.group.id);
      showToast(`Joined "${detail.group.name}"!`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("openAddMemberBtn").addEventListener("click", () => {
    $("addMemberForm").reset();
    openModal("addMemberModal");
  });

  $("addMemberForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch(`/api/groups/${state.activeGroupId}/members`, {
        method: "POST",
        body: JSON.stringify({
          email: $("memberEmail").value,
          name: $("memberName").value || null,
          bhawan: $("memberBhawan").value,
          upi_id: $("memberUpi").value,
        }),
      });
      closeModal("addMemberModal");
      await refreshGroups(state.activeGroupId);
      showToast("Member added to group");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("copyInviteBtn").addEventListener("click", async () => {
    const code = $("groupInviteCode").textContent;
    try {
      await navigator.clipboard.writeText(code);
      showToast(`Copied invite code: ${code}`);
    } catch {
      showToast(`Invite code: ${code}`);
    }
  });

  $("exportCsvBtn").addEventListener("click", async () => {
    if (!state.activeGroupId) return;
    try {
      const resp = await apiFetch(`/api/groups/${state.activeGroupId}/export.csv`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${state.activeGroup.group.name.replace(/\s+/g, "_")}_ledger.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("Exported ledger CSV");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("openAddExpenseBtn").addEventListener("click", () => openExpenseModal(null));

  $("expAmount").addEventListener("input", updateSplitPreview);

  $("toggleAllParticipantsBtn").addEventListener("click", () => {
    const checks = Array.from(document.querySelectorAll("[data-equal-uid]"));
    const allChecked = checks.every((c) => c.checked);
    checks.forEach((c) => {
      c.checked = !allChecked;
    });
    updateSplitPreview();
  });

  document.querySelectorAll("[data-split-type]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.splitType = btn.dataset.splitType;
      renderSplitEditor(null);
    });
  });

  $("expenseForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editingId = $("editingExpenseId").value;
    const payload = {
      title: $("expTitle").value,
      category: $("expCategory").value,
      amount_rupees: $("expAmount").value,
      paid_by: Number($("expPaidBy").value),
      split_type: state.splitType,
      expense_date: $("expDate").value,
      notes: $("expNotes").value,
      participant_ids: [],
      shares: [],
    };

    if (state.splitType === "equal") {
      payload.participant_ids = Array.from(document.querySelectorAll("[data-equal-uid]"))
        .filter((cb) => cb.checked)
        .map((cb) => Number(cb.dataset.equalUid));
    } else if (state.splitType === "exact") {
      payload.shares = Array.from(document.querySelectorAll("[data-exact-uid]")).map((inp) => ({
        user_id: Number(inp.dataset.exactUid),
        amount_rupees: inp.value || "0",
      }));
    } else {
      payload.shares = Array.from(document.querySelectorAll("[data-pct-uid]")).map((inp) => ({
        user_id: Number(inp.dataset.pctUid),
        percent: inp.value || "0",
      }));
    }

    try {
      const path = editingId
        ? `/api/groups/${state.activeGroupId}/expenses/${editingId}`
        : `/api/groups/${state.activeGroupId}/expenses`;
      const method = editingId ? "PUT" : "POST";
      state.activeGroup = await apiFetch(path, {
        method,
        body: JSON.stringify(payload),
      });
      closeModal("expenseModal");
      if (window.Liquid3D && typeof window.Liquid3D.pulse === "function") {
        window.Liquid3D.pulse();
      }
      await refreshGroups(state.activeGroupId);
      showToast(editingId ? "Expense updated" : "Expense added");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("customSettlementForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await recordSettlement({
      from_user_id: Number($("settleFrom").value),
      to_user_id: Number($("settleTo").value),
      amount_rupees: $("settleAmount").value,
      expense_date: $("settleDate").value || todayIso(),
      notes: "Custom settlement recorded",
    });
    $("settleAmount").value = "";
  });
}

function initLiquidGlassPointer() {
  if (!window.matchMedia || !window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
    return;
  }
  const reduceMotion =
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const tiltSelector = ".hero-card, .auth-card, .net-summary-card, .kpi-box";
  document.querySelectorAll(tiltSelector).forEach((el) => el.classList.add("tilt-3d"));

  let rafId = null;
  let lastEvent = null;
  let activeTiltEl = null;

  function resetTilt() {
    if (activeTiltEl) {
      activeTiltEl.classList.remove("is-tilting");
      activeTiltEl.style.setProperty("--rx", "0deg");
      activeTiltEl.style.setProperty("--ry", "0deg");
      activeTiltEl.style.setProperty("--tz", "0px");
      activeTiltEl = null;
    }
  }

  document.addEventListener("pointerleave", resetTilt, { passive: true });
  window.addEventListener("blur", resetTilt, { passive: true });

  document.addEventListener(
    "pointermove",
    (e) => {
      lastEvent = e;
      if (rafId !== null) return;
      rafId = requestAnimationFrame(() => {
        rafId = null;
        if (!lastEvent || !lastEvent.target || !lastEvent.target.closest) return;

        const card = lastEvent.target.closest(".card, .hero-card, .auth-card");
        if (card) {
          const rect = card.getBoundingClientRect();
          if (rect.width && rect.height) {
            const x = (((lastEvent.clientX - rect.left) / rect.width) * 100).toFixed(1);
            const y = (((lastEvent.clientY - rect.top) / rect.height) * 100).toFixed(1);
            card.style.setProperty("--mx", `${x}%`);
            card.style.setProperty("--my", `${y}%`);
          }
        }

        if (reduceMotion) return;
        const tiltEl = lastEvent.target.closest(tiltSelector);
        if (activeTiltEl && activeTiltEl !== tiltEl) {
          resetTilt();
        }
        if (tiltEl) {
          const rect = tiltEl.getBoundingClientRect();
          if (rect.width && rect.height) {
            const nx = (lastEvent.clientX - rect.left) / rect.width - 0.5;
            const ny = (lastEvent.clientY - rect.top) / rect.height - 0.5;
            const maxDeg = tiltEl.classList.contains("kpi-box") ? 3.4 : 2.2;
            const rx = (-ny * maxDeg * 2).toFixed(2);
            const ry = (nx * maxDeg * 2).toFixed(2);
            tiltEl.classList.add("is-tilting");
            tiltEl.style.setProperty("--rx", `${rx}deg`);
            tiltEl.style.setProperty("--ry", `${ry}deg`);
            tiltEl.style.setProperty("--tz", "6px");
            activeTiltEl = tiltEl;
          }
        }
      });
    },
    { passive: true }
  );
}

async function bootstrap() {
  applyTheme(state.theme);
  initLiquidGlassPointer();
  wireEvents();
  if (!state.token) {
    renderShell();
    return;
  }
  try {
    state.user = await apiFetch("/api/auth/me");
    renderShell();
    await refreshGroups();
    startLiveSync();
  } catch {
    logout(false);
  }
}

bootstrap();
