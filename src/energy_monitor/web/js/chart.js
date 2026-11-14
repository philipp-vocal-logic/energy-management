const PALETTE = ["#eab308", "#3b82f6", "#10b981", "#f97316", "#8b5cf6", "#ec4899", "#14b8a6", "#f43f5e"];

const PREFERRED_METRICS = [
  { suffix: ".total_ac_active_power", label: "Inverter AC (W)", scale: "W" },
  { suffix: ".production_w", label: "PV Production (W)", scale: "W" },
  { suffix: ".consumption_w", label: "Consumption (W)", scale: "W" },
  { suffix: ".pac_total_w", label: "Battery Pac (W)", scale: "W" },
  { suffix: ".grid_feed_in_w", label: "Grid Feed-In (W)", scale: "W" },
  { suffix: ".charging_power_w", label: "Charger (W)", scale: "W" },
  { suffix: ".usoc", label: "Battery USOC (%)", scale: "pct" },
];

function inferScale(key) {
  if (key.endsWith(".usoc") || key.endsWith(".rsoc")) return "pct";
  return "W";
}

function formatSeriesLabel(key) {
  for (const pref of PREFERRED_METRICS) {
    if (key.endsWith(pref.suffix)) {
      const prefix = key.slice(0, key.length - pref.suffix.length);
      return `${prefix}: ${pref.label}`;
    }
  }
  return key;
}

function defaultSeriesKeys(availableKeys) {
  const chosen = [];
  for (const pref of PREFERRED_METRICS) {
    for (const key of availableKeys) {
      if (key.endsWith(pref.suffix) && !chosen.includes(key)) chosen.push(key);
    }
  }
  if (!chosen.length) return availableKeys.slice(0, 5);
  return chosen.slice(0, 6);
}

export function resolveGapThreshold(pollInterval) {
  const validPoll = typeof pollInterval === "number" && pollInterval > 0 ? pollInterval : 5;
  return Math.max(5, validPoll * 3);
}

function appendNullRow(timestamps, columns, timestamp) {
  timestamps.push(timestamp);
  for (let s = 0; s < columns.length; s += 1) {
    columns[s].push(null);
  }
}

export function buildColumnarMatrix(samples, specs, options = {}) {
  const { gapThreshold = 15, pollInterval = 5, trailingTimestamp = null } = options;
  const pollStep = typeof pollInterval === "number" && pollInterval > 0 ? pollInterval : 5;
  const timestamps = [];
  const columns = specs.map(() => []);

  for (let i = 0; i < samples.length; i += 1) {
    const currTs = samples[i].timestamp;
    if (i > 0) {
      const prevTs = samples[i - 1].timestamp;
      const delta = currTs - prevTs;
      if (delta > gapThreshold) {
        const step = Math.min(pollStep, delta / 2);
        appendNullRow(timestamps, columns, prevTs + step);
      }
    }
    timestamps.push(currTs);
    const row = samples[i].readings ?? {};
    for (let s = 0; s < specs.length; s += 1) {
      const num = row[specs[s].key];
      columns[s].push(typeof num === "number" && Number.isFinite(num) ? num : null);
    }
  }

  if (typeof trailingTimestamp === "number" && samples.length > 0) {
    const lastTs = samples[samples.length - 1].timestamp;
    const trailingDelta = trailingTimestamp - lastTs;
    if (trailingDelta > gapThreshold) {
      const step = Math.min(pollStep, trailingDelta / 2);
      appendNullRow(timestamps, columns, lastTs + step);
      appendNullRow(timestamps, columns, trailingTimestamp);
    }
  }

  return [timestamps, ...columns];
}

function axisTextColor() {
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "#cbd5e1" : "#334155";
}

function gridLineColor() {
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches
    ? "rgba(148, 163, 184, 0.14)"
    : "rgba(100, 116, 139, 0.16)";
}

export class RollingChart {
  constructor(containerEl, emptyEl, metaEl, maxSamples = 720) {
    this.containerEl = containerEl;
    this.emptyEl = emptyEl;
    this.metaEl = metaEl;
    this.maxSamples = maxSamples;
    this.windowSeconds = 3600;
    this.selectedSeries = null;
    this.pollInterval = 5;
    this.daemonOnline = true;
    this.paused = false;
    this.referenceTimestamp = null;
    this.samples = [];
    this.signature = "";
    this.plot = null;

    this.resizeObserver = new ResizeObserver(() => {
      if (this.plot && this.containerEl.clientWidth > 0) {
        this.plot.setSize({ width: this.containerEl.clientWidth, height: 260 });
      }
    });
    this.resizeObserver.observe(this.containerEl);
  }

  lastTimestamp() {
    return this.samples.length ? this.samples[this.samples.length - 1].timestamp : null;
  }

  setMaxSamples(limit) {
    if (typeof limit === "number" && limit > 0) {
      this.maxSamples = limit;
      if (this.samples.length > this.maxSamples) {
        this.samples.splice(0, this.samples.length - this.maxSamples);
      }
      this.render();
    }
  }

  setDisplayOptions({ windowSeconds, selectedSeries }) {
    if (typeof windowSeconds === "number") this.windowSeconds = windowSeconds;
    if (selectedSeries !== undefined) this.selectedSeries = selectedSeries;
    this.render();
  }

  setConnectionState(
    { daemonOnline, pollInterval, serverTimestamp, paused } = {},
    { render = true } = {}
  ) {
    if (typeof daemonOnline === "boolean") this.daemonOnline = daemonOnline;
    if (typeof pollInterval === "number" && pollInterval > 0) this.pollInterval = pollInterval;
    if (typeof serverTimestamp === "number" && Number.isFinite(serverTimestamp)) {
      this.referenceTimestamp = serverTimestamp;
    }
    if (typeof paused === "boolean") this.paused = paused;
    if (render) this.render();
  }

  availableSeriesKeys() {
    const keys = new Set();
    for (const sample of this.samples) {
      for (const key of Object.keys(sample.readings ?? {})) keys.add(key);
    }
    return Array.from(keys).sort();
  }

  activeSeriesKeys() {
    const available = this.availableSeriesKeys();
    if (Array.isArray(this.selectedSeries)) {
      return this.selectedSeries.filter((k) => available.includes(k));
    }
    return defaultSeriesKeys(available);
  }

  clear() {
    this.samples = [];
    if (this.plot) {
      this.plot.destroy();
      this.plot = null;
      this.signature = "";
    }
    this.render();
  }

  appendSamples(incoming) {
    if (!Array.isArray(incoming) || !incoming.length) {
      this.render();
      return;
    }
    for (const sample of incoming) {
      if (typeof sample?.timestamp !== "number") continue;
      const lastTs = this.lastTimestamp();
      if (lastTs === null || sample.timestamp > lastTs) {
        this.samples.push(sample);
      } else if (sample.timestamp === lastTs) {
        this.samples[this.samples.length - 1] = sample;
      }
    }
    if (this.samples.length > this.maxSamples) {
      this.samples.splice(0, this.samples.length - this.maxSamples);
    }
    this.render();
  }

  _anchorTimestamp(lastTs) {
    if (this.paused) return lastTs;
    if (!this.daemonOnline) {
      const now =
        typeof this.referenceTimestamp === "number" ? this.referenceTimestamp : Date.now() / 1000;
      return Math.max(lastTs, now);
    }
    if (typeof this.referenceTimestamp === "number") {
      return Math.max(lastTs, this.referenceTimestamp);
    }
    return lastTs;
  }

  _visibleSamples(anchorTs) {
    if (!this.samples.length || !this.windowSeconds) return this.samples;
    const cutoff = anchorTs - this.windowSeconds;
    return this.samples.filter((sample) => sample.timestamp >= cutoff);
  }

  _buildPlot(specs, matrix) {
    if (this.plot) {
      this.plot.destroy();
      this.plot = null;
    }
    const hasPct = specs.some((s) => s.scale === "pct");
    const hasW = specs.some((s) => s.scale === "W");
    const stroke = axisTextColor();
    const grid = { stroke: gridLineColor(), width: 1 };

    const axes = [{ stroke, grid }];
    const scales = { x: { time: true } };
    if (hasW) {
      scales.W = { auto: true };
      axes.push({ scale: "W", label: "Value / Power", stroke, grid, size: 64 });
    }
    if (hasPct) {
      scales.pct = { range: [0, 100] };
      axes.push({
        scale: "pct",
        side: hasW ? 1 : 3,
        label: "SOC (%)",
        stroke,
        grid: { show: !hasW },
        size: 52,
      });
    }

    const series = [
      { label: "Time" },
      ...specs.map((spec, idx) => ({
        label: spec.label,
        scale: spec.scale,
        stroke: PALETTE[idx % PALETTE.length],
        width: 2,
        spanGaps: false,
      })),
    ];

    const width = Math.max(300, this.containerEl.clientWidth || 640);
    const UPlotCtor = window.uPlot;
    this.plot = new UPlotCtor({ width, height: 260, scales, axes, series }, matrix, this.containerEl);
  }

  render() {
    if (!this.samples.length) {
      this.emptyEl.textContent = this.daemonOnline
        ? "Waiting for telemetry samples…"
        : "Daemon unreachable — waiting for telemetry samples…";
      this.emptyEl.hidden = false;
      this.metaEl.textContent = `0 / ${this.maxSamples} samples buffered`;
      if (this.plot) {
        this.plot.destroy();
        this.plot = null;
        this.signature = "";
      }
      return;
    }

    const lastTs = this.samples[this.samples.length - 1].timestamp;
    const anchorTs = this._anchorTimestamp(lastTs);
    const visible = this._visibleSamples(anchorTs);
    if (!visible.length) {
      this.emptyEl.textContent = this.daemonOnline
        ? "No telemetry samples in the selected window."
        : "Daemon unreachable — no telemetry in the selected window.";
      this.emptyEl.hidden = false;
      this.metaEl.textContent = `0 shown (${this.samples.length}/${this.maxSamples} buffered)`;
      if (this.plot) {
        this.plot.destroy();
        this.plot = null;
        this.signature = "";
      }
      return;
    }

    const gapThreshold = resolveGapThreshold(this.pollInterval);
    const trailingTimestamp =
      !this.paused && anchorTs - visible[visible.length - 1].timestamp > gapThreshold
        ? anchorTs
        : null;
    const spanEnd = trailingTimestamp ?? visible[visible.length - 1].timestamp;
    const spanSeconds = Math.max(0, spanEnd - visible[0].timestamp);
    const spanMinutes = (spanSeconds / 60).toFixed(1);
    this.metaEl.textContent = `${visible.length} shown (${this.samples.length}/${this.maxSamples} buffered) · ${spanMinutes} min`;

    const keys = this.activeSeriesKeys();
    if (!keys.length) {
      this.emptyEl.textContent = "No chart series selected in Display & Rolling Log Settings.";
      this.emptyEl.hidden = false;
      if (this.plot) {
        this.plot.destroy();
        this.plot = null;
        this.signature = "";
      }
      return;
    }
    if (typeof window.uPlot !== "function") return;
    this.emptyEl.hidden = true;

    const specs = keys.map((key) => ({ key, label: formatSeriesLabel(key), scale: inferScale(key) }));
    const nextSig = specs.map((s) => `${s.key}:${s.scale}`).join("|");
    const matrix = buildColumnarMatrix(visible, specs, {
      gapThreshold,
      pollInterval: this.pollInterval,
      trailingTimestamp,
    });
    if (!this.plot || nextSig !== this.signature) {
      this.signature = nextSig;
      this._buildPlot(specs, matrix);
    } else {
      this.plot.setData(matrix);
    }
  }
}
