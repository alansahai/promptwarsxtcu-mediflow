import { announce, byId, el, fetchJson, state } from "./api.js";
import { setupDrawerKeyboard } from "./drawer.js";
import {
  populateSelectors,
  renderExpiryTable,
  renderForecastTable,
  renderHeader,
  renderHeatmap,
  renderProcurementTable,
  renderProposals,
} from "./render.js";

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
  renderProposals(refreshAll);
  renderForecastTable();
  renderExpiryTable();
  renderProcurementTable();
}

function setupShowMore(prefix, limitKey, step, renderFn) {
  const btn = byId(`${prefix}-more`);
  if (!btn) {
    return;
  }
  btn.addEventListener("click", () => {
    state[limitKey] += step;
    renderFn();
    const countText = byId(`${prefix}-count`)?.textContent || "";
    if (countText) {
      announce(countText);
    }
  });
}

function formatSpikeFeedback(res) {
  const cover = res.days_to_stockout !== null ? ` (${res.days_to_stockout.toFixed(1)}d cover)` : "";
  const pairProps = (res.proposals || []).filter(
    (p) => p.receiver_facility_id === res.facility_id && p.medicine_id === res.medicine_id
  ).length;
  const d = res.kpi_deltas || {};
  const riskDelta = d.items_at_risk_delta >= 0 ? `+${d.items_at_risk_delta}` : `${d.items_at_risk_delta}`;
  const propDelta = d.open_proposals_delta >= 0 ? `+${d.open_proposals_delta}` : `${d.open_proposals_delta}`;
  return (
    `Simulation only, live data unchanged: +${res.units_injected} units over ${res.days}d at ` +
    `${res.facility_id} for ${res.medicine_id} -> ${res.risk}${cover}, ` +
    `${pairProps} matching proposal(s) (KPI deltas: at-risk ${riskDelta}, proposals ${propDelta}).`
  );
}

async function handleSpikeSubmit(event) {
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
    feedback.textContent = formatSpikeFeedback(res);
    announce(feedback.textContent);
  } catch (err) {
    feedback.textContent = `Simulation error: ${err.message}`;
    announce(feedback.textContent);
  } finally {
    submitBtn.disabled = false;
  }
}

async function handleAskSubmit(event) {
  event.preventDefault();
  const input = byId("ask-input");
  const submitBtn = byId("ask-submit");
  const q = input.value.trim();
  if (!q) {
    return;
  }
  submitBtn.disabled = true;
  try {
    const res = await fetchJson(`/api/v1/ask?q=${encodeURIComponent(q)}`);
    renderAskResult(res);
  } catch (err) {
    byId("ask-result").hidden = false;
    byId("ask-answer").textContent = `Ask error: ${err.message}`;
    byId("ask-meta").textContent = "";
    byId("ask-drivers").replaceChildren();
    announce(byId("ask-answer").textContent);
  } finally {
    submitBtn.disabled = false;
  }
}

function renderAskResult(res) {
  byId("ask-result").hidden = false;
  byId("ask-answer").textContent = res.explanation;
  byId("ask-meta").textContent =
    `${res.facility_id} · ${res.medicine_id} · Risk: ${res.risk} · Action: ${res.recommended_action} · Source: ${res.explanation_source}`;
  const list = byId("ask-drivers");
  list.replaceChildren(...res.drivers.map((bullet) => el("li", "", bullet)));
  announce(res.explanation);
}

function setupControls() {
  byId("proposal-status-filter").addEventListener("change", () => renderProposals(refreshAll));
  byId("filter-risk").addEventListener("change", renderForecastTable);
  byId("filter-facility").addEventListener("change", renderForecastTable);
  byId("sort-forecast").addEventListener("change", renderForecastTable);
  setupShowMore("forecast", "forecastLimit", 40, renderForecastTable);
  setupShowMore("expiry", "expiryLimit", 20, renderExpiryTable);
  setupShowMore("procurement", "procurementLimit", 20, renderProcurementTable);
  byId("spike-form").addEventListener("submit", handleSpikeSubmit);
  byId("ask-form").addEventListener("submit", handleAskSubmit);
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
