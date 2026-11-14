import { clearHistoryBuffer, requestState, updateHistoryConfig } from "./api.js";
import { DeviceGridController, SummaryStripController } from "./cards.js";
import { RollingChart } from "./chart.js";
import { createStatusPill, el } from "./components.js";
import { loadPrefs, loadUiConfig, savePrefs } from "./prefs.js";

const uiConfig = loadUiConfig();
const DEFAULT_POLL_MS = Math.max(1000, Math.round(uiConfig.pollInterval * 1000));

const summaryCtrl = new SummaryStripController(document.getElementById("energy-summary"));
const gridCtrl = new DeviceGridController(document.getElementById("device-grid"));
const chartPanelEl = document.getElementById("chart-panel");
const daemonStatusEl = document.getElementById("daemon-status");
const syncMetaEl = document.getElementById("sync-meta");
const bannerEl = document.getElementById("daemon-banner");
const pauseBtn = document.getElementById("pause-toggle");

const toggleSummaryEl = document.getElementById("toggle-summary");
const toggleChartEl = document.getElementById("toggle-chart");
const toggleCompactEl = document.getElementById("toggle-compact");
const windowSelectEl = document.getElementById("rolling-window");
const bufferFormEl = document.getElementById("buffer-form");
const bufferInputEl = document.getElementById("buffer-max-samples");
const bufferUsageEl = document.getElementById("buffer-usage");
const clearHistoryBtn = document.getElementById("clear-history-btn");
const seriesAutoBtn = document.getElementById("series-auto-btn");
const seriesPickerEl = document.getElementById("series-picker");
const deviceTogglesEl = document.getElementById("device-toggles");

const chart = new RollingChart(
  document.getElementById("history-chart"),
  document.getElementById("chart-empty"),
  document.getElementById("chart-meta"),
  uiConfig.historyMaxSamples
);

let prefs = loadPrefs(uiConfig.defaults);
let pollIntervalMs = DEFAULT_POLL_MS;
let pollSec = uiConfig.pollInterval;
let lastRevision = null;
let lastDevices = [];
let lastServerTs = Date.now() / 1000;
let daemonOnline = true;
let paused = false;
let timerHandle = null;
let syncInFlight = false;
let knownDeviceSig = "";
let knownSeriesSig = "";

function setDaemonState(online, message) {
  const pillStatus = online ? (paused ? "stale" : "online") : "offline";
  const pillText = online ? (paused ? "paused" : "daemon online") : "daemon unreachable";
  daemonStatusEl.replaceChildren(createStatusPill(pillStatus, pillText));
  if (online) {
    bannerEl.hidden = true;
    bannerEl.textContent = "";
    syncMetaEl.textContent = message;
  } else {
    bannerEl.hidden = false;
    bannerEl.textContent = `Local API daemon unreachable: ${message}`;
  }
}

function applyPrefsToControls() {
  if (uiConfig.title) {
    document.title = uiConfig.title;
    const heading = document.querySelector(".topbar-title");
    if (heading) heading.textContent = uiConfig.title;
  }
  bufferInputEl.value = String(uiConfig.historyMaxSamples);
  toggleSummaryEl.checked = prefs.showSummary;
  toggleChartEl.checked = prefs.showChart;
  toggleCompactEl.checked = prefs.compactCards;
  windowSelectEl.value = String(prefs.windowSeconds);
  chartPanelEl.hidden = !prefs.showChart;
  chart.setDisplayOptions({
    windowSeconds: prefs.windowSeconds,
    selectedSeries: prefs.selectedSeries,
  });
}

function syncDeviceToggleCheckboxes(devices) {
  const sig = devices.map((d) => `${d.id}:${d.label}`).join("|");
  if (sig === knownDeviceSig) return;
  knownDeviceSig = sig;
  const hiddenSet = new Set(prefs.hiddenDevices);
  const nodes = devices.map((dev) => {
    const input = el("input", { type: "checkbox", checked: !hiddenSet.has(dev.id) });
    input.addEventListener("change", () => {
      const nextHidden = new Set(prefs.hiddenDevices);
      if (input.checked) nextHidden.delete(dev.id);
      else nextHidden.add(dev.id);
      prefs.hiddenDevices = Array.from(nextHidden);
      savePrefs(prefs);
      renderDevicesAndSummary();
    });
    return el("label", {}, [input, ` ${dev.label || dev.id}`]);
  });
  deviceTogglesEl.replaceChildren(...nodes);
}

function syncSeriesPickerCheckboxes() {
  const keys = chart.availableSeriesKeys();
  const active = new Set(chart.activeSeriesKeys());
  const sig = `${keys.join("|")}::${Array.from(active).sort().join("|")}`;
  if (sig === knownSeriesSig) return;
  knownSeriesSig = sig;
  const nodes = keys.map((key) => {
    const input = el("input", { type: "checkbox", checked: active.has(key) });
    input.addEventListener("change", () => {
      const next = new Set(chart.activeSeriesKeys());
      if (input.checked) next.add(key);
      else next.delete(key);
      prefs.selectedSeries = Array.from(next);
      savePrefs(prefs);
      chart.setDisplayOptions({ selectedSeries: prefs.selectedSeries });
    });
    return el("label", {}, [input, ` ${key}`]);
  });
  seriesPickerEl.replaceChildren(...nodes);
}

function renderDevicesAndSummary(serverTs = null) {
  const effectiveServerTs =
    serverTs ?? (daemonOnline ? lastServerTs : Math.max(lastServerTs, Date.now() / 1000));
  summaryCtrl.sync(lastDevices, prefs.showSummary, daemonOnline);
  gridCtrl.sync(lastDevices, effectiveServerTs, pollSec, {
    compact: prefs.compactCards,
    hiddenDevices: prefs.hiddenDevices,
    daemonOnline,
  });
}

function markDaemonOffline(message) {
  daemonOnline = false;
  const nowTs = Math.max(lastServerTs, Date.now() / 1000);
  setDaemonState(false, message);
  chart.setConnectionState({
    daemonOnline: false,
    pollInterval: pollSec,
    serverTimestamp: nowTs,
    paused,
  });
  renderDevicesAndSummary(nowTs);
}

function updateBufferUsage(maxSamples) {
  if (typeof maxSamples === "number" && maxSamples > 0) {
    chart.setMaxSamples(maxSamples);
    if (document.activeElement !== bufferInputEl) {
      bufferInputEl.value = String(maxSamples);
    }
  }
  bufferUsageEl.textContent = `${chart.samples.length} / ${chart.maxSamples} samples buffered`;
}

function applyStatePayload(payload) {
  daemonOnline = true;
  lastServerTs =
    typeof payload.server_timestamp === "number" ? payload.server_timestamp : Date.now() / 1000;
  lastRevision = typeof payload.revision === "number" ? payload.revision : lastRevision;

  if (!payload.unchanged) {
    pollSec =
      typeof payload.poll_interval === "number" && payload.poll_interval > 0
        ? payload.poll_interval
        : pollSec;
    pollIntervalMs = Math.max(1000, Math.round(pollSec * 1000));
    lastDevices = Array.isArray(payload.devices) ? payload.devices : lastDevices;
    chart.setConnectionState(
      { daemonOnline: true, pollInterval: pollSec, serverTimestamp: lastServerTs, paused },
      { render: false }
    );
    chart.appendSamples(payload.samples ?? []);
    syncDeviceToggleCheckboxes(lastDevices);
    syncSeriesPickerCheckboxes();
  } else {
    chart.setConnectionState({
      daemonOnline: true,
      pollInterval: pollSec,
      serverTimestamp: lastServerTs,
      paused,
    });
  }

  renderDevicesAndSummary(lastServerTs);
  updateBufferUsage(payload.history_max_samples);

  const clockStr = new Date(lastServerTs * 1000).toLocaleTimeString();
  const suffix = payload.unchanged ? "no new samples" : `polling every ${pollSec}s`;
  setDaemonState(true, `Last synced ${clockStr} · ${suffix}`);
}

async function syncOnce() {
  if (syncInFlight) return;
  syncInFlight = true;
  try {
    const payload = await requestState(chart.lastTimestamp(), lastRevision);
    applyStatePayload(payload);
  } catch (failure) {
    markDaemonOffline(failure instanceof Error ? failure.message : String(failure));
  } finally {
    syncInFlight = false;
  }
}

function scheduleNext() {
  if (timerHandle !== null) {
    clearTimeout(timerHandle);
    timerHandle = null;
  }
  if (document.hidden || paused) return;
  timerHandle = setTimeout(async () => {
    await syncOnce();
    scheduleNext();
  }, pollIntervalMs);
}

toggleSummaryEl.addEventListener("change", () => {
  prefs.showSummary = toggleSummaryEl.checked;
  savePrefs(prefs);
  renderDevicesAndSummary();
});

toggleChartEl.addEventListener("change", () => {
  prefs.showChart = toggleChartEl.checked;
  savePrefs(prefs);
  chartPanelEl.hidden = !prefs.showChart;
  if (prefs.showChart) chart.render();
});

toggleCompactEl.addEventListener("change", () => {
  prefs.compactCards = toggleCompactEl.checked;
  savePrefs(prefs);
  renderDevicesAndSummary();
});

windowSelectEl.addEventListener("change", () => {
  prefs.windowSeconds = Number(windowSelectEl.value) || 0;
  savePrefs(prefs);
  chart.setDisplayOptions({ windowSeconds: prefs.windowSeconds });
});

seriesAutoBtn.addEventListener("click", () => {
  prefs.selectedSeries = null;
  savePrefs(prefs);
  knownSeriesSig = "";
  chart.setDisplayOptions({ selectedSeries: null });
  syncSeriesPickerCheckboxes();
});

pauseBtn.addEventListener("click", async () => {
  paused = !paused;
  pauseBtn.textContent = paused ? "Resume" : "Pause";
  if (paused) {
    scheduleNext();
    chart.setConnectionState({ daemonOnline, pollInterval: pollSec, serverTimestamp: lastServerTs, paused });
    setDaemonState(
      daemonOnline,
      daemonOnline ? "Live updates paused by user" : "Live updates paused while daemon unreachable"
    );
  } else {
    chart.setConnectionState(
      { daemonOnline, pollInterval: pollSec, serverTimestamp: lastServerTs, paused },
      { render: false }
    );
    await syncOnce();
    scheduleNext();
  }
});

bufferFormEl.addEventListener("submit", async (event) => {
  event.preventDefault();
  const parsed = Number.parseInt(bufferInputEl.value, 10);
  if (!Number.isFinite(parsed)) return;
  try {
    const res = await updateHistoryConfig(parsed);
    lastRevision = res.revision;
    updateBufferUsage(res.history_max_samples);
    await syncOnce();
  } catch (failure) {
    markDaemonOffline(failure instanceof Error ? failure.message : String(failure));
  }
});

clearHistoryBtn.addEventListener("click", async () => {
  try {
    const res = await clearHistoryBuffer();
    lastRevision = res.revision;
    chart.clear();
    knownSeriesSig = "";
    syncSeriesPickerCheckboxes();
    updateBufferUsage(res.history_max_samples);
  } catch (failure) {
    markDaemonOffline(failure instanceof Error ? failure.message : String(failure));
  }
});

document.addEventListener("visibilitychange", async () => {
  if (document.hidden) {
    scheduleNext();
    return;
  }
  if (!paused) {
    await syncOnce();
    scheduleNext();
  }
});

applyPrefsToControls();
await syncOnce();
scheduleNext();
