import {
  createCardShell,
  createKeyValueTable,
  createMeterBar,
  createMetricGrid,
  createMetricTile,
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

export function resolveDisplayStatus(device, serverTimestamp, pollInterval) {
  if (device.status !== "online" || typeof device.updated_at !== "number") {
    return { status: "offline", ageSeconds: device.updated_at ? serverTimestamp - device.updated_at : null };
  }
  const ageSeconds = Math.max(0, serverTimestamp - device.updated_at);
  const staleLimit = Math.max(15, (pollInterval || 5) * 3);
  return {
    status: ageSeconds > staleLimit ? "stale" : "online",
    ageSeconds,
  };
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

function collectMpptTiles(readings) {
  const tiles = [];
  for (const [key, power] of Object.entries(readings)) {
    const match = /^mppt(\d+)_power$/.exec(key);
    if (!match || typeof power !== "number") continue;
    const index = match[1];
    const voltage = readings[`mppt${index}_voltage`];
    const current = readings[`mppt${index}_current`];
    const parts = [];
    if (typeof voltage === "number") parts.push(`${formatNumber(voltage, 1)} V`);
    if (typeof current === "number") parts.push(`${formatNumber(current, 2)} A`);
    tiles.push(
      createMetricTile({
        label: `MPPT ${index}`,
        value: power,
        unit: "W",
        decimals: 0,
        hint: parts.join(" · "),
      })
    );
  }
  return tiles;
}

function renderInverterCard(device, meta) {
  const r = device.readings ?? {};
  const stateCode = r.operating_state ?? r.inverter_state;
  const stateLabel =
    stateCode !== undefined ? OPERATING_STATES[stateCode] ?? `State ${stateCode}` : undefined;
  const modelHint = [r.manufacturer, r.product_name].filter(Boolean).join(" ");

  const kpis = createMetricGrid([
    createMetricTile({
      label: "AC Active Power",
      value: r.total_ac_active_power,
      unit: "W",
      decimals: 0,
      hint: stateLabel || modelHint,
    }),
    createMetricTile({
      label: "DC Input Power",
      value: r.total_dc_power,
      unit: "W",
      decimals: 0,
    }),
    createMetricTile({
      label: "Grid Frequency",
      value: r.grid_frequency,
      unit: "Hz",
      decimals: 2,
    }),
    r.heatsink_celsius !== undefined
      ? createMetricTile({
          label: "Heatsink Temp",
          value: r.heatsink_celsius,
          unit: "°C",
          decimals: 1,
          hint: r.cabinet_celsius !== undefined ? `Cabinet ${formatNumber(r.cabinet_celsius, 1)} °C` : "",
        })
      : null,
    ...collectMpptTiles(r),
  ]);

  return createCardShell({ ...device, ...meta }, [
    kpis,
    createKeyValueTable(r, { collapsible: true }),
  ]);
}

function renderBatteryCard(device, meta) {
  const r = device.readings ?? {};
  const socValue = typeof r.usoc === "number" ? r.usoc : r.rsoc;
  const socHints = [];
  if (typeof r.rsoc === "number") socHints.push(`RSOC ${formatNumber(r.rsoc)}%`);
  if (typeof r.full_charge_capacity_wh === "number") {
    socHints.push(`Capacity ${formatNumber(r.full_charge_capacity_wh / 1000, 2)} kWh`);
  }
  if (r.eclipse_status) socHints.push(String(r.eclipse_status));

  const socBar = createMeterBar({
    label: "Usable State of Charge",
    value: socValue,
    min: 0,
    max: 100,
    unit: "%",
    subtitle: socHints.join(" · "),
  });

  const cellSpreadMv =
    typeof r.max_cell_voltage === "number" && typeof r.min_cell_voltage === "number"
      ? Math.round((r.max_cell_voltage - r.min_cell_voltage) * 1000)
      : null;

  const kpis = createMetricGrid([
    createMetricTile({
      label: "Battery Power",
      value: typeof r.pac_total_w === "number" ? Math.abs(r.pac_total_w) : undefined,
      unit: "W",
      decimals: 0,
      hint: describeBatteryFlow(r.pac_total_w),
    }),
    createMetricTile({
      label: "House Consumption",
      value: r.consumption_w,
      unit: "W",
      decimals: 0,
    }),
    createMetricTile({
      label: "PV Production",
      value: r.production_w,
      unit: "W",
      decimals: 0,
    }),
    createMetricTile({
      label: "Grid Balance",
      value: typeof r.grid_feed_in_w === "number" ? Math.abs(r.grid_feed_in_w) : undefined,
      unit: "W",
      decimals: 0,
      hint: describeGridFlow(r.grid_feed_in_w),
    }),
    cellSpreadMv !== null
      ? createMetricTile({
          label: "Cell Voltage",
          value: `${formatNumber(r.min_cell_voltage, 3)}–${formatNumber(r.max_cell_voltage, 3)}`,
          unit: "V",
          hint: `Spread ${cellSpreadMv} mV`,
        })
      : null,
    r.max_cell_celsius !== undefined
      ? createMetricTile({
          label: "Cell Temp (Max)",
          value: r.max_cell_celsius,
          unit: "°C",
          decimals: 1,
          hint: r.cycle_count !== undefined ? `${formatNumber(r.cycle_count, 0)} cycles` : "",
        })
      : null,
  ]);

  return createCardShell({ ...device, ...meta }, [
    socBar,
    kpis,
    createKeyValueTable(r, { collapsible: true }),
  ]);
}

function renderGenericCard(device, meta) {
  const table =
    createKeyValueTable(device.readings, { collapsible: false }) ??
    el("p", { className: "muted-text", text: "No telemetry readings available yet." });
  return createCardShell({ ...device, ...meta }, [table]);
}

const CARD_RENDERERS = {
  inverter: renderInverterCard,
  battery: renderBatteryCard,
};

export function renderDeviceCard(device, serverTimestamp, pollInterval) {
  const meta = resolveDisplayStatus(device, serverTimestamp, pollInterval);
  const renderer = CARD_RENDERERS[device.kind] ?? renderGenericCard;
  return renderer(device, meta);
}

export function renderSystemSummary(devices) {
  const online = devices.filter((d) => d.status === "online");
  if (!online.length) return [];

  let inverterSum = null;
  let batteryReading = null;
  for (const dev of online) {
    const r = dev.readings ?? {};
    if (dev.kind === "inverter" && typeof r.total_ac_active_power === "number") {
      inverterSum = (inverterSum ?? 0) + r.total_ac_active_power;
    }
    if (dev.kind === "battery") {
      batteryReading = r;
    }
  }

  const pvWatts = inverterSum ?? batteryReading?.production_w;
  const tiles = [];
  if (typeof pvWatts === "number") {
    tiles.push(createMetricTile({ label: "Solar Generation", value: pvWatts, unit: "W" }));
  }
  if (typeof batteryReading?.consumption_w === "number") {
    tiles.push(
      createMetricTile({
        label: "House Consumption",
        value: batteryReading.consumption_w,
        unit: "W",
      })
    );
  }
  if (typeof batteryReading?.usoc === "number") {
    tiles.push(
      createMetricTile({
        label: "Battery SOC",
        value: batteryReading.usoc,
        unit: "%",
        hint: describeBatteryFlow(batteryReading.pac_total_w),
      })
    );
  }
  if (typeof batteryReading?.grid_feed_in_w === "number") {
    tiles.push(
      createMetricTile({
        label: "Grid Power",
        value: Math.abs(batteryReading.grid_feed_in_w),
        unit: "W",
        hint: describeGridFlow(batteryReading.grid_feed_in_w),
      })
    );
  }
  return tiles;
}
