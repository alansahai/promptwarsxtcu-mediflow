import {
  RISK_META,
  announce,
  byId,
  el,
  facilityLabel,
  fetchJson,
  medicineLabel,
  state,
} from "./api.js";

export async function openInsightDrawer(facilityId, medicineId, triggerEl) {
  state.lastFocusedElement = triggerEl || document.activeElement;
  try {
    const insight = await fetchJson(`/api/v1/insights/${facilityId}/${medicineId}`);
    populateDrawer(insight);
    byId("drawer-backdrop").hidden = false;
    byId("insight-drawer").hidden = false;
    byId("drawer-close").focus();
  } catch (err) {
    announce(`Could not load explanation: ${err.message}`);
  }
}

export function closeDrawer() {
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
  byId("drawer-source-badge").textContent = `Explainer: ${insight.explanation_source}`;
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
    ? Math.max(0, Math.round((new Date(insight.transfer_arrival) - new Date(points[0].on)) / 86400000))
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

  const maxStock = Math.max(10, ...points.map((p) => p.stock), ...transferSeries);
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

  const addSvg = (tag, attrs, textContent) => {
    const node = document.createElementNS(svgNs, tag);
    for (const [k, v] of Object.entries(attrs)) {
      node.setAttribute(k, String(v));
    }
    if (textContent !== undefined) {
      node.textContent = textContent;
    }
    svg.appendChild(node);
    return node;
  };

  addSvg("line", { x1: padL, y1: padT + plotH, x2: padL + plotW, y2: padT + plotH, stroke: "#7c8ea0", "stroke-width": 1.2 });
  addSvg("line", { x1: padL, y1: padT, x2: padL, y2: padT + plotH, stroke: "#7c8ea0", "stroke-width": 1.2 });
  addSvg("text", { x: 6, y: padT + 10, fill: "currentColor", "font-size": 10 }, Math.round(maxStock));
  addSvg("text", { x: 18, y: padT + plotH, fill: "currentColor", "font-size": 10 }, "0");
  addSvg("text", { x: padL, y: height - 8, fill: "currentColor", "font-size": 10 }, "Day 0");
  addSvg("text", { x: padL + plotW - 36, y: height - 8, fill: "currentColor", "font-size": 10 }, `Day ${maxDay}`);

  const basePath = points
    .map((p, idx) => `${idx === 0 ? "M" : "L"}${xFor(p.day).toFixed(1)},${yFor(p.stock).toFixed(1)}`)
    .join(" ");
  addSvg("path", { d: basePath, fill: "none", stroke: "#0f5c8a", "stroke-width": 2.4 });

  if (insight.transfer_quantity > 0 && arrivalDay !== null && arrivalDay <= maxDay) {
    const txPath = points
      .map((p, idx) => `${idx === 0 ? "M" : "L"}${xFor(p.day).toFixed(1)},${yFor(transferSeries[idx]).toFixed(1)}`)
      .join(" ");
    addSvg("path", { d: txPath, fill: "none", stroke: "#14633a", "stroke-width": 2, "stroke-dasharray": "5 4" });
    const ax = xFor(arrivalDay);
    addSvg("line", { x1: ax, y1: padT, x2: ax, y2: padT + plotH, stroke: "#14633a", "stroke-width": 1.3, "stroke-dasharray": "3 3" });
    addSvg("text", { x: Math.min(ax + 4, width - 90), y: padT + 12, fill: "#14633a", "font-size": 10 }, `Transfer +${insight.transfer_quantity}`);
  }

  if (insight.days_to_stockout !== null && insight.days_to_stockout <= maxDay) {
    const sx = xFor(insight.days_to_stockout);
    addSvg("line", { x1: sx, y1: padT, x2: sx, y2: padT + plotH, stroke: "#a61b1b", "stroke-width": 1.4, "stroke-dasharray": "4 3" });
    addSvg("text", { x: Math.min(sx + 4, width - 85), y: padT + 26, fill: "#a61b1b", "font-size": 10 }, `Stockout (${insight.days_to_stockout.toFixed(1)}d)`);
  }

  if (insight.expiry_marker) {
    const expDay = Math.round((new Date(insight.expiry_marker) - new Date(points[0].on)) / 86400000);
    if (expDay >= 0 && expDay <= maxDay) {
      const ex = xFor(expDay);
      addSvg("line", { x1: ex, y1: padT, x2: ex, y2: padT + plotH, stroke: "#9c4a00", "stroke-width": 1.3, "stroke-dasharray": "2 2" });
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

export function setupDrawerKeyboard() {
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
