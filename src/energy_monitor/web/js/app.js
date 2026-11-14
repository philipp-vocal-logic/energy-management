import { requestDevices, requestHistory } from "./api.js";
import { renderDeviceCard, renderSystemSummary } from "./cards.js";
import { RollingChart } from "./chart.js";
import { createStatusPill, el } from "./components.js";

const DEFAULT_POLL_MS = 5000;

const summaryEl = document.getElementById("energy-summary");
const gridEl = document.getElementById("device-grid");
const daemonStatusEl = document.getElementById("daemon-status");
const syncMetaEl = document.getElementById("sync-meta");
const bannerEl = document.getElementById("daemon-banner");

const chart = new RollingChart(
  document.getElementById("history-chart"),
  document.getElementById("chart-empty"),
  document.getElementById("chart-meta")
);

let pollIntervalMs = DEFAULT_POLL_MS;
let timerHandle = null;
let syncInFlight = false;

function setDaemonState(online, message) {
  daemonStatusEl.replaceChildren(
    createStatusPill(online ? "online" : "offline", online ? "daemon online" : "daemon unreachable")
  );
  if (online) {
    bannerEl.hidden = true;
    bannerEl.textContent = "";
    syncMetaEl.textContent = message;
  } else {
    bannerEl.hidden = false;
    bannerEl.textContent = `Local API daemon unreachable: ${message}`;
  }
}

function updateDashboard(devicesPayload) {
  const devices = Array.isArray(devicesPayload.devices) ? devicesPayload.devices : [];
  const serverTs =
    typeof devicesPayload.server_timestamp === "number"
      ? devicesPayload.server_timestamp
      : Date.now() / 1000;
  const pollSec =
    typeof devicesPayload.poll_interval === "number" && devicesPayload.poll_interval > 0
      ? devicesPayload.poll_interval
      : 5;

  pollIntervalMs = Math.max(1000, Math.round(pollSec * 1000));

  summaryEl.replaceChildren(...renderSystemSummary(devices));

  if (!devices.length) {
    gridEl.replaceChildren(
      el("article", { className: "device-card" }, [
        el("p", { className: "muted-text", text: "No devices configured in config.toml." }),
      ])
    );
  } else {
    const cards = devices.map((dev) => renderDeviceCard(dev, serverTs, pollSec));
    gridEl.replaceChildren(...cards);
  }

  const clockStr = new Date(serverTs * 1000).toLocaleTimeString();
  setDaemonState(true, `Last synced ${clockStr} · polling every ${pollSec}s`);
}

async function syncOnce() {
  if (syncInFlight) return;
  syncInFlight = true;
  try {
    const [devicesPayload, historyPayload] = await Promise.all([
      requestDevices(),
      requestHistory(chart.lastTimestamp()),
    ]);
    updateDashboard(devicesPayload);
    chart.appendSamples(historyPayload.samples ?? []);
  } catch (failure) {
    setDaemonState(false, failure instanceof Error ? failure.message : String(failure));
  } finally {
    syncInFlight = false;
  }
}

function scheduleNext() {
  if (timerHandle !== null) {
    clearTimeout(timerHandle);
    timerHandle = null;
  }
  if (document.hidden) return;
  timerHandle = setTimeout(async () => {
    await syncOnce();
    scheduleNext();
  }, pollIntervalMs);
}

document.addEventListener("visibilitychange", async () => {
  if (document.hidden) {
    if (timerHandle !== null) {
      clearTimeout(timerHandle);
      timerHandle = null;
    }
    return;
  }
  await syncOnce();
  scheduleNext();
});

await syncOnce();
scheduleNext();
