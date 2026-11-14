"""CLI entrypoints for KOSTAL inverter, SonnenBatterie, and local telemetry daemon."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from energy_monitor.config import (
    load_system_config,
    select_kostal_config,
    select_sonnen_config,
)
from energy_monitor.devices.kostal import KostalAdapter, KostalConfig
from energy_monitor.devices.modbus import DEFAULT_REGISTERS, Kind, RegisterSpec
from energy_monitor.devices.sonnen import SonnenAdapter
from energy_monitor.logger import append_jsonl_file, stream_adapter_jsonl
from energy_monitor.model import DeviceAdapter, ReadingValue

COUNT_BY_KIND: dict[Kind, int] = {"uint16": 1, "uint32": 2, "float32": 2, "string": 8}


def _add_common_cli_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--device", help="Configured device_id under [devices.<id>]")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    parser.add_argument("--interval", type=float, help="Poll interval in seconds")
    parser.add_argument("--output", type=Path, help="Append JSONL records to file")
    parser.add_argument("--max-samples", type=int, help="Stop after N samples")


def _build_kostal_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kostal-modbus")
    _add_common_cli_args(parser)
    parser.add_argument("--sunspec", action="store_true", help="Force SunSpec block reads")
    parser.add_argument("--address", type=int, help="Single holding register address")
    parser.add_argument(
        "--kind", choices=("float32", "uint16", "uint32", "string"), default="float32"
    )
    parser.add_argument("--count", type=int, help="Register count override")
    return parser


def _build_sonnen_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sonnen-battery")
    _add_common_cli_args(parser)
    parser.add_argument(
        "--battery", action="store_true", help="Include BMS cell and cycle telemetry"
    )
    return parser


def _select_registers(
    args: argparse.Namespace, config: KostalConfig
) -> Sequence[RegisterSpec] | None:
    if args.sunspec or (config.sunspec and args.address is None):
        return None
    if args.address is None:
        return DEFAULT_REGISTERS
    kind: Kind = args.kind
    count = args.count if args.count is not None else COUNT_BY_KIND[kind]
    return (RegisterSpec(f"register_{args.address}", args.address, count, kind),)


def _format_lines(
    registers: Sequence[RegisterSpec] | None, readings: Mapping[str, ReadingValue]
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


def _execute_adapter_cli(
    adapter: DeviceAdapter,
    args: argparse.Namespace,
    registers: Sequence[RegisterSpec] | None,
    error_tag: str,
) -> int:
    try:
        if args.interval is not None:
            stream = stream_adapter_jsonl(adapter, args.interval, args.max_samples)
            return _write_stream(stream, args.output)
        with adapter.connect() as session:
            readings = session.read_snapshot()
    except (OSError, ValueError) as failure:
        print(f"{adapter.device_id} [{error_tag}]: {failure}", file=sys.stderr)
        return 1
    output = json.dumps(readings, indent=2) if args.json else _format_lines(registers, readings)
    print(output)
    return 0


def kostal_main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for reading or logging KOSTAL inverter telemetry."""
    args = _build_kostal_parser().parse_args(argv)
    try:
        device_cfg = select_kostal_config(load_system_config(args.config), args.device)
    except (OSError, ValueError) as failure:
        print(f"{args.config} [ERR_CONFIG]: {failure}", file=sys.stderr)
        return 2
    registers = _select_registers(args, device_cfg)
    adapter = KostalAdapter(
        device_id=device_cfg.device_id,
        label=device_cfg.label,
        connection=device_cfg.modbus,
        sunspec=registers is None,
        registers=registers or DEFAULT_REGISTERS,
    )
    return _execute_adapter_cli(adapter, args, registers, "ERR_MODBUS")


def sonnen_main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for reading or logging SonnenBatterie telemetry."""
    args = _build_sonnen_parser().parse_args(argv)
    try:
        device_cfg = select_sonnen_config(load_system_config(args.config), args.device)
    except (OSError, ValueError) as failure:
        print(f"{args.config} [ERR_CONFIG]: {failure}", file=sys.stderr)
        return 2
    if args.battery:
        device_cfg = replace(device_cfg, include_battery=True)
    adapter = SonnenAdapter(
        device_id=device_cfg.device_id,
        label=device_cfg.label,
        connection=device_cfg,
    )
    return _execute_adapter_cli(adapter, args, None, "ERR_SONNEN")


def daemon_main(argv: Sequence[str] | None = None) -> int:
    """Placeholder daemon entrypoint wired in Phase 3."""
    _ = argv
    raise NotImplementedError("energy-daemon is wired in the telemetry daemon feature phase")
