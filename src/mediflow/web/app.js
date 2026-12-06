"use strict";

const RISK_META = {
  CRITICAL: { icon: "!", label: "CRITICAL" },
  HIGH: { icon: "^", label: "HIGH" },
  MEDIUM: { icon: "~", label: "MEDIUM" },
  LOW: { icon: "=", label: "LOW" },
};

const state = {
  facilities: [],
  medicines: [],
  forecasts: [],
  expiry: [],
  proposals: [],
  procurement: [],
  summary: null,
  lastFocusedElement: null,
};

function byId(id) {
  return document.getElementById(id);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== undefined && text !== null) {
    node.textContent = String(text);
  }
  return node;
}

function announce(message) {
  const live = byId("live-announcer");
  if (live) {
    live.textContent = "";
    window.setTimeout(() => {
      live.textContent = message;
    }, 20);
  }
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  const body = await response.json();
  if (!response.ok) {
    const msg = body?.error?.message || `Request failed (${response.status})`;
    throw new Error(msg);
  }
  return body;
}

function facilityLabel(id) {
  const found = state.facilities.find((f) => f.id === id);
  return found ? `${id} (${found.name})` : id;
}

function medicineLabel(id) {
  const found = state.medicines.find((m) => m.id === id);
  return found ? found.name : id;
}

function makeRiskBadge(risk) {
  const meta = RISK_META[risk] || { icon: "?", label: risk };
  return el("span", `risk-badge risk-${risk}`, `${meta.icon} ${meta.label}`);
}

async function refreshAll() {
  const [summary, facRes, medRes, fcRes, expRes, propRes, procRes] = await Promise.all([
    fetchJson("/api/v1/dashboard/summary"),
    fetchJson("/api/v1/facilities?limit=500"),
    fetchJson("/api/v1/medicines?limit=500"),
    fetchJson("/api/v1/forecast?limit=500"),
    fetchJson("/api/v1/expiry-risk?limit=500"),
    fetchJson("/api/v1/transfers/proposals?limit=500"),
    fetchJson("/api/v1/procurement/recommendations?limit=500"),
  ]);

  state.summary = summary;
  state.facilities = facRes.items;
  state.medicines = medRes.items;
  state.forecasts = fcRes.items;
  state.expiry = expRes.items;
  state.proposals = propRes.items;
  state.procurement = procRes.items;

  renderHeader(summary);
  populateSelectors();
  renderHeatmap();
  renderProposals();
  renderForecastTable();
  renderExpiryTable();
  renderProcurementTable();
}

function renderHeader(summary) {
  byId("sim-date-badge").textContent = `Simulation Date: ${summary.as_of}`;
  byId("version-badge").textContent = `Version: v${summary.data_version}`;
  byId("kpi-at-risk").textContent = String(summary.items_at_risk);
  byId("kpi-at-risk-sub").textContent =
    `${summary.critical_items} critical, ${summary.high_items} high`;
  byId("kpi-prevented").textContent = String(summary.stockouts_prevented);
  byId("kpi-wastage-units").textContent = `${summary.wastage_avoided_units} units`;
  byId("kpi-wastage-value").textContent =
    `Value protected: ${summary.wastage_avoided_value.toFixed(2)}`;
  byId("kpi-open-proposals").textContent = String(summary.open_proposals);
}

function populateSelectors() {
  const spikeFac = byId("spike-facility");
  const filterFac = byId("filter-facility");
  const spikeMed = byId("spike-medicine");

  const prevSpikeFac = spikeFac.value || "FAC-A";
  const prevFilterFac = filterFac.value || "";
  const prevSpikeMed = spikeMed.value || "MED-X";

  spikeFac.replaceChildren();
  filterFac.replaceChildren(el("option", "", "All facilities"));
  filterFac.firstChild.value = "";

  for (const fac of state.facilities) {
    const opt1 = el("option", "", `${fac.id} — ${fac.name}`);
    opt1.value = fac.id;
    spikeFac.appendChild(opt1);

    const opt2 = el("option", "", `${fac.id} — ${fac.name}`);
    opt2.value = fac.id;
    filterFac.appendChild(opt2);
  }
  spikeFac.value = prevSpikeFac;
  filterFac.value = prevFilterFac;

  spikeMed.replaceChildren();
  for (const med of state.medicines) {
    const opt = el("option", "", `${med.id} — ${med.name}`);
    opt.value = med.id;
    spikeMed.appendChild(opt);
  }
  spikeMed.value = prevSpikeMed;
}

function renderHeatmap() {
  const head = byId("heatmap-head");
  const body = byId("heatmap-body");
  head.replaceChildren();
  body.replaceChildren();

  const fcMap = new Map();
  for (const item of state.forecasts) {
    fcMap.set(`${item.facility_id}|${item.medicine_id}`, item);
  }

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
  head.appendChild(headerRow);

  for (const fac of state.facilities) {
    const tr = el("tr");
    const rowTh = el("th", "row-head", `${fac.id} · ${fac.name}`);
    rowTh.scope = "row";
    tr.appendChild(rowTh);

    for (const med of state.medicines) {
      const td = el("td");
      const fc = fcMap.get(`${fac.id}|${med.id}`);
      if (!fc) {
        td.textContent = "--";
        tr.appendChild(td);
        continue;
      }
      const meta = RISK_META[fc.risk] || { icon: "?", label: fc.risk };
      const daysText =
        fc.days_to_stockout === null ? "No demand" : `${fc.days_to_stockout.toFixed(1)}d`;
      const btn = el("button", `heat-cell-btn risk-${fc.risk}`);
      btn.type = "button";
      btn.setAttribute(
        "aria-label",
        `${fac.name}, ${med.name}, risk ${fc.risk}, ${daysText} to stockout`
      );
      btn.appendChild(el("span", "", `${meta.icon} ${meta.label}`));
      btn.appendChild(el("span", "", daysText));
      btn.addEventListener("click", () => openInsightDrawer(fac.id, med.id, btn));
      td.appendChild(btn);
      tr.appendChild(td);
    }
    body.appendChild(tr);
  }
}

function renderProposals() {
  const tbody = byId("proposals-body");
  tbody.replaceChildren();
  const statusFilter = byId("proposal-status-filter").value;
  const items =
    statusFilter === "ALL"
      ? state.proposals
      : state.proposals.filter((p) => p.status === statusFilter);

  if (items.length === 0) {
    const tr = el("tr");
    const td = el("td", "", "No transfer proposals match the selected status filter.");
    td.colSpan = 8;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const prop of items) {
    const tr = el("tr");
    tr.appendChild(el("td", "", prop.id));
    tr.appendChild(el("td", "", `${prop.medicine_id} · ${medicineLabel(prop.medicine_id)}`));
    tr.appendChild(el("td", "", `${prop.donor_facility_id} -> ${prop.receiver_facility_id} (${prop.distance_km.toFixed(1)} km)`));
    tr.appendChild(el("td", "", `${prop.quantity} units (${prop.batch_number})`));
    tr.appendChild(el("td", "", `Arr ${prop.arrival_date} / Exp ${prop.expiry_date}`));
    tr.appendChild(el("td", "", `${prop.score.toFixed(1)} / 100`));

    const statusTd = el("td");
    const statusClass =
      prop.status === "APPROVED"
        ? "risk-LOW"
        : prop.status === "REJECTED"
          ? "risk-CRITICAL"
          : "risk-MEDIUM";
    statusTd.appendChild(el("span", `risk-badge ${statusClass}`, prop.status));
    tr.appendChild(statusTd);

    const actionTd = el("td");
    const group = el("div", "btn-group");
    const explainBtn = el("button", "btn btn-ghost btn-sm", "Explain");
    explainBtn.type = "button";
    explainBtn.addEventListener("click", () =>
      openInsightDrawer(prop.receiver_facility_id, prop.medicine_id, explainBtn)
    );
    group.appendChild(explainBtn);

    if (prop.status === "PENDING_APPROVAL") {
      const approveBtn = el("button", "btn btn-approve btn-sm", "Approve");
      approveBtn.type = "button";
      approveBtn.addEventListener("click", () => handleProposalDecision(prop.id, "approve"));

      const rejectBtn = el("button", "btn btn-reject btn-sm", "Reject");
      rejectBtn.type = "button";
      rejectBtn.addEventListener("click", () => handleProposalDecision(prop.id, "reject"));

      group.appendChild(approveBtn);
      group.appendChild(rejectBtn);
    }
    actionTd.appendChild(group);
    tr.appendChild(actionTd);
    tbody.appendChild(tr);
  }
}

async function handleProposalDecision(proposalId, action) {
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
    await refreshAll();
  } catch (err) {
    announce(`Action failed: ${err.message}`);
  }
}

function renderForecastTable() {
  const tbody = byId("at-risk-body");
  tbody.replaceChildren();
  const riskFilter = byId("filter-risk").value;
  const facFilter = byId("filter-facility").value;
  const sortMode = byId("sort-forecast").value;

  let items = state.forecasts.slice();
  if (riskFilter) {
    items = items.filter((i) => i.risk === riskFilter);
  }
  if (facFilter) {
    items = items.filter((i) => i.facility_id === facFilter);
  }

  items.sort((a, b) => {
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

  const visible = items.slice(0, 40);
  if (visible.length === 0) {
    const tr = el("tr");
    const td = el("td", "", "No forecast items match the current filters.");
    td.colSpan = 9;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const item of visible) {
    const tr = el("tr");
    tr.appendChild(el("td", "", facilityLabel(item.facility_id)));
    tr.appendChild(el("td", "", medicineLabel(item.medicine_id)));
    tr.appendChild(el("td", "", String(item.usable_stock)));
    tr.appendChild(el("td", "", item.average_daily_demand.toFixed(2)));
    tr.appendChild(
      el("td", "", item.days_to_stockout === null ? "N/A" : `${item.days_to_stockout.toFixed(1)} d`)
    );
    tr.appendChild(el("td", "", item.stockout_date || "--"));

    const riskTd = el("td");
    riskTd.appendChild(makeRiskBadge(item.risk));
    tr.appendChild(riskTd);

    tr.appendChild(el("td", "", `${Math.round(item.confidence * 100)}%`));

    const btnTd = el("td");
    const btn = el("button", "btn btn-ghost btn-sm", "Inspect");
    btn.type = "button";
    btn.addEventListener("click", () =>
      openInsightDrawer(item.facility_id, item.medicine_id, btn)
    );
    btnTd.appendChild(btn);
    tr.appendChild(btnTd);
    tbody.appendChild(tr);
  }
}

function renderExpiryTable() {
  const tbody = byId("expiry-body");
  tbody.replaceChildren();
  const flagged = state.expiry.filter(
    (item) => item.at_risk_quantity > 0 || item.action !== "MONITOR"
  );
  const visible = flagged.slice(0, 15);
  if (visible.length === 0) {
    const tr = el("tr");
    const td = el("td", "", "No batches flagged for near-expiry action.");
    td.colSpan = 6;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  for (const item of visible) {
    const tr = el("tr");
    tr.appendChild(el("td", "", item.facility_id));
    tr.appendChild(el("td", "", `${item.medicine_id} · ${item.batch_number}`));
    tr.appendChild(el("td", "", String(item.quantity)));
    tr.appendChild(el("td", "", `${item.expiry_date} (${item.days_to_expiry}d)`));
    tr.appendChild(el("td", "", String(item.at_risk_quantity)));
    const actionClass = item.at_risk_quantity > 0 ? "risk-HIGH" : "risk-MEDIUM";
    const actionTd = el("td");
    actionTd.appendChild(el("span", `risk-badge ${actionClass}`, item.action));
    tr.appendChild(actionTd);
    tbody.appendChild(tr);
  }
}

function renderProcurementTable() {
  const tbody = byId("procurement-body");
  tbody.replaceChildren();
  const visible = state.procurement.slice(0, 15);
  if (visible.length === 0) {
    const tr = el("tr");
    const td = el("td", "", "All items are currently above reorder point.");
    td.colSpan = 6;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  for (const rec of visible) {
    const tr = el("tr");
    tr.appendChild(el("td", "", rec.facility_id));
    tr.appendChild(el("td", "", `${rec.medicine_id} · ${medicineLabel(rec.medicine_id)}`));
    tr.appendChild(el("td", "", `${rec.net_position.toFixed(0)} / ${rec.reorder_point.toFixed(0)}`));
    tr.appendChild(el("td", "", String(rec.order_quantity)));
    tr.appendChild(el("td", "", rec.order_by));
    const urgClass =
      rec.urgency === "IMMEDIATE"
        ? "risk-CRITICAL"
        : rec.urgency === "SOON"
          ? "risk-HIGH"
          : "risk-LOW";
    const urgTd = el("td");
    urgTd.appendChild(el("span", `risk-badge ${urgClass}`, rec.urgency));
    tr.appendChild(urgTd);
    tbody.appendChild(tr);
  }
}

async function openInsightDrawer(facilityId, medicineId, triggerEl) {
  state.lastFocusedElement = triggerEl || document.activeElement;
  try {
    const insight = await fetchJson(`/api/v1/insights/${facilityId}/${medicineId}`);
    populateDrawer(insight);
    byId("drawer-backdrop").hidden = false;
    const drawer = byId("insight-drawer");
    drawer.hidden = false;
    byId("drawer-close").focus();
  } catch (err) {
    announce(`Could not load explanation: ${err.message}`);
  }
}

function closeDrawer() {
  byId("insight-drawer").hidden = true;
  byId("drawer-backdrop").hidden = true;
  if (state.lastFocusedElement && typeof state.lastFocusedElement.focus === "function") {
    state.lastFocusedElement.focus();
  }
}

function populateDrawer(insight) {
  byId("drawer-title").textContent =
    `${insight.facility_id} — ${medicineLabel(insight.medicine_id)}`;
  byId("drawer-subtitle").textContent = facilityLabel(insight.facility_id);

  const riskBadge = byId("drawer-risk-badge");
  const meta = RISK_META[insight.risk] || { icon: "?", label: insight.risk };
  riskBadge.className = `risk-badge risk-${insight.risk}`;
  riskBadge.textContent = `${meta.icon} ${meta.label}`;

  byId("drawer-action-badge").textContent = `Recommended: ${insight.recommended_action}`;
  byId("drawer-source-badge").textContent =
    `Explainer: ${insight.explanation_source}`;

  byId("drawer-explanation").textContent = insight.explanation;
  const blockEl = byId("drawer-block-reason");
  if (insight.block_reason) {
    blockEl.hidden = false;
    blockEl.textContent = `Transfer constraint: ${insight.block_reason}`;
  } else {
    blockEl.hidden = true;
    blockEl.textContent = "";
  }

  const metricsDl = byId("drawer-metrics");
  metricsDl.replaceChildren();
  const metricPairs = [
    ["Usable Stock", `${insight.usable_stock} units`],
    ["Avg Demand", `${insight.average_daily_demand.toFixed(2)} / day`],
    [
      "Days to Stockout",
      insight.days_to_stockout === null ? "N/A" : `${insight.days_to_stockout.toFixed(1)} d`,
    ],
    ["Confidence", `${Math.round(insight.confidence * 100)}%`],
    ["Transfer Inbound", `${insight.transfer_quantity} units`],
    ["Procure Qty", `${insight.procurement_quantity} units`],
  ];
  for (const [label, val] of metricPairs) {
    const box = el("div", "metric-item");
    box.appendChild(el("dt", "", label));
    box.appendChild(el("dd", "", val));
    metricsDl.appendChild(box);
  }

  const driverList = byId("drawer-drivers");
  driverList.replaceChildren();
  for (const bullet of insight.drivers) {
    driverList.appendChild(el("li", "", bullet));
  }

  renderProjectionChart(insight);
}

function renderProjectionChart(insight) {
  const container = byId("drawer-chart-container");
  container.replaceChildren();
  const points = insight.projection || [];
  if (points.length === 0) {
    container.textContent = "No projection points available.";
    return;
  }

  const svgNs = "http://www.w3.org/2000/svg";
  const width = 480;
  const height = 210;
  const padL = 42;
  const padR = 16;
  const padT = 18;
  const padB = 34;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const arrivalDay = insight.transfer_arrival
    ? Math.max(
        0,
        Math.round(
          (new Date(insight.transfer_arrival) - new Date(points[0].on)) / 86400000
        )
      )
    : null;

  const transferSeries = [];
  let simStock = points[0].stock;
  for (let i = 0; i < points.length; i += 1) {
    const p = points[i];
    if (i > 0) {
      const prev = points[i - 1];
      const stepDrop = prev.stock > 0 ? prev.stock - p.stock : insight.average_daily_demand;
      simStock = Math.max(0, simStock - stepDrop);
    }
    if (arrivalDay !== null && insight.transfer_quantity > 0 && p.day === arrivalDay) {
      simStock += insight.transfer_quantity;
    }
    transferSeries.push(simStock);
  }

  const maxStock = Math.max(
    10,
    ...points.map((p) => p.stock),
    ...transferSeries
  );
  const maxDay = Math.max(1, points[points.length - 1].day);

  const xFor = (day) => padL + (day / maxDay) * plotW;
  const yFor = (stock) => padT + plotH - (stock / maxStock) * plotH;

  const svg = document.createElementNS(svgNs, "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("role", "img");
  svg.setAttribute(
    "aria-label",
    `30-day stock projection chart for ${insight.facility_id} ${insight.medicine_id}`
  );

  function addSvg(tag, attrs, textContent) {
    const node = document.createElementNS(svgNs, tag);
    for (const [k, v] of Object.entries(attrs)) {
      node.setAttribute(k, String(v));
    }
    if (textContent !== undefined) {
      node.textContent = textContent;
    }
    svg.appendChild(node);
    return node;
  }

  addSvg("line", {
    x1: padL,
    y1: padT + plotH,
    x2: padL + plotW,
    y2: padT + plotH,
    stroke: "#7c8ea0",
    "stroke-width": 1.2,
  });
  addSvg("line", {
    x1: padL,
    y1: padT,
    x2: padL,
    y2: padT + plotH,
    stroke: "#7c8ea0",
    "stroke-width": 1.2,
  });
  addSvg("text", { x: 6, y: padT + 10, fill: "currentColor", "font-size": 10 }, Math.round(maxStock));
  addSvg("text", { x: 18, y: padT + plotH, fill: "currentColor", "font-size": 10 }, "0");
  addSvg("text", { x: padL, y: height - 8, fill: "currentColor", "font-size": 10 }, "Day 0");
  addSvg(
    "text",
    { x: padL + plotW - 36, y: height - 8, fill: "currentColor", "font-size": 10 },
    `Day ${maxDay}`
  );

  const basePath = points
    .map((p, idx) => `${idx === 0 ? "M" : "L"}${xFor(p.day).toFixed(1)},${yFor(p.stock).toFixed(1)}`)
    .join(" ");
  addSvg("path", {
    d: basePath,
    fill: "none",
    stroke: "#0f5c8a",
    "stroke-width": 2.4,
  });

  if (insight.transfer_quantity > 0 && arrivalDay !== null && arrivalDay <= maxDay) {
    const txPath = points
      .map((p, idx) => {
        const val = transferSeries[idx];
        return `${idx === 0 ? "M" : "L"}${xFor(p.day).toFixed(1)},${yFor(val).toFixed(1)}`;
      })
      .join(" ");
    addSvg("path", {
      d: txPath,
      fill: "none",
      stroke: "#14633a",
      "stroke-width": 2,
      "stroke-dasharray": "5 4",
    });
    const ax = xFor(arrivalDay);
    addSvg("line", {
      x1: ax,
      y1: padT,
      x2: ax,
      y2: padT + plotH,
      stroke: "#14633a",
      "stroke-width": 1.3,
      "stroke-dasharray": "3 3",
    });
    addSvg("text", { x: Math.min(ax + 4, width - 90), y: padT + 12, fill: "#14633a", "font-size": 10 }, `Transfer +${insight.transfer_quantity}`);
  }

  if (insight.days_to_stockout !== null && insight.days_to_stockout <= maxDay) {
    const sx = xFor(insight.days_to_stockout);
    addSvg("line", {
      x1: sx,
      y1: padT,
      x2: sx,
      y2: padT + plotH,
      stroke: "#a61b1b",
      "stroke-width": 1.4,
      "stroke-dasharray": "4 3",
    });
    addSvg(
      "text",
      { x: Math.min(sx + 4, width - 85), y: padT + 26, fill: "#a61b1b", "font-size": 10 },
      `Stockout (${insight.days_to_stockout.toFixed(1)}d)`
    );
  }

  if (insight.expiry_marker) {
    const expDay = Math.round(
      (new Date(insight.expiry_marker) - new Date(points[0].on)) / 86400000
    );
    if (expDay >= 0 && expDay <= maxDay) {
      const ex = xFor(expDay);
      addSvg("line", {
        x1: ex,
        y1: padT,
        x2: ex,
        y2: padT + plotH,
        stroke: "#9c4a00",
        "stroke-width": 1.3,
        "stroke-dasharray": "2 2",
      });
      addSvg("text", { x: Math.min(ex + 4, width - 75), y: padT + 40, fill: "#9c4a00", "font-size": 10 }, `Expiry (${expDay}d)`);
    }
  }

  container.appendChild(svg);

  const parts = [
    `Baseline starts at ${insight.usable_stock} units`,
    insight.days_to_stockout !== null
      ? `reaches zero in ${insight.days_to_stockout.toFixed(1)} days`
      : "has negligible consumption",
  ];
  if (insight.transfer_quantity > 0 && insight.transfer_arrival) {
    parts.push(`proposed transfer adds ${insight.transfer_quantity} units on ${insight.transfer_arrival}`);
  }
  if (insight.expiry_marker) {
    parts.push(`earliest usable batch expires ${insight.expiry_marker}`);
  }
  byId("drawer-chart-summary").textContent = `${parts.join("; ")}.`;
}

function setupDrawerKeyboard() {
  const drawer = byId("insight-drawer");
  byId("drawer-close").addEventListener("click", closeDrawer);
  byId("drawer-backdrop").addEventListener("click", closeDrawer);

  document.addEventListener("keydown", (event) => {
    if (drawer.hidden) {
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      closeDrawer();
      return;
    }
    if (event.key === "Tab") {
      const focusables = drawer.querySelectorAll(
        'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
      );
      if (focusables.length === 0) {
        return;
      }
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  });
}

function setupControls() {
  byId("proposal-status-filter").addEventListener("change", renderProposals);
  byId("filter-risk").addEventListener("change", renderForecastTable);
  byId("filter-facility").addEventListener("change", renderForecastTable);
  byId("sort-forecast").addEventListener("change", renderForecastTable);

  byId("spike-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const feedback = byId("spike-feedback");
    const submitBtn = byId("spike-submit");
    submitBtn.disabled = true;
    try {
      const payload = {
        facility_id: byId("spike-facility").value,
        medicine_id: byId("spike-medicine").value,
        extra_units_per_day: Number(byId("spike-units").value),
        days: Number(byId("spike-days").value),
      };
      const res = await fetchJson("/api/v1/simulate/consumption-spike", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const msg =
        `Injected +${res.units_injected} units over ${res.days}d at ${res.facility_id} ` +
        `for ${res.medicine_id}: new risk ${res.risk}` +
        (res.days_to_stockout !== null ? ` (${res.days_to_stockout.toFixed(1)}d cover).` : ".");
      feedback.textContent = msg;
      announce(msg);
      await refreshAll();
    } catch (err) {
      feedback.textContent = `Simulation error: ${err.message}`;
      announce(feedback.textContent);
    } finally {
      submitBtn.disabled = false;
    }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  setupDrawerKeyboard();
  setupControls();
  try {
    await refreshAll();
  } catch (err) {
    announce(`Initial load error: ${err.message}`);
  }
});
