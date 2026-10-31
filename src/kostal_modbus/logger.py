"""Continuous telemetry polling and JSON Lines (JSONL) logging for KOSTAL and Sonnen."""

from __future__ import annotations

import http.client
import json
import socket
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from kostal_modbus.core import read_holding_bytes
from kostal_modbus.model import ModbusConfig, RegisterSpec, SonnenConfig, decode_register
from kostal_modbus.sonnen import read_sonnen_snapshot
from kostal_modbus.sunspec import (
    decode_model_1,
    discover_sunspec_blocks,
    read_sunspec_snapshot,
)

ReadingValue = float | int | str


def utc_timestamp() -> str:
    """Return the current UTC time formatted as an ISO-8601 string with Z suffix."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def format_jsonl_record(
    readings: Mapping[str, ReadingValue],
    timestamp: str | None = None,
) -> str:
    """Serialize a single telemetry sample with an ISO-8601 timestamp as a compact JSONL line."""
    record: dict[str, ReadingValue] = {"timestamp": timestamp or utc_timestamp(), **readings}
    return json.dumps(record, separators=(",", ":"))


def append_jsonl_file(path: Path, line: str) -> None:
    """Append a single JSONL record line to path and flush immediately."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{line}\n")
        handle.flush()


def _validate_stream_args(interval: float, max_samples: int | None) -> None:
    if interval <= 0:
        raise ValueError("interval must be positive")
    if max_samples is not None and max_samples < 1:
        raise ValueError("max_samples must be at least 1")


def _poll_registers_on_socket(
    sock: socket.socket, unit_id: int, registers: Sequence[RegisterSpec]
) -> dict[str, ReadingValue]:
    return {
        spec.name: decode_register(
            spec, read_holding_bytes(sock, unit_id, spec.address, spec.count, transaction_id=num)
        )
        for num, spec in enumerate(registers, start=1)
    }


def stream_jsonl_records(
    connection: ModbusConfig,
    registers: Sequence[RegisterSpec],
    interval: float,
    max_samples: int | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Iterator[str]:
    """Continuously poll registers over a persistent TCP socket and yield JSONL lines."""
    _validate_stream_args(interval, max_samples)
    emitted = 0
    with socket.create_connection(
        (connection.host, connection.port), timeout=connection.timeout
    ) as sock:
        while True:
            readings = _poll_registers_on_socket(sock, connection.unit_id, registers)
            yield format_jsonl_record(readings)
            emitted += 1
            if max_samples is not None and emitted >= max_samples:
                return
            sleep_fn(interval)


def stream_sunspec_jsonl_records(
    connection: ModbusConfig,
    interval: float,
    max_samples: int | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Iterator[str]:
    """Discover SunSpec blocks once, then poll Models 113 & 160 over a persistent TCP socket."""
    _validate_stream_args(interval, max_samples)
    emitted = 0
    with socket.create_connection(
        (connection.host, connection.port), timeout=connection.timeout
    ) as sock:
        blocks = discover_sunspec_blocks(sock, connection.unit_id)
        identity: dict[str, ReadingValue] = {}
        if 1 in blocks:
            blk = blocks[1]
            identity = decode_model_1(
                read_holding_bytes(sock, connection.unit_id, blk.address, blk.length)
            )
        while True:
            readings = read_sunspec_snapshot(sock, connection.unit_id, blocks, identity)
            yield format_jsonl_record(readings)
            emitted += 1
            if max_samples is not None and emitted >= max_samples:
                return
            sleep_fn(interval)


def stream_sonnen_jsonl_records(
    connection: SonnenConfig,
    interval: float,
    max_samples: int | None = None,
    include_battery: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Iterator[str]:
    """Continuously poll SonnenBatterie telemetry over HTTP keep-alive and yield JSONL lines."""
    _validate_stream_args(interval, max_samples)
    emitted = 0
    conn = http.client.HTTPConnection(connection.host, connection.port, timeout=connection.timeout)
    try:
        while True:
            readings = read_sonnen_snapshot(
                conn, connection.auth_token, include_battery=include_battery
            )
            yield format_jsonl_record(readings)
            emitted += 1
            if max_samples is not None and emitted >= max_samples:
                return
            sleep_fn(interval)
    finally:
        conn.close()
