"""CLI entrypoint for reading and logging KOSTAL inverter telemetry over Modbus TCP."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

from kostal_modbus.config import load_config
from kostal_modbus.core import read_telemetry
from kostal_modbus.logger import (
    append_jsonl_file,
    stream_jsonl_records,
    stream_sunspec_jsonl_records,
)
from kostal_modbus.model import DEFAULT_REGISTERS, Kind, RegisterSpec
from kostal_modbus.sunspec import read_sunspec_telemetry

COUNT_BY_KIND: dict[Kind, int] = {"uint16": 1, "uint32": 2, "float32": 2, "string": 8}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kostal-modbus")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--sunspec", action="store_true", help="Use SunSpec block reads")
    parser.add_argument("--address", type=int, help="Single holding register address")
    parser.add_argument(
        "--kind", choices=("float32", "uint16", "uint32", "string"), default="float32"
    )
    parser.add_argument("--count", type=int, help="Register count override")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    parser.add_argument("--interval", type=float, help="Poll interval in seconds")
    parser.add_argument("--output", type=Path, help="Append JSONL records to file")
    parser.add_argument("--max-samples", type=int, help="Stop after N samples")
    return parser


def _select_registers(args: argparse.Namespace) -> Sequence[RegisterSpec] | None:
    if args.sunspec:
        return None
    if args.address is None:
        return DEFAULT_REGISTERS
    kind: Kind = args.kind
    count = args.count if args.count is not None else COUNT_BY_KIND[kind]
    return (RegisterSpec(f"register_{args.address}", args.address, count, kind),)


def _format_lines(
    registers: Sequence[RegisterSpec] | None, readings: Mapping[str, float | int | str]
) -> str:
    if registers is None:
        return "\n".join(f"{name}: {reading}" for name, reading in readings.items())
    return "\n".join(
        f"{spec.name}: {readings[spec.name]}{f' {spec.unit}' if spec.unit else ''}"
        for spec in registers
    )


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
    """Parse CLI arguments, load Modbus config, and read or continuously log telemetry."""
    args = _build_parser().parse_args(argv)
    try:
        connection = load_config(args.config)
    except (OSError, ValueError) as failure:
        print(f"{args.config} [ERR_CONFIG]: {failure}", file=sys.stderr)
        return 2
    registers = _select_registers(args)
    try:
        if args.interval is not None:
            stream = (
                stream_sunspec_jsonl_records(connection, args.interval, args.max_samples)
                if registers is None
                else stream_jsonl_records(connection, registers, args.interval, args.max_samples)
            )
            return _write_stream(stream, args.output)
        readings = (
            read_sunspec_telemetry(connection)
            if registers is None
            else read_telemetry(connection, registers)
        )
    except (OSError, ValueError) as failure:
        print(f"kostal-modbus [ERR_MODBUS]: {failure}", file=sys.stderr)
        return 1
    print(json.dumps(readings, indent=2) if args.json else _format_lines(registers, readings))
    return 0
