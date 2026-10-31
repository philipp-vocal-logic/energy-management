# kostal-modbus

Minimal CLI tool to read or continuously log live telemetry from a KOSTAL solar inverter over Modbus TCP (CDAB little-endian word order) or SunSpec contiguous block reads.

## Configuration

Connection settings are stored in `config.toml`:

```toml
[modbus]
host = "192.0.2.88"
port = 1502
unit_id = 71
timeout = 3.0
```

## Usage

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

## Development

```bash
uv run harness check
uv run pytest
```
