import {
  RISK_META,
  announce,
  byId,
  el,
  facilityLabel,
  fetchJson,
  isColdChain,
  makeColdChainBadge,
  makeRiskBadge,
  medicineLabel,
  state,
} from "./api.js";
import { openInsightDrawer } from "./drawer.js";

/**
 * Populate top-bar metadata badges and KPI summary cards.
 * @param {object} summary - DashboardSummary payload from the API.
 */
export function renderHeader(summary) {
  byId("sim-date-badge").textContent = `Simulation Date: ${summary.as_of}`;
  byId("version-badge").textContent = `Version: v${summary.data_version}`;
  byId("kpi-at-risk").textContent = String(summary.items_at_risk);
  byId("kpi-at-risk-sub").textContent =
    `${summary.critical_items} critical, ${summary.high_items} high`;
  byId("kpi-addressable").textContent = String(summary.stockouts_addressable);
  byId("kpi-wastage-units").textContent = `${summary.wastage_avoided_units} units`;
  byId("kpi-wastage-value").textContent =
    `Value protected: ${summary.wastage_avoided_value.toFixed(2)}`;
  byId("kpi-open-proposals").textContent = String(summary.open_proposals);
}

function appendFacilityOptions(selectEl) {
  for (const fac of state.facilities) {
    const opt = el("option", "", `${fac.id} — ${fac.name}`);
    opt.value = fac.id;
    selectEl.appendChild(opt);
  }
}

/**
 * Synchronize facility and medicine selector dropdowns while preserving selections.
 */
export function populateSelectors() {
  const spikeFac = byId("spike-facility");
  const filterFac = byId("filter-facility");
  const spikeMed = byId("spike-medicine");
  const prev = { spikeFac: spikeFac.value || "FAC-A", filterFac: filterFac.value || "", spikeMed: spikeMed.value || "MED-X" };
  spikeFac.replaceChildren();
  filterFac.replaceChildren(el("option", "", "All facilities"));
  filterFac.firstChild.value = "";
  appendFacilityOptions(spikeFac);
  appendFacilityOptions(filterFac);
  spikeMed.replaceChildren();
  for (const med of state.medicines) {
    const opt = el("option", "", `${med.id} — ${med.name}`);
    opt.value = med.id;
    spikeMed.appendChild(opt);
  }
  spikeFac.value = prev.spikeFac;
  filterFac.value = prev.filterFac;
  spikeMed.value = prev.spikeMed;
}

function buildHeatmapHeader() {
  const headerRow = el("tr");
  const corner = el("th", "row-head", "Facility \\ Medicine");
  corner.scope = "col";
  headerRow.appendChild(corner);
  for (const med of state.medicines) {
    const th = el("th", "", med.id.replace("MED-", ""));
    th.scope = "col";
    th.title = med.name;
    headerRow.appendChild(th);
  }
  return headerRow;
}

function buildHeatmapCell(fac, med, fc) {
  const td = el("td");
  if (!fc) {
    td.textContent = "--";
    return td;
  }
  const meta = RISK_META[fc.risk] || { icon: "?", label: fc.risk };
  const daysText = fc.days_to_stockout === null ? "No demand" : `${fc.days_to_stockout.toFixed(1)}d`;
  const btn = el("button", `heat-cell-btn risk-${fc.risk}`);
  btn.type = "button";
  btn.setAttribute("aria-label", `${fac.name}, ${med.name}, risk ${fc.risk}, ${daysText} to stockout`);
  btn.appendChild(el("span", "", `${meta.icon} ${meta.label}`));
  btn.appendChild(el("span", "", daysText));
  btn.addEventListener("click", () => openInsightDrawer(fac.id, med.id, btn));
  td.appendChild(btn);
  return td;
}

/**
 * Render the interactive facility-by-medicine stockout risk heatmap matrix.
 */
export function renderHeatmap() {
  const head = byId("heatmap-head");
  const body = byId("heatmap-body");
  head.replaceChildren(buildHeatmapHeader());
  body.replaceChildren();
  const fcMap = new Map(state.forecasts.map((i) => [`${i.facility_id}|${i.medicine_id}`, i]));
  for (const fac of state.facilities) {
    const tr = el("tr");
    const rowTh = el("th", "row-head", `${fac.id} · ${fac.name}`);
    rowTh.scope = "row";
    tr.appendChild(rowTh);
    for (const med of state.medicines) {
      tr.appendChild(buildHeatmapCell(fac, med, fcMap.get(`${fac.id}|${med.id}`)));
    }
    body.appendChild(tr);
  }
}

function appendEmptyRow(tbody, colSpan, message) {
  const tr = el("tr");
  const td = el("td", "", message);
  td.colSpan = colSpan;
  tr.appendChild(td);
  tbody.appendChild(tr);
}

function buildProposalActionGroup(prop, onDecisionDone) {
  const group = el("div", "btn-group");
  const explainBtn = el("button", "btn btn-ghost btn-sm", "Explain");
  explainBtn.type = "button";
  explainBtn.addEventListener("click", () => openInsightDrawer(prop.receiver_facility_id, prop.medicine_id, explainBtn));
  group.appendChild(explainBtn);
  if (prop.status === "PENDING_APPROVAL") {
    const approveBtn = el("button", "btn btn-approve btn-sm", "Approve");
    approveBtn.type = "button";
    approveBtn.addEventListener("click", () => handleDecision(prop.id, "approve", onDecisionDone));
    const rejectBtn = el("button", "btn btn-reject btn-sm", "Reject");
    rejectBtn.type = "button";
    rejectBtn.addEventListener("click", () => handleDecision(prop.id, "reject", onDecisionDone));
    group.appendChild(approveBtn);
    group.appendChild(rejectBtn);
  }
  return group;
}

function appendMedicineCell(tr, medicineId, labelText) {
  const td = el("td", "", labelText);
  if (isColdChain(medicineId)) {
    td.appendChild(makeColdChainBadge());
  }
  tr.appendChild(td);
}

function buildProposalRow(prop, onDecisionDone) {
  const tr = el("tr");
  tr.appendChild(el("td", "", prop.id));
  appendMedicineCell(tr, prop.medicine_id, `${prop.medicine_id} · ${medicineLabel(prop.medicine_id)}`);
  tr.appendChild(el("td", "", `${prop.donor_facility_id} -> ${prop.receiver_facility_id} (${prop.distance_km.toFixed(1)} km)`));
  tr.appendChild(el("td", "", `${prop.quantity} units (${prop.batch_number})`));
  tr.appendChild(el("td", "", `Arr ${prop.arrival_date} / Exp ${prop.expiry_date}`));
  tr.appendChild(el("td", "", `${prop.score.toFixed(1)} / 100`));
  const statusMap = { APPROVED: "risk-LOW", REJECTED: "risk-CRITICAL" };
  const statusTd = el("td");
  statusTd.appendChild(el("span", `risk-badge ${statusMap[prop.status] || "risk-MEDIUM"}`, prop.status));
  tr.appendChild(statusTd);
  const actionTd = el("td");
  actionTd.appendChild(buildProposalActionGroup(prop, onDecisionDone));
  tr.appendChild(actionTd);
  return tr;
}

/**
 * Render the redistribution proposals table filtered by current status dropdown.
 * @param {() => Promise<void>} onDecisionDone - Callback to refresh UI after approve/reject.
 */
export function renderProposals(onDecisionDone) {
  const tbody = byId("proposals-body");
  tbody.replaceChildren();
  const statusFilter = byId("proposal-status-filter").value;
  const items =
    statusFilter === "ALL"
      ? state.proposals
      : state.proposals.filter((p) => p.status === statusFilter);
  if (items.length === 0) {
    appendEmptyRow(tbody, 8, "No transfer proposals match the selected status filter.");
    return;
  }
  for (const prop of items) {
    tbody.appendChild(buildProposalRow(prop, onDecisionDone));
  }
}

async function handleDecision(proposalId, action, onDecisionDone) {
  const reviewer = byId("reviewer-input").value.trim();
  const reason = byId("reason-input").value.trim();
  if (!reviewer || reason.length < 3) {
    announce("Please provide a valid reviewer name and reason of at least 3 characters.");
    return;
  }
  try {
    const result = await fetchJson(`/api/v1/transfers/${proposalId}/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reviewer, reason }),
    });
    announce(`Proposal ${result.id} marked ${result.status} by ${reviewer}.`);
    await onDecisionDone();
  } catch (err) {
    announce(`Action failed: ${err.message}`);
  }
}

function getSortedForecasts() {
  const riskFilter = byId("filter-risk").value;
  const facFilter = byId("filter-facility").value;
  const sortMode = byId("sort-forecast").value;
  const filtered = state.forecasts.filter(
    (i) => (!riskFilter || i.risk === riskFilter) && (!facFilter || i.facility_id === facFilter)
  );
  return filtered.sort((a, b) => {
    if (sortMode === "demand_desc") {
      return b.average_daily_demand - a.average_daily_demand;
    }
    if (sortMode === "stock_asc") {
      return a.usable_stock - b.usable_stock;
    }
    const da = a.days_to_stockout === null ? Infinity : a.days_to_stockout;
    const db = b.days_to_stockout === null ? Infinity : b.days_to_stockout;
    return da - db;
  });
}

function buildForecastRow(item) {
  const tr = el("tr");
  tr.appendChild(el("td", "", facilityLabel(item.facility_id)));
  appendMedicineCell(tr, item.medicine_id, medicineLabel(item.medicine_id));
  tr.appendChild(el("td", "", String(item.usable_stock)));
  tr.appendChild(el("td", "", item.average_daily_demand.toFixed(2)));
  tr.appendChild(el("td", "", item.days_to_stockout === null ? "N/A" : `${item.days_to_stockout.toFixed(1)} d`));
  tr.appendChild(el("td", "", item.stockout_date || "--"));
  const riskTd = el("td");
  riskTd.appendChild(makeRiskBadge(item.risk));
  tr.appendChild(riskTd);
  tr.appendChild(el("td", "", `${Math.round(item.confidence * 100)}%`));
  const btnTd = el("td");
  const btn = el("button", "btn btn-ghost btn-sm", "Inspect");
  btn.type = "button";
  btn.addEventListener("click", () => openInsightDrawer(item.facility_id, item.medicine_id, btn));
  btnTd.appendChild(btn);
  tr.appendChild(btnTd);
  return tr;
}

/**
 * Render the filtered, sorted forecast table with Show-More pagination.
 */
export function renderForecastTable() {
  const tbody = byId("at-risk-body");
  tbody.replaceChildren();
  const items = getSortedForecasts();
  const visible = items.slice(0, state.forecastLimit);
  updateShowMore("forecast", visible.length, items.length);
  if (visible.length === 0) {
    appendEmptyRow(tbody, 9, "No forecast items match the current filters.");
    return;
  }
  for (const item of visible) {
    tbody.appendChild(buildForecastRow(item));
  }
}

/**
 * Render batches flagged with FEFO at-risk quantity or non-MONITOR action.
 */
export function renderExpiryTable() {
  const tbody = byId("expiry-body");
  tbody.replaceChildren();
  const flagged = state.expiry.filter((item) => item.at_risk_quantity > 0 || item.action !== "MONITOR");
  const visible = flagged.slice(0, state.expiryLimit);
  updateShowMore("expiry", visible.length, flagged.length);
  if (visible.length === 0) {
    appendEmptyRow(tbody, 6, "No batches flagged for near-expiry action.");
    return;
  }
  for (const item of visible) {
    tbody.appendChild(buildExpiryRow(item));
  }
}

function buildExpiryRow(item) {
  const tr = el("tr");
  tr.appendChild(el("td", "", item.facility_id));
  appendMedicineCell(tr, item.medicine_id, `${item.medicine_id} · ${item.batch_number}`);
  tr.appendChild(el("td", "", String(item.quantity)));
  tr.appendChild(el("td", "", `${item.expiry_date} (${item.days_to_expiry}d)`));
  tr.appendChild(el("td", "", String(item.at_risk_quantity)));
  const actionTd = el("td");
  actionTd.appendChild(el("span", `risk-badge ${item.at_risk_quantity > 0 ? "risk-HIGH" : "risk-MEDIUM"}`, item.action));
  tr.appendChild(actionTd);
  return tr;
}

/**
 * Render the transfer-aware procurement recommendations table.
 */
export function renderProcurementTable() {
  const tbody = byId("procurement-body");
  tbody.replaceChildren();
  const visible = state.procurement.slice(0, state.procurementLimit);
  updateShowMore("procurement", visible.length, state.procurement.length);
  if (visible.length === 0) {
    appendEmptyRow(tbody, 6, "All items are currently above reorder point.");
    return;
  }
  for (const rec of visible) {
    tbody.appendChild(buildProcurementRow(rec));
  }
}

function buildProcurementRow(rec) {
  const tr = el("tr");
  tr.appendChild(el("td", "", rec.facility_id));
  appendMedicineCell(tr, rec.medicine_id, `${rec.medicine_id} · ${medicineLabel(rec.medicine_id)}`);
  tr.appendChild(el("td", "", `${rec.net_position.toFixed(0)} / ${rec.reorder_point.toFixed(0)}`));
  tr.appendChild(el("td", "", String(rec.order_quantity)));
  tr.appendChild(el("td", "", rec.order_by));
  const urgMap = { IMMEDIATE: "risk-CRITICAL", SOON: "risk-HIGH" };
  const urgTd = el("td");
  urgTd.appendChild(el("span", `risk-badge ${urgMap[rec.urgency] || "risk-LOW"}`, rec.urgency));
  tr.appendChild(urgTd);
  return tr;
}

function updateShowMore(prefix, shown, total) {
  const countEl = byId(`${prefix}-count`);
  const btnEl = byId(`${prefix}-more`);
  if (countEl) {
    countEl.textContent = `Showing ${shown} of ${total} rows`;
  }
  if (btnEl) {
    btnEl.hidden = shown >= total;
  }
}
