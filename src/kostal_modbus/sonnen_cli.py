"""CLI entrypoint for reading and logging SonnenBatterie telemetry over HTTP API v2."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

from kostal_modbus.config import load_sonnen_config
from kostal_modbus.logger import append_jsonl_file, stream_sonnen_jsonl_records
from kostal_modbus.sonnen import read_sonnen_telemetry


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sonnen-battery")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument(
        "--battery", action="store_true", help="Include BMS cell and cycle telemetry"
    )
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    parser.add_argument("--interval", type=float, help="Poll interval in seconds")
    parser.add_argument("--output", type=Path, help="Append JSONL records to file")
    parser.add_argument("--max-samples", type=int, help="Stop after N samples")
    return parser


def _write_stream(stream: Iterator[str], output_path: Path | None) -> int:
    try:
        for line in stream:
            if output_path is not None:
                append_jsonl_file(output_path, line)
            else:
                print(line, flush=True)
    except KeyboardInterrupt:
        return 0
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments, load Sonnen config, and read or continuously log telemetry."""
    args = _build_parser().parse_args(argv)
    try:
        connection = load_sonnen_config(args.config)
    except (OSError, ValueError) as failure:
        print(f"{args.config} [ERR_CONFIG]: {failure}", file=sys.stderr)
        return 2
    try:
        if args.interval is not None:
            stream = stream_sonnen_jsonl_records(
                connection,
                args.interval,
                args.max_samples,
                include_battery=args.battery,
            )
            return _write_stream(stream, args.output)
        readings = read_sonnen_telemetry(connection, include_battery=args.battery)
    except (OSError, ValueError) as failure:
        print(f"sonnen-battery [ERR_SONNEN]: {failure}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(readings, indent=2))
    else:
        print("\n".join(f"{name}: {reading}" for name, reading in readings.items()))
    return 0
