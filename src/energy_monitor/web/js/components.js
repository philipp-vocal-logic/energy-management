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
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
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

export function createPatchableTile(initialSpec) {
  const labelEl = el("div", { className: "metric-label" });
  const valueText = document.createTextNode("");
  const unitEl = el("span", { className: "metric-unit" });
  const hintEl = el("div", { className: "metric-hint" });
  const element = el("div", { className: "metric-tile" }, [
    labelEl,
    el("div", { className: "metric-value" }, [valueText, unitEl]),
    hintEl,
  ]);

  function update({ label, value, unit = "", decimals = 0, hint = "" }) {
    labelEl.textContent = label;
    const formatted = typeof value === "string" ? value : formatNumber(value, decimals);
    valueText.nodeValue = formatted;
    unitEl.textContent = unit;
    unitEl.hidden = !unit || formatted === "—";
    hintEl.textContent = hint || "";
    hintEl.hidden = !hint;
  }

  update(initialSpec);
  return { element, update };
}

export function createPatchableMeterBar({ label, min = 0, max = 100, unit = "%" }) {
  const readoutEl = el("span");
  const progressEl = el("progress", { value: 0, max: max - min });
  const subtitleEl = el("div", { className: "metric-hint" });
  const element = el("div", { className: "meter-block" }, [
    el("div", { className: "meter-header" }, [el("strong", { text: label }), readoutEl]),
    progressEl,
    subtitleEl,
  ]);

  function update({ value, subtitle = "", unavailable = false }) {
    if (unavailable) {
      element.hidden = false;
      readoutEl.textContent = "—";
      progressEl.removeAttribute("value");
      subtitleEl.textContent = subtitle;
      subtitleEl.hidden = !subtitle;
      return;
    }
    if (typeof value !== "number" || !Number.isFinite(value)) {
      element.hidden = true;
      return;
    }
    element.hidden = false;
    const clamped = Math.min(max, Math.max(min, value));
    readoutEl.textContent = `${formatNumber(value, 1)}${unit}`;
    progressEl.value = clamped - min;
    subtitleEl.textContent = subtitle;
    subtitleEl.hidden = !subtitle;
  }

  return { element, update };
}

export function createPatchableKVTable({ collapsible = true, isOpen = false, onToggle = null } = {}) {
  const tbody = el("tbody");
  const table = el("table", { className: "kv-table" }, [tbody]);
  const summaryEl = collapsible ? el("summary", { text: "All telemetry fields (0)" }) : null;
  const detailsEl = collapsible
    ? el("details", { className: "kv-details", open: isOpen }, [summaryEl, table])
    : null;
  const element = detailsEl || table;

  if (detailsEl && onToggle) {
    detailsEl.addEventListener("toggle", () => onToggle(detailsEl.open));
  }

  let currentKeys = [];
  const valueCells = [];

  function update(readings) {
    const entries = Object.entries(readings ?? {});
    element.hidden = entries.length === 0;
    if (summaryEl) {
      summaryEl.textContent = `All telemetry fields (${entries.length})`;
    }
    const keysMatch =
      entries.length === currentKeys.length &&
      entries.every(([key], idx) => key === currentKeys[idx]);

    if (!keysMatch) {
      currentKeys = entries.map(([key]) => key);
      valueCells.length = 0;
      const rows = entries.map(([key, raw]) => {
        const valCell = el("td", {
          text:
            typeof raw === "number"
              ? formatNumber(raw, 3)
              : raw === null || raw === undefined
                ? "—"
                : String(raw),
        });
        valueCells.push(valCell);
        return el("tr", {}, [el("td", { text: key }), valCell]);
      });
      tbody.replaceChildren(...rows);
      return;
    }

    for (let idx = 0; idx < entries.length; idx += 1) {
      const raw = entries[idx][1];
      valueCells[idx].textContent =
        typeof raw === "number"
          ? formatNumber(raw, 3)
          : raw === null || raw === undefined
            ? "—"
            : String(raw);
    }
  }

  return { element, update };
}

export function createPatchableCardShell({ id, kind, label }, bodyNodes) {
  const titleEl = el("h3", { className: "card-title", text: label || id });
  const subEl = el("small", { className: "muted-text" });
  const kindEl = el("span", { className: "kind-tag", text: kind || "device" });
  const statusEl = createStatusPill("offline", "offline");
  const errorEl = el("div", { className: "card-error", hidden: true });

  const element = el("article", { className: "device-card", "data-device-id": id }, [
    el("header", { className: "card-header" }, [
      el("div", {}, [titleEl, subEl]),
      el("div", { className: "card-badges" }, [kindEl, statusEl]),
    ]),
    errorEl,
    ...bodyNodes.filter(Boolean),
  ]);

  function updateMeta({ label: nextLabel, kind: nextKind, status, ageSeconds, error }) {
    titleEl.textContent = nextLabel || id;
    kindEl.textContent = nextKind || "device";
    const ageText = ageSeconds === null ? "awaiting first read" : `updated ${formatAge(ageSeconds)}`;
    subEl.textContent = `${id} · ${ageText}`;
    const normalized = status === "online" || status === "stale" ? status : "offline";
    statusEl.className = `status-pill status-${normalized}`;
    statusEl.textContent = normalized;
    errorEl.textContent = error || "";
    errorEl.hidden = !error;
  }

  return { element, updateMeta };
}
