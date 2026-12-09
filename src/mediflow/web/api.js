/**
 * Shared risk display metadata keyed by backend risk level.
 */
export const RISK_META = {
  CRITICAL: { icon: "!", label: "CRITICAL" },
  HIGH: { icon: "^", label: "HIGH" },
  MEDIUM: { icon: "~", label: "MEDIUM" },
  LOW: { icon: "=", label: "LOW" },
};

/**
 * Client-side view state populated from `/api/v1` endpoints.
 */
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

/**
 * Look up a DOM element by its ID.
 * @param {string} id - Element identifier.
 * @returns {HTMLElement | null} Matching element or null.
 */
export function byId(id) {
  return document.getElementById(id);
}

/**
 * Create a DOM element with an optional CSS class and plain text content.
 * @param {string} tag - HTML tag name.
 * @param {string} [className] - Space-separated CSS classes.
 * @param {string | number | null} [text] - Text content escaped via textContent.
 * @returns {HTMLElement} Newly created element.
 */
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

/**
 * Announce a status update to screen readers via the ARIA live region.
 * @param {string} message - Plain text announcement.
 */
export function announce(message) {
  const live = byId("live-announcer");
  if (live) {
    live.textContent = "";
    window.setTimeout(() => {
      live.textContent = message;
    }, 20);
  }
}

/**
 * Fetch JSON from an API endpoint and throw a readable error on non-2xx responses.
 * @param {string} url - Endpoint path or URL.
 * @param {RequestInit} [options] - Optional fetch request options.
 * @returns {Promise<any>} Parsed JSON response body.
 */
export async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  const body = await response.json();
  if (!response.ok) {
    const msg = body?.error?.message || `Request failed (${response.status})`;
    throw new Error(msg);
  }
  return body;
}

/**
 * Format a human-readable facility label from cached state.
 * @param {string} id - Facility identifier.
 * @returns {string} Display label with facility name when available.
 */
export function facilityLabel(id) {
  const found = state.facilities.find((f) => f.id === id);
  return found ? `${id} (${found.name})` : id;
}

/**
 * Format a medicine display name from cached state.
 * @param {string} id - Medicine identifier.
 * @returns {string} Medicine name or ID fallback.
 */
export function medicineLabel(id) {
  const found = state.medicines.find((m) => m.id === id);
  return found ? found.name : id;
}

/**
 * Return whether a medicine requires 2-8C cold-chain storage.
 * @param {string} id - Medicine identifier.
 * @returns {boolean} True when cold-chain storage is required.
 */
export function isColdChain(id) {
  const found = state.medicines.find((m) => m.id === id);
  return Boolean(found?.cold_chain_required);
}

/**
 * Build a text-labelled cold-chain badge (never colour-only).
 * @returns {HTMLElement} Styled badge element.
 */
export function makeColdChainBadge() {
  return el("span", "cold-chain-badge", "COLD 2-8C");
}

/**
 * Build a styled badge element containing an icon and risk text.
 * @param {string} risk - Risk level code.
 * @returns {HTMLElement} Styled badge element.
 */
export function makeRiskBadge(risk) {
  const meta = RISK_META[risk] || { icon: "?", label: risk };
  return el("span", `risk-badge risk-${risk}`, `${meta.icon} ${meta.label}`);
}
