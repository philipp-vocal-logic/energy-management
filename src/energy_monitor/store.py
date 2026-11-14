"""Thread-safe in-memory store for latest device snapshots and bounded rolling history."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from energy_monitor.model import DeviceAdapter, DeviceSnapshot, HistorySample, ReadingValue

STATIC_HISTORY_METRICS: frozenset[str] = frozenset({"unit_id", "battery_modules"})
SAMPLE_BOUNDS = (10, 10_000)


def _collect_online_numeric(
    order: tuple[str, ...], snapshots: Mapping[str, DeviceSnapshot], ignored: frozenset[str]
) -> dict[str, float | int]:
    return {
        f"{dev}.{k}": r
        for dev in order
        if snapshots[dev].status == "online"
        for k, r in snapshots[dev].readings.items()
        if k not in ignored
        and not isinstance(r, bool)
        and isinstance(r, int | float)
        and math.isfinite(r)
    }


class RollingStore:
    """Thread-safe store maintaining latest DeviceSnapshots and a FIFO HistorySample deque."""

    def __init__(
        self,
        adapters: Sequence[DeviceAdapter],
        max_samples: int = 720,
        bucket_seconds: float = 1.0,
        clock: Callable[[], float] = time.time,
        ignored_metrics: frozenset[str] = STATIC_HISTORY_METRICS,
    ) -> None:
        if max_samples < 1:
            raise ValueError("max_samples must be at least 1")
        self._lock = threading.Lock()
        self._clock = clock
        self._bucket_seconds = max(0.0, bucket_seconds)
        self._max_samples = max_samples
        self._ignored = ignored_metrics
        self._revision = 0
        self._order = tuple(adapter.device_id for adapter in adapters)
        self._snapshots: dict[str, DeviceSnapshot] = {
            a.device_id: DeviceSnapshot(
                a.device_id, a.kind, a.label, "offline", None, "awaiting initial poll", {}
            )
            for a in adapters
        }
        self._history: deque[HistorySample] = deque(maxlen=max_samples)

    @property
    def max_samples(self) -> int:
        """Current maximum capacity of the rolling history buffer."""
        with self._lock:
            return self._max_samples

    def _snapshot_copies(self) -> list[DeviceSnapshot]:
        return [
            replace(self._snapshots[d], readings=dict(self._snapshots[d].readings))
            for d in self._order
        ]

    def _history_copies(self, since: float | None) -> list[HistorySample]:
        return [
            HistorySample(timestamp=s.timestamp, readings=dict(s.readings))
            for s in self._history
            if since is None or s.timestamp > since
        ]

    def record_snapshot(
        self, device_id: str, readings: Mapping[str, ReadingValue], timestamp: float | None = None
    ) -> None:
        """Record a successful poll for device_id and update or append the rolling history."""
        now = self._clock() if timestamp is None else timestamp
        with self._lock:
            self._snapshots[device_id] = replace(
                self._snapshots[device_id],
                status="online",
                updated_at=now,
                error=None,
                readings=dict(readings),
            )
            self._revision += 1
            numeric = _collect_online_numeric(self._order, self._snapshots, self._ignored)
            if not numeric:
                return
            if self._history and (now - self._history[-1].timestamp) < self._bucket_seconds:
                self._history[-1] = HistorySample(timestamp=now, readings=numeric)
            else:
                self._history.append(HistorySample(timestamp=now, readings=numeric))

    def record_failure(self, device_id: str, failure_text: str) -> None:
        """Mark device_id offline with failure_text while preserving last-known readings."""
        with self._lock:
            self._snapshots[device_id] = replace(
                self._snapshots[device_id], status="offline", error=failure_text
            )
            self._revision += 1

    def clear_history(self) -> int:
        """Clear all buffered rolling history samples and return the new state revision."""
        with self._lock:
            self._history.clear()
            self._revision += 1
            return self._revision

    def reconfigure_history(self, max_samples: int) -> int:
        """Resize the rolling history buffer while retaining the newest samples."""
        lo, hi = SAMPLE_BOUNDS
        if not (lo <= max_samples <= hi):
            raise ValueError(f"max_samples must be in {lo}..{hi}")
        with self._lock:
            self._max_samples = max_samples
            self._history = deque(self._history, maxlen=max_samples)
            self._revision += 1
            return self._revision

    def list_devices(self) -> list[DeviceSnapshot]:
        """Return shallow copies of all configured DeviceSnapshots in declaration order."""
        with self._lock:
            return self._snapshot_copies()

    def query_history(self, since: float | None = None) -> list[HistorySample]:
        """Return rolling HistorySamples, optionally filtered to timestamp > since."""
        with self._lock:
            return self._history_copies(since)

    def read_state(
        self, since: float | None = None, known_revision: int | None = None
    ) -> tuple[int, int, list[DeviceSnapshot], list[HistorySample]]:
        """Return (revision, max_samples, devices, history) or empty lists when rev matches."""
        with self._lock:
            if known_revision is not None and known_revision == self._revision:
                return self._revision, self._max_samples, [], []
            return (
                self._revision,
                self._max_samples,
                self._snapshot_copies(),
                self._history_copies(since),
            )
