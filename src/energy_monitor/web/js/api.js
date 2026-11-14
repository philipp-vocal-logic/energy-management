import { loadUiConfig } from "./prefs.js";

const uiConfig = loadUiConfig();
const API_BASE_URL = uiConfig.apiBaseUrl;
const REQUEST_TIMEOUT_MS = uiConfig.requestTimeoutMs;

async function fetchJson(path, options = {}) {
  const url = `${API_BASE_URL}${path}`;
  const response = await fetch(url, {
    headers: { Accept: "application/json", ...options.headers },
    cache: "no-store",
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `HTTP ${response.status} on ${path}`);
  }
  return payload;
}

export function requestState(sinceTimestamp = null, revision = null) {
  const params = new URLSearchParams();
  if (sinceTimestamp !== null) params.set("since", String(sinceTimestamp));
  if (revision !== null) params.set("rev", String(revision));
  const query = params.toString();
  return fetchJson(query ? `/api/state?${query}` : "/api/state");
}

export function updateHistoryConfig(maxSamples) {
  return fetchJson("/api/history/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ max_samples: maxSamples }),
  });
}

export function clearHistoryBuffer() {
  return fetchJson("/api/history/clear", { method: "POST" });
}
