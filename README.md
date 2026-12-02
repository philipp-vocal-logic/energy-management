# energy-monitor

Modular local CLI tools, HTTP JSON API daemon, and offline-ready web dashboard for KOSTAL solar inverters (Modbus TCP / SunSpec), SonnenBatterie storage systems (HTTP JSON API v2), and extensible energy devices.

## Configuration

Copy `config.example.toml` to `config.toml` (gitignored) and enter your local device addresses and API token:

```toml
[daemon]
host = "127.0.0.1"
port = 8080
poll_interval = 5.0
history_max_samples = 720

[devices.kostal]
driver = "kostal"
label = "KOSTAL Inverter"
host = "192.0.2.88"
port = 1502
unit_id = 71
sunspec = true
timeout = 3.0

[devices.sonnen]
driver = "sonnen"
label = "SonnenBatterie"
host = "192.0.2.89"
port = 80
auth_token = "REPLACE-WITH-SONNEN-API-TOKEN"
include_battery = true
timeout = 3.0
```

## Usage

### Local Web Dashboard & API Daemon (`energy-daemon`)

```bash
# Run live against configured LAN devices (serves Web UI on / and JSON on /api/*)
uv run energy-daemon --config config.toml

# Expose on home LAN or run offline demo/replay mode (uses sonnen.jsonl + derived inverter curve)
uv run energy-daemon --replay --interval 2 --port 8080
```

Read-only JSON endpoints:
- `GET /api/devices` — Latest status, staleness timestamp, and normalized readings per device
- `GET /api/history?since=<unix_ts>` — Bounded in-memory rolling log samples (`<device_id>.<metric>`)

### Static UI `dist/` Build (`energy-ui-build`)

Build a standalone static UI bundle in `dist/` configured from `config.toml` (including optional `[ui]` settings) or a UI-only TOML config:

```bash
# Build dist/ using config.toml (inherits daemon poll_interval & history_max_samples, strips secrets)
uv run energy-ui-build --config config.toml --output dist

# Build with explicit API endpoint or subpath overrides
uv run energy-ui-build --config config.toml --api-base-url http://127.0.0.1:8080 --base-path ./ --output dist
```

Optional `[ui]` TOML section keys: `title`, `api_base_url`, `base_path`, `poll_interval`, `history_max_samples`, `request_timeout_ms`, `show_summary`, `show_chart`, `compact_cards`, `window_seconds`, `hidden_devices`, `selected_series`.

### KOSTAL Inverter CLI (`kostal-modbus`)

```bash
# Read SunSpec telemetry once using config.toml
uv run kostal-modbus

# Continuously log SunSpec telemetry every 5s over a persistent TCP socket (JSONL)
uv run kostal-modbus --sunspec --interval 5 --output telemetry.jsonl

# Read a single holding register address
uv run kostal-modbus --config config.toml --address 172 --kind float32
```

### SonnenBatterie CLI (`sonnen-battery`)

```bash
# Read live SonnenBatterie power, SOC, and BMS telemetry
uv run sonnen-battery --battery --json

# Continuously log SonnenBatterie telemetry every 5s over HTTP keep-alive (JSONL)
uv run sonnen-battery --battery --interval 5 --output sonnen.jsonl
```

## Development

```bash
uv run harness check
uv run pytest
```
