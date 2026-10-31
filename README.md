# kostal-modbus

Minimal CLI tools to read or continuously log live telemetry from a KOSTAL solar inverter over Modbus TCP (CDAB little-endian word order / SunSpec contiguous block reads) and a SonnenBatterie over HTTP JSON API v2.

## Configuration

Connection settings are stored in `config.toml`:

```toml
[modbus]
host = "192.0.2.88"
port = 1502
unit_id = 71
timeout = 3.0

[sonnen]
host = "192.0.2.89"
port = 80
auth_token = "REPLACE-WITH-SONNEN-API-TOKEN"
timeout = 3.0
```

## Usage

### KOSTAL Inverter (`kostal-modbus`)

```bash
# Read default inverter telemetry once using config.toml
uv run kostal-modbus

# Read full SunSpec telemetry (Models 1, 113, 160) via contiguous block reads
uv run kostal-modbus --sunspec

# Continuously log SunSpec telemetry every 5s over a persistent TCP socket (JSONL)
uv run kostal-modbus --sunspec --interval 5 --output telemetry.jsonl

# Read a single holding register address
uv run kostal-modbus --config config.toml --address 172 --kind float32
```

### SonnenBatterie (`sonnen-battery`)

```bash
# Read live SonnenBatterie power and SOC telemetry (/api/v2/latestdata)
uv run sonnen-battery

# Include low-level BMS cell voltages, cell temperatures, and cycle count (/api/v2/battery)
uv run sonnen-battery --battery --json

# Continuously log SonnenBatterie telemetry every 5s over HTTP keep-alive (JSONL)
uv run sonnen-battery --battery --interval 5 --output sonnen.jsonl
```

## Development

```bash
uv run harness check
uv run pytest
```
