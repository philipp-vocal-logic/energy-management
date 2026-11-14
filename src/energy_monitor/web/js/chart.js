const PALETTE = ["#eab308", "#3b82f6", "#10b981", "#f97316", "#8b5cf6", "#ec4899"];

const PREFERRED_METRICS = [
  { suffix: ".total_ac_active_power", label: "Inverter AC (W)", scale: "W" },
  { suffix: ".production_w", label: "PV Production (W)", scale: "W" },
  { suffix: ".consumption_w", label: "Consumption (W)", scale: "W" },
  { suffix: ".pac_total_w", label: "Battery Pac (W)", scale: "W" },
  { suffix: ".grid_feed_in_w", label: "Grid Feed-In (W)", scale: "W" },
  { suffix: ".charging_power_w", label: "Charger (W)", scale: "W" },
  { suffix: ".usoc", label: "Battery USOC (%)", scale: "pct" },
];

function selectSeriesSpecs(samples) {
  const availableKeys = new Set();
  for (const sample of samples) {
    for (const key of Object.keys(sample.readings ?? {})) {
      availableKeys.add(key);
    }
  }
  const chosen = [];
  const used = new Set();

  for (const pref of PREFERRED_METRICS) {
    for (const key of availableKeys) {
      if (key.endsWith(pref.suffix) && !used.has(key)) {
        const prefix = key.slice(0, key.length - pref.suffix.length);
        chosen.push({ key, label: `${prefix}: ${pref.label}`, scale: pref.scale });
        used.add(key);
      }
    }
  }

  if (!chosen.length) {
    for (const key of Array.from(availableKeys).slice(0, 5)) {
      chosen.push({ key, label: key, scale: "W" });
    }
  }
  return chosen.slice(0, 6);
}

function buildColumnarMatrix(samples, specs) {
  const timestamps = new Array(samples.length);
  const columns = specs.map(() => new Array(samples.length));
  for (let i = 0; i < samples.length; i += 1) {
    timestamps[i] = samples[i].timestamp;
    const row = samples[i].readings ?? {};
    for (let s = 0; s < specs.length; s += 1) {
      const num = row[specs[s].key];
      columns[s][i] = typeof num === "number" && Number.isFinite(num) ? num : null;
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
    this.samples = [];
    this.specs = [];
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

  appendSamples(incoming) {
    if (!Array.isArray(incoming) || !incoming.length) {
      this._render();
      return;
    }
    const lastTs = this.lastTimestamp();
    for (const sample of incoming) {
      if (typeof sample?.timestamp !== "number") continue;
      if (lastTs === null || sample.timestamp > this.lastTimestamp()) {
        this.samples.push(sample);
      } else if (sample.timestamp === this.lastTimestamp()) {
        this.samples[this.samples.length - 1] = sample;
      }
    }
    if (this.samples.length > this.maxSamples) {
      this.samples.splice(0, this.samples.length - this.maxSamples);
    }
    this._render();
  }

  _buildPlot(specs, matrix) {
    if (this.plot) {
      this.plot.destroy();
      this.plot = null;
    }
    const hasPct = specs.some((s) => s.scale === "pct");
    const stroke = axisTextColor();
    const grid = { stroke: gridLineColor(), width: 1 };

    const axes = [
      { stroke, grid },
      { scale: "W", label: "Power (W)", stroke, grid, size: 64 },
    ];
    const scales = { x: { time: true }, W: { auto: true } };
    if (hasPct) {
      scales.pct = { range: [0, 100] };
      axes.push({
        scale: "pct",
        side: 1,
        label: "SOC (%)",
        stroke,
        grid: { show: false },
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

  _render() {
    if (!this.samples.length) {
      this.emptyEl.hidden = false;
      this.metaEl.textContent = "In-memory rolling buffer (0 samples)";
      return;
    }
    this.emptyEl.hidden = true;
    const spanSeconds = Math.max(
      0,
      this.samples[this.samples.length - 1].timestamp - this.samples[0].timestamp
    );
    const spanMinutes = (spanSeconds / 60).toFixed(1);
    this.metaEl.textContent = `${this.samples.length} samples · ${spanMinutes} min window`;

    const nextSpecs = selectSeriesSpecs(this.samples);
    if (!nextSpecs.length || typeof window.uPlot !== "function") return;

    const nextSig = nextSpecs.map((s) => `${s.key}:${s.scale}`).join("|");
    const matrix = buildColumnarMatrix(this.samples, nextSpecs);
    if (!this.plot || nextSig !== this.signature) {
      this.specs = nextSpecs;
      this.signature = nextSig;
      this._buildPlot(nextSpecs, matrix);
    } else {
      this.plot.setData(matrix);
    }
  }
}
