"""Starlette ASGI application serving live device snapshots, history, and local Web UI."""

from __future__ import annotations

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


def _serialize_device(snapshot: DeviceSnapshot) -> dict[str, Any]:
    return {
        "id": snapshot.device_id,
        "kind": snapshot.kind,
        "label": snapshot.label,
        "status": snapshot.status,
        "updated_at": snapshot.updated_at,
        "error": snapshot.error,
        "readings": snapshot.readings,
    }


def _serialize_sample(sample: HistorySample) -> dict[str, Any]:
    return {
        "timestamp": sample.timestamp,
        "readings": sample.readings,
    }


def _parse_since_param(raw_since: str | None) -> float | None:
    if raw_since is None or not raw_since.strip():
        return None
    parsed = float(raw_since)
    if not math.isfinite(parsed):
        raise ValueError("since must be finite")
    return parsed


def create_app(
    store: RollingStore,
    daemon_config: DaemonConfig,
    poller_group: PollerGroup | None = None,
    clock: Callable[[], float] = time.time,
) -> Starlette:
    """Create the read-only Starlette ASGI telemetry and static dashboard application."""

    @asynccontextmanager
    async def _lifespan(_app: Starlette) -> AsyncIterator[None]:
        if poller_group is None:
            yield
            return
        with poller_group:
            yield

    async def get_devices(_request: Request) -> JSONResponse:
        payload = {
            "server_timestamp": clock(),
            "poll_interval": daemon_config.poll_interval,
            "devices": [_serialize_device(snap) for snap in store.list_devices()],
        }
        return JSONResponse(payload)

    async def get_history(request: Request) -> JSONResponse:
        try:
            since = _parse_since_param(request.query_params.get("since"))
        except ValueError:
            return JSONResponse({"error": "invalid 'since' query parameter"}, status_code=400)
        payload = {
            "server_timestamp": clock(),
            "samples": [_serialize_sample(sample) for sample in store.query_history(since=since)],
        }
        return JSONResponse(payload)

    routes: list[BaseRoute] = [
        Route("/api/devices", get_devices, methods=["GET"]),
        Route("/api/history", get_history, methods=["GET"]),
        Mount("/", app=StaticFiles(packages=[("energy_monitor", "web")], html=True), name="web"),
    ]
    return Starlette(routes=routes, lifespan=_lifespan)
