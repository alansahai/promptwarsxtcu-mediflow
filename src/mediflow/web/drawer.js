import {
  RISK_META,
  announce,
  byId,
  el,
  facilityLabel,
  fetchJson,
  isColdChain,
  medicineLabel,
  state,
} from "./api.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const CHART_DIMS = { w: 480, h: 210, padL: 42, padR: 16, padT: 18, padB: 34 };

/**
 * Fetch decision intelligence for a facility-medicine pair and open the drawer.
 * @param {string} facilityId - Target facility identifier.
 * @param {string} medicineId - Target medicine identifier.
 * @param {HTMLElement | null} [triggerEl] - Trigger element to restore focus on close.
 * @returns {Promise<void>} Resolves once the drawer is populated and shown.
 */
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
  const storageNote = isColdChain(insight.medicine_id) ? " · COLD 2-8C required" : "";
  byId("drawer-subtitle").textContent = `${facilityLabel(insight.facility_id)}${storageNote}`;
  const riskBadge = byId("drawer-risk-badge");
  const meta = RISK_META[insight.risk] || { icon: "?", label: insight.risk };
  riskBadge.className = `risk-badge risk-${insight.risk}`;
  riskBadge.textContent = `${meta.icon} ${meta.label}`;
  byId("drawer-action-badge").textContent = `Recommended: ${insight.recommended_action}`;
  byId("drawer-source-badge").textContent = `Explainer: ${insight.explanation_source}`;
  byId("drawer-explanation").textContent = insight.explanation;
  setBlockReason(insight.block_reason);
  renderDrawerMetrics(insight);
  renderDrawerDrivers(insight.drivers);
  renderProjectionChart(insight);
}

function setBlockReason(reason) {
  const blockEl = byId("drawer-block-reason");
  blockEl.hidden = !reason;
  blockEl.textContent = reason ? `Transfer constraint: ${reason}` : "";
}

function renderDrawerMetrics(insight) {
  const metricsDl = byId("drawer-metrics");
  metricsDl.replaceChildren();
  const days =
    insight.days_to_stockout === null ? "N/A" : `${insight.days_to_stockout.toFixed(1)} d`;
  const pairs = [
    ["Usable Stock", `${insight.usable_stock} units`],
    ["Avg Demand", `${insight.average_daily_demand.toFixed(2)} / day`],
    ["Days to Stockout", days],
    ["Confidence", `${Math.round(insight.confidence * 100)}%`],
    ["Transfer Inbound", `${insight.transfer_quantity} units`],
    ["Procure Qty", `${insight.procurement_quantity} units`],
  ];
  for (const [label, val] of pairs) {
    const box = el("div", "metric-item");
    box.appendChild(el("dt", "", label));
    box.appendChild(el("dd", "", val));
    metricsDl.appendChild(box);
  }
}

function renderDrawerDrivers(drivers) {
  const driverList = byId("drawer-drivers");
  driverList.replaceChildren();
  for (const bullet of drivers) {
    driverList.appendChild(el("li", "", bullet));
  }
}

function addSvg(parent, tag, attrs, textContent) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    node.setAttribute(k, String(v));
  }
  if (textContent !== undefined) {
    node.textContent = String(textContent);
  }
  parent.appendChild(node);
  return node;
}

function computeTransferSeries(insight, points, arrivalDay) {
  const series = [];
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
    series.push(simStock);
  }
  return series;
}

function buildChartAxes(svg, maxStock, maxDay) {
  const { w, h, padL, padR, padT, padB } = CHART_DIMS;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const xAxis = { x1: padL, y1: padT + plotH, x2: padL + plotW, y2: padT + plotH };
  const yAxis = { x1: padL, y1: padT, x2: padL, y2: padT + plotH };
  addSvg(svg, "line", { ...xAxis, stroke: "#7c8ea0", "stroke-width": 1.2 });
  addSvg(svg, "line", { ...yAxis, stroke: "#7c8ea0", "stroke-width": 1.2 });
  addSvg(svg, "text", { x: 6, y: padT + 10, fill: "currentColor", "font-size": 10 }, Math.round(maxStock));
  addSvg(svg, "text", { x: 18, y: padT + plotH, fill: "currentColor", "font-size": 10 }, "0");
  addSvg(svg, "text", { x: padL, y: h - 8, fill: "currentColor", "font-size": 10 }, "Day 0");
  addSvg(svg, "text", { x: padL + plotW - 36, y: h - 8, fill: "currentColor", "font-size": 10 }, `Day ${maxDay}`);
}

function drawVerticalMarker(svg, xVal, label, spec) {
  const yEnd = CHART_DIMS.h - CHART_DIMS.padB;
  addSvg(svg, "line", {
    x1: xVal,
    y1: CHART_DIMS.padT,
    x2: xVal,
    y2: yEnd,
    stroke: spec.color,
    "stroke-width": 1.3,
    "stroke-dasharray": spec.dash,
  });
  addSvg(
    svg,
    "text",
    { x: Math.min(xVal + 4, CHART_DIMS.w - spec.offset), y: spec.y, fill: spec.color, "font-size": 10 },
    label
  );
}

function buildPolyline(points, xFor, yFor, valueAt) {
  return points
    .map((p, idx) => `${idx === 0 ? "M" : "L"}${xFor(p.day).toFixed(1)},${yFor(valueAt(idx, p)).toFixed(1)}`)
    .join(" ");
}

function drawChartContent(svg, insight, points, ctx) {
  const { arrivalDay, transferSeries, xFor, yFor, maxDay } = ctx;
  const basePath = buildPolyline(points, xFor, yFor, (_i, p) => p.stock);
  addSvg(svg, "path", { d: basePath, fill: "none", stroke: "#0f5c8a", "stroke-width": 2.4 });
  if (insight.transfer_quantity > 0 && arrivalDay !== null && arrivalDay <= maxDay) {
    const txPath = buildPolyline(points, xFor, yFor, (i) => transferSeries[i]);
    addSvg(svg, "path", { d: txPath, fill: "none", stroke: "#14633a", "stroke-width": 2, "stroke-dasharray": "5 4" });
    drawVerticalMarker(svg, xFor(arrivalDay), `Transfer +${insight.transfer_quantity}`, { color: "#14633a", dash: "3 3", offset: 90, y: 30 });
  }
  if (insight.days_to_stockout !== null && insight.days_to_stockout <= maxDay) {
    drawVerticalMarker(svg, xFor(insight.days_to_stockout), `Stockout (${insight.days_to_stockout.toFixed(1)}d)`, { color: "#a61b1b", dash: "4 3", offset: 85, y: 44 });
  }
  if (insight.expiry_marker) {
    const expDay = Math.round((new Date(insight.expiry_marker) - new Date(points[0].on)) / 86400000);
    if (expDay >= 0 && expDay <= maxDay) {
      drawVerticalMarker(svg, xFor(expDay), `Expiry (${expDay}d)`, { color: "#9c4a00", dash: "2 2", offset: 75, y: 58 });
    }
  }
}

function renderProjectionChart(insight) {
  const container = byId("drawer-chart-container");
  container.replaceChildren();
  const points = insight.projection || [];
  if (points.length === 0) {
    container.textContent = "No projection points available.";
    return;
  }
  const arrivalDay = insight.transfer_arrival
    ? Math.max(0, Math.round((new Date(insight.transfer_arrival) - new Date(points[0].on)) / 86400000))
    : null;
  const transferSeries = computeTransferSeries(insight, points, arrivalDay);
  const maxStock = Math.max(10, ...points.map((p) => p.stock), ...transferSeries);
  const maxDay = Math.max(1, points[points.length - 1].day);
  const { w, h, padL, padR, padT, padB } = CHART_DIMS;
  const xFor = (day) => padL + (day / maxDay) * (w - padL - padR);
  const yFor = (stock) => padT + (h - padT - padB) - (stock / maxStock) * (h - padT - padB);
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `30-day stock projection chart for ${insight.facility_id} ${insight.medicine_id}`);
  buildChartAxes(svg, maxStock, maxDay);
  drawChartContent(svg, insight, points, { arrivalDay, transferSeries, xFor, yFor, maxDay });
  container.appendChild(svg);
  updateChartSummary(insight);
}

function updateChartSummary(insight) {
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

function trapDrawerFocus(drawer, event) {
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

/**
 * Bind close controls, Escape key dismissal, and Tab focus trapping for the insight drawer.
 */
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
    } else if (event.key === "Tab") {
      trapDrawerFocus(drawer, event);
    }
  });
}
