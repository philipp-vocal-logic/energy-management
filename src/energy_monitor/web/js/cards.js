import {
  createPatchableCardShell,
  createPatchableKVTable,
  createPatchableMeterBar,
  createPatchableTile,
  el,
  formatNumber,
} from "./components.js";

const OPERATING_STATES = {
  1: "Off",
  2: "Sleeping",
  3: "Starting",
  4: "MPPT / Running",
  5: "Throttled",
  6: "Shutting Down",
  7: "Fault",
  8: "Standby",
};

export function resolveDisplayStatus(device, serverTimestamp, pollInterval, daemonOnline = true) {
  const ageSeconds =
    typeof device.updated_at === "number" ? Math.max(0, serverTimestamp - device.updated_at) : null;
  if (!daemonOnline || device.status !== "online" || typeof device.updated_at !== "number") {
    return { status: "offline", ageSeconds };
  }
  const staleLimit = Math.max(15, (pollInterval || 5) * 3);
  return { status: ageSeconds > staleLimit ? "stale" : "online", ageSeconds };
}

function maskUnavailableReadings(readings) {
  const masked = {};
  for (const key of Object.keys(readings ?? {})) {
    masked[key] = null;
  }
  return masked;
}

function describeBatteryFlow(pacWatts) {
  if (typeof pacWatts !== "number") return "";
  if (pacWatts < -15) return `Charging (${formatNumber(Math.abs(pacWatts))} W)`;
  if (pacWatts > 15) return `Discharging (${formatNumber(pacWatts)} W)`;
  return "Idle";
}

function describeGridFlow(gridFeedInWatts) {
  if (typeof gridFeedInWatts !== "number") return "";
  if (gridFeedInWatts > 15) return "Exporting to grid";
  if (gridFeedInWatts < -15) return "Importing from grid";
  return "Balanced";
}

function mpptIndices(readings) {
  return Object.keys(readings ?? {})
    .map((key) => /^mppt(\d+)_power$/.exec(key)?.[1])
    .filter(Boolean);
}

function buildInverterSpecs(readings) {
  const r = readings ?? {};
  const stateCode = r.operating_state ?? r.inverter_state;
  const stateLabel =
    stateCode !== undefined && stateCode !== null
      ? OPERATING_STATES[stateCode] ?? `State ${stateCode}`
      : "";
  const modelHint = [r.manufacturer, r.product_name].filter(Boolean).join(" ");
  const specs = [
    {
      label: "AC Active Power",
      value: r.total_ac_active_power,
      unit: "W",
      hint: stateLabel || modelHint,
    },
    { label: "DC Input Power", value: r.total_dc_power, unit: "W" },
    { label: "Grid Frequency", value: r.grid_frequency, unit: "Hz", decimals: 2 },
  ];
  if (r.heatsink_celsius !== undefined) {
    specs.push({
      label: "Heatsink Temp",
      value: r.heatsink_celsius,
      unit: "°C",
      decimals: 1,
      hint: typeof r.cabinet_celsius === "number" ? `Cabinet ${formatNumber(r.cabinet_celsius, 1)} °C` : "",
    });
  }
  for (const idx of mpptIndices(r)) {
    const v = r[`mppt${idx}_voltage`];
    const a = r[`mppt${idx}_current`];
    const parts = [];
    if (typeof v === "number") parts.push(`${formatNumber(v, 1)} V`);
    if (typeof a === "number") parts.push(`${formatNumber(a, 2)} A`);
    specs.push({ label: `MPPT ${idx}`, value: r[`mppt${idx}_power`], unit: "W", hint: parts.join(" · ") });
  }
  return specs;
}

function buildBatterySpecs(readings) {
  const r = readings ?? {};
  const specs = [
    {
      label: "Battery Power",
      value: typeof r.pac_total_w === "number" ? Math.abs(r.pac_total_w) : undefined,
      unit: "W",
      hint: describeBatteryFlow(r.pac_total_w),
    },
    { label: "House Consumption", value: r.consumption_w, unit: "W" },
    { label: "PV Production", value: r.production_w, unit: "W" },
    {
      label: "Grid Balance",
      value: typeof r.grid_feed_in_w === "number" ? Math.abs(r.grid_feed_in_w) : undefined,
      unit: "W",
      hint: describeGridFlow(r.grid_feed_in_w),
    },
  ];
  if (r.max_cell_voltage !== undefined && r.min_cell_voltage !== undefined) {
    const hasVoltage = typeof r.max_cell_voltage === "number" && typeof r.min_cell_voltage === "number";
    const spread = hasVoltage ? Math.round((r.max_cell_voltage - r.min_cell_voltage) * 1000) : null;
    specs.push({
      label: "Cell Voltage",
      value: hasVoltage
        ? `${formatNumber(r.min_cell_voltage, 3)}–${formatNumber(r.max_cell_voltage, 3)}`
        : null,
      unit: "V",
      hint: spread !== null ? `Spread ${spread} mV` : "",
    });
  }
  if (r.max_cell_celsius !== undefined) {
    specs.push({
      label: "Cell Temp (Max)",
      value: r.max_cell_celsius,
      unit: "°C",
      decimals: 1,
      hint: typeof r.cycle_count === "number" ? `${formatNumber(r.cycle_count, 0)} cycles` : "",
    });
  }
  return specs;
}

function cardSchemaKey(device, compact) {
  const r = device.readings ?? {};
  const extras =
    device.kind === "inverter"
      ? `${r.heatsink_celsius !== undefined}:${mpptIndices(r).join(",")}`
      : device.kind === "battery"
        ? `${r.max_cell_voltage !== undefined}:${r.max_cell_celsius !== undefined}`
        : "generic";
  return `${device.kind}:${compact}:${extras}`;
}

function mountTypedCard(device, compact, openDetails) {
  const isGeneric = device.kind !== "inverter" && device.kind !== "battery";
  const initialSpecs =
    device.kind === "inverter"
      ? buildInverterSpecs(device.readings)
      : device.kind === "battery"
        ? buildBatterySpecs(device.readings)
        : [];
  const tiles = initialSpecs.map((spec) => createPatchableTile(spec));
  const meter = device.kind === "battery" ? createPatchableMeterBar({ label: "Usable State of Charge" }) : null;
  const kv =
    !compact || isGeneric
      ? createPatchableKVTable({
          collapsible: !isGeneric,
          isOpen: openDetails.has(device.id),
          onToggle: (open) => {
            if (open) openDetails.add(device.id);
            else openDetails.delete(device.id);
          },
        })
      : null;
  const grid = tiles.length ? el("div", { className: "metric-grid" }, tiles.map((t) => t.element)) : null;
  const shell = createPatchableCardShell(device, [meter?.element, grid, kv?.element]);

  function update(nextDevice, serverTimestamp, pollInterval, daemonOnline = true) {
    const meta = resolveDisplayStatus(nextDevice, serverTimestamp, pollInterval, daemonOnline);
    shell.updateMeta({ ...nextDevice, ...meta });
    shell.element.classList.toggle("is-unavailable", !daemonOnline);
    const displayReadings = daemonOnline
      ? nextDevice.readings
      : maskUnavailableReadings(nextDevice.readings);
    if (meter) {
      const r = nextDevice.readings ?? {};
      const hasSoc = typeof r.usoc === "number" || typeof r.rsoc === "number";
      if (!daemonOnline && hasSoc) {
        meter.update({ value: null, unavailable: true, subtitle: "Daemon unreachable" });
      } else {
        const hints = [];
        if (typeof r.rsoc === "number") hints.push(`RSOC ${formatNumber(r.rsoc)}%`);
        if (typeof r.full_charge_capacity_wh === "number") {
          hints.push(`Capacity ${formatNumber(r.full_charge_capacity_wh / 1000, 2)} kWh`);
        }
        if (r.eclipse_status) hints.push(String(r.eclipse_status));
        meter.update({
          value: typeof r.usoc === "number" ? r.usoc : r.rsoc,
          subtitle: hints.join(" · "),
        });
      }
    }
    const specs =
      nextDevice.kind === "inverter"
        ? buildInverterSpecs(displayReadings)
        : nextDevice.kind === "battery"
          ? buildBatterySpecs(displayReadings)
          : [];
    for (let idx = 0; idx < tiles.length && idx < specs.length; idx += 1) {
      tiles[idx].update(specs[idx]);
    }
    kv?.update(displayReadings);
  }

  return { element: shell.element, schemaKey: cardSchemaKey(device, compact), update };
}

export class DeviceGridController {
  constructor(gridEl) {
    this.gridEl = gridEl;
    this.cards = new Map();
    this.openDetails = new Set();
    this.emptyEl = el("article", { className: "device-card" }, [
      el("p", { className: "muted-text", text: "No visible devices configured." }),
    ]);
  }

  sync(devices, serverTimestamp, pollInterval, { compact, hiddenDevices, daemonOnline = true }) {
    const hiddenSet = new Set(hiddenDevices ?? []);
    const visible = devices.filter((dev) => !hiddenSet.has(dev.id));
    if (!visible.length) {
      this.cards.clear();
      this.gridEl.replaceChildren(this.emptyEl);
      return;
    }

    const activeIds = new Set(visible.map((dev) => dev.id));
    for (const [id, card] of this.cards.entries()) {
      if (!activeIds.has(id)) {
        card.element.remove();
        this.cards.delete(id);
      }
    }

    let orderChanged = this.emptyEl.isConnected;
    if (this.emptyEl.isConnected) this.emptyEl.remove();

    visible.forEach((dev, index) => {
      const nextSchema = cardSchemaKey(dev, compact);
      let entry = this.cards.get(dev.id);
      if (!entry || entry.schemaKey !== nextSchema) {
        const mounted = mountTypedCard(dev, compact, this.openDetails);
        if (entry) entry.element.replaceWith(mounted.element);
        else orderChanged = true;
        entry = mounted;
        this.cards.set(dev.id, entry);
      }
      entry.update(dev, serverTimestamp, pollInterval, daemonOnline);
      if (orderChanged || this.gridEl.children[index] !== entry.element) {
        this.gridEl.insertBefore(entry.element, this.gridEl.children[index] || null);
      }
    });
  }
}

export class SummaryStripController {
  constructor(containerEl) {
    this.containerEl = containerEl;
    this.tiles = new Map();
    this.signature = "";
  }

  sync(devices, visible, daemonOnline = true) {
    this.containerEl.hidden = !visible;
    if (!visible) return;
    this.containerEl.classList.toggle("is-unavailable", !daemonOnline);
    const online = devices.filter((d) => d.status === "online");
    const rawSpecs = computeSummarySpecs(online);
    const specs = daemonOnline
      ? rawSpecs
      : rawSpecs.map((spec) => ({ ...spec, value: null, unit: "", hint: "Daemon unreachable" }));
    const nextSig = specs.map((s) => s.label).join("|");
    if (nextSig !== this.signature) {
      this.signature = nextSig;
      this.tiles.clear();
      const nodes = specs.map((spec) => {
        const tile = createPatchableTile(spec);
        this.tiles.set(spec.label, tile);
        return tile.element;
      });
      this.containerEl.replaceChildren(...nodes);
      return;
    }
    for (const spec of specs) {
      this.tiles.get(spec.label)?.update(spec);
    }
  }
}

function computeSummarySpecs(onlineDevices) {
  let inverterSum = null;
  let batteryReading = null;
  for (const dev of onlineDevices) {
    const r = dev.readings ?? {};
    if (dev.kind === "inverter" && typeof r.total_ac_active_power === "number") {
      inverterSum = (inverterSum ?? 0) + r.total_ac_active_power;
    }
    if (dev.kind === "battery") batteryReading = r;
  }
  const specs = [];
  const pvWatts = inverterSum ?? batteryReading?.production_w;
  if (typeof pvWatts === "number") specs.push({ label: "Solar Generation", value: pvWatts, unit: "W" });
  if (typeof batteryReading?.consumption_w === "number") {
    specs.push({ label: "House Consumption", value: batteryReading.consumption_w, unit: "W" });
  }
  if (typeof batteryReading?.usoc === "number") {
    specs.push({
      label: "Battery SOC",
      value: batteryReading.usoc,
      unit: "%",
      hint: describeBatteryFlow(batteryReading.pac_total_w),
    });
  }
  if (typeof batteryReading?.grid_feed_in_w === "number") {
    specs.push({
      label: "Grid Power",
      value: Math.abs(batteryReading.grid_feed_in_w),
      unit: "W",
      hint: describeGridFlow(batteryReading.grid_feed_in_w),
    });
  }
  return specs;
}
