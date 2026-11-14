"""CLI entrypoints for KOSTAL inverter, SonnenBatterie, and local telemetry daemon."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import uvicorn

from energy_monitor.api import create_app
from energy_monitor.config import load_system_config, select_kostal_config, select_sonnen_config
from energy_monitor.devices import build_adapters
from energy_monitor.devices.kostal import KostalAdapter, KostalConfig
from energy_monitor.devices.modbus import DEFAULT_REGISTERS, Kind, RegisterSpec
from energy_monitor.devices.replay import build_replay_adapters
from energy_monitor.devices.sonnen import SonnenAdapter
from energy_monitor.logger import append_jsonl_file, stream_adapter_jsonl
from energy_monitor.model import DaemonConfig, DeviceAdapter, ReadingValue
from energy_monitor.poller import PollerGroup
from energy_monitor.store import RollingStore

COUNT_BY_KIND: dict[Kind, int] = {"uint16": 1, "uint32": 2, "float32": 2, "string": 8}


def _build_device_parser(prog: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--device")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--interval", type=float)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-samples", type=int)
    return parser


def _build_kostal_parser() -> argparse.ArgumentParser:
    parser = _build_device_parser("kostal-modbus")
    parser.add_argument("--sunspec", action="store_true")
    parser.add_argument("--address", type=int)
    parser.add_argument(
        "--kind", choices=("float32", "uint16", "uint32", "string"), default="float32"
    )
    parser.add_argument("--count", type=int)
    return parser


def _build_daemon_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="energy-daemon")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--interval", type=float)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--replay-file", type=Path, default=Path("sonnen.jsonl"))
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
        pass
    return 0


def _execute_adapter_cli(
    adapter: DeviceAdapter,
    args: argparse.Namespace,
    registers: Sequence[RegisterSpec] | None,
    error_tag: str,
) -> int:
    try:
        if args.interval is not None:
            return _write_stream(
                stream_adapter_jsonl(adapter, args.interval, args.max_samples), args.output
            )
        with adapter.connect() as session:
            readings = session.read_snapshot()
    except (OSError, ValueError) as failure:
        print(f"{adapter.device_id} [{error_tag}]: {failure}", file=sys.stderr)
        return 1
    print(json.dumps(readings, indent=2) if args.json else _format_lines(registers, readings))
    return 0


def kostal_main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for reading or logging KOSTAL inverter telemetry."""
    args = _build_kostal_parser().parse_args(argv)
    try:
        cfg = select_kostal_config(load_system_config(args.config), args.device)
    except (OSError, ValueError) as failure:
        print(f"{args.config} [ERR_CONFIG]: {failure}", file=sys.stderr)
        return 2
    regs = _select_registers(args, cfg)
    adapter = KostalAdapter(
        cfg.device_id, cfg.label, cfg.modbus, regs is None, regs or DEFAULT_REGISTERS
    )
    return _execute_adapter_cli(adapter, args, regs, "ERR_MODBUS")


def sonnen_main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for reading or logging SonnenBatterie telemetry."""
    parser = _build_device_parser("sonnen-battery")
    parser.add_argument("--battery", action="store_true")
    args = parser.parse_args(argv)
    try:
        cfg = select_sonnen_config(load_system_config(args.config), args.device)
    except (OSError, ValueError) as failure:
        print(f"{args.config} [ERR_CONFIG]: {failure}", file=sys.stderr)
        return 2
    cfg = replace(cfg, include_battery=True) if args.battery else cfg
    return _execute_adapter_cli(
        SonnenAdapter(cfg.device_id, cfg.label, cfg), args, None, "ERR_SONNEN"
    )


def _resolve_daemon_setup(args: argparse.Namespace) -> tuple[DaemonConfig, list[DeviceAdapter]]:
    if args.replay:
        base = load_system_config(args.config).daemon if args.config.is_file() else DaemonConfig()
        adapters = build_replay_adapters(args.replay_file)
    else:
        loaded = load_system_config(args.config)
        base, adapters = loaded.daemon, build_adapters(loaded.devices)
    daemon_cfg = DaemonConfig(
        host=args.host or base.host,
        port=args.port if args.port is not None else base.port,
        poll_interval=args.interval if args.interval is not None else base.poll_interval,
        history_max_samples=base.history_max_samples,
    )
    return daemon_cfg, adapters


def daemon_main(argv: Sequence[str] | None = None) -> int:
    """Start the local HTTP API and web dashboard daemon."""
    args = _build_daemon_parser().parse_args(argv)
    try:
        daemon_cfg, adapters = _resolve_daemon_setup(args)
        bucket = min(1.0, daemon_cfg.poll_interval * 0.5)
        store = RollingStore(
            adapters, max_samples=daemon_cfg.history_max_samples, bucket_seconds=bucket
        )
        poller = PollerGroup(adapters, store, interval=daemon_cfg.poll_interval)
    except (OSError, ValueError) as failure:
        print(f"{args.config} [ERR_CONFIG]: {failure}", file=sys.stderr)
        return 2
    uvicorn.run(create_app(store, daemon_cfg, poller), host=daemon_cfg.host, port=daemon_cfg.port)
    return 0
