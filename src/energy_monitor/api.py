"""Starlette ASGI application serving live device snapshots, history, and local Web UI."""

from __future__ import annotations

import json
import math
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles

from energy_monitor.model import DaemonConfig, DeviceSnapshot, HistorySample
from energy_monitor.poller import PollerGroup
from energy_monitor.store import RollingStore


def _serialize_device(s: DeviceSnapshot) -> dict[str, Any]:
    return {
        "id": s.device_id,
        "kind": s.kind,
        "label": s.label,
        "status": s.status,
        "updated_at": s.updated_at,
        "error": s.error,
        "readings": s.readings,
    }


def _serialize_sample(sample: HistorySample) -> dict[str, Any]:
    return {"timestamp": sample.timestamp, "readings": sample.readings}


def _parse_since(raw: str | None) -> float | None:
    if raw is None or not raw.strip():
        return None
    parsed = float(raw)
    if not math.isfinite(parsed):
        raise ValueError("since must be finite")
    return parsed


def _parse_max_samples_body(body: Any) -> int:
    if not isinstance(body, dict):
        raise ValueError("body must be JSON object")
    max_samples = body.get("max_samples")
    if isinstance(max_samples, bool) or not isinstance(max_samples, int):
        raise ValueError("max_samples must be an integer")
    return max_samples


class _ApiHandlers:
    def __init__(
        self, store: RollingStore, daemon_config: DaemonConfig, clock: Callable[[], float]
    ) -> None:
        self._store, self._daemon_config, self._clock = store, daemon_config, clock

    async def get_devices(self, _request: Request) -> JSONResponse:
        devices = [_serialize_device(snap) for snap in self._store.list_devices()]
        return JSONResponse(
            {
                "server_timestamp": self._clock(),
                "poll_interval": self._daemon_config.poll_interval,
                "devices": devices,
            }
        )

    async def get_history(self, request: Request) -> JSONResponse:
        try:
            since = _parse_since(request.query_params.get("since"))
        except ValueError:
            return JSONResponse({"error": "invalid 'since' query parameter"}, status_code=400)
        samples = [_serialize_sample(s) for s in self._store.query_history(since=since)]
        return JSONResponse({"server_timestamp": self._clock(), "samples": samples})

    async def get_state(self, request: Request) -> JSONResponse:
        try:
            since = _parse_since(request.query_params.get("since"))
            raw_rev = request.query_params.get("rev")
            known_rev = int(raw_rev) if raw_rev is not None and raw_rev.strip() else None
        except ValueError:
            return JSONResponse({"error": "invalid query parameter"}, status_code=400)
        rev, max_samples, devices, samples = self._store.read_state(
            since=since, known_revision=known_rev
        )
        if known_rev is not None and known_rev == rev:
            return JSONResponse(
                {
                    "unchanged": True,
                    "server_timestamp": self._clock(),
                    "revision": rev,
                    "history_max_samples": max_samples,
                }
            )
        return JSONResponse(
            {
                "unchanged": False,
                "server_timestamp": self._clock(),
                "revision": rev,
                "poll_interval": self._daemon_config.poll_interval,
                "history_max_samples": max_samples,
                "devices": [_serialize_device(snap) for snap in devices],
                "samples": [_serialize_sample(sample) for sample in samples],
            }
        )

    async def post_history_config(self, request: Request) -> JSONResponse:
        try:
            rev = self._store.reconfigure_history(_parse_max_samples_body(await request.json()))
        except (ValueError, json.JSONDecodeError) as failure:
            return JSONResponse({"error": str(failure)}, status_code=400)
        return JSONResponse({"revision": rev, "history_max_samples": self._store.max_samples})

    async def post_history_clear(self, _request: Request) -> JSONResponse:
        rev = self._store.clear_history()
        return JSONResponse({"revision": rev, "history_max_samples": self._store.max_samples})


def create_app(
    store: RollingStore,
    daemon_config: DaemonConfig,
    poller_group: PollerGroup | None = None,
    clock: Callable[[], float] = time.time,
) -> Starlette:
    """Create the read/configure Starlette ASGI telemetry and static dashboard application."""

    @asynccontextmanager
    async def _lifespan(_app: Starlette) -> AsyncIterator[None]:
        if poller_group is None:
            yield
            return
        with poller_group:
            yield

    handlers = _ApiHandlers(store, daemon_config, clock)
    routes: list[BaseRoute] = [
        Route("/api/state", handlers.get_state, methods=["GET"]),
        Route("/api/devices", handlers.get_devices, methods=["GET"]),
        Route("/api/history", handlers.get_history, methods=["GET"]),
        Route("/api/history/config", handlers.post_history_config, methods=["POST"]),
        Route("/api/history/clear", handlers.post_history_clear, methods=["POST"]),
        Mount("/", app=StaticFiles(packages=[("energy_monitor", "web")], html=True), name="web"),
    ]
    return Starlette(routes=routes, lifespan=_lifespan)
