export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "className") {
      node.className = value;
    } else if (key === "text") {
      node.textContent = String(value);
    } else if (value === true) {
      node.setAttribute(key, "");
    } else {
      node.setAttribute(key, String(value));
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === null || child === undefined) continue;
    node.append(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

export function formatNumber(value, decimals = 0) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "—";
  }
  return value.toLocaleString(undefined, {
    minimumFractionDigits: 0,
    maximumFractionDigits: decimals,
  });
}

export function formatAge(ageSeconds) {
  if (typeof ageSeconds !== "number" || !Number.isFinite(ageSeconds) || ageSeconds < 0) {
    return "never";
  }
  if (ageSeconds < 2) return "just now";
  if (ageSeconds < 60) return `${Math.round(ageSeconds)}s ago`;
  const minutes = Math.floor(ageSeconds / 60);
  return `${minutes}m ${Math.round(ageSeconds % 60)}s ago`;
}

export function createStatusPill(status, labelText) {
  const normalized = status === "online" || status === "stale" ? status : "offline";
  return el("span", {
    className: `status-pill status-${normalized}`,
    text: labelText ?? normalized,
  });
}

export function createMetricTile({ label, value, unit = "", decimals = 0, hint = "" }) {
  const display = typeof value === "string" ? value : formatNumber(value, decimals);
  const valueRow = el("div", { className: "metric-value" }, [
    display,
    unit ? el("span", { className: "metric-unit", text: unit }) : null,
  ]);
  return el("div", { className: "metric-tile" }, [
    el("div", { className: "metric-label", text: label }),
    valueRow,
    hint ? el("div", { className: "metric-hint", text: hint }) : null,
  ]);
}

export function createMetricGrid(tiles) {
  const valid = tiles.filter(Boolean);
  return valid.length ? el("div", { className: "metric-grid" }, valid) : null;
}

export function createMeterBar({ label, value, min = 0, max = 100, unit = "%", subtitle = "" }) {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  const clamped = Math.min(max, Math.max(min, value));
  return el("div", { className: "meter-block" }, [
    el("div", { className: "meter-header" }, [
      el("strong", { text: label }),
      el("span", { text: `${formatNumber(value, 1)}${unit}` }),
    ]),
    el("progress", { value: clamped - min, max: max - min }),
    subtitle ? el("div", { className: "metric-hint", text: subtitle }) : null,
  ]);
}

export function createKeyValueTable(readings, { excludeKeys = [], collapsible = true } = {}) {
  const omitted = new Set(excludeKeys);
  const entries = Object.entries(readings ?? {}).filter(([key]) => !omitted.has(key));
  if (!entries.length) return null;

  const rows = entries.map(([key, raw]) => {
    const formatted = typeof raw === "number" ? formatNumber(raw, 3) : String(raw);
    return el("tr", {}, [el("td", { text: key }), el("td", { text: formatted })]);
  });
  const table = el("table", { className: "kv-table" }, [el("tbody", {}, rows)]);
  if (!collapsible) return table;
  return el("details", { className: "kv-details" }, [
    el("summary", { text: `All telemetry fields (${entries.length})` }),
    table,
  ]);
}

export function createCardShell({ label, id, kind, status, ageSeconds, error }, bodyNodes) {
  const ageText = ageSeconds === null ? "awaiting first read" : `updated ${formatAge(ageSeconds)}`;
  return el("article", { className: "device-card", "data-device-id": id }, [
    el("header", { className: "card-header" }, [
      el("div", {}, [
        el("h3", { className: "card-title", text: label || id }),
        el("small", { className: "muted-text", text: `${id} · ${ageText}` }),
      ]),
      el("div", { className: "card-badges" }, [
        el("span", { className: "kind-tag", text: kind || "device" }),
        createStatusPill(status, status),
      ]),
    ]),
    error ? el("div", { className: "card-error", text: error }) : null,
    ...(Array.isArray(bodyNodes) ? bodyNodes : [bodyNodes]),
  ]);
}
