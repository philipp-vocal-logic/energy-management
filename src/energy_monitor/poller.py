"""Resilient background polling threads isolating each DeviceAdapter with backoff."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from types import TracebackType

from energy_monitor.model import DeviceAdapter, PollSession
from energy_monitor.store import RollingStore

MAX_BACKOFF_SECONDS = 60.0


def _poll_session_loop(
    adapter: DeviceAdapter,
    session: PollSession,
    store: RollingStore,
    interval: float,
    stop_event: threading.Event,
) -> None:
    while not stop_event.is_set():
        readings = session.read_snapshot()
        store.record_snapshot(adapter.device_id, readings)
        if stop_event.wait(interval):
            return


def _run_device_poller(
    adapter: DeviceAdapter,
    store: RollingStore,
    interval: float,
    stop_event: threading.Event,
) -> None:
    failures = 0
    while not stop_event.is_set():
        try:
            with adapter.connect() as session:
                failures = 0
                _poll_session_loop(adapter, session, store, interval, stop_event)
        except Exception as failure:
            store.record_failure(adapter.device_id, str(failure))
            delay = min(interval * (2**failures), MAX_BACKOFF_SECONDS)
            failures = min(failures + 1, 6)
            if stop_event.wait(delay):
                return


class PollerGroup:
    """Lifecycle controller running one resilient daemon poller thread per DeviceAdapter."""

    def __init__(
        self,
        adapters: Sequence[DeviceAdapter],
        store: RollingStore,
        interval: float,
    ) -> None:
        if interval <= 0:
            raise ValueError("interval must be positive")
        self._adapters = tuple(adapters)
        self._store = store
        self._interval = interval
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        """Spawn and start background poller threads for all configured adapters."""
        if self._threads:
            return
        self._stop_event.clear()
        for adapter in self._adapters:
            worker = threading.Thread(
                target=_run_device_poller,
                args=(adapter, self._store, self._interval, self._stop_event),
                name=f"poller-{adapter.device_id}",
                daemon=True,
            )
            worker.start()
            self._threads.append(worker)

    def stop(self, timeout: float = 3.0) -> None:
        """Signal all poller threads to exit and join them up to timeout seconds."""
        self._stop_event.set()
        for worker in self._threads:
            worker.join(timeout=timeout)
        self._threads.clear()

    def __enter__(self) -> PollerGroup:
        self.start()
        return self

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        _ = (error_type, error, traceback)
        self.stop()
