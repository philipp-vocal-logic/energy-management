"""Contract and offline-asset tests for the local modular web dashboard UI."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from starlette.testclient import TestClient
from trace_check import trace

from energy_monitor.api import create_app
from energy_monitor.devices.replay import build_replay_adapters
from energy_monitor.model import CallbackSession, DaemonConfig, PollSession, ReadingValue
from energy_monitor.store import RollingStore

ASSET_ATTR_PATTERN = re.compile(r"""(?:href|src)=["']([^"']+)["']""")
ES_IMPORT_PATTERN = re.compile(r"""from\s+["']([^"']+)["']""")
EXTERNAL_URL_PATTERN = re.compile(r"https?://", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _CustomDeviceAdapter:
    device_id: str
    kind: str
    label: str

    @contextmanager
    def connect(self) -> Iterator[PollSession]:
        def _read() -> dict[str, ReadingValue]:
            return {"charging_power_w": 7400, "vehicle_connected": "yes"}

        yield CallbackSession(_read)


@trace("REQ-UI")
def test_dashboard_root_and_all_local_modules_resolve_offline() -> None:
    adapters = [*build_replay_adapters(), _CustomDeviceAdapter("wallbox", "charger", "Wallbox")]
    store = RollingStore(adapters, max_samples=60, clock=lambda: 3000.0)
    store.record_snapshot("wallbox", {"charging_power_w": 7400}, timestamp=3000.0)

    app = create_app(
        store=store, daemon_config=DaemonConfig(poll_interval=5.0), clock=lambda: 3000.0
    )
    with TestClient(app) as client:
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "text/html" in root_resp.headers["content-type"]
        html = root_resp.text
        assert 'id="energy-summary"' in html
        assert 'id="history-chart"' in html
        assert 'id="device-grid"' in html
        assert 'id="view-settings"' in html
        assert 'id="rolling-window"' in html
        assert 'id="pause-toggle"' in html
        assert 'id="buffer-max-samples"' in html
        assert 'id="clear-history-btn"' in html
        assert 'id="series-picker"' in html
        assert 'id="device-toggles"' in html
        assert EXTERNAL_URL_PATTERN.search(html) is None

        referenced = ASSET_ATTR_PATTERN.findall(html)
        assert "/vendor/pico.min.css" in referenced
        assert "/vendor/uPlot.iife.min.js" in referenced
        assert "/js/app.js" in referenced

        for asset_path in referenced:
            assert asset_path.startswith("/")
            asset_resp = client.get(asset_path)
            assert asset_resp.status_code == 200, f"missing asset {asset_path}"
            if not asset_path.startswith("/vendor/"):
                assert EXTERNAL_URL_PATTERN.search(asset_resp.text) is None

        js_queue = ["/js/app.js"]
        visited: set[str] = set()
        while js_queue:
            current_js = js_queue.pop()
            if current_js in visited:
                continue
            visited.add(current_js)
            js_resp = client.get(current_js)
            assert js_resp.status_code == 200
            assert EXTERNAL_URL_PATTERN.search(js_resp.text) is None
            for rel_import in ES_IMPORT_PATTERN.findall(js_resp.text):
                assert rel_import.startswith("./")
                resolved = f"/js/{rel_import.removeprefix('./')}"
                js_queue.append(resolved)

        assert visited == {
            "/js/app.js",
            "/js/api.js",
            "/js/components.js",
            "/js/cards.js",
            "/js/chart.js",
            "/js/prefs.js",
        }

        # Verify API routes remain shadowed ahead of StaticFiles mount
        devices_resp = client.get("/api/devices")
        assert devices_resp.status_code == 200
        ids = [entry["id"] for entry in devices_resp.json()["devices"]]
        assert ids == ["kostal", "sonnen", "wallbox"]

        # Verify outage gap-splitting and unavailable-state handlers are served cleanly
        chart_js = client.get("/js/chart.js").text
        assert "export function resolveGapThreshold" in chart_js
        assert "export function buildColumnarMatrix" in chart_js
        assert "setConnectionState(" in chart_js
        assert "trailingTimestamp" in chart_js

        cards_js = client.get("/js/cards.js").text
        assert "daemonOnline" in cards_js
        assert "maskUnavailableReadings" in cards_js

        app_js = client.get("/js/app.js").text
        assert "markDaemonOffline" in app_js
