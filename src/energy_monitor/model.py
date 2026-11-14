"""Shared telemetry envelopes, daemon configuration, and device adapter protocols."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Literal, Protocol

ReadingValue = float | int | str
DeviceStatus = Literal["online", "offline"]


@dataclass(frozen=True, slots=True)
class DaemonConfig:
    """HTTP server and polling parameters for the local telemetry daemon."""

    host: str = "127.0.0.1"
    port: int = 8080
    poll_interval: float = 5.0
    history_max_samples: int = 720


@dataclass(frozen=True, slots=True)
class UiConfig:
    """Static dashboard build and default browser display settings."""

    title: str = "Energy Monitor"
    api_base_url: str = ""
    base_path: str = "/"
    poll_interval: float = 5.0
    history_max_samples: int = 720
    request_timeout_ms: int = 4000
    show_summary: bool = True
    show_chart: bool = True
    compact_cards: bool = False
    window_seconds: int = 3600
    hidden_devices: tuple[str, ...] = ()
    selected_series: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class DeviceSnapshot:
    """Normalized live state envelope for any configured energy device."""

    device_id: str
    kind: str
    label: str
    status: DeviceStatus
    updated_at: float | None
    error: str | None
    readings: dict[str, ReadingValue]


@dataclass(frozen=True, slots=True)
class HistorySample:
    """Single point-in-time numeric sample stored in the rolling history buffer."""

    timestamp: float
    readings: dict[str, float | int]


class PollSession(Protocol):
    """Open device session capable of reading one normalized telemetry snapshot."""

    def read_snapshot(self) -> dict[str, ReadingValue]:
        """Read and return current key-value telemetry measurements."""


@dataclass(frozen=True, slots=True)
class CallbackSession:
    """PollSession delegating snapshot reads to a bound zero-argument callable."""

    reader: Callable[[], dict[str, ReadingValue]]

    def read_snapshot(self) -> dict[str, ReadingValue]:
        """Invoke the bound snapshot reader."""
        return self.reader()


class DeviceAdapter(Protocol):
    """Uniform contract implemented by every device driver (Modbus, HTTP, replay, etc.)."""

    device_id: str
    kind: str
    label: str

    def connect(self) -> AbstractContextManager[PollSession]:
        """Open a persistent session to the device and close it on exit."""
