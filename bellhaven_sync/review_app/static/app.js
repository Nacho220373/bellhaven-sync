"use strict";

const TYPE_BADGE_CLASSES = {
  chow_reparent: "badge-chow",
  chow_divestiture: "badge-chow",
  create_account: "badge-create",
  mark_duplicate: "badge-duplicate",
  reparent_update: "badge-reparent",
  update_fields: "badge-update",
  orphan_review: "badge-orphan",
};

const CATEGORY_OPTIONS = [
  { value: "all", label: "All Change Categories" },
  { value: "create_account", label: "New Facility to Add" },
  { value: "chow_reparent", label: "Ownership Change (Billing Protected)" },
  { value: "chow_divestiture", label: "Facility Sold (Billing Protected)" },
  { value: "reparent_update", label: "Move Under Bellhaven" },
  { value: "mark_duplicate", label: "Duplicate Record to Retire" },
  { value: "update_fields", label: "Update Facility Details" },
  { value: "orphan_review", label: "Missing from Website" },
];

const VIEW_META = {
  pending: {
    heading: "Pending Review",
    subheading: "Follow Steps 1 → 2 → 3 for each facility",
  },
  applied: {
    heading: "Applied to Meridian CRM",
    subheading: "Approved changes already saved in your CRM copy",
  },
  rejected: {
    heading: "Rejected Suggestions",
    subheading: "Skipped items that will not reappear on future sync runs",
  },
  clean: {
    heading: "Clean Matches",
    subheading: "Verified Bellhaven facilities requiring no CRM updates",
  },
  audit: {
    heading: "Activity Log",
    subheading: "Complete history of reviewer decisions and sync pipeline runs",
  },
};

const STEP_ICONS = {
  pass: "✓",
  warn: "!",
  info: "i",
  action: "→",
};

const state = {
  activeTab: "pending",
  typeFilter: "all",
  search: "",
  proposals: [],
  allStatusProposals: [],
  cleanMatches: [],
  auditLog: { runs: [], decisions: [] },
  selectedId: null,
  selectedCleanSlug: null,
  crmBrowserBaseUrl: "",
};

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(message) {
  const toast = document.getElementById("toast");
  toast.textContent = message;
  toast.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => toast.classList.add("hidden"), 3500);
}

function showError(message) {
  const banner = document.getElementById("error-banner");
  if (!message) {
    banner.classList.add("hidden");
    banner.textContent = "";
    return;
  }
  banner.textContent = message;
  banner.classList.remove("hidden");
}

function showSuccessBanner(message, crmUrl) {
  const banner = document.getElementById("success-banner");
  const textEl = document.getElementById("success-banner-text");
  const linkEl = document.getElementById("success-crm-link");
  if (!message) {
    banner.classList.add("hidden");
    textEl.textContent = "";
    linkEl.classList.add("hidden");
    return;
  }
  textEl.textContent = message;
  if (crmUrl) {
    linkEl.href = crmUrl;
    linkEl.classList.remove("hidden");
  } else {
    linkEl.classList.add("hidden");
  }
  banner.classList.remove("hidden");
}

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || `Request failed with status ${resp.status}`);
  }
  return data;
}

function buildCrmAccountLink(accountId) {
  if (!state.crmBrowserBaseUrl || !accountId) return "";
  const base = state.crmBrowserBaseUrl.replace(/\/accounts\/?$/, "");
  return `${base}/accounts/${encodeURIComponent(accountId)}`;
}

function renderKeyValues(pairs) {
  return `<dl class="kv-list">${pairs
    .map(([k, v]) => `<dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v || "—")}</dd>`)
    .join("")}</dl>`;
}

function renderContactsSummary(contacts) {
  if (!contacts || !contacts.length) return "None on file";
  return contacts
    .map((c) => `${c.name} (${c.title}${c.is_active ? "" : ", Inactive"})`)
    .join("; ");
}

function renderAccountCard(title, acc) {
  if (!acc) return "";
  const crmUrl = buildCrmAccountLink(acc.account_id);
  return `
    <div class="evidence-card">
      <div class="evidence-card-head">
        <h4>${escapeHtml(title)}</h4>
        ${crmUrl ? `<a class="ext-link" href="${escapeHtml(crmUrl)}" target="_blank" rel="noopener noreferrer">Open in Meridian CRM ↗</a>` : ""}
      </div>
      ${renderKeyValues([
        ["Facility Name", acc.name],
        ["Parent Company", acc.parent_name || "No Parent Assigned"],
        ["Address", acc.address],
        ["Care Type", acc.care_type],
        ["Status", acc.status],
        ["Phone", acc.phone],
        ["Past Revenue", `$${Number(acc.lifetime_revenue || 0).toLocaleString()}`],
        ["Unpaid AR", `$${Number(acc.outstanding_ar || 0).toLocaleString()}`],
        ["Contacts", renderContactsSummary(acc.contacts)],
      ])}
    </div>
  `;
}

function renderWebsiteCard(loc) {
  if (!loc) return "";
  return `
    <div class="evidence-card">
      <div class="evidence-card-head">
        <h4>Official Bellhaven Website</h4>
        ${loc.url ? `<a class="ext-link" href="${escapeHtml(loc.url)}" target="_blank" rel="noopener noreferrer">Open Website ↗</a>` : ""}
      </div>
      ${renderKeyValues([
        ["Facility Name", loc.name],
        ["Address", loc.address],
        ["Care Offerings", (loc.care_offerings || []).join(", ")],
        ["Administrator", loc.administrator],
        ["Phone", loc.phone],
        ["Listed On", (loc.discovered_from || []).join(", ")],
      ])}
    </div>
  `;
}

function renderReasoningSteps(steps) {
  if (!steps || !steps.length) return "";
  return `
    <div class="step-list">
      ${steps
        .map((s) => {
          const cls = `step-${escapeHtml(s.status || "info")}`;
          const icon = STEP_ICONS[s.status] || "i";
          return `
            <div class="step-row">
              <span class="step-icon ${cls}">${icon}</span>
              <div>
                <strong>${escapeHtml(s.step)}:</strong> ${escapeHtml(s.detail)}
              </div>
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderCategoryDropdown() {
  const dropdown = document.getElementById("category-dropdown");
  const visible = state.activeTab === "pending" || state.activeTab === "applied" || state.activeTab === "rejected";
  dropdown.classList.toggle("hidden", !visible);
  if (!visible) return;

  const counts = { all: state.allStatusProposals.length };
  for (const p of state.allStatusProposals) {
    counts[p.proposal_type] = (counts[p.proposal_type] || 0) + 1;
  }

  const activeOpt = CATEGORY_OPTIONS.find((o) => o.value === state.typeFilter) || CATEGORY_OPTIONS[0];
  document.getElementById("category-dot").className = `cat-dot dot-${activeOpt.value}`;
  document.getElementById("category-label").textContent = activeOpt.label;
  document.getElementById("category-count").textContent = counts[activeOpt.value] || 0;

  const menuEl = document.getElementById("category-menu");
  menuEl.innerHTML = CATEGORY_OPTIONS.map((opt) => {
    const selected = opt.value === state.typeFilter;
    const c = counts[opt.value] || 0;
    return `
      <button class="custom-option ${selected ? "selected" : ""}" type="button" role="option" data-value="${opt.value}" aria-selected="${selected}">
        <span class="option-left">
          <span class="cat-dot dot-${opt.value}"></span>
          <span>${escapeHtml(opt.label)}</span>
        </span>
        <span class="count-pill">${c}</span>
      </button>
    `;
  }).join("");

  menuEl.querySelectorAll(".custom-option").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.typeFilter = btn.dataset.value;
      closeCategoryMenu();
      await refreshAll();
    });
  });
}

function closeCategoryMenu() {
  const dropdown = document.getElementById("category-dropdown");
  const trigger = document.getElementById("category-trigger");
  const menu = document.getElementById("category-menu");
  dropdown.classList.remove("open");
  menu.classList.add("hidden");
  trigger.setAttribute("aria-expanded", "false");
}

function renderProposalDetail(p, filtered) {
  const detailPanel = document.getElementById("detail-panel");
  if (!p) {
    detailPanel.innerHTML =
      '<div class="empty-state">No item selected. Choose a facility from the left list to review it.</div>';
    return;
  }

  const rv = p.review_view || {};
  const ev = p.evidence || {};
  const idx = filtered.findIndex((item) => item.id === p.id);
  const badgeCls = TYPE_BADGE_CLASSES[p.proposal_type] || "badge-update";

  const billing = rv.billing_check;
  const billingBanner = billing
    ? `<div class="billing-banner ${billing.protected ? "billing-protected" : "billing-safe"}">
        <strong>${escapeHtml(billing.status_label)}:</strong> ${escapeHtml(billing.explanation)}
      </div>`
    : "";

  const actionStepsHtml = (rv.action_steps || []).length
    ? `<div class="step-list">
        ${rv.action_steps
          .map(
            (st) => `
          <div class="step-row">
            <span class="step-icon step-action">→</span>
            <div><strong>${escapeHtml(st.step)}:</strong> ${escapeHtml(st.detail)}</div>
          </div>`
          )
          .join("")}
      </div>`
    : "";

  const changesHtml = (rv.changes_table || []).length
    ? `<table class="diff-table">
        <thead>
          <tr>
            <th>Field</th>
            <th>Current CRM Value</th>
            <th>After Approval</th>
          </tr>
        </thead>
        <tbody>
          ${rv.changes_table
            .map(
              (row) => `
            <tr>
              <td><strong>${escapeHtml(row.field)}</strong></td>
              <td>${escapeHtml(row.before)}</td>
              <td class="${row.highlight ? "diff-after" : ""}">${escapeHtml(row.after)}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>`
    : "";

  const lookalikesHtml = (rv.lookalikes_ruled_out || []).length
    ? `<div class="lookalike-box">
        <strong>Lookalike Records Checked &amp; Ruled Out:</strong>
        ${rv.lookalikes_ruled_out
          .map(
            (nm) => `
          <div style="margin-top:6px;">
            • <strong>${escapeHtml(nm.name)}</strong> (${escapeHtml(nm.address)} · Parent: ${escapeHtml(nm.parent_name || "NONE")}) — <em>${escapeHtml(nm.reason)}</em>
          </div>`
          )
          .join("")}
      </div>`
    : "";

  let cardsHtml = "";
  if (ev.website_location) cardsHtml += renderWebsiteCard(ev.website_location);
  if (ev.crm_account) cardsHtml += renderAccountCard("Current CRM Account", ev.crm_account);
  if (ev.losing_account) cardsHtml += renderAccountCard("Duplicate Record to Retire", ev.losing_account);
  if (ev.surviving_account) cardsHtml += renderAccountCard("Surviving CRM Record (Kept Active)", ev.surviving_account);
  if (ev.orphan_account) cardsHtml += renderAccountCard("Bellhaven CRM Account", ev.orphan_account);
  if (ev.successor_account) cardsHtml += renderAccountCard("New Operator Account Found", ev.successor_account);

  let step3Content = "";
  if (p.status === "pending") {
    step3Content = `
      <p class="decision-hint">
        Approving sends this update to Meridian CRM right away. Rejecting saves your decision locally and leaves Meridian CRM unchanged.
      </p>
      <label class="field-label" for="decision-note">Note (optional)</label>
      <input id="decision-note" class="decision-input" type="text" placeholder="Add a short reason for your decision (optional)...">
      <div class="decision-buttons">
        <div class="decision-main-btns">
          <button id="approve-btn" class="btn btn-primary" type="button">✓ Approve &amp; Save to CRM</button>
          <button id="reject-btn" class="btn btn-danger" type="button">✕ Reject &amp; Skip</button>
        </div>
        ${idx >= 0 && idx < filtered.length - 1 ? '<button id="skip-next-btn" class="btn-link-subtle" type="button">Skip for now →</button>' : ""}
      </div>
    `;
  } else {
    const applied = p.applied_result || {};
    const resultId = applied.new_account_id || applied.account_id || p.target_account_id;
    const crmUrl = buildCrmAccountLink(resultId);
    step3Content = `
      <div class="audit-panel">
        <strong>Decision Recorded:</strong> ${escapeHtml(p.status.toUpperCase())} on ${escapeHtml(p.decided_at || p.updated_at)}
        ${p.decision_note ? `<div style="margin-top:4px;"><strong>Your Note:</strong> ${escapeHtml(p.decision_note)}</div>` : ""}
        ${resultId ? `<div style="margin-top:4px;"><strong>Meridian CRM Account:</strong> <code>${escapeHtml(resultId)}</code>${crmUrl ? ` · <a class="ext-link" href="${escapeHtml(crmUrl)}" target="_blank" rel="noopener noreferrer">Verify in Meridian CRM ↗</a>` : ""}</div>` : ""}
      </div>
    `;
  }

  detailPanel.innerHTML = `
    <div class="detail-topbar">
      <div>
        <div class="detail-badges">
          <span class="badge ${badgeCls}">${escapeHtml(rv.category_label || p.proposal_type)}</span>
          <span class="badge badge-${escapeHtml(p.status)}">${escapeHtml(p.status)}</span>
          <span class="badge badge-conf">${escapeHtml(rv.confidence_label || p.confidence)}</span>
        </div>
        <h2>#${escapeHtml(p.id)} · ${escapeHtml(rv.display_title || p.title)}</h2>
      </div>
      <div class="nav-pills">
        <button id="prev-btn" class="btn-nav" type="button" ${idx <= 0 ? "disabled" : ""}>← Previous</button>
        <button id="next-btn" class="btn-nav" type="button" ${idx < 0 || idx >= filtered.length - 1 ? "disabled" : ""}>Next →</button>
      </div>
    </div>

    <div class="flow-step">
      <div class="flow-step-head">
        <span class="flow-badge">Step 1</span>
        <h3 class="flow-title">Review the Proposed Change</h3>
      </div>
      <div class="impact-box">
        <strong>What will happen:</strong> ${escapeHtml(rv.plain_impact || p.summary)}
      </div>
      ${billingBanner}
      ${actionStepsHtml}
      ${changesHtml}
    </div>

    <div class="flow-step">
      <div class="flow-step-head">
        <span class="flow-badge">Step 2</span>
        <h3 class="flow-title">Verify the Evidence &amp; Reasoning</h3>
      </div>
      ${renderReasoningSteps(rv.reasoning_steps)}
      ${lookalikesHtml}
      <div class="evidence-grid">${cardsHtml}</div>
    </div>

    <div class="flow-step decision-card">
      <div class="flow-step-head">
        <span class="flow-badge">Step 3</span>
        <h3 class="flow-title">${p.status === "pending" ? "Make Your Decision" : "Decision Summary"}</h3>
      </div>
      ${step3Content}
    </div>
  `;

  document.getElementById("prev-btn").addEventListener("click", () => {
    if (idx > 0) {
      state.selectedId = filtered[idx - 1].id;
      renderQueue();
    }
  });
  document.getElementById("next-btn").addEventListener("click", () => {
    if (idx >= 0 && idx < filtered.length - 1) {
      state.selectedId = filtered[idx + 1].id;
      renderQueue();
    }
  });

  if (p.status === "pending") {
    document.getElementById("approve-btn").addEventListener("click", () => handleDecision(p.id, "approve", filtered));
    document.getElementById("reject-btn").addEventListener("click", () => handleDecision(p.id, "reject", filtered));
    const skipBtn = document.getElementById("skip-next-btn");
    if (skipBtn) {
      skipBtn.addEventListener("click", () => {
        state.selectedId = filtered[idx + 1].id;
        renderQueue();
      });
    }
  }
}

function getFilteredProposals() {
  const q = state.search.trim().toLowerCase();
  return state.proposals.filter((p) => {
    if (!q) return true;
    const rv = p.review_view || {};
    const haystack = [
      rv.display_title,
      rv.category_label,
      p.title,
      p.summary,
      p.target_account_id,
      p.related_account_id,
      JSON.stringify(p.evidence || {}),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(q);
  });
}

function renderQueue() {
  const listEl = document.getElementById("queue-list");
  const filtered = getFilteredProposals();
  document.getElementById("queue-count").textContent = `${filtered.length} item${filtered.length === 1 ? "" : "s"}`;

  if (!filtered.length) {
    listEl.innerHTML = '<div class="empty-state">No items match this filter. Choose another category or clear your search.</div>';
    renderProposalDetail(null, []);
    return;
  }

  if (!filtered.some((p) => p.id === state.selectedId)) {
    state.selectedId = filtered[0].id;
  }

  listEl.innerHTML = filtered
    .map((p) => {
      const rv = p.review_view || {};
      const selectedClass = p.id === state.selectedId ? "selected" : "";
      const badgeCls = TYPE_BADGE_CLASSES[p.proposal_type] || "badge-update";
      return `
        <div class="queue-item ${selectedClass}" data-id="${p.id}">
          <div class="queue-item-top">
            <span class="badge ${badgeCls}">${escapeHtml(rv.category_label || p.proposal_type)}</span>
            <span class="badge badge-${escapeHtml(p.status)}">${escapeHtml(p.status)}</span>
          </div>
          <div class="queue-item-title">#${escapeHtml(p.id)} · ${escapeHtml(rv.display_title || p.title)}</div>
          <div class="queue-item-meta">${escapeHtml(rv.short_action || p.summary)}</div>
        </div>
      `;
    })
    .join("");

  listEl.querySelectorAll(".queue-item").forEach((el) => {
    el.addEventListener("click", () => {
      state.selectedId = Number(el.dataset.id);
      renderQueue();
    });
  });

  const selected = filtered.find((p) => p.id === state.selectedId) || filtered[0];
  renderProposalDetail(selected, filtered);
}

function renderCleanMatches() {
  const listEl = document.getElementById("clean-list");
  const detailEl = document.getElementById("clean-detail-panel");
  const q = state.search.trim().toLowerCase();
  const rows = state.cleanMatches.filter((m) => {
    if (!q) return true;
    return `${m.website_name} ${m.account_name} ${m.account_id}`.toLowerCase().includes(q);
  });

  document.getElementById("clean-count").textContent = `${rows.length} of ${state.cleanMatches.length}`;
  if (!rows.length) {
    listEl.innerHTML = '<div class="empty-state">No clean matches found for this search.</div>';
    detailEl.innerHTML = '<div class="empty-state">No facility selected.</div>';
    return;
  }

  if (!rows.some((r) => r.website_slug === state.selectedCleanSlug)) {
    state.selectedCleanSlug = rows[0].website_slug;
  }

  listEl.innerHTML = rows
    .map((m) => {
      const selectedClass = m.website_slug === state.selectedCleanSlug ? "selected" : "";
      return `
        <div class="queue-item ${selectedClass}" data-slug="${escapeHtml(m.website_slug)}">
          <div class="queue-item-top">
            <span class="badge badge-reparent">Clean Match</span>
            <span class="badge badge-applied">Verified</span>
          </div>
          <div class="queue-item-title">${escapeHtml(m.website_name)}</div>
          <div class="queue-item-meta">CRM: ${escapeHtml(m.account_name)}</div>
        </div>
      `;
    })
    .join("");

  listEl.querySelectorAll(".queue-item").forEach((el) => {
    el.addEventListener("click", () => {
      state.selectedCleanSlug = el.dataset.slug;
      renderCleanMatches();
    });
  });

  const selected = rows.find((r) => r.website_slug === state.selectedCleanSlug) || rows[0];
  const rv = selected.review_view || {};
  const crmUrl = buildCrmAccountLink(selected.account_id);
  detailEl.innerHTML = `
    <div class="detail-topbar">
      <div>
        <div class="detail-badges">
          <span class="badge badge-reparent">${escapeHtml(rv.status_label || "Verified Clean Match")}</span>
        </div>
        <h2>${escapeHtml(selected.website_name)}</h2>
      </div>
      ${crmUrl ? `<a class="btn btn-primary" href="${escapeHtml(crmUrl)}" target="_blank" rel="noopener noreferrer">Open in Meridian CRM ↗</a>` : ""}
    </div>
    <div class="impact-box">
      <strong>No CRM changes needed:</strong> Website listing matches active CRM record <strong>${escapeHtml(selected.account_name)}</strong>.
    </div>
    <div class="flow-step">
      <div class="flow-step-head">
        <span class="flow-badge">Audit</span>
        <h3 class="flow-title">Why This Facility Matched Cleanly</h3>
      </div>
      ${renderReasoningSteps(rv.reasoning_steps || [])}
    </div>
  `;
}

function renderAuditTrail() {
  const decisionsEl = document.getElementById("audit-decisions-list");
  const runsEl = document.getElementById("audit-runs-list");
  const decisions = state.auditLog.decisions || [];
  const runs = state.auditLog.runs || [];

  document.getElementById("audit-decisions-count").textContent = `${decisions.length} recorded`;
  document.getElementById("audit-runs-count").textContent = `${runs.length} run${runs.length === 1 ? "" : "s"}`;

  if (!decisions.length) {
    decisionsEl.innerHTML =
      '<div class="empty-state">No approvals or rejections recorded yet. Decisions appear here automatically as you review items.</div>';
  } else {
    decisionsEl.innerHTML = decisions
      .map((d) => {
        const rv = d.review_view || {};
        const applied = d.applied_result || {};
        const resultId = applied.new_account_id || applied.account_id || d.target_account_id;
        const crmUrl = buildCrmAccountLink(resultId);
        return `
          <div class="audit-row">
            <div class="queue-item-top">
              <span class="badge badge-${escapeHtml(d.status)}">${escapeHtml(d.status)}</span>
              <span class="run-meta">${escapeHtml(d.decided_at || d.updated_at)}</span>
            </div>
            <div><strong>#${escapeHtml(d.id)} · ${escapeHtml(rv.display_title || d.title)}</strong></div>
            ${d.decision_note ? `<div style="color:var(--muted);margin-top:2px;">Note: ${escapeHtml(d.decision_note)}</div>` : ""}
            ${resultId ? `<div style="margin-top:3px;">CRM ID: <code>${escapeHtml(resultId)}</code>${crmUrl ? ` · <a class="ext-link" href="${escapeHtml(crmUrl)}" target="_blank" rel="noopener noreferrer">Open ↗</a>` : ""}</div>` : ""}
          </div>
        `;
      })
      .join("");
  }

  runsEl.innerHTML = runs.length
    ? runs
        .map(
          (r) => `
        <div class="audit-row">
          <div class="queue-item-top">
            <strong>Sync Run #${escapeHtml(r.run_id)}</strong>
            <span class="run-meta">${escapeHtml(r.started_at)}</span>
          </div>
          <div style="color:var(--muted);">
            Website: ${escapeHtml(r.website_count)} · CRM Accounts: ${escapeHtml(r.crm_accounts_count)} · Clean Matches: ${escapeHtml(r.clean_matches_count)}
          </div>
          <div style="margin-top:3px;">
            New: <strong>${escapeHtml(r.proposals_created)}</strong> ·
            Pending: ${escapeHtml(r.proposals_already_pending)} ·
            Decided (skipped): ${escapeHtml(r.proposals_skipped_decided)}
          </div>
        </div>`
        )
        .join("")
    : '<div class="empty-state">No sync runs logged yet.</div>';
}

async function handleDecision(proposalId, action, currentFiltered) {
  const noteEl = document.getElementById("decision-note");
  const decisionNote = noteEl ? noteEl.value : "";
  const approveBtn = document.getElementById("approve-btn");
  const rejectBtn = document.getElementById("reject-btn");
  if (approveBtn) approveBtn.disabled = true;
  if (rejectBtn) rejectBtn.disabled = true;
  showError("");

  const currentIdx = currentFiltered.findIndex((item) => item.id === proposalId);
  const nextItem =
    currentIdx >= 0 && currentIdx + 1 < currentFiltered.length
      ? currentFiltered[currentIdx + 1]
      : currentIdx > 0
      ? currentFiltered[currentIdx - 1]
      : null;

  try {
    const res = await apiFetch(`/api/proposals/${proposalId}/${action}`, {
      method: "POST",
      body: JSON.stringify({ decision_note: decisionNote }),
    });
    const updated = res.proposal;
    if (action === "approve") {
      const rv = updated.review_view || {};
      const applied = updated.applied_result || {};
      const resultId = applied.new_account_id || applied.account_id || updated.target_account_id;
      const movedCount = (applied.reassigned_contacts || []).length;
      const movedSuffix = movedCount ? ` · ${movedCount} active contact reassigned` : "";
      const crmUrl = buildCrmAccountLink(resultId);
      showSuccessBanner(
        `✓ Saved to Meridian CRM: ${rv.display_title || updated.title} (Account ID: ${resultId}${movedSuffix})`,
        crmUrl
      );
      showToast(`Saved #${proposalId} to Meridian CRM.`);
    } else {
      showSuccessBanner("", "");
      showToast(`Skipped #${proposalId} — Meridian CRM unchanged.`);
    }
    state.selectedId = nextItem ? nextItem.id : null;
    await refreshAll();
  } catch (err) {
    showError(err.message);
    if (approveBtn) approveBtn.disabled = false;
    if (rejectBtn) rejectBtn.disabled = false;
  }
}

function syncActiveTabUi() {
  document.querySelectorAll(".kpi-card").forEach((card) => {
    card.classList.toggle("active", card.dataset.kpiTab === state.activeTab);
  });
  const meta = VIEW_META[state.activeTab] || VIEW_META.pending;
  document.getElementById("view-heading").textContent = meta.heading;
  document.getElementById("view-subheading").textContent = meta.subheading;

  const searchWrap = document.querySelector(".search-wrap");
  searchWrap.classList.toggle("hidden", state.activeTab === "audit");
}

async function switchTab(tabName) {
  state.activeTab = tabName;
  state.typeFilter = "all";
  closeCategoryMenu();
  syncActiveTabUi();
  await refreshAll();
}

async function refreshAll() {
  const [overview, auditLog] = await Promise.all([
    apiFetch("/api/overview"),
    apiFetch("/api/audit-log"),
  ]);

  const counts = overview.counts;
  document.getElementById("kpi-pending").textContent = counts.pending;
  document.getElementById("kpi-applied").textContent = counts.applied;
  document.getElementById("kpi-rejected").textContent = counts.rejected;
  document.getElementById("kpi-clean").textContent = counts.clean_matches;

  const decidedCount = counts.applied + counts.rejected;
  const totalCount = counts.total;
  const pct = totalCount > 0 ? Math.round((decidedCount / totalCount) * 100) : 0;
  document.getElementById("kpi-activity").textContent = decidedCount + (auditLog.runs || []).length;
  document.getElementById("progress-label").textContent =
    `Review Progress: ${decidedCount} of ${totalCount} items decided (${pct}%)`;
  document.getElementById("progress-fill").style.width = `${pct}%`;

  state.crmBrowserBaseUrl = overview.crm_browser_base_url || "";
  const crmLink = document.getElementById("crm-link");
  if (state.crmBrowserBaseUrl) {
    crmLink.href = state.crmBrowserBaseUrl;
    crmLink.classList.remove("hidden");
  }

  const runInfo = document.getElementById("latest-run-info");
  if (overview.latest_run) {
    runInfo.textContent = `Last Sync #${overview.latest_run.run_id} · ${overview.latest_run.started_at}`;
  }

  document.getElementById("split-view").classList.add("hidden");
  document.getElementById("clean-view").classList.add("hidden");
  document.getElementById("audit-view").classList.add("hidden");

  if (state.activeTab === "clean") {
    document.getElementById("clean-view").classList.remove("hidden");
    renderCategoryDropdown();
    const data = await apiFetch("/api/clean-matches");
    state.cleanMatches = data.clean_matches || [];
    renderCleanMatches();
  } else if (state.activeTab === "audit") {
    document.getElementById("audit-view").classList.remove("hidden");
    renderCategoryDropdown();
    state.auditLog = auditLog;
    renderAuditTrail();
  } else {
    document.getElementById("split-view").classList.remove("hidden");
    const allInTab = await apiFetch(`/api/proposals?status=${encodeURIComponent(state.activeTab)}`);
    state.allStatusProposals = allInTab.proposals || [];
    state.proposals =
      state.typeFilter === "all"
        ? state.allStatusProposals
        : state.allStatusProposals.filter((p) => p.proposal_type === state.typeFilter);
    renderCategoryDropdown();
    renderQueue();
  }
}

function init() {
  document.querySelectorAll(".kpi-card").forEach((card) => {
    card.addEventListener("click", () => switchTab(card.dataset.kpiTab));
  });

  document.getElementById("guide-btn").addEventListener("click", () => {
    document.getElementById("guide-drawer").classList.toggle("hidden");
  });
  document.getElementById("guide-close").addEventListener("click", () => {
    document.getElementById("guide-drawer").classList.add("hidden");
  });
  document.getElementById("success-close").addEventListener("click", () => {
    showSuccessBanner("", "");
  });

  const dropdown = document.getElementById("category-dropdown");
  const trigger = document.getElementById("category-trigger");
  const menu = document.getElementById("category-menu");

  trigger.addEventListener("click", (e) => {
    e.stopPropagation();
    const isOpen = dropdown.classList.toggle("open");
    menu.classList.toggle("hidden", !isOpen);
    trigger.setAttribute("aria-expanded", String(isOpen));
  });

  document.addEventListener("click", (e) => {
    if (!dropdown.contains(e.target)) {
      closeCategoryMenu();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeCategoryMenu();
  });

  document.getElementById("search-input").addEventListener("input", () => {
    state.search = document.getElementById("search-input").value;
    if (state.activeTab === "clean") renderCleanMatches();
    else if (state.activeTab !== "audit") renderQueue();
  });

  document.getElementById("sync-btn").addEventListener("click", async () => {
    const btn = document.getElementById("sync-btn");
    btn.disabled = true;
    btn.textContent = "Syncing...";
    showError("");
    try {
      const res = await apiFetch("/api/sync", { method: "POST" });
      const run = res.run || {};
      showToast(
        `Sync #${run.run_id} finished: ${run.proposals_created} new, ${run.proposals_already_pending} pending, ${run.proposals_skipped_decided} skipped.`
      );
      await refreshAll();
    } catch (err) {
      showError(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Refresh / Run Sync";
    }
  });

  syncActiveTabUi();
  refreshAll().catch((err) => showError(err.message));
}

document.addEventListener("DOMContentLoaded", init);
