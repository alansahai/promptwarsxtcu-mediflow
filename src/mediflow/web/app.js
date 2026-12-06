import { announce, byId, fetchJson, state } from "./api.js";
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

function setupControls() {
  byId("proposal-status-filter").addEventListener("change", () => renderProposals(refreshAll));
  byId("filter-risk").addEventListener("change", renderForecastTable);
  byId("filter-facility").addEventListener("change", renderForecastTable);
  byId("sort-forecast").addEventListener("change", renderForecastTable);

  setupShowMore("forecast", "forecastLimit", 40, renderForecastTable);
  setupShowMore("expiry", "expiryLimit", 20, renderExpiryTable);
  setupShowMore("procurement", "procurementLimit", 20, renderProcurementTable);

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
