"""Device-agnostic JSON Lines (JSONL) formatting, file appending, and adapter streaming."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path

from energy_monitor.model import DeviceAdapter, ReadingValue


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


def stream_adapter_jsonl(
    adapter: DeviceAdapter,
    interval: float,
    max_samples: int | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Iterator[str]:
    """Continuously poll any DeviceAdapter over a persistent session and yield JSONL lines."""
    _validate_stream_args(interval, max_samples)
    emitted = 0
    with adapter.connect() as session:
        while True:
            yield format_jsonl_record(session.read_snapshot())
            emitted += 1
            if max_samples is not None and emitted >= max_samples:
                return
            sleep_fn(interval)
