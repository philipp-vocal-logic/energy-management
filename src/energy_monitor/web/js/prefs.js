const STORAGE_KEY = "energy_monitor_ui_prefs_v1";

const DEFAULT_PREFS = {
  showSummary: true,
  showChart: true,
  compactCards: false,
  windowSeconds: 3600,
  hiddenDevices: [],
  selectedSeries: null,
};

export function loadPrefs() {
  try {
    const raw = window.localStorage?.getItem(STORAGE_KEY);
    if (!raw) return { ...DEFAULT_PREFS };
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return { ...DEFAULT_PREFS };
    return {
      showSummary: typeof parsed.showSummary === "boolean" ? parsed.showSummary : true,
      showChart: typeof parsed.showChart === "boolean" ? parsed.showChart : true,
      compactCards: typeof parsed.compactCards === "boolean" ? parsed.compactCards : false,
      windowSeconds: typeof parsed.windowSeconds === "number" ? parsed.windowSeconds : 3600,
      hiddenDevices: Array.isArray(parsed.hiddenDevices)
        ? parsed.hiddenDevices.filter((id) => typeof id === "string")
        : [],
      selectedSeries: Array.isArray(parsed.selectedSeries)
        ? parsed.selectedSeries.filter((k) => typeof k === "string")
        : null,
    };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

export function savePrefs(prefs) {
  try {
    window.localStorage?.setItem(STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // Ignore storage quota or private mode restrictions
  }
}
