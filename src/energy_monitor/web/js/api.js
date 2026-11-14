const REQUEST_TIMEOUT_MS = 4000;

async function getJson(path) {
  const response = await fetch(path, {
    method: "GET",
    headers: { Accept: "application/json" },
    cache: "no-store",
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  if (!response.ok) {
    throw new Error(`HTTP ${response.status} on ${path}`);
  }
  return response.json();
}

export function requestDevices() {
  return getJson("/api/devices");
}

export function requestHistory(sinceTimestamp = null) {
  if (sinceTimestamp === null) {
    return getJson("/api/history");
  }
  const encoded = encodeURIComponent(String(sinceTimestamp));
  return getJson(`/api/history?since=${encoded}`);
}
