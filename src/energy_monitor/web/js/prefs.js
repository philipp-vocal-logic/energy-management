const STORAGE_KEY = "energy_monitor_ui_prefs_v1";

const DEFAULT_PREFS = {
  showSummary: true,
  showChart: true,
  compactCards: false,
  windowSeconds: 3600,
  hiddenDevices: [],
  selectedSeries: null,
};

const DEFAULT_UI_CONFIG = {
  title: "Energy Monitor",
  apiBaseUrl: "",
  basePath: "/",
  pollInterval: 5,
  historyMaxSamples: 720,
  requestTimeoutMs: 4000,
  defaults: { ...DEFAULT_PREFS },
};

function normalizeDefaults(raw) {
  const src = raw && typeof raw === "object" ? raw : {};
  return {
    showSummary: typeof src.showSummary === "boolean" ? src.showSummary : DEFAULT_PREFS.showSummary,
    showChart: typeof src.showChart === "boolean" ? src.showChart : DEFAULT_PREFS.showChart,
    compactCards:
      typeof src.compactCards === "boolean" ? src.compactCards : DEFAULT_PREFS.compactCards,
    windowSeconds:
      typeof src.windowSeconds === "number" && src.windowSeconds >= 0
        ? src.windowSeconds
        : DEFAULT_PREFS.windowSeconds,
    hiddenDevices: Array.isArray(src.hiddenDevices)
      ? src.hiddenDevices.filter((id) => typeof id === "string")
      : [...DEFAULT_PREFS.hiddenDevices],
    selectedSeries: Array.isArray(src.selectedSeries)
      ? src.selectedSeries.filter((k) => typeof k === "string")
      : DEFAULT_PREFS.selectedSeries,
  };
}

export function loadUiConfig() {
  try {
    const raw = document.getElementById("ui-config")?.textContent;
    if (!raw || !raw.trim()) return { ...DEFAULT_UI_CONFIG, defaults: { ...DEFAULT_PREFS } };
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") {
      return { ...DEFAULT_UI_CONFIG, defaults: { ...DEFAULT_PREFS } };
    }
    return {
      title:
        typeof parsed.title === "string" && parsed.title.trim()
          ? parsed.title.trim()
          : DEFAULT_UI_CONFIG.title,
      apiBaseUrl:
        typeof parsed.apiBaseUrl === "string" ? parsed.apiBaseUrl.trim().replace(/\/+$/, "") : "",
      basePath:
        typeof parsed.basePath === "string" && parsed.basePath.trim()
          ? parsed.basePath.trim()
          : DEFAULT_UI_CONFIG.basePath,
      pollInterval:
        typeof parsed.pollInterval === "number" && parsed.pollInterval > 0
          ? parsed.pollInterval
          : DEFAULT_UI_CONFIG.pollInterval,
      historyMaxSamples:
        typeof parsed.historyMaxSamples === "number" && parsed.historyMaxSamples >= 10
          ? Math.round(parsed.historyMaxSamples)
          : DEFAULT_UI_CONFIG.historyMaxSamples,
      requestTimeoutMs:
        typeof parsed.requestTimeoutMs === "number" && parsed.requestTimeoutMs >= 250
          ? Math.round(parsed.requestTimeoutMs)
          : DEFAULT_UI_CONFIG.requestTimeoutMs,
      defaults: normalizeDefaults(parsed.defaults),
    };
  } catch {
    return { ...DEFAULT_UI_CONFIG, defaults: { ...DEFAULT_PREFS } };
  }
}

export function loadPrefs(baseDefaults = loadUiConfig().defaults) {
  const defaults = normalizeDefaults(baseDefaults);
  try {
    const raw = window.localStorage?.getItem(STORAGE_KEY);
    if (!raw) return defaults;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return defaults;
    return {
      showSummary: typeof parsed.showSummary === "boolean" ? parsed.showSummary : defaults.showSummary,
      showChart: typeof parsed.showChart === "boolean" ? parsed.showChart : defaults.showChart,
      compactCards:
        typeof parsed.compactCards === "boolean" ? parsed.compactCards : defaults.compactCards,
      windowSeconds:
        typeof parsed.windowSeconds === "number" ? parsed.windowSeconds : defaults.windowSeconds,
      hiddenDevices: Array.isArray(parsed.hiddenDevices)
        ? parsed.hiddenDevices.filter((id) => typeof id === "string")
        : defaults.hiddenDevices,
      selectedSeries: Array.isArray(parsed.selectedSeries)
        ? parsed.selectedSeries.filter((k) => typeof k === "string")
        : defaults.selectedSeries,
    };
  } catch {
    return defaults;
  }
}

export function savePrefs(prefs) {
  try {
    window.localStorage?.setItem(STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // Ignore storage quota or private mode restrictions
  }
}
