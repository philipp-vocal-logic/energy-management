"""Thread-safe in-memory store for latest device snapshots and bounded rolling history."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from energy_monitor.model import (
    DeviceAdapter,
    DeviceSnapshot,
    HistorySample,
    ReadingValue,
)


def _is_finite_number(reading: ReadingValue) -> bool:
    if isinstance(reading, bool) or not isinstance(reading, int | float):
        return False
    return math.isfinite(reading)


def _collect_online_numeric(
    order: tuple[str, ...], snapshots: Mapping[str, DeviceSnapshot]
) -> dict[str, float | int]:
    merged: dict[str, float | int] = {}
    for device_id in order:
        snap = snapshots[device_id]
        if snap.status != "online":
            continue
        for metric, reading in snap.readings.items():
            if _is_finite_number(reading) and isinstance(reading, int | float):
                merged[f"{device_id}.{metric}"] = reading
    return merged


class RollingStore:
    """Thread-safe store maintaining latest DeviceSnapshots and a FIFO HistorySample deque."""

    def __init__(
        self,
        adapters: Sequence[DeviceAdapter],
        max_samples: int = 720,
        bucket_seconds: float = 1.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if max_samples < 1:
            raise ValueError("max_samples must be at least 1")
        self._lock = threading.Lock()
        self._clock = clock
        self._bucket_seconds = max(0.0, bucket_seconds)
        self._order = tuple(adapter.device_id for adapter in adapters)
        self._snapshots: dict[str, DeviceSnapshot] = {
            adapter.device_id: DeviceSnapshot(
                device_id=adapter.device_id,
                kind=adapter.kind,
                label=adapter.label,
                status="offline",
                updated_at=None,
                error="awaiting initial poll",
                readings={},
            )
            for adapter in adapters
        }
        self._history: deque[HistorySample] = deque(maxlen=max_samples)

    def record_snapshot(
        self,
        device_id: str,
        readings: Mapping[str, ReadingValue],
        timestamp: float | None = None,
    ) -> None:
        """Record a successful poll for device_id and update or append the rolling history."""
        now = self._clock() if timestamp is None else timestamp
        with self._lock:
            current = self._snapshots[device_id]
            self._snapshots[device_id] = replace(
                current,
                status="online",
                updated_at=now,
                error=None,
                readings=dict(readings),
            )
            numeric = _collect_online_numeric(self._order, self._snapshots)
            if not numeric:
                return
            if self._history and (now - self._history[-1].timestamp) < self._bucket_seconds:
                self._history[-1] = HistorySample(timestamp=now, readings=numeric)
            else:
                self._history.append(HistorySample(timestamp=now, readings=numeric))

    def record_failure(self, device_id: str, failure_text: str) -> None:
        """Mark device_id offline with failure_text while preserving last-known readings."""
        with self._lock:
            current = self._snapshots[device_id]
            self._snapshots[device_id] = replace(
                current,
                status="offline",
                error=failure_text,
            )

    def list_devices(self) -> list[DeviceSnapshot]:
        """Return shallow copies of all configured DeviceSnapshots in declaration order."""
        with self._lock:
            return [
                replace(self._snapshots[dev_id], readings=dict(self._snapshots[dev_id].readings))
                for dev_id in self._order
            ]

    def query_history(self, since: float | None = None) -> list[HistorySample]:
        """Return rolling HistorySamples, optionally filtered to timestamp > since."""
        with self._lock:
            return [
                HistorySample(timestamp=sample.timestamp, readings=dict(sample.readings))
                for sample in self._history
                if since is None or sample.timestamp > since
            ]
