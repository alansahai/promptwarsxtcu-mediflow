export const RISK_META = {
  CRITICAL: { icon: "!", label: "CRITICAL" },
  HIGH: { icon: "^", label: "HIGH" },
  MEDIUM: { icon: "~", label: "MEDIUM" },
  LOW: { icon: "=", label: "LOW" },
};

export const state = {
  facilities: [],
  medicines: [],
  forecasts: [],
  expiry: [],
  proposals: [],
  procurement: [],
  summary: null,
  lastFocusedElement: null,
  forecastLimit: 40,
  expiryLimit: 15,
  procurementLimit: 15,
};

export function byId(id) {
  return document.getElementById(id);
}

export function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== undefined && text !== null) {
    node.textContent = String(text);
  }
  return node;
}

export function announce(message) {
  const live = byId("live-announcer");
  if (live) {
    live.textContent = "";
    window.setTimeout(() => {
      live.textContent = message;
    }, 20);
  }
}

export async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  const body = await response.json();
  if (!response.ok) {
    const msg = body?.error?.message || `Request failed (${response.status})`;
    throw new Error(msg);
  }
  return body;
}

export function facilityLabel(id) {
  const found = state.facilities.find((f) => f.id === id);
  return found ? `${id} (${found.name})` : id;
}

export function medicineLabel(id) {
  const found = state.medicines.find((m) => m.id === id);
  return found ? found.name : id;
}

export function makeRiskBadge(risk) {
  const meta = RISK_META[risk] || { icon: "?", label: risk };
  return el("span", `risk-badge risk-${risk}`, `${meta.icon} ${meta.label}`);
}
